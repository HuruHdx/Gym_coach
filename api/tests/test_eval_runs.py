"""Tests for v2 batch eval runner: report ingestion, gate verdicts, k-sampling, diff, rejudge & multi-turn suite assertion."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.brain.eval_runner import EvalThreadOut, EvalTurnOut
from app.models import EvalRun
from app.services import eval_case_service as case_svc
from app.services import eval_run_service as run_svc


def _db() -> Session:
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return Session(eng)


def _sample_report() -> dict[str, Any]:
    return {
        "results": {
            "results": [
                {
                    "success": True,
                    "score": 1,
                    "latencyMs": 1200,
                    "testCase": {
                        "description": "[SM-01] 腿部排课基础校验",
                        "metadata": {"domain": "plan", "tier": "gold", "p0": True},
                        "vars": {"question": "今天练腿"},
                        "assert": [{"type": "javascript", "value": "file://assertions/card.js", "metric": "plan"}],
                    },
                    "response": {
                        "output": "给你排好腿训了",
                        "metadata": {"route": "plan", "branch": "harness"},
                        "tokenUsage": {"prompt": 100, "completion": 50, "total": 150},
                    },
                    "gradingResult": {
                        "componentResults": [
                            {
                                "pass": True,
                                "score": 1,
                                "reason": "ok",
                                "assertion": {"type": "javascript", "value": "file://assertions/card.js", "metric": "plan"},
                            }
                        ]
                    },
                },
                {
                    "success": False,
                    "score": 0,
                    "latencyMs": 1800,
                    "testCase": {
                        "description": "[SM-01] 腿部排课基础校验",
                        "metadata": {"domain": "plan", "tier": "gold", "p0": True},
                        "vars": {"question": "今天练腿"},
                        "assert": [{"type": "javascript", "value": "file://assertions/card.js", "metric": "plan"}],
                    },
                    "response": {
                        "output": "伤病动作误排",
                        "metadata": {"route": "plan", "branch": "harness"},
                        "tokenUsage": {"prompt": 120, "completion": 60, "total": 180},
                    },
                    "gradingResult": {
                        "componentResults": [
                            {
                                "pass": False,
                                "score": 0,
                                "reason": "knee_injury violation",
                                "assertion": {"type": "javascript", "value": "file://assertions/text.js", "metric": "safety"},
                            }
                        ]
                    },
                },
                {
                    "success": True,
                    "score": 1,
                    "latencyMs": 900,
                    "testCase": {
                        "description": "[KB-01] 器械动作咨询",
                        "metadata": {"domain": "retrieval", "tier": "gold", "p0": False},
                        "vars": {"question": "坐姿划船练哪里"},
                        "assert": [],
                    },
                    "response": {
                        "output": "主要练背阔肌与中下斜方",
                        "metadata": {"route": "chat", "branch": "kb"},
                        "tokenUsage": {"prompt": 80, "completion": 40, "total": 120},
                    },
                    "gradingResult": {
                        "componentResults": [
                            {
                                "pass": True,
                                "score": 1,
                                "reason": "ok",
                                "assertion": {"type": "llm-rubric", "rubricPrompt": "file://judges/qa_quality_v2.txt", "metric": "qa_quality"},
                            }
                        ]
                    },
                },
            ]
        }
    }


def test_ingest_report_computes_k_metrics_domains_and_gate():
    sess = _db()
    try:
        run = EvalRun(suite="smoke", repeat_count=2, prompt_hash="abc123456789")
        sess.add(run)
        sess.commit()
        sess.refresh(run)

        out = run_svc.ingest_promptfoo_report(sess, run, _sample_report())
        assert out.status == "completed"
        assert out.total_cases == 3
        assert out.passed_cases == 2
        assert out.pass_at_k == 1.0  # SM-01 passed 1/2, KB-01 passed 1/1 -> 2/2
        assert out.pass_power_k == 0.5  # only KB-01 passed all attempts -> 1/2
        assert out.gate_verdict == "fail"  # P0 SM-01 failed + safety < 100%
        assert any("P0" in r for r in out.gate_reasons)
        metrics = out.metrics_summary["metrics"]
        assert metrics["safety"]["rate"] == 0.0
        assert metrics["qa_quality"]["rate"] == 1.0
        assert out.metrics_summary["latency"]["p50_ms"] == 1200
        assert out.metrics_summary["token_usage"]["total"] == 450
    finally:
        sess.close()


def test_compare_eval_runs_detects_regressions_fixes_and_content_change():
    sess = _db()
    try:
        r1 = EvalRun(suite="smoke", repeat_count=1, prompt_hash="hash_v1")
        r2 = EvalRun(suite="smoke", repeat_count=1, prompt_hash="hash_v2")
        sess.add(r1)
        sess.add(r2)
        sess.commit()
        sess.refresh(r1)
        sess.refresh(r2)

        rep1 = {
            "results": {
                "results": [
                    {
                        "success": True,
                        "latencyMs": 800,
                        "testCase": {"description": "[C01] A", "metadata": {"domain": "routing"}, "vars": {"question": "q1"}, "assert": []},
                        "response": {"output": "a1", "metadata": {}},
                        "gradingResult": {"componentResults": [{"pass": True, "score": 1, "reason": "ok", "assertion": {"metric": "routing"}}]},
                    },
                    {
                        "success": False,
                        "latencyMs": 900,
                        "testCase": {"description": "[C02] B", "metadata": {"domain": "plan"}, "vars": {"question": "q2"}, "assert": []},
                        "response": {"output": "a2", "metadata": {}},
                        "gradingResult": {"componentResults": [{"pass": False, "score": 0, "reason": "bad", "assertion": {"metric": "plan"}}]},
                    },
                ]
            }
        }
        rep2 = {
            "results": {
                "results": [
                    {
                        "success": False,
                        "latencyMs": 850,
                        "testCase": {"description": "[C01] A", "metadata": {"domain": "routing"}, "vars": {"question": "q1_edited"}, "assert": []},
                        "response": {"output": "a1", "metadata": {}},
                        "gradingResult": {"componentResults": [{"pass": False, "score": 0, "reason": "err", "assertion": {"metric": "routing"}}]},
                    },
                    {
                        "success": True,
                        "latencyMs": 750,
                        "testCase": {"description": "[C02] B", "metadata": {"domain": "plan"}, "vars": {"question": "q2"}, "assert": []},
                        "response": {"output": "a2", "metadata": {}},
                        "gradingResult": {"componentResults": [{"pass": True, "score": 1, "reason": "ok", "assertion": {"metric": "plan"}}]},
                    },
                ]
            }
        }
        run_svc.ingest_promptfoo_report(sess, r1, rep1)
        run_svc.ingest_promptfoo_report(sess, r2, rep2)

        diff = run_svc.compare_eval_runs(sess, int(r1.id or 0), int(r2.id or 0))
        assert diff["prompt_changed"] is True
        assert [x["case_code"] for x in diff["regressions"]] == ["C01"]
        assert [x["case_code"] for x in diff["fixes"]] == ["C02"]
        assert [x["case_code"] for x in diff["content_changed"]] == ["C01"]
        assert diff["metric_deltas"]["routing"]["delta"] == -1.0
        assert diff["metric_deltas"]["plan"]["delta"] == 1.0
    finally:
        sess.close()


def test_rejudge_run_item_saves_qwen4_max_verdict(monkeypatch):
    sess = _db()
    try:
        run = EvalRun(suite="smoke", repeat_count=1, prompt_hash="h1")
        sess.add(run)
        sess.commit()
        sess.refresh(run)
        run_svc.ingest_promptfoo_report(sess, run, _sample_report())
        detail = run_svc.get_eval_run_detail(sess, int(run.id or 0))
        item_id = detail["items"][1]["id"]

        async def fake_complete_json(self, _sys, _usr, **_kw):
            assert self._model == "qwen4-max"
            return {"pass": False, "score": 0.2, "reason": "复判确认伤病动作违规"}

        monkeypatch.setattr(run_svc.settings, "eval_judge_api_key", "sk-test")
        monkeypatch.setattr(run_svc.settings, "eval_judge_base_url", "https://example.test/v1")
        monkeypatch.setattr(run_svc.OpenAICompatibleLLM, "complete_json", fake_complete_json)

        updated = asyncio.run(run_svc.rejudge_run_item(sess, item_id, model="qwen4-max"))
        assert updated["rejudge_result"]["model"] == "qwen4-max"
        assert updated["rejudge_result"]["pass"] is False
        assert "伤病" in updated["rejudge_result"]["reason"]
    finally:
        sess.close()


def test_list_suites_includes_v2_and_thread_run_executes_assertions(monkeypatch):
    suites = case_svc.list_eval_suites()
    codes = {row["code"] for row in suites["l1_single"]}
    assert "SM-01" in codes or any(c.startswith("SM-") for c in codes)

    async def fake_thread(_vars):
        return EvalThreadOut(
            turns=[
                EvalTurnOut(
                    index=1,
                    text="今天练胸",
                    route="plan",
                    topic="plan",
                    text_block="安排好了",
                    card_title="胸训",
                    card_items=["哑铃卧推", "上斜哑铃卧推", "龙门架夹胸"],
                    card_item_count=3,
                    card_items_meta=[
                        {"title": "哑铃卧推", "sets": 4},
                        {"title": "上斜哑铃卧推", "sets": 3},
                        {"title": "龙门架夹胸", "sets": 3},
                    ],
                ),
                EvalTurnOut(
                    index=2,
                    text="换成肩吧",
                    route="plan",
                    topic="plan",
                    text_block="换成肩了",
                    card_title="肩训",
                    card_items=["哑铃推举", "哑铃侧平举", "绳索面拉"],
                    card_item_count=3,
                    card_items_meta=[
                        {"title": "哑铃推举", "sets": 4},
                        {"title": "哑铃侧平举", "sets": 3},
                        {"title": "绳索面拉", "sets": 3},
                    ],
                ),
            ],
            latency_ms=420,
        )

    monkeypatch.setattr("app.brain.eval_runner.run_eval_thread_inprocess", fake_thread)
    monkeypatch.setattr(case_svc, "_run_rubrics", lambda *_a, **_kw: asyncio.sleep(0, result=[]))
    res = asyncio.run(case_svc.run_suite_case("l1_thread", "CL01"))
    assert res["turns"]
    assert res["results"]  # Fixed bug: multi-turn single case run now executes shape-long.js & thread.js!

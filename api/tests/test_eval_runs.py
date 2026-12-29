"""Tests for v2 batch eval runner: report ingestion, gate verdicts, k-sampling, diff, rejudge & multi-turn suite assertion."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import HTTPException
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


def test_suite_configs_full_release_and_fat_loss_filename():
    files, tier = run_svc.suite_config_files("full_release")
    assert files == ("promptfooconfig-v2-single.yaml", "promptfooconfig-core-long.yaml")
    assert tier is None
    fat_files, fat_tier = run_svc.suite_config_files("fat_loss")
    assert fat_files == ("promptfooconfig-fat-loss.yaml",)
    assert fat_tier is None
    root = case_svc.repo_root() / "eval"
    for name in (*files, *fat_files, "promptfooconfig-v2-single.yaml"):
        assert (root / name).is_file(), name
    for key in ("v2_single", "smoke", "core_single", "core_long", "multi_intent"):
        assert key in run_svc.SUITE_CONFIGS
    smoke_files, smoke_tier = run_svc.suite_config_files("smoke")
    assert smoke_files == ("promptfooconfig-v2-single.yaml",)
    assert smoke_tier == "gold"


def test_merge_promptfoo_reports_keeps_case_order():
    merged = run_svc.merge_promptfoo_reports(
        [
            {"results": {"results": [{"success": True, "testCase": {"description": "单轮"}}], "stats": {"a": 1}}},
            {"results": {"results": [{"success": False, "testCase": {"description": "多轮"}}]}},
        ]
    )
    rows = merged["results"]["results"]
    assert [row["testCase"]["description"] for row in rows] == ["单轮", "多轮"]
    assert merged["results"]["stats"] == {"a": 1}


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


def _reset_eval_runtime() -> None:
    run_svc._ACTIVE_TASKS.clear()
    run_svc._ACTIVE_PROCS.clear()
    run_svc._CANCEL_FLAGS.clear()
    run_svc._QUEUE_ORDER.clear()
    run_svc._RUN_TELEMETRY.clear()


class _LiveTask:
    def done(self) -> bool:
        return False

    def add_done_callback(self, _cb: Any) -> None:
        return None

    def cancel(self) -> bool:
        return True


def test_estimate_suite_case_count_matches_release_set():
    assert run_svc.estimate_suite_case_count("full_release") == 75
    assert run_svc.estimate_suite_case_count("smoke") == 46
    assert run_svc.estimate_suite_case_count("core_long") == 17


def test_start_eval_run_supports_concurrent_queue_and_cap(monkeypatch):
    sess = _db()
    _reset_eval_runtime()

    def _fake_create(coro):
        coro.close()
        return _LiveTask()

    monkeypatch.setattr(run_svc.asyncio, "create_task", _fake_create)
    try:
        first = run_svc.start_eval_run(sess, suite="full_release", repeat_count=1, concurrency=6)
        assert first["status"] == "queued"
        assert first["total_cases"] == 75
        assert first["live"]["concurrency"] == 6
        assert first["live"]["queue_position"] == 1

        second = run_svc.start_eval_run(sess, suite="smoke", repeat_count=3)
        assert second["status"] == "queued"
        assert second["total_cases"] == 46 * 3
        assert second["live"]["concurrency"] == run_svc.DEFAULT_CASE_CONCURRENCY
        assert second["live"]["queue_position"] == 2

        # 填满队列上限（MAX_CONCURRENT_RUNS + MAX_QUEUED_RUNS）后触发 429 背压
        max_total = run_svc.MAX_CONCURRENT_RUNS + run_svc.MAX_QUEUED_RUNS
        for _ in range(max_total - 2):
            run_svc.start_eval_run(sess, suite="nutrition_v2")
        with pytest.raises(HTTPException) as exc_info:
            run_svc.start_eval_run(sess, suite="nutrition_v2")
        assert exc_info.value.status_code == 429
    finally:
        _reset_eval_runtime()
        sess.close()


def test_promptfoo_argv_concurrency_and_isolated_pf_dir(tmp_path):
    run = EvalRun(suite="nutrition_v2", status="running", repeat_count=1, prompt_hash="h")
    cfg = tmp_path / "cfg.yaml"
    out = tmp_path / "out.json"
    prog = tmp_path / "prog.jsonl"
    pf_dir = tmp_path / ".pf" / "runs" / "run-42"

    cmd_default = run_svc.build_promptfoo_argv(run, cfg_path=cfg, out_file=out, tier=None)
    j_idx = cmd_default.index("-j")
    assert cmd_default[j_idx + 1] == str(run_svc.DEFAULT_CASE_CONCURRENCY)

    cmd_fast = run_svc.build_promptfoo_argv(run, cfg_path=cfg, out_file=out, tier=None, concurrency=6)
    assert cmd_fast[cmd_fast.index("-j") + 1] == "6"

    env = run_svc._promptfoo_env(tmp_path, prog, pf_dir=pf_dir)
    assert env["PROMPTFOO_CONFIG_DIR"] == str(pf_dir)

    prog.write_text(
        '{"event":"afterEach","code":"NU-10","title":"饮食记账","success":true,"latencyMs":1230}\n'
        '{"event":"afterEach","code":"NU-18","title":"忌口硬拦","success":false,"latencyMs":2100}\n',
        encoding="utf-8",
    )
    done, passed, items = run_svc._parse_progress_file(prog)
    assert (done, passed) == (2, 1)
    assert [it["code"] for it in items] == ["NU-10", "NU-18"]
    assert [it["passed"] for it in items] == [True, False]


def test_run_promptfoo_config_uses_popen_and_counts_progress(monkeypatch, tmp_path):
    sess = _db()
    run = EvalRun(suite="smoke", status="running", repeat_count=1, prompt_hash="h", total_cases=2)
    sess.add(run)
    sess.commit()
    sess.refresh(run)

    out_file = tmp_path / "out.json"
    out_file.write_text(json.dumps({"results": {"results": []}}), encoding="utf-8")
    prog = tmp_path / "p.jsonl"
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("tests: []\n", encoding="utf-8")
    seen: dict[str, Any] = {}

    class _Proc:
        pid = 99

        def poll(self):
            return 0

    def _fake_popen(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["kwargs"] = kwargs
        prog.write_text('{"event":"afterEach","success":true}\n', encoding="utf-8")
        return _Proc()

    monkeypatch.setattr(run_svc.subprocess, "Popen", _fake_popen)
    try:
        ok, err, raw = asyncio.run(
            run_svc._run_promptfoo_config(
                sess,
                run,
                cfg_path=cfg,
                out_file=out_file,
                prog_file=prog,
                eval_dir=tmp_path,
                tier=None,
                base_done=0,
                base_passed=0,
            )
        )
        assert ok is True
        assert err == ""
        assert raw == {"results": {"results": []}}
        assert "promptfoo" in seen["cmd"]
        assert "eval" in seen["cmd"]
        assert seen["kwargs"]["stdout"] is not None
        sess.refresh(run)
        assert run.done_cases == 1
        assert run.passed_cases == 1
    finally:
        run_svc._ACTIVE_PROCS.pop(int(run.id or 0), None)
        sess.close()


def test_execute_eval_run_records_exception_type_when_message_empty(monkeypatch):
    sess = _db()
    run = EvalRun(suite="smoke", status="queued", repeat_count=1, prompt_hash="h")
    sess.add(run)
    sess.commit()
    sess.refresh(run)

    @contextmanager
    def _open():
        yield sess

    async def _boom(*_args, **_kwargs):
        raise NotImplementedError()

    monkeypatch.setattr(run_svc, "_open_session", _open)
    monkeypatch.setattr(run_svc, "_run_promptfoo_config", _boom)
    try:
        asyncio.run(run_svc._execute_eval_run(int(run.id or 0)))
        sess.refresh(run)
        assert run.status == "failed"
        assert run.error
        assert run.error.startswith("NotImplementedError:")
        assert run.finished_at is not None
    finally:
        sess.close()


def test_execute_eval_run_marks_reload_interrupt_as_failed_not_canceled(monkeypatch):
    sess = _db()
    _reset_eval_runtime()
    run = EvalRun(suite="smoke", status="queued", repeat_count=1, prompt_hash="h")
    sess.add(run)
    sess.commit()
    sess.refresh(run)

    @contextmanager
    def _open():
        yield sess

    async def _interrupt(*_args, **_kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(run_svc, "_open_session", _open)
    monkeypatch.setattr(run_svc, "_run_promptfoo_config", _interrupt)
    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run_svc._execute_eval_run(int(run.id or 0)))
        sess.refresh(run)
        assert run.status == "failed"
        assert "热重载" in (run.error or "")
        assert run.finished_at is not None
    finally:
        _reset_eval_runtime()
        sess.close()


def test_kill_proc_tree_uses_taskkill_on_windows(monkeypatch):
    calls: list[list[str]] = []

    def _run(cmd, **_kwargs):
        calls.append(list(cmd))
        return None

    monkeypatch.setattr(run_svc.subprocess, "run", _run)

    class _Proc:
        pid = 77

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 1

        def terminate(self):
            calls.append(["terminate"])

        def kill(self):
            calls.append(["kill"])

    run_svc._kill_proc_tree(_Proc())  # type: ignore[arg-type]
    if run_svc.os.name == "nt":
        assert calls[0] == ["taskkill", "/F", "/T", "/PID", "77"]
    else:
        assert calls[0] == ["terminate"]


def test_cancel_eval_run_kills_proc_and_marks_canceled(monkeypatch):
    sess = _db()
    _reset_eval_runtime()
    run = EvalRun(
        suite="smoke",
        status="running",
        repeat_count=1,
        prompt_hash="h",
        total_cases=42,
        done_cases=4,
    )
    sess.add(run)
    sess.commit()
    sess.refresh(run)
    rid = int(run.id or 0)
    killed: list[Any] = []

    class _Proc:
        pid = 4321

        def poll(self):
            return None

    monkeypatch.setattr(run_svc, "_kill_proc_tree", lambda proc: killed.append(proc.pid))
    run_svc._ACTIVE_PROCS[rid] = _Proc()  # type: ignore[assignment]

    class _Task(_LiveTask):
        def cancel(self) -> bool:
            killed.append("task")
            return True

    run_svc._ACTIVE_TASKS[rid] = _Task()  # type: ignore[assignment]
    try:
        out = run_svc.cancel_eval_run(sess, rid)
        assert out["status"] == "canceled"
        assert out["finished_at"]
        assert out["error"]
        assert killed[0] == 4321
        assert "task" in killed
    finally:
        _reset_eval_runtime()
        sess.close()


def test_cancel_endpoint_marks_run_canceled():
    from fastapi.testclient import TestClient
    from sqlmodel.pool import StaticPool

    from app.auth import issue_admin_token
    from app.db import get_session
    from app.main import app

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def _override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = _override
    try:
        with Session(engine) as session:
            run = EvalRun(
                suite="smoke",
                status="running",
                repeat_count=1,
                prompt_hash="h",
                total_cases=42,
                done_cases=2,
            )
            session.add(run)
            session.commit()
            session.refresh(run)
            rid = int(run.id or 0)
        with TestClient(app) as client:
            res = client.post(
                f"/api/admin/ai-ops/eval-runs/{rid}/cancel",
                headers={"Authorization": f"Bearer {issue_admin_token('admin')}"},
            )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "canceled"
        assert body["finished_at"]
        assert (body.get("error") or "").strip()
    finally:
        app.dependency_overrides.clear()


def test_reap_orphan_running_and_blank_failed_error():
    sess = _db()
    _reset_eval_runtime()
    try:
        zombie = EvalRun(suite="smoke", status="running", repeat_count=1, prompt_hash="z")
        blank = EvalRun(suite="smoke", status="failed", repeat_count=1, prompt_hash="b", error="")
        live = EvalRun(suite="smoke", status="queued", repeat_count=1, prompt_hash="l")
        sess.add(zombie)
        sess.add(blank)
        sess.add(live)
        sess.commit()
        sess.refresh(live)
        run_svc._ACTIVE_TASKS[int(live.id or 0)] = _LiveTask()  # type: ignore[assignment]
        changed = run_svc.reap_orphan_eval_runs(sess)
        sess.refresh(zombie)
        sess.refresh(blank)
        sess.refresh(live)
        assert changed >= 2
        assert zombie.status == "failed"
        assert (zombie.error or "").strip()
        assert (blank.error or "").strip()
        assert "NotImplementedError" in (blank.error or "")
        assert live.status == "queued"
    finally:
        _reset_eval_runtime()
        sess.close()

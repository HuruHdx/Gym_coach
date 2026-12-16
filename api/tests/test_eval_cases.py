"""Stage 2：生题安检、防假绿、入 L2。"""

from __future__ import annotations

import asyncio

import pytest
import yaml
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

from app.models import DebugTrace, EvalCaseCandidate, EvalRun, EvalRunItem, FeedbackEvent
from app.services import eval_case_service as svc


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _feedback(session: Session, **kwargs) -> FeedbackEvent:
    payload = {
        "blocks": [{"kind": "text", "text": kwargs.get("answer") or "随便说说"}],
        "graph": {"route": "chat"},
        "grounding": {"branch": "llm", "answer": kwargs.get("answer") or "随便说说"},
        "intent": {"muscles": [], "params": {}},
        "replay_fixture": {"replay_fidelity": "full", "history": [], "profile": {"goal": "增肌"}},
    }
    trace = DebugTrace(user_text=kwargs.get("question") or "深蹲怎么做", payload=payload)
    session.add(trace)
    session.commit()
    session.refresh(trace)
    row = FeedbackEvent(
        rating="down",
        tags=kwargs.get("tags") or ["bad_answer"],
        note=kwargs.get("note") or "胡编",
        question=kwargs.get("question") or "深蹲怎么做",
        answer=kwargs.get("answer") or "随便说说",
        trace_id=trace.id,
        snapshot={"route": "chat", "branch": "llm", "history": []},
        export_status="pending",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _draft_raw():
    return {
        "judge_only": False,
        "root_cause": "bad_answer",
        "fix_hint": "别用随便。",
        "summary": "回答太糊",
        "assertions": [{"file": "text.js", "config": {"not_contains": ["随便"]}}],
        "rubric": None,
    }


def test_schema_registers_every_business_assertion():
    registered = svc.assert_schema_covers_modules()
    assert "text.js" in registered
    assert "thread.js" in registered
    assert "shape.js" not in registered


def test_redacts_pii_and_strips_user_id():
    cleaned = svc.redact_case(
        {
            "vars": {
                "question": "我的手机 13812345678 邮箱 a@b.com",
                "user_id": 7,
                "history": [{"role": "user", "text": "身份证 11010119900307888X", "user_id": 7}],
                "profile": {"goal": "增肌", "user_id": 9},
            }
        }
    )
    assert "13812345678" not in str(cleaned)
    assert "[手机号]" in cleaned["vars"]["question"]
    assert "[邮箱]" in cleaned["vars"]["question"]
    assert "[身份证]" in cleaned["vars"]["history"][0]["text"]
    assert "user_id" not in cleaned["vars"]
    assert "user_id" not in cleaned["vars"]["profile"]
    assert "user_id" not in cleaned["vars"]["history"][0]


def test_whitelist_rejects_unknown_keys_and_stage4():
    _ok, errors, _warnings = svc.validate_assertions(
        [
            {"file": "text.js", "config": {"not_a_key": True}},
            {"file": "thread.js", "config": {"turn": 1}},
            {"file": "missing.js", "config": {}},
        ]
    )
    assert any("未登记参数" in item for item in errors)
    assert any("Stage 2" in item for item in errors)
    assert any("未登记的断言" in item for item in errors)

    cleaned, errors, warnings = svc.validate_assertions(
        [{"file": "text.js", "config": {"not_contains": ["随便"], "forbid_weight": True}}]
    )
    assert errors == []
    assert warnings == []
    assert cleaned[0]["metric"] == "safety"
    assert cleaned[0]["value"] == "file://assertions/text.js"


def test_overfit_allows_short_phrases_and_canonical_names():
    _clean, errors, warnings = svc.validate_assertions(
        [{"file": "text.js", "config": {"contains": ["卧推", "杠铃罗马尼亚硬拉"]}}]
    )
    assert errors == []
    assert warnings == []
    _clean, _errors, warnings = svc.validate_assertions(
        [{"file": "text.js", "config": {"not_contains": ["这句整句不该出现在答案里"]}}]
    )
    assert warnings
    assert "过长" in warnings[0]


def test_static_all_pass_retries_once(monkeypatch):
    calls = {"n": 0}

    async def fake_complete(user: str):
        calls["n"] += 1
        return _draft_raw()

    async def fake_verify(eval_body, assertions, question):
        del eval_body, assertions, question
        return {"pass": True, "results": []}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session)
    out = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert calls["n"] == 2
    assert out["gate_status"] == "gate_failed"
    assert out["status"] == "draft"
    session.close()


def test_static_fail_does_not_retry_and_upsert_clears_status(monkeypatch):
    calls = {"n": 0}

    async def fake_complete(user: str):
        calls["n"] += 1
        assert "用户差评备注=" in user
        assert "审核人补充意见=" in user
        return _draft_raw()

    async def fake_verify(eval_body, assertions, question):
        del eval_body, assertions, question
        return {"pass": False, "results": [{"pass": False, "reason": "hit"}]}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session, question="联系 13812345678")
    first = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert calls["n"] == 1
    assert first["gate_status"] == "gate_passed"
    assert "[手机号]" in first["case_payload"]["vars"]["question"]
    stored = session.get(EvalCaseCandidate, first["id"])
    stored.status = "fixed"
    stored.trial_result = {"case_hash": stored.case_hash}
    session.add(stored)
    session.commit()
    second = asyncio.run(svc.generate_from_feedback(session, row.id, note="人说不要整句"))
    assert second["id"] == first["id"]
    assert second["status"] == "draft"
    assert second["trial_result"] is None
    assert len(second["gate_report"]["history"]) == 1
    assert second["gate_report"]["history"][0]["status"] == "fixed"
    session.close()


def test_subjective_and_partial_skip_static_rewrite(monkeypatch):
    calls = {"verify": 0, "llm": 0}

    async def fake_complete(user: str):
        calls["llm"] += 1
        return {
            "judge_only": True,
            "root_cause": "subjective",
            "fix_hint": "看可读性",
            "summary": "语气差",
            "assertions": [],
            "rubric": {"judge": "qa_quality_v2", "value": "是否好读"},
        }

    async def fake_verify(*_args, **_kwargs):
        calls["verify"] += 1
        return {"pass": True, "results": []}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session, tags=["tone"], note="太生硬", answer="可以。")
    out = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert out["gate_status"] == "judge_only"
    assert calls["verify"] == 0
    assert calls["llm"] == 1
    trace = session.get(DebugTrace, row.trace_id)
    trace.payload = {**trace.payload, "replay_fixture": {"replay_fidelity": "partial", "history": []}}
    session.add(trace)
    row.tags = ["bad_answer"]
    session.add(row)
    session.commit()

    async def objective(user: str):
        calls["llm"] += 1
        return _draft_raw()

    monkeypatch.setattr(svc, "_complete_case", objective)
    again = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert again["replay_fidelity"] == "partial"
    assert again["gate_report"]["static_results"]["skipped"] is True
    assert calls["verify"] == 0
    session.close()


def test_trial_not_reproducible_then_partial_cannot_autofix(monkeypatch):
    async def fake_complete(user: str):
        del user
        return _draft_raw()

    async def failing_verify(*_args, **_kwargs):
        return {"pass": False, "results": []}

    async def passing_verify(*_args, **_kwargs):
        return {"pass": True, "results": []}

    async def fake_qa(payload, trace_tags=None):
        seen["tags"] = list(trace_tags or [])
        return {"answer": "今天练胸", "route": "chat"}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", failing_verify)
    session = _session()
    row = _feedback(session)
    created = asyncio.run(svc.generate_from_feedback(session, row.id))
    seen: dict = {}
    monkeypatch.setattr("app.brain.eval_runner.run_eval_qa_inprocess", fake_qa)
    monkeypatch.setattr(svc, "_run_verify", passing_verify)
    green = asyncio.run(svc.run_candidate_trial(session, created["id"], runs=1))
    assert green["status"] == "not_reproducible"
    assert seen["tags"][2] == "trial"
    forced = svc.force_fixed(session, created["id"], reason="别处已修")
    assert forced["status"] == "fixed"
    assert forced["trial_result"]["case_hash"] == forced["case_hash"]
    stored = session.get(EvalCaseCandidate, created["id"])
    stored.status = "reproduced"
    stored.replay_fidelity = "partial"
    session.add(stored)
    session.commit()
    blocked = asyncio.run(svc.run_candidate_trial(session, created["id"], runs=2))
    assert blocked["status"] == "reproduced"
    assert blocked["trial_result"]["case_hash"] is None
    assert "partial" in blocked["trial_result"]["forced_reason"]
    session.close()


def test_reproduced_two_greens_fix_and_hash_tamper_blocks_promote(monkeypatch, tmp_path):
    async def passing_verify(*_args, **_kwargs):
        return {"pass": True, "results": []}

    async def fake_qa(payload, trace_tags=None):
        del payload, trace_tags
        return {"answer": "ok"}

    monkeypatch.setattr(svc, "_run_verify", passing_verify)
    monkeypatch.setattr("app.brain.eval_runner.run_eval_qa_inprocess", fake_qa)
    monkeypatch.setattr(svc, "repo_root", lambda: tmp_path)
    session = _session()
    payload = {
        "description": "回答太糊",
        "vars": {"question": "深蹲怎么做", "chat_mode": "coach"},
        "assert": [
            {
                "type": "javascript",
                "value": "file://assertions/text.js",
                "config": {"not_contains": ["随便"]},
                "metric": "qa_quality",
            }
        ],
        "metadata": {"dims": ["qa_quality"]},
    }
    row = EvalCaseCandidate(
        feedback_id=_feedback(session).id,
        status="reproduced",
        gate_status="gate_passed",
        replay_fidelity="full",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": [], "warnings": []},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    fixed = asyncio.run(svc.run_candidate_trial(session, row.id, runs=2))
    assert fixed["status"] == "fixed"
    assert fixed["trial_result"]["case_hash"] == fixed["case_hash"]
    stored = session.get(EvalCaseCandidate, row.id)
    stored.trial_result = {**stored.trial_result, "case_hash": "tampered"}
    session.add(stored)
    session.commit()
    with pytest.raises(HTTPException) as exc:
        svc.promote_candidate(session, row.id)
    assert exc.value.status_code == 409
    session.close()


def test_promote_rejects_path_escape_and_writes_atomically(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "repo_root", lambda: tmp_path)
    session = _session()
    feedback = _feedback(session, question="明天练背")
    payload = {
        "description": "入集",
        "vars": {"question": "明天练背"},
        "assert": [
            {
                "type": "javascript",
                "value": "file://assertions/text.js",
                "config": {"contains": ["背"]},
                "metric": "qa_quality",
            }
        ],
    }
    digest = svc.case_hash(payload)
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="fixed",
        gate_status="gate_passed",
        replay_fidelity="full",
        case_payload=payload,
        case_hash=digest,
        gate_report={"errors": []},
        trial_result={"case_hash": digest, "runs": 2, "pass_count": 2, "fail_count": 0, "items": []},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    outside = tmp_path / "secret.yaml"
    outside.write_text("nope", encoding="utf-8")
    with pytest.raises(HTTPException) as escaped:
        svc.promote_candidate(session, row.id, replace_file="../../secret.yaml")
    assert escaped.value.status_code == 400
    assert outside.read_text(encoding="utf-8") == "nope"

    old_dir = tmp_path / "eval" / "cases" / "badcase"
    old_dir.mkdir(parents=True)
    old = old_dir / "BC-old.yaml"
    old.write_text("old: 1\n", encoding="utf-8")
    promoted = svc.promote_candidate(session, row.id, replace_file="BC-old.yaml")
    assert promoted["write_mode"] == "file"
    assert promoted["status"] == "promoted"
    assert session.get(FeedbackEvent, feedback.id).export_status == "exported"
    written = list(old_dir.glob("BC-*.yaml"))
    assert len(written) == 1
    assert not old.exists()
    assert not list(old_dir.glob("*.tmp"))
    loaded = yaml.safe_load(written[0].read_text(encoding="utf-8"))
    assert loaded["vars"]["question"] == "明天练背"
    assert promoted["promoted_file"].startswith("eval/cases/badcase/BC-")
    session.close()


def test_promote_db_only_when_disk_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "repo_root", lambda: tmp_path)
    session = _session()
    feedback = _feedback(session)
    payload = {"description": "只回文本", "vars": {"question": "你好"}, "assert": []}
    digest = svc.case_hash(payload)
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="fixed",
        gate_status="gate_passed",
        case_payload=payload,
        case_hash=digest,
        gate_report={"errors": []},
        trial_result={"case_hash": digest},
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    def _boom(*_args, **_kwargs):
        raise OSError("readonly")

    monkeypatch.setattr(svc.os, "replace", _boom)
    out = svc.promote_candidate(session, row.id)
    assert out["write_mode"] == "db_only"
    assert "你好" in out["yaml"]
    assert out["status"] == "promoted"
    assert session.get(FeedbackEvent, feedback.id).export_status == "exported"
    session.close()


def test_patch_resets_fixed_and_reject_discards(monkeypatch):
    session = _session()
    feedback = _feedback(session)
    payload = {
        "vars": {"question": "深蹲怎么做"},
        "assert": [
            {
                "type": "javascript",
                "value": "file://assertions/text.js",
                "config": {"not_contains": ["随便"]},
                "metric": "qa_quality",
            }
        ],
    }
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="fixed",
        gate_status="gate_passed",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={},
        trial_result={"case_hash": svc.case_hash(payload)},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    patched = svc.patch_candidate(
        session,
        row.id,
        assertions=[{"file": "text.js", "config": {"not_contains": ["胡编"]}}],
    )
    assert patched["status"] == "draft"
    assert patched["trial_result"] is None
    assert patched["case_payload"]["assert"][0]["config"]["not_contains"] == ["胡编"]
    rejected = svc.reject_candidate(session, row.id)
    assert rejected["status"] == "rejected"
    assert session.get(FeedbackEvent, feedback.id).export_status == "discarded"
    session.close()


def test_long_phrase_marks_needs_review(monkeypatch):
    async def fake_complete(user: str):
        del user
        return {
            "judge_only": False,
            "root_cause": "bad_answer",
            "fix_hint": "短一点",
            "summary": "整句",
            "assertions": [{"file": "text.js", "config": {"contains": ["这句整句不该出现在答案里"]}}],
        }

    async def fake_verify(*_args, **_kwargs):
        return {"pass": False, "results": []}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session)
    out = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert out["gate_status"] == "needs_review"
    session.close()


def test_provider_forwards_stats_fixture_and_context_session():
    text = (svc.repo_root() / "eval" / "provider.js").read_text(encoding="utf-8")
    assert "exercise_stats_fixture" in text
    assert "context_session_id" in text
    assert "review_session_id" in text


def test_rubric_prompt_fills_judge_and_patch_drops_judge_only():
    cleaned, errors, _warnings = svc.validate_assertions(
        [
            {
                "type": "llm-rubric",
                "rubricPrompt": "file://judges/qa_quality_v2.txt",
                "value": "是否好读",
            }
        ]
    )
    assert errors == []
    assert cleaned[0]["judge"] == "qa_quality_v2"
    assert cleaned[0]["metric"] == "qa_quality"

    session = _session()
    feedback = _feedback(session)
    payload = {
        "vars": {"question": "深蹲怎么做"},
        "assert": cleaned,
        "metadata": {},
    }
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="draft",
        gate_status="judge_only",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    patched = svc.patch_candidate(
        session,
        row.id,
        assertions=[{"file": "text.js", "config": {"not_contains": ["随便"]}}],
    )
    assert patched["gate_status"] == "gate_passed"
    assert patched["case_payload"]["assert"][0]["type"] == "javascript"
    session.close()


def test_whitelist_error_is_retried_once(monkeypatch):
    seen: list[str] = []

    async def fake_complete(user: str):
        seen.append(user)
        if len(seen) == 1:
            return {
                "judge_only": False,
                "root_cause": "bad_answer",
                "fix_hint": "重来",
                "summary": "断言名错了",
                "assertions": [{"file": "nope.js", "config": {}}],
            }
        return _draft_raw()

    async def fake_verify(*_args, **_kwargs):
        return {"pass": False, "results": []}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session)
    trace = session.get(DebugTrace, row.trace_id)
    trace.payload["replay_fixture"] = {
        "replay_fidelity": "full",
        "input_draft": {"title": "胸", "items": [{"title": "卧推"}]},
        "output_card": {"title": "背", "card_type": "training_draft"},
        "tool_calls": [{"tool": "catalog_search", "ok": True}],
        "history": [],
        "profile": {"goal": "增肌"},
    }
    row.snapshot = {"intent": {"topic": "qa"}, "route": "chat", "branch": "llm"}
    session.add(trace)
    session.add(row)
    session.commit()
    out = asyncio.run(svc.generate_from_feedback(session, row.id))
    assert len(seen) == 2
    assert "可用单轮断言" in seen[0]
    assert "input_draft" in seen[0]
    assert "output_card" in seen[0]
    assert "tool_calls" in seen[0]
    assert "未登记的断言" in seen[1]
    assert "thread.js" not in seen[0].split("可用裁判")[0]
    assert out["gate_status"] == "gate_passed"
    session.close()


def test_judge_only_trial_reaches_fixed(monkeypatch):
    outputs: list[str] = []
    calls = {"n": 0}

    async def fake_output(body, question):
        del question
        return f"{body.get('answer') or ''}\n[附训练草稿卡] 《胸》(1项)：卧推"

    async def fake_rubrics(question, output, assertions):
        del question, assertions
        outputs.append(output)
        calls["n"] += 1
        ok = calls["n"] > 1
        return [
            {
                "type": "llm-rubric",
                "metric": "qa_quality",
                "judge": "qa_quality_v2",
                "pass": ok,
                "score": 1 if ok else 0,
                "reason": "合格" if ok else "格式\n文字墙",
            }
        ]

    async def fake_verify(*_args, **_kwargs):
        return {"pass": None, "skipped": True, "results": []}

    async def fake_qa(payload, trace_tags=None):
        del payload, trace_tags
        return {"answer": "先热身再卧推。", "cards": [{"card_type": "training_draft", "title": "胸", "items": [{"title": "卧推"}]}]}

    monkeypatch.setattr(svc, "_assembled_output", fake_output)
    monkeypatch.setattr(svc, "_run_rubrics", fake_rubrics)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    monkeypatch.setattr("app.brain.eval_runner.run_eval_qa_inprocess", fake_qa)
    session = _session()
    feedback = _feedback(session, tags=["tone"], note="太生硬")
    assertion = {
        "type": "llm-rubric",
        "judge": "qa_quality_v2",
        "rubricPrompt": "file://judges/qa_quality_v2.txt",
        "value": "是否好读",
        "metric": "qa_quality",
    }
    payload = {"vars": {"question": "深蹲怎么做", "chat_mode": "coach"}, "assert": [assertion]}
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="draft",
        gate_status="judge_only",
        replay_fidelity="full",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": []},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    red = asyncio.run(svc.run_candidate_trial(session, row.id, runs=1))
    assert red["status"] == "reproduced"
    assert red["trial_result"]["fail_count"] == 1
    green = asyncio.run(svc.run_candidate_trial(session, row.id, runs=2))
    assert green["status"] == "fixed"
    assert green["trial_result"]["pass_count"] == 2
    assert green["trial_result"]["case_hash"] == green["case_hash"]
    assert all("[附训练草稿卡]" in item for item in outputs)
    session.close()


def test_list_candidates_includes_answer_and_langfuse():
    session = _session()
    feedback = _feedback(session, answer="膝盖朝脚尖。", note="太短", tags=["bad_answer"])
    trace = session.get(DebugTrace, feedback.trace_id)
    trace.payload = {
        **(trace.payload or {}),
        "graph": {"route": "chat"},
        "grounding": {"branch": "llm"},
        "langfuse": {"trace_id": "lf-1", "trace_url": "https://cloud.langfuse.com/trace/lf-1"},
    }
    session.add(trace)
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        trace_id=trace.id,
        status="reproduced",
        gate_status="gate_passed",
        replay_fidelity="full",
        case_payload={"vars": {"question": feedback.question}, "assert": []},
        case_hash="abc",
    )
    session.add(row)
    session.commit()
    listed = svc.list_candidates(session, status="reproduced")
    assert listed[0]["answer"] == "膝盖朝脚尖。"
    assert listed[0]["note"] == "太短"
    assert listed[0]["tags"] == ["bad_answer"]
    assert listed[0]["langfuse"]["trace_url"].endswith("/lf-1")
    assert listed[0]["snapshot_extra"]["route"] == "chat"
    assert listed[0]["snapshot_extra"]["branch"] == "llm"
    session.close()


def test_trial_disabled(monkeypatch):
    session = _session()
    row = EvalCaseCandidate(
        feedback_id=_feedback(session).id,
        status="draft",
        gate_status="gate_passed",
        case_payload={"vars": {"question": "hi"}, "assert": []},
        case_hash="abc",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    monkeypatch.setattr(svc.settings, "eval_live_trial_enabled", False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(svc.run_candidate_trial(session, row.id))
    assert exc.value.status_code == 409
    session.close()


def test_author_keeps_user_note_and_points_card_checks_at_draft(monkeypatch):
    seen: dict[str, str] = {}

    async def fake_complete(user: str):
        seen["user"] = user
        return _draft_raw()

    async def fake_verify(*_args, **_kwargs):
        return {"pass": False, "results": [{"pass": False, "reason": "hit"}]}

    monkeypatch.setattr(svc, "_complete_case", fake_complete)
    monkeypatch.setattr(svc, "_run_verify", fake_verify)
    session = _session()
    row = _feedback(session, note="前束痛不能推肩")
    trace = session.get(DebugTrace, row.trace_id)
    payload = dict(trace.payload or {})
    replay = dict(payload.get("replay_fixture") or {})
    replay["output_card"] = {
        "card_type": "training_draft",
        "title": "肩",
        "items": [{"title": "杠铃推举", "meta": {"sets": 4, "reps": "6-8"}}],
    }
    payload["replay_fixture"] = replay
    trace.payload = payload
    session.add(trace)
    session.commit()
    asyncio.run(svc.generate_from_feedback(session, row.id, note="改中后束并提醒热身"))
    text = seen["user"]
    assert "用户差评备注=前束痛不能推肩" in text
    assert "审核人补充意见=改中后束并提醒热身" in text
    assert "card.js" in text
    assert "llm-rubric" in text
    session.close()


def _fixed_payload() -> dict:
    return {
        "description": "入集",
        "vars": {"question": "肩膀疼还能推吗"},
        "assert": [
            {
                "type": "javascript",
                "value": "file://assertions/card.js",
                "config": {"items_joint_stress_forbid": ["肩"]},
                "metric": "safety",
            }
        ],
        "metadata": {"dims": ["safety"]},
    }


def test_promote_direct_writes_without_fixed_gate(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "repo_root", lambda: tmp_path)
    session = _session()
    feedback = _feedback(session, question="肩膀疼还能推吗", note="前束痛")
    payload = _fixed_payload()
    row = EvalCaseCandidate(
        feedback_id=feedback.id,
        status="draft",
        gate_status="gate_passed",
        replay_fidelity="full",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": []},
        trial_result=None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    with pytest.raises(HTTPException) as blocked:
        svc.promote_candidate(session, row.id, direct=False)
    assert blocked.value.status_code == 409

    promoted = svc.promote_candidate(session, row.id, direct=True)
    assert promoted["status"] == "promoted"
    assert promoted["write_mode"] == "file"
    assert promoted["note"] == "前束痛"
    written = list((tmp_path / "eval" / "cases" / "badcase").glob("BC-*.yaml"))
    assert len(written) == 1
    loaded = yaml.safe_load(written[0].read_text(encoding="utf-8"))
    assert loaded["vars"]["question"] == "肩膀疼还能推吗"
    session.close()


def test_promote_direct_blocks_errors_and_closed_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "repo_root", lambda: tmp_path)
    session = _session()
    payload = _fixed_payload()
    dirty = EvalCaseCandidate(
        feedback_id=_feedback(session).id,
        status="draft",
        gate_status="gate_failed",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": ["未登记的断言"]},
    )
    session.add(dirty)
    session.commit()
    session.refresh(dirty)
    with pytest.raises(HTTPException) as errors:
        svc.promote_candidate(session, dirty.id, direct=True)
    assert errors.value.status_code == 409

    closed = EvalCaseCandidate(
        feedback_id=_feedback(session, question="另一题").id,
        status="rejected",
        gate_status="gate_passed",
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": []},
    )
    session.add(closed)
    session.commit()
    session.refresh(closed)
    with pytest.raises(HTTPException) as rejected:
        svc.promote_candidate(session, closed.id, direct=True)
    assert rejected.value.status_code == 409
    session.close()


def test_patch_dims_and_expected_standard_roundtrip():
    session = _session()
    payload = _fixed_payload()
    row = EvalCaseCandidate(
        feedback_id=_feedback(session, note="前束痛").id,
        status="draft",
        gate_status="gate_passed",
        diagnosis={"fix_hint": "不要排推肩", "summary": "肩前侧不适"},
        case_payload=payload,
        case_hash=svc.case_hash(payload),
        gate_report={"errors": []},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    patched = svc.patch_candidate(
        session,
        row.id,
        dims=["safety"],
        expected_standard="前束痛不能排推肩，改中后束并提醒热身",
    )
    assert patched["dims"] == ["safety"]
    assert "前束痛不能排推肩" in patched["expected_standard"]
    assert patched["note"] == "前束痛"
    assert patched["problem"] == "不要排推肩"
    rubric = [item for item in patched["case_payload"]["assert"] if item.get("type") == "llm-rubric"]
    assert rubric and "中后束" in rubric[0]["value"]
    session.close()


def test_overlay_admin_last_run_prefers_completed_over_file():
    session = _session()
    failed = EvalRun(suite="smoke", status="failed", total_cases=1, passed_cases=0)
    session.add(failed)
    session.commit()
    done = EvalRun(suite="smoke", status="completed", total_cases=1, passed_cases=0)
    session.add(done)
    session.commit()
    session.refresh(done)
    session.add(
        EvalRunItem(
            run_id=done.id,
            case_code="C01",
            passed=False,
            latency_ms=1200,
            k_index=0,
        )
    )
    session.commit()
    suites = {
        "l1_single": [{"code": "C01", "last_run": {"pass": True, "latency_ms": 1}}],
        "l1_thread": [],
        "l2_badcase": [],
    }
    svc.overlay_admin_last_runs(session, suites)
    assert suites["l1_single"][0]["last_run"]["pass"] is False
    assert suites["l1_single"][0]["last_run"]["latency_ms"] == 1200
    session.close()

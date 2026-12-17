"""复盘重写、深聊双轨、周期报告快返、今日已练与观测字段。"""

from __future__ import annotations

from datetime import date

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.harness import HarnessResult, classify_reject_reason
from app.brain.memory import Intent
from app.brain.memory_context import (
    build_today_done_snapshot,
    get_active_chat_meta,
    get_or_create_review_conversation,
    load_conversation_messages,
)
from app.brain.plan_loop import _verify_plan_submission
from app.brain.tools import ToolContext, execute_tool
from app.models import TrainingSession, TrainingSetLog
from app.schemas import SessionInsightOut
from app.services import insight_service
from app.services.report_service import get_or_build_period_report, run_period_report_background
from app.tenancy import set_current_user_id


def _engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _done_session(db: Session, *, uid: int, label: str, muscle: str, sets: int, minutes: int) -> int:
    sess = TrainingSession(
        user_id=uid,
        session_date=date.today(),
        split_label=label,
        source="adopted",
        status="done",
        duration_minutes=minutes,
    )
    db.add(sess)
    db.flush()
    for i in range(sets):
        db.add(
            TrainingSetLog(
                session_id=sess.id or 0,
                exercise_name="杠铃卧推" if muscle == "胸" else "平板支撑",
                muscle=muscle,
                set_index=i + 1,
                completed=True,
                is_warmup=False,
                actual_weight=40 if muscle == "胸" else None,
                actual_reps=8 if muscle == "胸" else 10,
            )
        )
    db.commit()
    return int(sess.id or 0)


def test_resummarize_refreshes_insight_and_counts(monkeypatch):
    import asyncio

    seen: list[str] = []

    class _Fake:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            seen.append(user)
            n = len(seen)
            return {"headline": f"第{n}版开局", "comment": f"这是第{n}版短评，盯住 **节奏** 就好。"}

    monkeypatch.setattr(insight_service.settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(insight_service.settings, "llm_api_key", "test-key")
    monkeypatch.setattr("app.brain.llm.get_llm", lambda *a, **k: _Fake())

    async def _run() -> None:
        engine = _engine()
        with Session(engine) as db:
            set_current_user_id(7)
            try:
                sid = _done_session(db, uid=7, label="胸训", muscle="胸", sets=3, minutes=40)
                insight_service.begin_insight_rewrite(db, sid)
                first = await insight_service.generate_session_insight(db, sid, uid=7, rewrite=True)
                assert first["regenerate_count"] == 1
                assert first["status"] == "ready"
                assert "第1版" in first["comment"]
                parsed = SessionInsightOut.model_validate(first)
                assert parsed.comment
                assert parsed.regenerate_count == 1

                insight_service.begin_insight_rewrite(db, sid)
                second = await insight_service.generate_session_insight(db, sid, uid=7, rewrite=True)
                assert second["regenerate_count"] == 2
                assert second["comment"] != first["comment"]
                assert "上一版复盘" in seen[-1]
                assert "第1版开局" in seen[-1]
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_review_session_does_not_replace_coach():
    engine = _engine()
    with Session(engine) as db:
        set_current_user_id(3)
        try:
            sid = _done_session(db, uid=3, label="背训", muscle="背", sets=2, minutes=30)
            coach = get_active_chat_meta(db)
            review = get_or_create_review_conversation(db, sid)
            again = get_or_create_review_conversation(db, sid)
            assert again == review
            assert get_active_chat_meta(db)["conversation_id"] == coach["conversation_id"]
            assert get_active_chat_meta(db)["mode"] == "coach"
            loaded = load_conversation_messages(db)
            assert loaded["mode"] == "coach"
            review_loaded = load_conversation_messages(db, conversation_id=review)
            assert review_loaded["mode"] == "review_session"
            assert review_loaded["context_session_id"] == sid
        finally:
            set_current_user_id(None)


def test_today_done_line_is_silent_at_zero_and_factual():
    engine = _engine()
    with Session(engine) as db:
        set_current_user_id(4)
        try:
            empty = build_today_done_snapshot(db)
            assert empty["count"] == 0
            assert empty["line"] == ""
            _done_session(db, uid=4, label="胸", muscle="胸", sets=4, minutes=35)
            one = build_today_done_snapshot(db)
            assert one["count"] == 1
            assert one["line"].startswith("【今日已练】1场")
            assert "严禁" not in one["line"]
            assert "不要" not in one["line"]
            _done_session(db, uid=4, label="核心", muscle="核心", sets=3, minutes=20)
            two = build_today_done_snapshot(db)
            assert two["count"] == 2
            assert "累计" in two["line"]
        finally:
            set_current_user_id(None)


def test_verify_recovery_volume_and_overlap():
    engine = _engine()
    with Session(engine) as db:
        intent = Intent(expert="training", muscles=[], raw="放松一下", params={"recovery_request": True})
        ctx = ToolContext(session=db, profile=None, intent=intent, today_done={"count": 0, "resistance_sets": 0, "big_muscles": {}})
        stretch = {
            "card": {
                "title": "放松",
                "items": [
                    {"title": "杠铃卧推", "meta": {"sets": 3, "reps": "8", "muscle": "胸", "modality": "抗阻"}},
                ],
            }
        }
        bad = _verify_plan_submission(stretch, ctx, "draft_create", {})
        assert any("[recovery_purity]" in item for item in bad)

        pure = {
            "card": {
                "title": "放松",
                "items": [
                    {"title": "胸部拉伸", "meta": {"sets": 1, "reps": "30秒", "muscle": "胸", "modality": "灵活性"}},
                ],
            }
        }
        assert not any("[recovery_purity]" in item for item in _verify_plan_submission(pure, ctx, "draft_create", {}))

        heavy_intent = Intent(expert="training", muscles=[], raw="再来一场", params={})
        heavy = ToolContext(
            session=db,
            profile=None,
            intent=heavy_intent,
            today_done={"count": 2, "resistance_sets": 20, "big_muscles": {"胸": 12}},
        )
        fat = {
            "card": {
                "title": "加练",
                "items": [
                    {"title": f"动作{i}", "meta": {"sets": 3, "reps": "10", "muscle": "臂", "modality": "抗阻"}}
                    for i in range(5)
                ],
            }
        }
        capped = _verify_plan_submission(fat, heavy, "draft_create", {})
        assert any("[volume_limit]" in item for item in capped)

        overlap_intent = Intent(expert="training", muscles=[], raw="再练", params={})
        overlap = ToolContext(
            session=db,
            profile=None,
            intent=overlap_intent,
            today_done={"count": 1, "resistance_sets": 10, "big_muscles": {"胸": 10}},
        )
        chest = {
            "card": {
                "title": "胸",
                "items": [
                    {"title": "卧推", "meta": {"sets": 3, "reps": "8", "muscle": "胸", "modality": "抗阻"}},
                    {"title": "飞鸟", "meta": {"sets": 3, "reps": "12", "muscle": "胸", "modality": "抗阻"}},
                ],
            }
        }
        hit = _verify_plan_submission(chest, overlap, "draft_create", {})
        assert any("[same_day_overlap]" in item for item in hit)


def test_debug_trace_observability_defaults():
    result = HarnessResult(ok=True, scene="plan_fresh")
    traced = result.to_trace_dict()
    summary = traced["harness_summary"]
    assert summary["verify_reject_count"] == 0
    assert summary["verify_reject_reasons"] == []
    assert summary["repair_3b_triggered"] is False
    assert summary["fallback_level"] == "none"
    assert summary["corrupted_retry"] is False
    assert traced["token_usage_by_model"] == []
    assert classify_reject_reason(["[same_day_overlap] 撞车"]) == "same_day_overlap"

    engine = _engine()
    with Session(engine) as db:
        ctx = ToolContext(session=db, profile=None, intent=Intent(expert="training", raw="x"))
        res = execute_tool("not_a_tool", {}, ctx)
        assert res["ok"] is False
        row = ctx.tool_trace[-1]
        assert row["tool_name"] == "not_a_tool"
        assert row["ok"] is False
        assert row["error_kind"] in ("invalid_args", "runtime_error")
        assert "duration_ms" in row


def test_period_report_returns_pending_then_ready(monkeypatch):
    import asyncio

    calls = {"n": 0}

    class _Fake:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            calls["n"] += 1
            return {
                "headline": "本期节奏清楚",
                "volume_comment": "练了三场",
                "balance_comment": "部位比较匀",
                "progress_comment": "负荷能对上记录",
                "next_period_focus": "继续记下体感",
            }

    monkeypatch.setattr("app.services.report_service.get_llm", lambda *a, **k: _Fake())

    async def _run() -> None:
        from app.models import Profile

        engine = _engine()
        with Session(engine) as db:
            db.add(Profile(user_id=9, weight_kg=70, days_per_week=4))
            db.commit()
            set_current_user_id(9)
            try:
                for i, label in enumerate(("胸", "背", "腿")):
                    sess = TrainingSession(
                        user_id=9,
                        session_date=date.today(),
                        split_label=label,
                        source="adopted",
                        status="done",
                        duration_minutes=30,
                    )
                    db.add(sess)
                    db.flush()
                    db.add(
                        TrainingSetLog(
                            session_id=sess.id or 0,
                            exercise_name=f"动作{i}",
                            muscle="胸",
                            set_index=1,
                            completed=True,
                            actual_weight=50,
                            actual_reps=8,
                        )
                    )
                db.commit()
                first = await get_or_build_period_report(db, period="week", offset=0)
                assert first["ai_status"] == "pending"
                assert first["ai_summary"] is None
                assert first["stats"]["sessions"] >= 3
                assert first.get("_kick")
                second = await get_or_build_period_report(db, period="week", offset=0)
                assert second["ai_status"] == "pending"
                assert "_kick" not in second
                kick = first["_kick"]
                await run_period_report_background(
                    engine,
                    9,
                    period=kick["period"],
                    offset=kick["offset"],
                    job_key=kick["job_key"],
                )
                set_current_user_id(9)
                ready = await get_or_build_period_report(db, period="week", offset=0)
                assert ready["ai_status"] == "ready"
                assert ready["ai_summary"]["headline"] == "本期节奏清楚"
                assert calls["n"] == 1
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_period_report_failed_cools_down_then_retries(monkeypatch):
    import asyncio
    from datetime import datetime, timedelta, timezone

    from app.models import Profile, TrainingPeriodReport
    from app.services.report_service import (
        _end_report_job,
        _period_bounds,
        _period_key,
        _report_job_key,
        _shifted_anchor,
    )

    class _Fake:
        async def complete_json(self, *args, **kwargs):
            return {
                "headline": "重试后的诊断",
                "volume_comment": "练了",
                "balance_comment": "匀",
                "progress_comment": "稳",
                "next_period_focus": "继续",
            }

    monkeypatch.setattr("app.services.report_service.get_llm", lambda *a, **k: _Fake())

    async def _run() -> None:
        engine = _engine()
        with Session(engine) as db:
            db.add(Profile(user_id=11, weight_kg=70, days_per_week=4))
            for _ in range(3):
                _done_session(db, uid=11, label="胸", muscle="胸", sets=2, minutes=30)
            today = date.today()
            anchor = _shifted_anchor(today, "week", 0)
            start, _end, *_rest = _period_bounds(anchor, "week")
            pkey = _period_key(start, "week")
            fresh = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
            db.add(
                TrainingPeriodReport(
                    user_id=11,
                    period_type="week",
                    period_key=pkey,
                    is_sealed=False,
                    report_date=today,
                    metrics_json={"stats": {"sessions": 3}},
                    ai_summary_json={"status": "failed", "source": "failed", "failed_at": fresh},
                )
            )
            db.commit()
            set_current_user_id(11)
            try:
                cooling = await get_or_build_period_report(db, period="week", offset=0)
                assert cooling["ai_status"] == "failed"
                assert "_kick" not in cooling

                row = db.exec(select(TrainingPeriodReport)).first()
                assert row is not None
                stale = (datetime.now(timezone.utc) - timedelta(seconds=31)).isoformat()
                row.ai_summary_json = {"status": "failed", "source": "failed", "failed_at": stale}
                db.add(row)
                db.commit()
                again = await get_or_build_period_report(db, period="week", offset=0)
                assert again["ai_status"] == "pending"
                assert again.get("_kick")
                job = _report_job_key(11, "week", pkey)
                _end_report_job(str(again["_kick"]["job_key"]))

                row.ai_summary_json = {"status": "failed", "source": "failed", "failed_at": fresh}
                db.add(row)
                db.commit()
                forced = await get_or_build_period_report(db, period="week", offset=0, retry=True)
                assert forced["ai_status"] == "pending"
                assert forced.get("_kick")
                _end_report_job(job)
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_nested_track_llm_usage_model_rows_not_double_counted():
    """嵌套 track_llm_usage 时 _record_usage 会写多层；model_usage_rows 只读栈顶。"""
    from app.brain.llm import _record_usage, model_usage_rows, track_llm_usage

    with track_llm_usage() as outer:
        with track_llm_usage() as inner:
            _record_usage(
                {
                    "model": "nested-model",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                },
                model="nested-model",
                role="chat",
            )
            rows = model_usage_rows()
            assert len(rows) == 1
            assert rows[0]["model"] == "nested-model"
            assert rows[0]["role"] == "chat"
            assert rows[0]["input_tokens"] == 10
            assert rows[0]["output_tokens"] == 5
            assert inner["calls"] == 1
            assert inner["prompt"] == 10
            assert inner["completion"] == 5
        # 内层退出后外层仍保有该次调用；汇总仍只读当前栈顶（外层）一次
        outer_rows = model_usage_rows()
        assert len(outer_rows) == 1
        assert outer_rows[0]["input_tokens"] == 10
        assert outer_rows[0]["output_tokens"] == 5
        assert outer["calls"] == 1
        assert outer["prompt"] == 10


def test_pipeline_non_harness_records_model_tokens(monkeypatch):
    import asyncio

    from app.brain.llm import _record_usage
    from app.brain.pipeline import run_chat_pipeline
    from app.models import DebugTrace

    async def _fake_graph(*args, **kwargs):
        _record_usage(
            {"model": "fake-chat", "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}},
            model="fake-chat",
            role="chat",
        )
        return {
            "blocks": [{"kind": "text", "text": "好的"}],
            "suggestions": [],
            "route": "chat",
            "steps": [],
            "intent": {},
            "grounding": {"branch": "llm", "tool_calls": []},
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", _fake_graph)

    async def _run() -> None:
        engine = _engine()
        with Session(engine) as db:
            set_current_user_id(12)
            try:
                await run_chat_pipeline(db, "今天练什么好")
                trace = db.exec(select(DebugTrace).order_by(DebugTrace.id.desc())).first()
                assert trace is not None
                rows = trace.payload.get("token_usage_by_model") or []
                assert rows
                assert rows[0]["model"] == "fake-chat"
                assert rows[0]["input_tokens"] == 11
                assert rows[0]["output_tokens"] == 7
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_parallel_read_timeout_writes_tool_trace(monkeypatch):
    import asyncio

    from app.brain import harness
    from app.brain.harness import _run_read_tool_with_timeout
    from app.brain.memory import Intent
    from app.brain.tools import ToolContext

    async def _boom(coro, *args, **kwargs):
        close = getattr(coro, "close", None)
        if close:
            close()
        raise asyncio.TimeoutError()

    monkeypatch.setattr(harness.asyncio, "wait_for", _boom)

    async def _run() -> None:
        engine = _engine()
        with Session(engine) as db:
            ctx = ToolContext(session=db, profile=None, intent=Intent(expert="training", raw="x"))
            out = await _run_read_tool_with_timeout(
                "history_get_exercise_stats",
                {"muscles": ["胸"]},
                ctx,
                allowed_names=frozenset({"history_get_exercise_stats"}),
                timeout_sec=0.2,
            )
            assert out.get("ok") is False
            row = ctx.tool_trace[-1]
            assert row["tool"] == "history_get_exercise_stats"
            assert row["tool_name"] == "history_get_exercise_stats"
            assert row["ok"] is False
            assert row["error_kind"] == "timeout"
            assert row["reject_reason"] == ""
            assert "duration_ms" in row

    asyncio.run(_run())

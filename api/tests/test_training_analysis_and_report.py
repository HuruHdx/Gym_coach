from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.analysis import build_recent_period_overview, format_compact_session_detail
from app.brain.graph import _pick_route, _wants_explicit_plan_in_review
from app.brain.memory import Intent
from app.brain.memory_context import (
    get_active_chat_meta,
    get_or_create_review_conversation,
    load_conversation_messages,
    start_new_conversation,
)
from app.brain.tools import ANALYSIS_TOOL_SCHEMAS, build_tool_context, execute_tool, specs_for_scene
from app.models import Profile, TrainingPeriodReport, TrainingSession, TrainingSetLog
from app.services.report_service import get_or_build_period_report
from app.tenancy import set_current_user_id


def _seed_done_session(
    db: Session,
    *,
    uid: int | None,
    days_ago: int,
    split_label: str,
    exercises: list[tuple[str, str, list[tuple[float, int, bool, str | None, str | None]]]],
) -> int:
    sess = TrainingSession(
        user_id=uid,
        session_date=date.today() - timedelta(days=days_ago),
        split_label=split_label,
        source="adopted",
        status="done",
        duration_minutes=45,
        session_outcome="完成",
    )
    db.add(sess)
    db.flush()
    for order, (ex_name, muscle, sets) in enumerate(exercises, start=1):
        for s_idx, (w, reps, is_w, feel, note) in enumerate(sets, start=1):
            db.add(
                TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name=ex_name,
                    muscle=muscle,
                    exercise_order=order,
                    set_index=s_idx,
                    target_reps="8-10",
                    target_weight=w,
                    actual_weight=w,
                    actual_reps=reps,
                    completed=True,
                    is_warmup=is_w,
                    feeling=feel,
                    note=note,
                )
            )
    db.commit()
    return sess.id or 0


def test_session_review_context_isolation_and_read_only_tools():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Profile(user_id=1, weight_kg=72))
        db.add(Profile(user_id=2, weight_kg=80))
        db.commit()

        s1 = _seed_done_session(
            db,
            uid=1,
            days_ago=1,
            split_label="推日",
            exercises=[
                (
                    "杠铃卧推",
                    "胸",
                    [
                        (40.0, 10, True, None, None),
                        (80.0, 8, False, "合适", None),
                        (80.0, 7, False, "合适", None),
                        (75.0, 6, False, "力竭", "右肩前侧略紧"),
                    ],
                )
            ],
        )
        s2_other = _seed_done_session(
            db,
            uid=2,
            days_ago=1,
            split_label="腿训",
            exercises=[("杠铃深蹲", "腿", [(150.0, 5, False, "合适", "别人记录")])],
        )

        # 分析工具白名单物理屏蔽排课/改稿；注册表可含只读 nutrition overview，
        # 但纯训练分析经 specs_for_scene 裁剪后仍仅历史三件套
        tool_names = {s["function"]["name"] for s in ANALYSIS_TOOL_SCHEMAS}
        assert {
            "history_get_exercise_stats",
            "history_get_recent_sets",
            "history_get_session_detail",
        }.issubset(tool_names)
        assert "draft_create" not in tool_names
        assert "draft_patch" not in tool_names
        assert "nutrition_create_meal_draft" not in tool_names
        pure_analysis = {s.name for s in specs_for_scene("analysis")}
        assert pure_analysis == {
            "history_get_exercise_stats",
            "history_get_recent_sets",
            "history_get_session_detail",
        }

        set_current_user_id(1)
        try:
            brief, detail, prompts = format_compact_session_detail(db, s1, uid=1)
            assert brief is not None
            assert brief["split_label"] == "推日"
            assert "[热身" in detail
            assert "右肩前侧略紧" in detail
            assert 2 <= len(prompts) <= 3

            # 跨用户隔离：user 1 拿不到 user 2 的场次详情
            other_brief, _, _ = format_compact_session_detail(db, s2_other, uid=1)
            assert other_brief is None

            ctx = build_tool_context(db, Intent(expert="chat", muscles=[], raw="查明细"), None)
            bad = execute_tool("history_get_session_detail", {"session_id": s2_other}, ctx)
            assert bad["ok"] is False
            good = execute_tool("history_get_session_detail", {"session_id": s1}, ctx)
            assert good["ok"] is True
            assert "杠铃卧推" in good["text"]

            # 深聊与日常主会话双轨：进入深聊不覆盖 coach，默认加载仍是 coach
            coach_before = get_active_chat_meta(db)
            review_cid = get_or_create_review_conversation(db, s1)
            meta = get_active_chat_meta(db)
            assert meta["mode"] == "coach"
            assert meta["conversation_id"] == coach_before["conversation_id"]
            assert meta["context_session_id"] is None
            loaded = load_conversation_messages(db, session_id=s1)
            assert loaded["mode"] == "review_session"
            assert loaded["conversation_id"] == review_cid
            assert loaded["context_session"]["id"] == s1
            assert len(loaded["suggested_prompts"]) >= 2
            assert get_or_create_review_conversation(db, s1) == review_cid

            start_new_conversation(db, mode="coach")
            meta2 = get_active_chat_meta(db)
            assert meta2["mode"] == "coach"
            assert meta2["conversation_id"] != coach_before["conversation_id"]
            assert get_or_create_review_conversation(db, s1) == review_cid
            loaded_coach = load_conversation_messages(db)
            assert loaded_coach["mode"] == "coach"
            assert loaded_coach["context_session_id"] is None
        finally:
            set_current_user_id(None)


def test_review_route_guards():
    # R01/R02: 问掉力、怎么调、分析均不触发排课
    q_drop = Intent(expert="training", muscles=["胸"], raw="为什么卧推后面两组掉力了，下次怎么调整？", params={"topic": "plan"})
    assert _wants_explicit_plan_in_review(q_drop.raw, q_drop, has_draft=False) is False

    # R04: 显式说按这场排下一练 → 允许切回排课出卡
    q_plan = Intent(expert="training", muscles=["胸"], raw="按这场表现直接帮我排下一场训练", params={"topic": "plan", "plan_kind": "today_session"})
    assert _wants_explicit_plan_in_review(q_plan.raw, q_plan, has_draft=False) is True

    # R03: 宏观周期问句走 capabilities=analysis 路由（不再依赖关键词死函数）
    q_macro = Intent(
        expert="chat",
        muscles=[],
        raw="近期哪几场练得不错？",
        params={"topic": "qa", "qa_kind": "recall", "capabilities": ["analysis"]},
    )
    assert _pick_route(q_macro, False) == "analysis"


def test_period_report_cold_start_and_caching(monkeypatch):
    import asyncio
    from app.services import report_service

    monkeypatch.setattr(report_service, "get_llm", lambda: None)

    async def _run() -> None:
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(Profile(user_id=1, weight_kg=72, days_per_week=4))
            db.commit()
            set_current_user_id(1)
            try:
                # 只有 1 场时冷启动锁定（<3场），不瞎编
                _seed_done_session(
                    db,
                    uid=1,
                    days_ago=0,
                    split_label="胸训",
                    exercises=[("杠铃卧推", "胸", [(60.0, 10, False, "合适", None)])],
                )
                r_locked = await get_or_build_period_report(db, period="week", offset=0)
                assert r_locked["locked"] is True
                assert r_locked["ai_summary"] is None

                # 补够 3 场后解锁并写入 DB 缓存
                _seed_done_session(
                    db,
                    uid=1,
                    days_ago=1,
                    split_label="背训",
                    exercises=[("高位下拉", "背", [(50.0, 10, False, "合适", None)])],
                )
                _seed_done_session(
                    db,
                    uid=1,
                    days_ago=2,
                    split_label="腿训",
                    exercises=[("杠铃深蹲", "腿", [(80.0, 8, False, "合适", None)])],
                )
                r1 = await get_or_build_period_report(db, period="month", offset=0)
                assert r1["locked"] is False
                assert r1["stats"]["sessions"] == 3
                assert r1["ai_summary"]["headline"]
                assert r1["ai_summary"]["progress_comment"]
                assert any(k in r1["ai_summary"]["progress_comment"] for k in ("60", "50", "80"))

                rows = db.exec(select(TrainingPeriodReport)).all()
                assert len(rows) == 1
                # 再次读取命中同日缓存
                r2 = await get_or_build_period_report(db, period="month", offset=0)
                assert r2["ai_summary"]["headline"] == r1["ai_summary"]["headline"]
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_period_report_sync_ai_versus_async_pending(monkeypatch):
    """真实模型默认先回 pending；sync_ai 同步落完整摘要。"""
    import asyncio
    from app.services import report_service

    class _LiveLLM:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {
                "headline": "这周练得挺稳",
                "volume_comment": "三场都完成了，时长也够",
                "balance_comment": "胸背腿都碰到了",
                "progress_comment": "卧推 60 公斤有记录，先把动作稳住",
                "next_period_focus": "下次在动作不变形时小幅加次数",
            }

    monkeypatch.setattr(report_service, "get_llm", lambda: _LiveLLM())

    async def _run() -> None:
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(Profile(user_id=1, weight_kg=72, days_per_week=4))
            db.commit()
            set_current_user_id(1)
            pending: dict = {}
            try:
                for days, label, name, muscle, kg in (
                    (0, "胸训", "杠铃卧推", "胸", 60.0),
                    (1, "背训", "高位下拉", "背", 50.0),
                    (2, "腿训", "杠铃深蹲", "腿", 80.0),
                ):
                    _seed_done_session(
                        db,
                        uid=1,
                        days_ago=days,
                        split_label=label,
                        exercises=[(name, muscle, [(kg, 10, False, "合适", None)])],
                    )
                pending = await get_or_build_period_report(db, period="week", offset=0)
                assert pending["ai_status"] == "pending"
                assert pending["ai_summary"] is None

                ready = await get_or_build_period_report(db, period="month", offset=0, sync_ai=True)
                assert ready["ai_status"] == "ready"
                assert ready["ai_summary"]["headline"] == "这周练得挺稳"
                assert ready["ai_summary"]["source"] == "llm"
            finally:
                kick = pending.get("_kick") if isinstance(pending, dict) else None
                job_key = str((kick or {}).get("job_key") or "")
                if job_key:
                    report_service._end_report_job(job_key)
                set_current_user_id(None)

    asyncio.run(_run())


def test_period_report_ai_summary_feeds_objective_lift_facts(monkeypatch):
    """给 LLM 只喂客观事实，不塞前端话术 delta_label（避免照抄「较30天前持平」）。"""
    import asyncio
    from types import SimpleNamespace

    from app.services import report_service

    captured: dict[str, str] = {}

    class _FakeLLM:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            captured["system"] = system
            captured["user"] = user
            return {
                "headline": "节奏扎实负荷清晰",
                "volume_comment": "本周练了三场，时长够用",
                "balance_comment": "胸背腿都有覆盖，暂无明显偏科",
                "progress_comment": "深蹲90kg相对体重属扎实中段，卧推有基线对比",
                "next_period_focus": "记录每组体感，动作稳且留余力再小幅递增",
            }

    monkeypatch.setattr(report_service, "get_llm", lambda: _FakeLLM())

    async def _run() -> None:
        profile = SimpleNamespace(
            goal=SimpleNamespace(value="增肌"),
            experience=SimpleNamespace(value="进阶"),
            weight_kg=78.0,
        )
        out = await report_service._generate_ai_summary(
            profile=profile,
            period_label="本周",
            stats={
                "sessions": 3,
                "trained_days": 3,
                "target_days": 4,
                "total_minutes": 120,
                "total_sets": 30,
                "pr_count": 0,
            },
            pulse=[{"muscle": "腿", "count_period": 1, "count_30d": 1}],
            key_lifts=[
                {
                    "exercise_name": "杠铃深蹲",
                    "load": "90kg×8",
                    "has_baseline": False,
                    "delta_label": "首次记录",
                },
                {
                    "exercise_name": "杠铃卧推",
                    "load": "60kg×10",
                    "has_baseline": True,
                    "baseline_weight": 55.0,
                    "delta_label": "较30天前 +5kg",
                },
            ],
        )
        assert out["source"] == "llm"
        prompt = captured["user"]
        assert "体重：78kg" in prompt
        assert "经验：进阶" in prompt
        assert "杠铃深蹲 90kg×8（本周期单次记录，无更早对比）" in prompt
        assert "杠铃卧推 60kg×10（前期基线 55kg）" in prompt
        assert "较30天前" not in prompt
        assert "首次记录" not in prompt
        assert "持平" not in prompt
        assert "相对水平" in captured["system"] or "专业评估" in captured["system"]
        assert "观察锚点" in captured["system"] or "留有余力" in captured["system"]

    asyncio.run(_run())


def test_rp01_report_prompt_addressing_and_hypertrophy_no_blind_pr():
    """RP-01：称呼禁档位昵称；增肌不乱喊冲 PR，围绕质量/容量渐进。"""
    from app.services.report_service import REPORT_SYSTEM_PROMPT

    assert "称呼一律用「你」" in REPORT_SYSTEM_PROMPT
    assert "老炮" in REPORT_SYSTEM_PROMPT
    assert "新手" in REPORT_SYSTEM_PROMPT
    assert "严禁把档案经验档位" in REPORT_SYSTEM_PROMPT
    assert "冲 PR" in REPORT_SYSTEM_PROMPT
    assert "增肌" in REPORT_SYSTEM_PROMPT
    assert "6～12" in REPORT_SYSTEM_PROMPT or "6~12" in REPORT_SYSTEM_PROMPT
    assert "动作质量" in REPORT_SYSTEM_PROMPT or "有效容量" in REPORT_SYSTEM_PROMPT
    assert "体感" in REPORT_SYSTEM_PROMPT


def test_run_analysis_reply_tool_loop_uses_chat_turn(monkeypatch):
    import asyncio
    from app.brain import analysis as analysis_mod
    from app.brain.llm import LLMClient

    class _FakeToolLLM(LLMClient):
        def __init__(self, sid: int) -> None:
            self.sid = sid
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "name": "history_get_session_detail", "arguments": {"session_id": self.sid}}
                    ],
                }
            # 验证第二轮确实收到了 tool_calls 序列化和 tool 结果
            assert any(m.get("role") == "tool" and "杠铃卧推" in m.get("content", "") for m in messages)
            return {
                "content": '{"text": "第3组70kg掉到5次属于前序力竭累积，下次组间歇3分钟。"}',
                "tool_calls": [],
            }

    async def _run() -> None:
        from sqlalchemy.pool import StaticPool

        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(engine)
        with Session(engine) as db:
            prof = Profile(user_id=1, weight_kg=72, days_per_week=4)
            db.add(prof)
            db.commit()
            sid = _seed_done_session(
                db,
                uid=1,
                days_ago=1,
                split_label="推日",
                exercises=[("杠铃卧推", "胸", [(70.0, 8, False, "合适", None), (70.0, 5, False, "力竭", None)])],
            )
            fake_llm = _FakeToolLLM(int(sid))
            monkeypatch.setattr(analysis_mod, "get_llm", lambda: fake_llm)
            set_current_user_id(1)
            try:
                res = await analysis_mod.run_analysis_reply(
                    db,
                    user_text="这场卧推为什么后面掉力了？",
                    profile=prof,
                    context_session_id=int(sid),
                )
                assert res["model_called"] is True
                assert "70kg" in res["text"]
                assert res["tool_trace"] and res["tool_trace"][0]["tool"] == "history_get_session_detail"
            finally:
                set_current_user_id(None)

    asyncio.run(_run())


def test_run_analysis_reply_reads_db_chatturn_when_history_empty(monkeypatch):
    """history=[] 时仍从 DB chatturn 读出同会话前文并注入【本段分析对话】。"""
    import asyncio

    from app.brain import analysis as analysis_mod
    from app.brain.llm import LLMClient
    from app.models import ActiveChat, ChatTurn
    from app.time_utils import today_cn
    from sqlalchemy.pool import StaticPool

    captured: dict[str, str] = {}

    class _CapturePromptLLM(LLMClient):
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            for m in messages:
                if m.get("role") == "user":
                    captured["user"] = str(m.get("content") or "")
            return {
                "content": "结合前文明细，蛋白摄入补上后训练恢复会更稳。",
                "tool_calls": [],
            }

    async def _run() -> None:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(engine)
        with Session(engine) as db:
            prof = Profile(user_id=9, weight_kg=70, days_per_week=4)
            db.add(prof)
            db.add(ActiveChat(user_id=9, conversation_id="analysis-mem-1", mode="coach"))
            db.add(
                ChatTurn(
                    user_id=9,
                    conversation_id="analysis-mem-1",
                    session_day=today_cn(),
                    role="user",
                    text="帮我看看最近一个月吃练怎么样",
                )
            )
            db.add(
                ChatTurn(
                    user_id=9,
                    conversation_id="analysis-mem-1",
                    session_day=today_cn(),
                    role="assistant",
                    text="近一个月训练完成度不错，但饮食记录只有 3 天，样本偏少。",
                )
            )
            db.commit()
            monkeypatch.setattr(analysis_mod, "get_llm", lambda: _CapturePromptLLM())
            set_current_user_id(9)
            try:
                res = await analysis_mod.run_analysis_reply(
                    db,
                    user_text="我刚补记了这两周饮食，现在呢？",
                    profile=prof,
                    history=[],
                )
                assert res["model_called"] is True
                prompt = captured.get("user") or ""
                assert "【本段分析对话】" in prompt
                assert "帮我看看最近一个月吃练怎么样" in prompt
                assert "饮食记录只有 3 天" in prompt
            finally:
                set_current_user_id(None)

    asyncio.run(_run())

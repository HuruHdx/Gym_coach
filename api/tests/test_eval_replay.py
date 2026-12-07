"""Stage 1：写 trace 时固化 replay_fixture，进程内评测与 _eval_body 口径一致。"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.eval_runner import _eval_body, payload_to_eval_body, run_eval_qa_inprocess
from app.brain.feedback import build_snapshot
from app.brain.memory import Intent
from app.brain.pipeline import run_chat_pipeline
from app.brain.replay_fixture import build_replay_fixture, replay_capture_scope
from app.brain.tools import build_tool_context, execute_tool
from app.models import (
    ActiveChat,
    ChatTurn,
    DebugTrace,
    ExerciseStats,
    Experience,
    Goal,
    Profile,
    TrainingSession,
    TrainingSetLog,
)
from app.schemas import FeedbackRequest
from app.taxonomy import canonicalize_exercise


def _db() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_pipeline_replay_matches_eval_body_and_strips_memory_note(monkeypatch):
    """同一轮里 _eval_body(state) 与 payload_to_eval_body(trace.payload) 一致，记忆提示从答案里剥掉。"""
    captured: dict = {}

    async def fake_invoke(session, **kwargs):
        del session
        state = {
            "route": "chat",
            "blocks": [
                {"kind": "text", "text": "这家店没有划船机，之后排课会避开。"},
                {
                    "kind": "card",
                    "card_type": "training_draft",
                    "title": "改后的胸",
                    "items": [
                        {
                            "id": "c1",
                            "title": "哑铃卧推",
                            "selected": True,
                            "meta": {"sets": 4, "reps": "8-10"},
                        }
                    ],
                },
            ],
            "grounding": {
                "branch": "llm",
                "model_called": False,
                "suggestions": [],
                "citations": [],
                "answer": "这家店没有划船机，之后排课会避开。",
                "kb": {},
                "search": {"called": False, "query": None, "results": []},
            },
            "intent": {"muscles": [], "params": {"agent": "coach_chat", "rewrite": ""}},
            "suggestions": [],
        }
        captured["state"] = state
        captured["draft_title"] = kwargs.get("draft_title")
        return state

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_invoke)
    session = _db()
    session.add(Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70, days_per_week=4))
    session.commit()
    asyncio.run(
        run_chat_pipeline(
            session,
            "我们健身房没有划船机，以后别排",
            draft_title="原草稿",
            draft_items=[{"title": "杠铃卧推", "selected": True, "meta": {"sets": 3}}],
            history=[{"role": "user", "text": "今天练胸", "card_title": None, "card_items": []}],
        )
    )
    trace = session.exec(select(DebugTrace).order_by(DebugTrace.id.desc())).first()
    assert trace is not None
    fixture = trace.payload["replay_fixture"]
    for key in (
        "profile",
        "input_draft",
        "output_card",
        "history",
        "chat_mode",
        "context_session_id",
        "conversation_id",
        "active_plan",
        "stats_fixture",
        "exercise_stats_fixture",
        "history_fixture",
        "search_fixture",
        "tool_calls",
        "memory_note_appended",
        "langfuse",
        "replay_fidelity",
    ):
        assert key in fixture
    assert fixture["input_draft"]["title"] == "原草稿"
    assert fixture["input_draft"]["items"][0]["title"] == "杠铃卧推"
    assert fixture["output_card"]["title"] == "改后的胸"
    assert fixture["output_card"]["title"] != fixture["input_draft"]["title"]
    assert fixture["history"][0]["text"] == "今天练胸"
    assert fixture["profile"]["avoid_exercises"] == ["划船(划船机)"]
    assert "以后避开" in (fixture["memory_note_appended"] or "")
    assert fixture["replay_fidelity"] == "full"
    assert "已记下" in trace.payload["blocks"][0]["text"]

    left = _eval_body(captured["state"])
    right = payload_to_eval_body(trace.payload)
    assert right == left
    assert right["answer"] == "这家店没有划船机，之后排课会避开。"
    assert "已记下" not in right["answer"]
    session.close()


def test_inprocess_replay_applies_avoid_and_exercise_stats(monkeypatch):
    name = canonicalize_exercise("哑铃卧推")
    seen: dict = {}

    async def fake_rewrite(text: str, **_kwargs):
        return Intent(
            expert="chat",
            muscles=["胸"],
            raw=text,
            params={
                "agent": "coach_chat",
                "topic": "qa",
                "qa_kind": "recall",
                "focus_exercises": [name],
                "rewrite": text,
            },
        )

    real_invoke = __import__("app.brain.graph", fromlist=["invoke_chat_graph"]).invoke_chat_graph

    async def wrapped(session, **kwargs):
        profile = session.exec(select(Profile)).first()
        assert profile is not None
        seen["avoid"] = list(profile.avoid_exercises or [])
        seen["preferences"] = list(profile.preferences or [])
        seen["minutes"] = profile.session_minutes
        seen["gender"] = profile.gender
        seen["birth"] = profile.birth_date
        ctx = build_tool_context(session, Intent(expert="training", muscles=["胸"], raw="查", params={}), profile)
        seen["tool_avoid"] = list(ctx.avoid)
        seen["stat_names"] = [row.exercise_name for row in session.exec(select(ExerciseStats)).all()]
        return await real_invoke(session, **kwargs)

    monkeypatch.setattr("app.brain.graph.rewrite_intent", fake_rewrite)
    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", wrapped)
    body = asyncio.run(
        run_eval_qa_inprocess(
            {
                "question": "我上次哑铃卧推多少",
                "profile": {
                    "goal": "增肌",
                    "experience": "新手",
                    "weight_kg": 70,
                    "days_per_week": 4,
                    "injuries": [],
                    "avoid_exercises": ["杠铃深蹲"],
                    "preferences": ["哑铃"],
                    "session_minutes": 45,
                    "gender": "男",
                    "birth_date": "1995-04-01",
                },
                "exercise_stats_fixture": [
                    {
                        "exercise_name": name,
                        "muscle": "胸",
                        "last_weight": 83.5,
                        "last_reps": 8,
                        "best_weight": 90,
                        "estimate_1rm": 110,
                        "last_feeling": "合适",
                        "trend": "↑",
                    }
                ],
            }
        )
    )
    assert seen["avoid"] == ["杠铃深蹲"]
    assert seen["tool_avoid"] == ["杠铃深蹲"]
    assert seen["preferences"] == ["哑铃"]
    assert seen["minutes"] == 45
    assert seen["gender"] == "男"
    assert seen["birth"] == "1995-04-01"
    assert name in seen["stat_names"]
    assert "83.5" in body["answer"]
    assert any(hit.get("name") == name for hit in body["stats"]["hits"])


def test_history_fixture_keeps_explicit_id_for_review(monkeypatch):
    seen: dict = {}

    async def fake_invoke(session, **kwargs):
        row = session.get(TrainingSession, 42)
        other = session.get(TrainingSession, 7)
        seen["ctx"] = kwargs.get("context_session_id")
        seen["found"] = row is not None and row.id == 42 and row.split_label == "推日"
        seen["other"] = other is not None and other.id == 7
        sets = session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == 42)).all()
        seen["sets"] = len(sets)
        return {
            "route": "analysis",
            "blocks": [{"kind": "text", "text": "看过这场了"}],
            "grounding": {"branch": "analysis", "tool_calls": [], "context_session_id": kwargs.get("context_session_id")},
            "intent": {"muscles": [], "params": {}},
            "suggestions": [],
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_invoke)
    asyncio.run(
        run_eval_qa_inprocess(
            {
                "question": "这场卧推为什么掉力",
                "mode": "intent",
                "chat_mode": "review_session",
                "review_session_id": 42,
                "history_fixture": [
                    {
                        "id": 7,
                        "days_ago": 3,
                        "split_label": "腿",
                        "sets": [{"exercise_name": "杠铃深蹲", "muscle": "腿", "set_index": 1, "actual_reps": 8}],
                    },
                    {
                        "id": 42,
                        "days_ago": 1,
                        "split_label": "推日",
                        "sets": [
                            {
                                "exercise_name": "杠铃卧推",
                                "muscle": "胸",
                                "set_index": 1,
                                "actual_weight": 70,
                                "actual_reps": 8,
                            }
                        ],
                    },
                ],
            }
        )
    )
    assert seen["found"] is True
    assert seen["other"] is True
    assert seen["ctx"] == 42
    assert seen["sets"] == 1


def test_read_tools_fill_replay_capture():
    session = _db()
    session.add(
        ExerciseStats(
            user_id=None,
            exercise_name="杠铃卧推",
            last_weight=80,
            last_reps=8,
            best_weight=90,
            estimate_1rm=100,
            last_feeling="合适",
            trend="↑",
        )
    )
    session.add(
        TrainingSession(
            id=5,
            user_id=None,
            session_date=date.today(),
            status="done",
            split_label="推日",
            source="adopted",
        )
    )
    session.commit()
    session.add(
        TrainingSetLog(
            session_id=5,
            exercise_name="杠铃卧推",
            muscle="胸",
            exercise_order=1,
            set_index=1,
            actual_weight=80,
            actual_reps=8,
            completed=True,
        )
    )
    session.commit()
    intent = Intent(expert="training", muscles=[], raw="查重量", params={"modality": ["抗阻"]})
    with replay_capture_scope() as bag:
        ctx = build_tool_context(session, intent, None)
        execute_tool("history_get_exercise_stats", {"limit": 6}, ctx)
        execute_tool("history_get_session_detail", {"session_id": 5}, ctx)
        exported = bag.export()
    names = [row["exercise_name"] for row in exported["exercise_stats"]]
    assert "杠铃卧推" in names
    stat = next(row for row in exported["exercise_stats"] if row["exercise_name"] == "杠铃卧推")
    assert stat["last_weight"] == 80
    assert stat["best_weight"] == 90
    assert stat["estimate_1rm"] == 100
    hist = next(row for row in exported["history"] if row["id"] == 5)
    assert hist["sets"][0]["exercise_name"] == "杠铃卧推"
    assert hist["sets"][0]["actual_weight"] == 80
    tools = {call["tool"]: call["ok"] for call in exported["tool_calls"]}
    assert tools["history_get_exercise_stats"] is True
    assert tools["history_get_session_detail"] is True
    assert exported["partial_tools"] is False
    session.close()


def test_replay_fidelity_marks_missing_review_and_past_chat():
    session = _db()
    partial = build_replay_fixture(
        session=session,
        profile=None,
        user_text="这场怎么样",
        draft_title=None,
        draft_items=[],
        history=[],
        chat_meta={"mode": "review_session", "context_session_id": 9, "conversation_id": "c"},
        blocks=[],
        memory_note=None,
        langfuse=None,
        capture={"history": [], "tool_calls": [], "partial_tools": False},
    )
    assert partial["replay_fidelity"] == "partial"

    full = build_replay_fixture(
        session=session,
        profile=None,
        user_text="这场怎么样",
        draft_title=None,
        draft_items=[],
        history=[],
        chat_meta={"mode": "review_session", "context_session_id": 9, "conversation_id": "c"},
        blocks=[],
        memory_note=None,
        langfuse=None,
        capture={"history": [{"id": 9, "sets": []}], "tool_calls": [], "partial_tools": False},
    )
    assert full["replay_fidelity"] == "full"

    session.add(
        ChatTurn(
            session_day=date.today() - timedelta(days=1),
            role="user",
            text="昨天想练背",
            conversation_id="old",
            user_id=None,
        )
    )
    session.commit()
    drifted = build_replay_fixture(
        session=session,
        profile=None,
        user_text="还是昨天说的那个",
        draft_title=None,
        draft_items=[],
        history=[],
        chat_meta={"mode": "coach", "context_session_id": None, "conversation_id": "today"},
        blocks=[],
        memory_note=None,
        langfuse=None,
        capture=None,
    )
    assert drifted["replay_fidelity"] == "partial"
    session.close()


def test_snapshot_prefers_replay_fixture_over_live_profile():
    session = _db()
    session.add(Profile(goal=Goal.CUT, experience=Experience.ADVANCED, weight_kg=60, days_per_week=3))
    session.add(
        DebugTrace(
            user_text="深蹲怎么做",
            payload={
                "graph": {"route": "chat", "steps": []},
                "intent": {"muscles": ["腿"], "params": {"agent": "coach_chat", "topic": "qa"}},
                "grounding": {"branch": "knowledge", "kb": {}, "citations": []},
                "blocks": [{"kind": "text", "text": "膝盖对准脚尖。"}],
                "replay_fixture": {
                    "profile": {
                        "goal": "增肌",
                        "experience": "新手",
                        "avoid_exercises": ["杠铃深蹲"],
                    },
                    "history": [{"role": "user", "text": "上一句原话", "card_title": None, "card_items": []}],
                    "input_draft": {"title": "原草稿", "items": [{"title": "卧推"}]},
                    "output_card": {
                        "kind": "card",
                        "card_type": "training_draft",
                        "title": "输出卡",
                        "items": [],
                    },
                    "replay_fidelity": "full",
                    "chat_mode": "coach",
                    "context_session_id": None,
                },
            },
        )
    )
    session.commit()
    trace = session.exec(select(DebugTrace)).first()
    assert trace is not None
    snap = build_snapshot(
        session,
        trace=trace,
        assistant_turn=None,
        question="深蹲怎么做",
        answer="",
    )
    assert snap["profile"]["goal"] == "增肌"
    assert snap["profile"]["avoid_exercises"] == ["杠铃深蹲"]
    assert snap["history"][0]["text"] == "上一句原话"
    assert snap["input_draft"]["title"] == "原草稿"
    assert snap["output_card"]["title"] == "输出卡"
    assert snap["replay_fidelity"] == "full"
    assert snap["answer"] == "膝盖对准脚尖。"
    session.close()


def test_old_snapshot_without_replay_still_reads_live_profile():
    """没有 replay_fixture 的旧 trace 继续用当时的库内画像。"""
    from app.brain.feedback import submit_feedback

    session = _db()
    session.add(Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
    session.add(DebugTrace(user_text="你好", payload={"graph": {"route": "chat"}, "blocks": [{"kind": "text", "text": "在。"}]}))
    session.commit()
    trace = session.exec(select(DebugTrace)).first()
    assert trace is not None and trace.id is not None
    event = submit_feedback(
        session,
        FeedbackRequest(rating="down", tags=["bad_answer"], note="", trace_id=trace.id),
    )
    assert event.snapshot["profile"]["goal"] == "增肌"
    assert "input_draft" not in (event.snapshot or {})
    session.close()


def test_h5_empty_history_replays_today_turns_capped_at_24(monkeypatch):
    """H5 不传 history。回放应记下今天同段对话，超过 24 条只留最近 24 条。"""
    from app.tenancy import current_user_id, set_current_user_id

    async def fake_invoke(session, **kwargs):
        del session, kwargs
        return {
            "route": "chat",
            "blocks": [{"kind": "text", "text": "接着练胸。"}],
            "grounding": {
                "branch": "llm",
                "suggestions": [],
                "citations": [],
                "kb": {},
                "search": {"called": False, "results": []},
            },
            "intent": {"muscles": ["胸"], "params": {}},
            "suggestions": [],
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_invoke)
    previous = current_user_id()
    set_current_user_id(None)
    session = _db()
    try:
        cid = "h5-today"
        session.add(ActiveChat(conversation_id=cid, mode="coach", user_id=None))
        for index in range(30):
            assistant = index % 2 == 1
            session.add(
                ChatTurn(
                    conversation_id=cid,
                    session_day=date.today(),
                    role="assistant" if assistant else "user",
                    text=f"第{index}句",
                    card_title="胸训" if assistant else None,
                    card_items=["卧推"] if assistant else [],
                    user_id=None,
                )
            )
        session.commit()
        asyncio.run(run_chat_pipeline(session, "接着练", history=[]))
        trace = session.exec(select(DebugTrace).order_by(DebugTrace.id.desc())).first()
        assert trace is not None
        fixture = trace.payload["replay_fixture"]
        expected = [f"第{index}句" for index in range(6, 30)]
        assert [row["text"] for row in fixture["history"]] == expected
        assert fixture["history"][1]["role"] == "assistant"
        assert fixture["history"][1]["card_title"] == "胸训"
        assert fixture["history"][1]["card_items"] == ["卧推"]
        assert fixture["replay_fidelity"] == "full"
        snap = build_snapshot(
            session,
            trace=trace,
            assistant_turn=None,
            question="接着练",
            answer="",
        )
        assert [row["text"] for row in snap["history"]] == expected
    finally:
        session.close()
        set_current_user_id(previous)


def test_eval_qa_clears_outer_user_and_restores_it(monkeypatch):
    """外层 JWT 用户不能滤掉 user_id 为空的评测夹具，跑完要还原。"""
    from app.tenancy import current_user_id, set_current_user_id

    name = canonicalize_exercise("哑铃卧推")
    seen: dict = {}

    async def fake_rewrite(text: str, **_kwargs):
        return Intent(
            expert="chat",
            muscles=["胸"],
            raw=text,
            params={
                "agent": "coach_chat",
                "topic": "qa",
                "qa_kind": "recall",
                "focus_exercises": [name],
                "rewrite": text,
            },
        )

    real_invoke = __import__("app.brain.graph", fromlist=["invoke_chat_graph"]).invoke_chat_graph

    async def wrapped(session, **kwargs):
        seen["uid"] = current_user_id()
        seen["tags"] = list(kwargs.get("trace_tags") or [])
        profile = session.exec(select(Profile)).first()
        assert profile is not None
        seen["avoid"] = list(profile.avoid_exercises or [])
        return await real_invoke(session, **kwargs)

    monkeypatch.setattr("app.brain.graph.rewrite_intent", fake_rewrite)
    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", wrapped)
    set_current_user_id(999)
    try:
        body = asyncio.run(
            run_eval_qa_inprocess(
                {
                    "question": "我上次哑铃卧推多少",
                    "profile": {
                        "goal": "增肌",
                        "experience": "新手",
                        "weight_kg": 70,
                        "days_per_week": 4,
                        "injuries": [],
                        "avoid_exercises": ["杠铃深蹲"],
                    },
                    "exercise_stats_fixture": [
                        {
                            "exercise_name": name,
                            "last_weight": 83.5,
                            "last_reps": 8,
                            "best_weight": 90,
                            "estimate_1rm": 110,
                            "last_feeling": "合适",
                            "trend": "↑",
                        }
                    ],
                }
            )
        )
        assert current_user_id() == 999
    finally:
        set_current_user_id(None)
    assert seen["uid"] is None
    assert seen["tags"] == ["gym-coach", "eval", "eval-qa", "coach"]
    assert seen["avoid"] == ["杠铃深蹲"]
    assert "83.5" in body["answer"]

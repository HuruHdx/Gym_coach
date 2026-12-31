"""企业级记忆升级 L0：语义画像确认、便签去重、滚动摘要与 Redis 热缓存。"""

from __future__ import annotations

import asyncio

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.intent_rewrite import intent_from_model_json, merge_intents
from app.brain.memory import parse_intent
from app.brain.memory_compaction import (
    get_conversation_summary,
    maybe_schedule_compaction,
)
from app.brain.memory_context import (
    build_worker_context,
    clear_split_turns_request_cache,
    extract_session_constraints,
    format_short_term,
    get_or_create_active_conversation_id,
    save_exchange,
    split_turns,
)
from app.brain.memory_write import apply_user_memory, propose_profile_updates
from app.brain.nutrition_agent import build_day_overview_payload
from app.cache_keys import invalidate_nutrition_day_cache
from app.brain.pipeline import _merged_profile_proposals
from app.models import (
    ChatTurn,
    ConversationSummary,
    Experience,
    Goal,
    PendingMemory,
    Profile,
)
from app.tenancy import set_current_user_id
from app.time_utils import today_cn


def _engine():
    return create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _session_with_profile(*, user_id: int | None = None, days: int = 4, goal: Goal = Goal.BULK) -> Session:
    engine = _engine()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(
        Profile(
            user_id=user_id,
            goal=goal,
            experience=Experience.NOVICE,
            weight_kg=72,
            days_per_week=days,
            injuries=[],
        )
    )
    session.commit()
    return session


def test_profile_updates_sanitized_and_merged():
    intent = intent_from_model_json(
        {
            "topic": "qa",
            "domain": "training",
            "qa_kind": "decide",
            "profile_updates": {
                "days_per_week": 5,
                "goal": "减脂",
                "weight_kg": 68,
                "experience": "老炮",
                "session_minutes": 30,
                "foo": 1,
            },
            "rewrite": "申报长期档案变更",
        },
        "我打算换成五连，以后改减脂",
    )
    updates = intent.params.get("profile_updates") or {}
    assert updates["days_per_week"] == 5
    assert updates["goal"] == "减脂"
    assert updates["weight_kg"] == 68
    assert updates["experience"] == "老炮"
    assert "session_minutes" not in updates

    bad = intent_from_model_json(
        {
            "topic": "qa",
            "domain": "training",
            "profile_updates": {"days_per_week": 9, "weight_kg": 12, "goal": "减肥"},
            "rewrite": "非法值应丢弃",
        },
        "一周练九天",
    )
    assert not bad.params.get("profile_updates")

    stale = intent_from_model_json(
        {
            "topic": "qa",
            "domain": "training",
            "profile_updates": {"goal": "恢复", "experience": "零基础"},
            "rewrite": "库外枚举应丢弃",
        },
        "我是零基础想恢复",
    )
    assert not stale.params.get("profile_updates")

    merged = merge_intents(parse_intent("我打算换成五连"), intent)
    assert merged.params.get("profile_updates", {}).get("days_per_week") == 5


def test_propose_profile_updates_pending_only_and_dedupe():
    set_current_user_id(None)
    session = _session_with_profile()
    profile = session.exec(select(Profile).limit(1)).one()
    created = propose_profile_updates(
        session,
        {"days_per_week": 5, "goal": "减脂", "weight_kg": 68, "experience": "老炮"},
        conversation_id="cid-1",
    )
    session.refresh(profile)
    assert profile.days_per_week == 4
    assert profile.goal == Goal.BULK
    assert profile.weight_kg == 72
    assert profile.experience == Experience.NOVICE
    fields = {p.field for p in created}
    assert fields == {"days_per_week", "goal", "weight_kg", "experience"}
    pending = list(session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).all())
    assert len(pending) == 4
    exp_row = next(r for r in pending if r.field == "experience")
    assert exp_row.new_value == "老炮"

    again = propose_profile_updates(
        session,
        {"days_per_week": 6},
        conversation_id="cid-1",
    )
    assert again == []
    still = session.exec(select(PendingMemory).where(PendingMemory.field == "days_per_week")).first()
    assert still is not None and still.new_value == "5"

    same = propose_profile_updates(session, {"days_per_week": 4}, conversation_id="cid-2")
    assert same == []
    session.close()


def test_regex_and_intent_proposals_merge_by_field():
    set_current_user_id(None)
    session = _session_with_profile()
    effect = apply_user_memory(session, "我一周六练", conversation_id="cid-m")
    intent_created = propose_profile_updates(
        session,
        {"days_per_week": 5, "weight_kg": 68},
        conversation_id="cid-m",
    )
    merged = _merged_profile_proposals(effect.proposals, [p.__dict__ for p in intent_created])
    fields = [p.field for p in merged]
    assert fields.count("days_per_week") == 1
    assert "weight_kg" in fields
    profile = session.exec(select(Profile).limit(1)).one()
    assert profile.days_per_week == 4
    session.close()


def test_include_current_false_avoids_sticky_echo():
    turns = [{"role": "user", "text": "今天只有30分钟"}]
    echoed = extract_session_constraints(turns, "今天只有30分钟", include_current=True)
    quiet = extract_session_constraints(turns, "今天只有30分钟", include_current=False)
    assert echoed["minutes"] == 30
    assert quiet["minutes"] == 30

    current_only = extract_session_constraints([], "今天只有30分钟，帮我排练胸", include_current=False)
    assert current_only.get("minutes") is None
    still_live = extract_session_constraints([], "今天只有30分钟，帮我排练胸", include_current=True)
    assert still_live.get("minutes") == 30

    set_current_user_id(None)
    session = _session_with_profile()
    cid = get_or_create_active_conversation_id(session)
    session.add(
        ChatTurn(
            conversation_id=cid,
            session_day=today_cn(),
            role="user",
            text="今天只有30分钟",
        )
    )
    session.commit()
    prompt = build_worker_context(
        session,
        "帮我排练胸",
        history=None,
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案",
        intent_line="问答",
        profile_goal="增肌",
    )
    session.close()
    sticky = prompt.split("【短期记忆】", 1)[0]
    assert "帮我排练胸" not in sticky
    assert "30 分钟" in sticky
    assert "用户本句：帮我排练胸" in prompt

    session = _session_with_profile()
    prompt_now = build_worker_context(
        session,
        "今天只有30分钟，帮我排练胸",
        history=None,
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案",
        intent_line="排课",
        profile_goal="增肌",
    )
    session.close()
    sticky_now = prompt_now.split("【短期记忆】", 1)[0]
    assert "今天只有30分钟，帮我排练胸" not in sticky_now
    assert "用户本句：今天只有30分钟，帮我排练胸" in prompt_now


def test_qa_does_not_inherit_prior_session_minutes(monkeypatch):
    from app.brain.graph import rewrite_intent_node
    from app.brain.memory import Intent
    import app.brain.graph as graph_mod

    set_current_user_id(None)

    async def fake_qa(text: str, **_kwargs):
        return Intent(
            expert="chat",
            muscles=[],
            raw=text,
            params={"topic": "qa", "qa_kind": "decide", "domain": "training", "capabilities": ["qa"]},
        )

    monkeypatch.setattr("app.brain.graph.rewrite_intent", fake_qa)
    session = _session_with_profile()
    cid = get_or_create_active_conversation_id(session)
    session.add(
        ChatTurn(
            conversation_id=cid,
            session_day=today_cn(),
            role="user",
            text="今天只有30分钟，帮我排练胸",
        )
    )
    session.commit()
    token = graph_mod._db.set(session)
    try:
        qa_state = asyncio.run(
            rewrite_intent_node(
                {
                    "user_text": "一周练几天合适",
                    "history": [],
                    "draft_title": None,
                    "draft_items": [],
                }
            )
        )
    finally:
        graph_mod._db.reset(token)
        session.close()
    assert qa_state["intent"]["params"].get("session_minutes") is None

    async def fake_plan(text: str, **_kwargs):
        return Intent(
            expert="training",
            muscles=["胸"],
            raw=text,
            params={
                "topic": "plan",
                "plan_kind": "today_session",
                "domain": "training",
                "capabilities": ["plan"],
                "modality": ["抗阻"],
            },
        )

    monkeypatch.setattr("app.brain.graph.rewrite_intent", fake_plan)
    session = _session_with_profile()
    cid = get_or_create_active_conversation_id(session)
    session.add(
        ChatTurn(
            conversation_id=cid,
            session_day=today_cn(),
            role="user",
            text="今天只有30分钟，帮我排练胸",
        )
    )
    session.commit()
    token = graph_mod._db.set(session)
    try:
        plan_state = asyncio.run(
            rewrite_intent_node(
                {
                    "user_text": "还是按刚才那样排",
                    "history": [],
                    "draft_title": None,
                    "draft_items": [],
                }
            )
        )
    finally:
        graph_mod._db.reset(token)
        session.close()
    assert plan_state["intent"]["params"].get("session_minutes") == 30


def test_format_short_term_summary_and_l4_fallback():
    turns = [
        {"id": 1, "role": "user", "text": "先定胸训"},
        {"id": 2, "role": "assistant", "text": "已记下"},
        {"id": 3, "role": "user", "text": "改成背训"},
        {"id": 4, "role": "assistant", "text": "好"},
    ]
    block = format_short_term(
        turns,
        summary={
            "covered_until_turn_id": 2,
            "covered_turn_count": 2,
            "summary_text": "1. 已定方案：胸训\n2. 关键数字结论：无\n3. 未决事项：无\n4. 本场偏好：无",
        },
    )
    assert "【本段早期滚动摘要（已覆盖前 2 条）】" in block
    assert "先定胸训" not in block
    assert "改成背训" in block

    long_turns = [{"role": "user", "text": ("很长" * 250) + str(i)} for i in range(12)]
    folded = format_short_term(long_turns)
    assert "更早的本段已折叠" in folded
    short_ok = format_short_term([{"role": "user", "text": "今天练胸"}])
    assert "更早的本段已折叠" not in short_ok


def test_conversation_summary_read_write_and_no_redis(monkeypatch):
    set_current_user_id(1)
    session = _session_with_profile(user_id=1)
    day = today_cn()
    session.add(
        ConversationSummary(
            user_id=1,
            conversation_id="cid-s",
            session_day=day,
            covered_until_turn_id=4,
            covered_turn_count=4,
            summary_text="已定方案：胸训",
        )
    )
    session.commit()

    store: dict[str, object] = {}

    def fake_get(key: str):
        return store.get(key)

    def fake_set(key: str, value, ttl_sec: int = 600, jitter_pct: float = 0.1):
        store[key] = value
        return True

    monkeypatch.setattr("app.cache.get_json", fake_get)
    monkeypatch.setattr("app.cache.set_json", fake_set)

    first = get_conversation_summary(session, "cid-s", day, user_id=1)
    assert first is not None
    assert first["covered_until_turn_id"] == 4
    assert "mem:summary:1:cid-s" in store

    row = session.exec(select(ConversationSummary)).first()
    assert row is not None
    row.summary_text = "不该读到库"
    cached = get_conversation_summary(session, "cid-s", day, user_id=1)
    assert cached is not None
    assert cached["summary_text"] == "已定方案：胸训"

    monkeypatch.setattr("app.cache.get_json", lambda key: None)
    monkeypatch.setattr("app.cache.set_json", lambda *a, **k: False)
    db_only = get_conversation_summary(session, "cid-s", day, user_id=1)
    assert db_only is not None
    assert db_only["covered_until_turn_id"] == 4
    session.close()
    set_current_user_id(None)


def test_compaction_skips_eval_user_and_respects_lock(monkeypatch):
    engine = _engine()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    day = today_cn()
    for i in range(12):
        session.add(
            ChatTurn(
                user_id=1,
                conversation_id="cid-c",
                session_day=day,
                role="user" if i % 2 == 0 else "assistant",
                text=("内容" * 200) + str(i),
            )
        )
    session.commit()
    session.close()

    assert maybe_schedule_compaction(engine, user_id=0, conversation_id="cid-c", session_day=day) is False
    assert maybe_schedule_compaction(engine, user_id=None, conversation_id="cid-c", session_day=day) is False

    scheduled = {"n": 0}

    class _DummyTask:
        def add_done_callback(self, _cb):
            return None

    def fake_create_task(coro):
        scheduled["n"] += 1
        coro.close()
        return _DummyTask()

    monkeypatch.setattr("app.brain.memory_compaction.asyncio.get_running_loop", lambda: object())
    monkeypatch.setattr("app.brain.memory_compaction.asyncio.create_task", fake_create_task)
    assert maybe_schedule_compaction(engine, user_id=1, conversation_id="cid-c", session_day=day) is True
    assert scheduled["n"] == 1
    from app.brain.memory_compaction import _INFLIGHT

    _INFLIGHT.clear()

    from app.brain.memory_compaction import _run_compaction

    monkeypatch.setattr("app.cache.acquire_lock", lambda *a, **k: False)
    asyncio.run(_run_compaction(engine, user_id=1, conversation_id="cid-c", session_day=day))
    from app.brain.memory_compaction import _INFLIGHT

    _INFLIGHT.clear()
    session = Session(engine)
    assert session.exec(select(ConversationSummary)).first() is None
    session.close()


def test_compaction_writes_summary_without_redis(monkeypatch):
    engine = _engine()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    day = today_cn()
    ids: list[int] = []
    for i in range(12):
        row = ChatTurn(
            user_id=1,
            conversation_id="cid-w",
            session_day=day,
            role="user" if i % 2 == 0 else "assistant",
            text=f"轮次{i} 胸训安排",
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        ids.append(int(row.id or 0))
    session.close()

    class FakeLLM:
        async def complete_json(self, system, user, temperature=0.0, max_tokens=None):
            return {"summary": "1. 已定方案：胸训\n2. 关键数字结论：无\n3. 未决事项：无\n4. 本场偏好：无"}

    monkeypatch.setattr("app.brain.intent_rewrite.get_intent_llm", lambda: FakeLLM())
    monkeypatch.setattr("app.cache.acquire_lock", lambda *a, **k: True)
    monkeypatch.setattr("app.cache.release_lock", lambda *a, **k: None)
    monkeypatch.setattr("app.cache.set_json", lambda *a, **k: False)
    monkeypatch.setattr("app.cache.get_json", lambda key: None)

    from app.brain.memory_compaction import _run_compaction

    asyncio.run(_run_compaction(engine, user_id=1, conversation_id="cid-w", session_day=day))
    session = Session(engine)
    row = session.exec(select(ConversationSummary)).first()
    session.close()
    assert row is not None
    assert row.covered_turn_count == 6
    assert row.covered_until_turn_id == ids[5]
    assert "胸训" in (row.summary_text or "")


def test_turns_request_cache_reuse_without_redis(monkeypatch):
    store: dict[str, object] = {}

    def fake_get(key: str):
        return store.get(key)

    def fake_set(key: str, value, ttl_sec: int = 600, jitter_pct: float = 0.1):
        store[key] = value
        return True

    monkeypatch.setattr("app.cache.get_json", fake_get)
    monkeypatch.setattr("app.cache.set_json", fake_set)

    loads = {"n": 0}
    from app.brain import memory_context as mc

    real_load = mc.load_turns

    def counting_load(session):
        loads["n"] += 1
        return real_load(session)

    monkeypatch.setattr(mc, "load_turns", counting_load)

    set_current_user_id(1)
    clear_split_turns_request_cache()
    session = _session_with_profile(user_id=1)
    save_exchange(session, "今天练胸", [{"kind": "text", "text": "先热身"}])
    today_turns, _ = split_turns(session, "继续", None)
    assert today_turns
    first_loads = loads["n"]
    cached_turns, _ = split_turns(session, "继续", None)
    assert cached_turns[0]["text"] == today_turns[0]["text"]
    assert loads["n"] == first_loads
    assert not any(str(k).startswith("mem:turns:") for k in store)

    save_exchange(session, "再问一句", [{"kind": "text", "text": "好"}])
    refreshed, _ = split_turns(session, "继续", None)
    assert len(refreshed) > len(today_turns)
    assert not any(str(k).startswith("mem:turns:") for k in store)
    session.close()
    clear_split_turns_request_cache()
    set_current_user_id(None)


def test_nutrition_day_cache_and_eval_skip(monkeypatch):
    store: dict[str, object] = {}

    def fake_get(key: str):
        return store.get(key)

    def fake_set(key: str, value, ttl_sec: int = 600, jitter_pct: float = 0.1):
        store[key] = value
        return True

    def fake_delete(*keys: str):
        for key in keys:
            store.pop(key, None)
        return 1

    monkeypatch.setattr("app.cache.get_json", fake_get)
    monkeypatch.setattr("app.cache.set_json", fake_set)
    monkeypatch.setattr("app.cache.delete", fake_delete)
    monkeypatch.setattr("app.cache.get_int", lambda key: 0)

    session = _session_with_profile(user_id=1)
    profile = session.exec(select(Profile).limit(1)).one()

    set_current_user_id(1)
    first = build_day_overview_payload(session, profile)
    assert first["ok"] is True
    assert any(k.startswith("nutr:day:1:") for k in store)
    store_key = next(k for k in store if k.startswith("nutr:day:1:"))
    store[store_key] = {**first, "today_date": "cached-hit"}
    second = build_day_overview_payload(session, profile)
    assert second["today_date"] == "cached-hit"

    invalidate_nutrition_day_cache(1)
    assert not any(k.startswith("nutr:day:1:") for k in store)

    set_current_user_id(None)
    build_day_overview_payload(session, profile)
    assert store == {}

    set_current_user_id(0)
    build_day_overview_payload(session, profile)
    assert store == {}
    invalidate_nutrition_day_cache(0)
    invalidate_nutrition_day_cache(None)
    session.close()
    set_current_user_id(None)


def test_compaction_stops_before_live_draft(monkeypatch):
    engine = _engine()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    day = today_cn()
    ids: list[int] = []
    for i in range(12):
        card = None
        title = None
        items: list[str] = []
        if i == 4:
            card = {
                "card_type": "meal_draft",
                "status": "draft",
                "title": "午餐确认",
                "items": [{"title": "鸡胸肉", "meta": {"food_name": "鸡胸肉", "grams": 150, "kcal": 200}}],
            }
            title = "午餐确认"
            items = ["鸡胸肉"]
        row = ChatTurn(
            user_id=1,
            conversation_id="cid-draft",
            session_day=day,
            role="user" if i % 2 == 0 else "assistant",
            text=f"轮次{i} 午餐安排",
            card_title=title,
            card_items=items,
            card=card,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        ids.append(int(row.id or 0))
    session.close()

    captured: dict[str, str] = {}

    class FakeLLM:
        async def complete_json(self, system, user, temperature=0.0, max_tokens=None):
            captured["user"] = user
            return {"summary": "1. 已定方案：午餐\n2. 关键数字结论：无\n3. 未决事项：无\n4. 本场偏好：无"}

    monkeypatch.setattr("app.brain.intent_rewrite.get_intent_llm", lambda: FakeLLM())
    monkeypatch.setattr("app.cache.acquire_lock", lambda *a, **k: True)
    monkeypatch.setattr("app.cache.release_lock", lambda *a, **k: None)
    monkeypatch.setattr("app.cache.set_json", lambda *a, **k: False)
    monkeypatch.setattr("app.cache.get_json", lambda key: None)

    from app.brain.memory_compaction import _run_compaction

    asyncio.run(_run_compaction(engine, user_id=1, conversation_id="cid-draft", session_day=day))
    session = Session(engine)
    row = session.exec(select(ConversationSummary)).first()
    session.close()
    assert row is not None
    assert row.covered_until_turn_id == ids[3]
    assert row.covered_until_turn_id < ids[4]
    assert "午餐确认" not in (captured.get("user") or "")


def test_compaction_cas_does_not_rollback_coverage():
    engine = _engine()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    day = today_cn()
    session.add(
        ConversationSummary(
            user_id=1,
            conversation_id="cid-cas",
            session_day=day,
            covered_until_turn_id=20,
            covered_turn_count=8,
            summary_text="已覆盖到 20",
        )
    )
    session.commit()
    session.close()

    from app.brain.memory_compaction import _cas_write_summary

    payload = _cas_write_summary(
        engine,
        user_id=1,
        conversation_id="cid-cas",
        session_day=day,
        last_id=12,
        overflow_count=4,
        summary_text="不该回退",
    )
    assert payload is None
    session = Session(engine)
    row = session.exec(select(ConversationSummary)).first()
    session.close()
    assert row is not None
    assert row.covered_until_turn_id == 20
    assert row.summary_text == "已覆盖到 20"


def test_rewrite_intent_node_does_not_write_pending(monkeypatch):
    from app.brain.graph import rewrite_intent_node
    from app.brain.memory import Intent
    import app.brain.graph as graph_mod

    set_current_user_id(None)

    async def fake_intent(text: str, **_kwargs):
        return Intent(
            expert="chat",
            muscles=[],
            raw=text,
            params={
                "topic": "qa",
                "qa_kind": "decide",
                "domain": "training",
                "capabilities": ["qa"],
                "profile_updates": {"days_per_week": 5},
            },
        )

    monkeypatch.setattr("app.brain.graph.rewrite_intent", fake_intent)
    session = _session_with_profile()
    token = graph_mod._db.set(session)
    try:
        state = asyncio.run(
            rewrite_intent_node(
                {
                    "user_text": "我打算换成五连",
                    "history": [],
                    "draft_title": None,
                    "draft_items": [],
                }
            )
        )
    finally:
        graph_mod._db.reset(token)
    pending = list(session.exec(select(PendingMemory)).all())
    session.close()
    assert pending == []
    assert (state.get("intent") or {}).get("params", {}).get("profile_updates", {}).get("days_per_week") == 5

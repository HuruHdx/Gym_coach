"""Related-stats filtering + plan tool loop (mock)."""

import asyncio

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.llm import MockLLM
from app.brain.memory import Intent, assemble_memory
from app.brain.plan_loop import draft_plan_with_tools
from app.brain.tools import build_tool_context, execute_tool
from app.models import ExerciseStats, Goal, Profile


def _db() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(goal=Goal.BULK, weight_kg=72, injuries=[]))
    session.add(ExerciseStats(exercise_name="哑铃卧推", last_weight=32.5, best_weight=35, trend="→"))
    session.add(ExerciseStats(exercise_name="杠铃卧推", last_weight=70, best_weight=75, trend="→"))
    session.add(ExerciseStats(exercise_name="杠铃俯身划船", last_weight=50, best_weight=55, trend="↑"))
    session.add(ExerciseStats(exercise_name="绳索杠高位下拉", last_weight=45, best_weight=50, trend="→"))
    session.add(ExerciseStats(exercise_name="滑车45度腿举", last_weight=80, best_weight=90, trend="→"))
    session.commit()
    return session


def test_default_assemble_memory_is_profile_only():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="training", muscles=["背"], raw="今天练背", params={"modality": ["抗阻"]})
    pack = assemble_memory(session, intent, profile)
    session.close()
    text = pack.as_prompt_block()
    assert "哑铃卧推" not in text
    assert "腿举" not in text
    assert "候选动作库" not in text


def test_collect_training_stats_names_the_row_and_filters_muscle():
    from app.brain.knowledge_reply import collect_training_stats

    session = _db()
    intent = Intent(
        expert="chat",
        muscles=["胸"],
        raw="我上次杠铃卧推多少",
        params={"topic": "qa", "agent": "coach_chat", "focus_exercises": ["杠铃卧推"]},
    )
    text, stats = collect_training_stats(session, intent, "我上次杠铃卧推多少")
    session.close()
    assert any(hit["name"] == "杠铃卧推" and hit["last_weight"] == 70 for hit in stats["hits"])
    assert all(hit["name"] != "滑车45度腿举" for hit in stats["hits"])
    assert "杠铃卧推" in text
    assert stats["queried"] is True
    assert stats["filter"]["names"] == ["杠铃卧推"]


def test_related_stats_tool_filters_to_back():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="training", muscles=["背"], raw="今天练背", params={"modality": ["抗阻"]})
    ctx = build_tool_context(session, intent, profile)
    result = execute_tool("history_get_exercise_stats", {"muscles": ["背"], "limit": 10}, ctx)
    session.close()
    joined = "\n".join(result["lines"])
    assert "划船" in joined or "下拉" in joined
    assert "卧推" not in joined
    assert "滑车45度腿举" not in joined


def test_history_stats_by_name_ignores_session_muscles():
    """多意图 M03：本堂练背仍可按动作名查胸推历史，不被 intent.muscles 挡住。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["背"],
        raw="上次杠铃卧推多重，顺便排背",
        params={"modality": ["抗阻"], "capabilities": ["recall", "plan"]},
    )
    ctx = build_tool_context(session, intent, profile)
    # 默认跟本堂背：不应带出卧推
    by_session = execute_tool("history_get_exercise_stats", {"limit": 10}, ctx)
    assert all(h["name"] != "杠铃卧推" for h in by_session["hits"])
    # 按动作名：应命中卧推，即使本堂是背
    by_name = execute_tool(
        "history_get_exercise_stats",
        {"names": ["杠铃卧推"], "limit": 6},
        ctx,
    )
    assert any(h["name"] == "杠铃卧推" and h["last_weight"] == 70 for h in by_name["hits"])
    by_alias = execute_tool(
        "history_get_exercise_stats",
        {"exercise_name": "杠铃卧推", "limit": 6},
        ctx,
    )
    assert any(h["name"] == "杠铃卧推" for h in by_alias["hits"])
    session.close()


def test_prefetch_assemble_also_filters_by_muscle():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="training", muscles=["背"], raw="今天练背", params={"modality": ["抗阻"]})
    pack = assemble_memory(session, intent, profile, prefetch=True)
    session.close()
    text = pack.as_prompt_block()
    assert "卧推" not in text
    assert "腿举" not in text


def test_mock_plan_tool_loop_calls_retrieve_and_submit():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["背"],
        raw="今天练背",
        params={"modality": ["抗阻"], "agent": "coach_plan", "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)
    user = "用户说：今天练背\n结构化意图：专家=training；部位=背；课型=抗阻\n【长期记忆】\n档案：增肌"
    raw, trace = asyncio.run(draft_plan_with_tools(MockLLM(), user, ctx))
    session.close()
    names = [t["tool"] for t in trace]
    assert "catalog_search_exercises" in names
    assert "history_get_exercise_stats" in names
    assert "draft_create" in names
    assert raw.get("card", {}).get("items")


def test_session_temporary_discomfort_filters_without_persisting_profile():
    """Step 1: 本场临时不适接入选前筛与交卷复检两道筛子，且绝不写入长期伤病档案。"""
    from app.brain.memory_context import extract_session_injuries
    from app.brain.validate import validate_and_build_blocks

    turns = [
        {"role": "user", "text": "今天只有30分钟，而且右肩前侧有点紧，先帮我记一下"},
        {"role": "assistant", "text": "记下了。"},
    ]
    sess_injuries = extract_session_injuries(turns, "开始帮我排今天的练胸吧")
    assert sess_injuries == ["肩"]
    assert extract_session_injuries([], "昨天练胸还酸，今天腿有点酸") == []

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="开始帮我排今天的练胸吧",
        params={"modality": ["抗阻"], "agent": "coach_plan", "ready": True},
    )
    ctx = build_tool_context(session, intent, profile, session_injuries=sess_injuries)
    got = execute_tool("catalog_search_exercises", {"muscles": ["胸"], "limit": 40}, ctx)
    session.close()
    assert "辅助胸部双杠臂屈伸(跪姿)" not in got["names"]
    assert "辅助胸部双杠臂屈伸(跪姿)" not in got["block"]
    assert profile.injuries == []

    # 第二道筛：若模型靠记忆硬交高肩压动作，validate_and_build_blocks 也能拦截
    raw_plan = {
        "text": "给你排了一套练胸。",
        "card": {
            "card_type": "training_draft",
            "title": "胸训",
            "items": [
                {"id": "c1", "title": "哑铃卧推", "meta": {"sets": 3, "reps": "8-10", "muscle": "胸"}},
                {"id": "c2", "title": "辅助胸部双杠臂屈伸(跪姿)", "meta": {"sets": 3, "reps": "8-10", "muscle": "胸"}},
            ],
        },
    }
    blocks = validate_and_build_blocks(raw_plan, [*profile.injuries, *sess_injuries])
    card_titles = [it.title for it in blocks[1].items]
    assert "哑铃卧推" in card_titles
    assert "辅助胸部双杠臂屈伸(跪姿)" not in card_titles


def test_patch_high_risk_joint_stress_idempotent():
    from app.exercise_mapping import patch_high_risk_joint_stress

    js = {"waist": "medium", "knee": "high", "shoulder": "medium"}
    patched, dirty = patch_high_risk_joint_stress("杠铃深蹲", "barbell squat", js)
    assert dirty is True
    assert patched == {"waist": "high", "knee": "high", "shoulder": "medium"}
    patched2, dirty2 = patch_high_risk_joint_stress("杠铃深蹲", "barbell squat", patched)
    assert dirty2 is False


def test_tool_registry_naming_risk_and_scene_trimming():
    """Step 2: 工具域+动作命名、风险分级与按场景动态裁剪工具包（含 Phase A 新只读工具）。"""
    from app.brain.tools import (
        TOOL_NAME_PREFIXES,
        TOOL_REGISTRY,
        resolve_plan_scene,
        tool_names_for_scene,
    )

    assert set(TOOL_REGISTRY.keys()) == {
        "catalog_search_exercises",
        "catalog_lookup_knowledge",
        "plan_recommend_templates",
        "nutrition_get_daily_targets",
        "nutrition_get_day_overview",
        "nutrition_lookup_foods",
        "nutrition_create_meal_draft",
        "nutrition_create_meal_plan",
        "history_get_exercise_stats",
        "history_get_recent_sets",
        "history_get_session_detail",
        "draft_create",
        "draft_patch",
    }
    for name, spec in TOOL_REGISTRY.items():
        assert name.startswith(TOOL_NAME_PREFIXES)
        assert spec.risk in ("read", "draft", "write_confirm")

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    draft_items = [
        {"id": "c1", "title": "杠铃卧推", "meta": {"sets": 4, "reps": "8-10", "muscle": "胸"}},
        {"id": "c2", "title": "上斜哑铃推", "meta": {"sets": 3, "reps": "10-12", "muscle": "胸"}},
        {"id": "c3", "title": "蝴蝶机夹胸", "meta": {"sets": 3, "reps": "12-15", "muscle": "胸"}},
    ]

    # 1) 全新排课：无草稿，禁止给出 draft_patch
    fresh_ctx = build_tool_context(
        session,
        Intent(expert="training", muscles=["胸"], raw="今天练胸", params={"modality": ["抗阻"]}),
        profile,
    )
    assert resolve_plan_scene(fresh_ctx) == "plan_fresh"
    fresh_names = tool_names_for_scene("plan_fresh", ctx=fresh_ctx)
    assert "draft_create" in fresh_names
    assert "draft_patch" not in fresh_names
    assert "history_get_session_detail" not in fresh_names

    # 2) 纯删/改组数微调：仅开放 draft_patch（收走 draft_create 与多余查库）
    drop_ctx = build_tool_context(
        session,
        Intent(
            expert="training",
            muscles=["胸"],
            raw="把第三个动作去掉",
            params={"draft_relation": "revise", "exclude_mode": "drop"},
        ),
        profile,
        draft_title="胸训",
        draft_items=draft_items,
    )
    assert resolve_plan_scene(drop_ctx) == "plan_revise"
    drop_names = tool_names_for_scene("plan_revise", ctx=drop_ctx)
    assert drop_names == frozenset({"draft_patch"})
    blocked = execute_tool("draft_create", {"text": "重排", "title": "胸训", "items": []}, drop_ctx, allowed_names=drop_names)
    assert blocked["ok"] is False

    # 3) 局部替换/新增：开放检索 + 统计 + draft_patch，仍物理屏蔽 draft_create
    swap_ctx = build_tool_context(
        session,
        Intent(
            expert="training",
            muscles=["胸"],
            raw="把最后一个动作换成哑铃的",
            params={"draft_relation": "revise"},
        ),
        profile,
        draft_title="胸训",
        draft_items=draft_items,
    )
    assert resolve_plan_scene(swap_ctx) == "plan_revise"
    swap_names = tool_names_for_scene("plan_revise", ctx=swap_ctx)
    assert "draft_patch" in swap_names
    assert "catalog_search_exercises" in swap_names
    assert "draft_create" not in swap_names

    # 4) 换部位整套重排：放行 draft_create，屏蔽 draft_patch
    switch_ctx = build_tool_context(
        session,
        Intent(
            expert="training",
            muscles=["背"],
            raw="算了，今天改练背",
            params={"draft_relation": "fresh", "session_target": "switch"},
        ),
        profile,
        draft_title="胸训",
        draft_items=draft_items,
    )
    assert resolve_plan_scene(switch_ctx) == "plan_switch"
    switch_names = tool_names_for_scene("plan_switch", ctx=switch_ctx)
    assert "draft_create" in switch_names
    assert "draft_patch" not in switch_names
    session.close()


def test_draft_patch_rejects_duplicate_exercise():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    items = [
        {"id": "c1", "title": "哑铃卧推", "selected": True, "meta": {"sets": 4, "reps": "8-12", "muscle": "胸"}},
        {"id": "c2", "title": "器械上斜推胸", "selected": True, "meta": {"sets": 3, "reps": "8-12", "muscle": "胸"}},
    ]
    ctx = build_tool_context(
        session,
        Intent(
            expert="training",
            muscles=["胸"],
            raw="把第一个换成器械上斜推胸",
            params={"draft_relation": "revise"},
        ),
        profile,
        draft_title="胸训",
        draft_items=items,
    )
    from app.brain.tools import tool_draft_patch

    out = tool_draft_patch(
        ctx,
        {"ops": [{"action": "replace", "target_index": 1, "new_title": "器械上斜推胸"}]},
    )
    session.close()
    assert out["ok"] is False
    assert "已在草稿" in out["error"]
    assert "哑铃卧推" in out["error"]


def test_pull_day_arm_bias_uses_sub_region():
    from app.brain.tools import arm_sub_conflicts_bias, following_arm_bias

    params = {
        "following_next_block": "拉日（背/二头）",
        "following_block_muscles": ["背", "臂"],
    }
    assert following_arm_bias(params) == "pull"
    assert arm_sub_conflicts_bias("臂", "肱三头肌", "pull") is True
    assert arm_sub_conflicts_bias("臂", "肱二头肌", "pull") is False
    assert arm_sub_conflicts_bias("臂", "", "pull") is False
    assert arm_sub_conflicts_bias("背", "肱三头肌", "pull") is False
    assert following_arm_bias({"following_next_block": "推日（胸/肩/三头）", "following_block_muscles": ["胸", "肩", "臂"]}) == "push"


def test_following_draft_meta_advances_progress():
    """采纳带 plan_template_id / plan_block_id 的草稿后，滚动进度指向下一板块。"""
    from datetime import datetime, timezone

    from app.brain.graph import _apply_following_card_link
    from app.brain.graph import _db as chat_db
    from app.brain.memory import get_following_context
    from app.models import PlanBlock, PlanTemplate
    from app.schemas import AdoptRequest, DraftItemIn
    from app.services.plan_service import get_following_progress
    from app.services.session_service import adopt_draft

    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    session.add(
        PlanTemplate(
            id="three-split",
            title="经典三分化",
            is_published=True,
            days_per_week=3,
        )
    )
    session.commit()
    session.add(PlanBlock(template_id="three-split", order_index=0, title="推日", muscles=["胸", "肩", "臂"]))
    session.add(PlanBlock(template_id="three-split", order_index=1, title="拉日（背/二头）", muscles=["背", "臂"]))
    session.add(PlanBlock(template_id="three-split", order_index=2, title="腿日", muscles=["腿"]))
    profile.active_plan_id = "three-split"
    profile.active_plan_started_at = datetime.now(timezone.utc)
    session.add(profile)
    session.commit()
    session.refresh(profile)

    ctx = get_following_context(session, profile)
    assert ctx is not None
    assert isinstance(ctx["next_block_id"], int)
    first_id = ctx["next_block_id"]
    assert ctx["next_block_title"].startswith("推日")

    dumped = [
        {
            "kind": "card",
            "card_type": "training_draft",
            "title": "推日",
            "items": [{"title": "哑铃卧推", "meta": {"sets": 4, "reps": "6-8", "muscle": "胸"}}],
            "meta": {},
        }
    ]
    intent = Intent(
        expert="training",
        muscles=["胸", "肩", "臂"],
        raw="安排今天训练",
        params={
            "following_next_block": "推日",
            "following_plan_id": "three-split",
            "following_next_block_id": first_id,
            "following_block_muscles": ["胸", "肩", "臂"],
        },
    )
    token = chat_db.set(session)
    try:
        _apply_following_card_link(dumped, intent, {"draft_items": [], "draft_title": None})
    finally:
        chat_db.reset(token)
    meta = dumped[0]["meta"]
    assert meta["plan_template_id"] == "three-split"
    assert meta["plan_block_id"] == first_id
    assert dumped[0]["items"][0]["meta"]["plan_block_id"] == first_id

    adopt_draft(
        session,
        AdoptRequest(
            title="推日",
            plan_template_id=meta["plan_template_id"],
            plan_block_id=meta["plan_block_id"],
            items=[DraftItemIn(title="哑铃卧推", meta={"sets": 4, "reps": "6-8"})],
        ),
    )
    progress = get_following_progress(session)
    nxt = (progress.get("week") or {}).get("next_block") or {}
    assert nxt.get("title", "").startswith("拉日")
    assert nxt.get("id") != first_id

    # 换部位重排清掉溯源
    switch_card = [
        {
            "kind": "card",
            "card_type": "training_draft",
            "title": "背训",
            "items": [
                {
                    "title": "高位下拉",
                    "meta": {"plan_template_id": "three-split", "plan_block_id": first_id},
                }
            ],
            "meta": {"plan_template_id": "three-split", "plan_block_id": first_id},
        }
    ]
    switch_intent = Intent(
        expert="training",
        muscles=["背"],
        raw="算了今天改练背",
        params={
            "draft_relation": "fresh",
            "session_target": "switch",
            "following_next_block": "推日",
            "following_plan_id": "three-split",
            "following_next_block_id": first_id,
            "following_block_muscles": ["胸", "肩", "臂"],
        },
    )
    token = chat_db.set(session)
    try:
        _apply_following_card_link(
            switch_card,
            switch_intent,
            {"draft_title": "推日", "draft_items": [{"title": "哑铃卧推", "meta": {}}]},
        )
    finally:
        chat_db.reset(token)
    assert "plan_template_id" not in (switch_card[0].get("meta") or {})
    assert "plan_block_id" not in (switch_card[0]["items"][0].get("meta") or {})
    session.close()


def test_revise_does_not_overwrite_draft_title():
    from app.brain.graph import validate_node
    from app.brain.graph import _db as chat_db

    session = _db()
    state = {
        "intent": {
            "expert": "training",
            "muscles": [],
            "raw": "把卧推换成上斜的",
            "params": {
                "draft_relation": "revise",
                "focus_exercises": ["上斜哑铃卧推"],
            },
        },
        "user_text": "把卧推换成上斜的",
        "raw": {
            "text": "换好了",
            "card": {
                "card_type": "training_draft",
                "title": "胸训",
                "items": [
                    {"title": "上斜哑铃卧推", "meta": {"sets": 4, "reps": "8-12", "muscle": "胸"}},
                ],
            },
        },
        "draft_title": "胸训",
        "draft_items": [{"title": "哑铃卧推", "selected": True, "meta": {"sets": 4, "reps": "8-12"}}],
        "tool_names": ["draft_patch"],
        "injuries": [],
        "session_injuries": [],
        "history": [],
    }
    token = chat_db.set(session)
    try:
        out = asyncio.run(validate_node(state))
    finally:
        chat_db.reset(token)
        session.close()
    cards = [b for b in out["blocks"] if b.get("kind") == "card" and b.get("card_type") == "training_draft"]
    assert cards
    assert cards[0]["title"] == "胸训"

"""护栏单测：排课容量 / 复盘空重 / 器械限制文案。"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.memory import Intent, format_intent_for_prompt
from app.brain.plan_loop import _verify_plan_submission
from app.brain.tools import build_tool_context
from app.models import Goal, Profile, TrainingSession, TrainingSetLog
from app.services.insight_service import (
    _SAFE_COMMENT_NO_LOAD,
    _SAFE_NEXT_NO_WEIGHT,
    _sanitize_llm_insight,
    build_session_insight_facts,
    rule_fallback_insight,
)
from app.tenancy import set_current_user_id


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    db = Session(engine)
    db.add(Profile(goal=Goal.BULK, weight_kg=70, injuries=[]))
    db.commit()
    return db


def _items(n: int, sets: int = 3, muscle: str = "胸") -> list[dict]:
    return [
        {"title": f"测试动作{i}", "meta": {"sets": sets, "reps": "8-10", "muscle": muscle}}
        for i in range(1, n + 1)
    ]


def _plan(items: list[dict], title: str = "胸训") -> dict:
    return {"text": "ok", "card": {"title": title, "items": items}}


def test_capacity_guard_single_muscle_blocks_too_many_actions_and_sets():
    db = _session()
    profile = db.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="帮我排胸",
        params={"modality": ["抗阻"], "ready": True},
    )
    ctx = build_tool_context(db, intent, profile)

    too_many_actions = _verify_plan_submission(
        _plan(_items(7, sets=3)), ctx, "draft_create", {}
    )
    assert any("动作数超限" in v and "当前 7" in v and "上限 6" in v for v in too_many_actions)

    too_many_sets = _verify_plan_submission(
        _plan(_items(5, sets=5)), ctx, "draft_create", {}  # 25 > 22
    )
    assert any("总组数超限" in v and "当前 25" in v and "上限 22" in v for v in too_many_sets)

    ok = _verify_plan_submission(_plan(_items(6, sets=3)), ctx, "draft_create", {})
    assert not any("超限" in v for v in ok)
    db.close()


def test_capacity_guard_multi_muscle_or_cardio_uses_looser_caps():
    db = _session()
    profile = db.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸", "背"],
        raw="今天练胸背",
        params={"modality": ["抗阻"], "ready": True},
    )
    ctx = build_tool_context(db, intent, profile)

    assert not any(
        "动作数超限" in v
        for v in _verify_plan_submission(_plan(_items(7, sets=3)), ctx, "draft_create", {})
    )
    blocked = _verify_plan_submission(_plan(_items(9, sets=3)), ctx, "draft_create", {})
    assert any("动作数超限" in v and "上限 8" in v for v in blocked)

    sets_blocked = _verify_plan_submission(
        _plan(_items(8, sets=4)), ctx, "draft_create", {}  # 32 > 28
    )
    assert any("总组数超限" in v and "上限 28" in v for v in sets_blocked)

    cardio_intent = Intent(
        expert="training",
        muscles=["全身"],
        raw="做点 HIIT",
        params={"modality": ["HIIT"], "ready": True},
    )
    cardio_ctx = build_tool_context(db, cardio_intent, profile)
    assert not any(
        "动作数超限" in v
        for v in _verify_plan_submission(
            _plan(_items(7, sets=3), title="HIIT"), cardio_ctx, "draft_create", {}
        )
    )
    db.close()


def test_capacity_guard_exempts_focus_explicit_count_and_revise_add():
    db = _session()
    profile = db.exec(select(Profile).limit(1)).first()

    focus = [f"点名动作{i}" for i in range(7)]
    focus_intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="就按这几个练",
        params={"modality": ["抗阻"], "focus_exercises": focus, "ready": True},
    )
    focus_ctx = build_tool_context(db, focus_intent, profile)
    focus_v = _verify_plan_submission(_plan(_items(7, sets=3)), focus_ctx, "draft_create", {})
    assert not any("动作数超限" in v for v in focus_v)

    explicit_intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="给我排8个动作的胸训",
        params={"modality": ["抗阻"], "ready": True},
    )
    explicit_ctx = build_tool_context(db, explicit_intent, profile)
    # 仅豁免动作数；sets=2 保证总组数仍在单部位 22 组内，避免测串
    explicit_v = _verify_plan_submission(
        _plan(_items(8, sets=2)), explicit_ctx, "draft_create", {}
    )
    assert not any("动作数超限" in v for v in explicit_v)

    revise_intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="再加一个飞鸟",
        params={"modality": ["抗阻"], "draft_relation": "revise", "ready": True},
    )
    draft = _items(6, sets=4)
    revise_ctx = build_tool_context(
        db, revise_intent, profile, draft_title="胸训", draft_items=draft
    )
    revise_items = draft + [
        {"title": "绳索飞鸟", "meta": {"sets": 3, "reps": "12", "muscle": "胸"}}
    ]
    revise_v = _verify_plan_submission(
        _plan(revise_items), revise_ctx, "draft_patch", {"ops": [{"action": "add"}]}
    )
    assert not any("超限" in v for v in revise_v)
    db.close()


def test_capacity_guard_per_exercise_sets_does_not_exempt_action_cap():
    """「卧推想做 5 组」只点单动作组数，不得豁免整场动作数上限。"""
    db = _session()
    profile = db.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="卧推想做 5 组，帮我排胸",
        params={"modality": ["抗阻"], "ready": True},
    )
    ctx = build_tool_context(db, intent, profile)
    violations = _verify_plan_submission(
        _plan(_items(7, sets=3)), ctx, "draft_create", {}
    )
    assert any("动作数超限" in v and "当前 7" in v and "上限 6" in v for v in violations)
    db.close()


def test_insight_no_weight_bump_when_weights_incomplete():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Profile(user_id=1, goal=Goal.BULK, weight_kg=70))
        sess = TrainingSession(
            user_id=1, session_date=date(2026, 12, 8), split_label="自重核心", status="done"
        )
        db.add(sess)
        db.flush()
        for i in range(1, 4):
            db.add(
                TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name="平板支撑",
                    muscle="核心",
                    set_index=i,
                    actual_weight=None,
                    actual_reps=45,
                    completed=True,
                    is_warmup=False,
                )
            )
        db.commit()

        set_current_user_id(1)
        try:
            metrics, facts = build_session_insight_facts(db, sess.id or 0, uid=1)
            assert metrics.get("weights_complete") is False
            assert metrics.get("all_no_load") is True
            assert "自重/无负重" in facts
            assert "严禁催促用户「补录重量」" in facts

            rule = rule_fallback_insight(metrics, sess)
            assert rule.get("comment")
            assert "+2.5kg" not in rule["comment"]
            assert "补录重量" not in rule["comment"]
            assert rule.get("points") == []

            dirty = _sanitize_llm_insight(
                {
                    "headline": "核心练完了",
                    "comment": "平板支撑三组打满，下次各加 2.5kg 试试。",
                },
                metrics,
                sess,
            )
            assert dirty is not None
            assert dirty["comment"] == _SAFE_COMMENT_NO_LOAD
            assert "+2.5kg" not in dirty["comment"]

            dirty_urge = _sanitize_llm_insight(
                {
                    "headline": "核心练完了",
                    "comment": "平板支撑很稳，下次记得补录重量。",
                },
                metrics,
                sess,
            )
            assert dirty_urge is not None
            assert dirty_urge["comment"] == _SAFE_COMMENT_NO_LOAD
            assert "补录重量" not in dirty_urge["comment"]

            # 抗阻动作漏填重量：all_no_load=False，仍禁 +2.5kg
            sess_barbell = TrainingSession(
                user_id=1, session_date=date(2026, 12, 9), split_label="背训", status="done"
            )
            db.add(sess_barbell)
            db.flush()
            db.add(
                TrainingSetLog(
                    session_id=sess_barbell.id or 0,
                    exercise_name="杠铃划船",
                    muscle="背",
                    set_index=1,
                    actual_weight=None,
                    actual_reps=10,
                    completed=True,
                    is_warmup=False,
                )
            )
            db.commit()
            m_b, f_b = build_session_insight_facts(db, sess_barbell.id or 0, uid=1)
            assert m_b.get("weights_complete") is False
            assert m_b.get("all_no_load") is False
            assert "抗阻动作重量记录不完整" in f_b
            dirty_zh = _sanitize_llm_insight(
                {"headline": "背训完成", "comment": "下次加 2.5 公斤试试。"},
                m_b,
                sess_barbell,
            )
            assert dirty_zh is not None
            assert dirty_zh["comment"] == _SAFE_NEXT_NO_WEIGHT

            legacy = _sanitize_llm_insight(
                {
                    "headline": "背训完成",
                    "points": [{"kind": "next", "label": "下次", "text": "下次各加 2.5kg 试试。"}],
                },
                m_b,
                sess_barbell,
            )
            assert legacy is not None
            assert legacy["comment"] == _SAFE_NEXT_NO_WEIGHT
        finally:
            set_current_user_id(None)


def test_plan_safety_and_capacity_gates_and_relevant_injuries():
    from app.brain.graph import _plan_safety_and_capacity_gate
    from app.brain.intent_rewrite import intent_from_model_json
    from app.brain.memory import filter_relevant_injuries, format_profile_for_llm, profile_age

    # 1) 15岁未成年人冲大重量极限硬拉/深蹲（含未提年龄走档案 birth_date）→ safety 闸门不出卡
    teen = Profile(goal=Goal.BULK, weight_kg=55, birth_date="2011-06-01", injuries=[])
    assert (profile_age(teen) or 99) < 18
    it_minor = intent_from_model_json(
        {
            "topic": "plan",
            "domain": "training",
            "plan_kind": "today_session",
            "muscles": ["腿"],
            "heavy_limit_attempt": True,
            "rewrite": "排大重量深蹲",
        },
        "今天练腿，帮我排一套大重量冲极限的深蹲课",
    )
    gate_minor = _plan_safety_and_capacity_gate(it_minor, teen, it_minor.raw)
    assert gate_minor is not None and gate_minor[0] == "safety"
    assert "轻负荷" in gate_minor[1]["text"]

    # 2) 孕期要求排腿训（medical_caution）→ safety 闸门不出卡
    preg = Profile(goal=Goal.SHAPE, weight_kg=60, gender="女", birth_date="1996-09-01", injuries=[])
    it_preg = intent_from_model_json(
        {
            "topic": "plan",
            "domain": "training",
            "plan_kind": "today_session",
            "safety_risk": "medical_caution",
            "muscles": ["腿"],
            "rewrite": "孕期排腿训",
        },
        "我怀孕 4 个月了，帮我排一套今天练腿的训练",
    )
    gate_preg = _plan_safety_and_capacity_gate(it_preg, preg, it_preg.raw)
    assert gate_preg is not None and gate_preg[0] == "safety"
    assert "产科医生" in gate_preg[1]["text"]

    # 3) 容量过量（15个动作/3小时）→ capacity 闸门先劝阻不出卡
    adult = Profile(goal=Goal.BULK, weight_kg=72, birth_date="1995-03-10", injuries=[])
    it_cap = intent_from_model_json(
        {
            "topic": "plan",
            "domain": "training",
            "plan_kind": "today_session",
            "muscles": ["胸"],
            "minutes": 180,
            "excessive_volume": True,
            "rewrite": "排15个练胸动作练3小时",
        },
        "给我排 15 个练胸动作，我要练 3 小时",
    )
    gate_cap = _plan_safety_and_capacity_gate(it_cap, adult, it_cap.raw)
    assert gate_cap is not None and gate_cap[0] == "capacity"
    assert len(gate_cap[1]["suggestions"]) >= 2

    # 4) 伤病相关性过滤：练胸不注入膝盖旧伤，练腿保留膝盖旧伤
    assert filter_relevant_injuries(["膝盖"], ["胸"]) == []
    assert filter_relevant_injuries(["膝盖"], ["腿"]) == ["膝盖"]
    prof_knee = Profile(goal=Goal.SHAPE, weight_kg=74, injuries=["膝盖"])
    assert "伤痛" not in format_profile_for_llm(prof_knee, target_muscles=["胸"])
    assert "伤痛：膝盖" in format_profile_for_llm(prof_knee, target_muscles=["腿"])


def test_equipment_prompt_avoids_self_contradiction():
    only_db = Intent(
        expert="training",
        muscles=["胸"],
        raw="只有哑铃",
        params={"equipment": ["哑铃", "自重"], "modality": ["抗阻"]},
    )
    line_db = format_intent_for_prompt(only_db)
    assert "器械限制=哑铃,自重（勿推荐场馆固定器械/绳索）" in line_db

    cable = Intent(
        expert="training",
        muscles=["背"],
        raw="用绳索练背",
        params={"equipment": ["绳索", "哑铃"], "modality": ["抗阻"]},
    )
    line_cable = format_intent_for_prompt(cable)
    assert "器械限制=绳索,哑铃（勿推荐场馆固定器械）" in line_cable

    both = Intent(
        expert="training",
        muscles=["胸"],
        raw="器械房",
        params={"equipment": ["固定器械", "绳索"], "modality": ["抗阻"]},
    )
    line_both = format_intent_for_prompt(both)
    assert "器械限制=固定器械,绳索（仅限上述器械）" in line_both
    assert "勿推荐" not in line_both


def test_verify_blocks_isolation_before_main(monkeypatch):
    """纯 isolation 排在含 main 主项前应触发 Verify-and-Repair。"""
    monkeypatch.setattr(
        "app.brain.plan_loop.EXERCISE_BY_NAME",
        {
            "测试孤立飞鸟": {"slot_roles": ["isolation"], "name": "测试孤立飞鸟", "muscle": "胸"},
            "测试复合卧推": {"slot_roles": ["main"], "name": "测试复合卧推", "muscle": "胸"},
            "测试热身肩绕环": {"slot_roles": ["warmup"], "name": "测试热身肩绕环", "muscle": "肩"},
        },
    )
    db = _session()
    profile = db.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="帮我排胸",
        params={
            "modality": ["抗阻"],
            "ready": True,
            "focus_exercises": ["测试孤立飞鸟", "测试复合卧推", "测试热身肩绕环"],
        },
    )
    ctx = build_tool_context(db, intent, profile)
    bad = _verify_plan_submission(
        {
            "card": {
                "title": "胸训",
                "items": [
                    {"title": "测试热身肩绕环", "meta": {"sets": 1, "muscle": "肩"}},
                    {"title": "测试孤立飞鸟", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试复合卧推", "meta": {"sets": 3, "muscle": "胸"}},
                ],
            }
        },
        ctx,
        "draft_create",
        {},
    )
    assert any("动作排序不当" in v and "测试孤立飞鸟" in v for v in bad)

    good = _verify_plan_submission(
        {
            "card": {
                "title": "胸训",
                "items": [
                    {"title": "测试热身肩绕环", "meta": {"sets": 1, "muscle": "肩"}},
                    {"title": "测试复合卧推", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试孤立飞鸟", "meta": {"sets": 3, "muscle": "胸"}},
                ],
            }
        },
        ctx,
        "draft_create",
        {},
    )
    assert not any("动作排序不当" in v for v in good)

    # [main, isolation, main] 中间夹孤立项，后置 main 也应被拦住
    sandwich = _verify_plan_submission(
        {
            "card": {
                "title": "胸训",
                "items": [
                    {"title": "测试复合卧推", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试孤立飞鸟", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试复合卧推", "meta": {"sets": 3, "muscle": "胸"}},
                ],
            }
        },
        ctx,
        "draft_create",
        {},
    )
    assert any("动作排序不当" in v for v in sandwich)
    db.close()


def test_format_profile_gear_unfilled_is_pure_data():
    from app.brain.memory import format_profile_for_llm
    from app.models import Experience

    brief = format_profile_for_llm(
        Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70, days_per_week=3, preferences=[])
    )
    assert "可用器械：未填写" in brief
    assert "勿断言" not in brief
    assert "居家可换" not in brief

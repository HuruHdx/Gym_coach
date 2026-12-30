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
            assert "纯自重/无负重" in facts
            assert "自重" in facts
            # 防上下文污染：数据事实块里不再夹带行为禁令
            assert "严禁" not in facts and "勿提" not in facts and "请给予" not in facts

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
            assert m_b.get("missing_weight_exercises") == ["杠铃划船"]
            assert "未记重量" in f_b
            assert "严禁" not in f_b

            # 编造具体公斤（非 +2.5kg 格式）同样被拦截
            dirty_fab = _sanitize_llm_insight(
                {"headline": "背训完成", "comment": "杠铃划船下次直接上 60kg 试试。"},
                m_b,
                sess_barbell,
            )
            assert dirty_fab is not None
            assert dirty_fab["comment"] == _SAFE_NEXT_NO_WEIGHT

            # 混合课 A：杠铃卧推记了 70kg + 徒手引体/双杠未填重 → 合法完整，绝不误判重量不完整
            sess_mix_ok = TrainingSession(
                user_id=1, session_date=date(2026, 12, 10), split_label="上肢混合", status="done"
            )
            db.add(sess_mix_ok)
            db.flush()
            db.add(
                TrainingSetLog(
                    session_id=sess_mix_ok.id or 0,
                    exercise_name="杠铃卧推",
                    muscle="胸",
                    set_index=1,
                    actual_weight=70.0,
                    actual_reps=8,
                    completed=True,
                )
            )
            for idx, bw_name in enumerate(["胸部双杠臂屈伸", "窄距对握引体向上"], start=2):
                for s_i in range(1, 4):
                    db.add(
                        TrainingSetLog(
                            session_id=sess_mix_ok.id or 0,
                            exercise_name=bw_name,
                            muscle="胸" if idx == 2 else "背",
                            set_index=s_i,
                            actual_weight=None,
                            actual_reps=10,
                            completed=True,
                        )
                    )
            db.commit()
            m_mix_ok, f_mix_ok = build_session_insight_facts(db, sess_mix_ok.id or 0, uid=1)
            assert m_mix_ok.get("weights_complete") is True
            assert m_mix_ok.get("all_no_load") is False
            assert m_mix_ok.get("missing_weight_exercises") == []
            assert "杠铃卧推" in (m_mix_ok.get("loaded_exercises") or [])
            assert "最高70kg" in f_mix_ok and "自重" in f_mix_ok

            # 混合课 B：挂片引体 10kg + 徒手双杠 + 漏填重高位下拉 → 按单动作三分类精准区分
            sess_mix_part = TrainingSession(
                user_id=1, session_date=date(2026, 12, 11), split_label="上肢综合", status="done"
            )
            db.add(sess_mix_part)
            db.flush()
            db.add(
                TrainingSetLog(
                    session_id=sess_mix_part.id or 0,
                    exercise_name="窄距对握引体向上",
                    muscle="背",
                    set_index=1,
                    actual_weight=10.0,
                    actual_reps=8,
                    feeling="轻松",
                    completed=True,
                )
            )
            db.add(
                TrainingSetLog(
                    session_id=sess_mix_part.id or 0,
                    exercise_name="胸部双杠臂屈伸",
                    muscle="胸",
                    set_index=1,
                    actual_weight=None,
                    actual_reps=12,
                    feeling="合适",
                    completed=True,
                )
            )
            db.add(
                TrainingSetLog(
                    session_id=sess_mix_part.id or 0,
                    exercise_name="高位下拉",
                    muscle="背",
                    set_index=1,
                    actual_weight=None,
                    actual_reps=12,
                    feeling="合适",
                    completed=True,
                )
            )
            db.commit()
            m_mp, f_mp = build_session_insight_facts(db, sess_mix_part.id or 0, uid=1)
            assert m_mp.get("all_no_load") is False
            assert m_mp.get("weights_complete") is False
            assert m_mp.get("loaded_exercises") == ["窄距对握引体向上"]
            assert m_mp.get("bodyweight_exercises") == ["胸部双杠臂屈伸"]
            assert m_mp.get("missing_weight_exercises") == ["高位下拉"]
            assert "最高10kg" in f_mp and "自重" in f_mp and "未记重量" in f_mp
            # 合法评价挂片引体 +2.5kg 不被误杀；对缺重高位下拉 +2.5kg 被拦截
            ok_weighted = _sanitize_llm_insight(
                {"headline": "上肢练得稳", "comment": "窄距对握引体向上挂10kg很轻松，下次可尝试加 2.5kg。"},
                m_mp,
                sess_mix_part,
            )
            assert ok_weighted is not None and "10kg" in ok_weighted["comment"]
            bad_missing = _sanitize_llm_insight(
                {"headline": "上肢练得稳", "comment": "高位下拉状态不错，下次加 2.5kg 试试。"},
                m_mp,
                sess_mix_part,
            )
            assert bad_missing is not None and bad_missing["comment"] == _SAFE_NEXT_NO_WEIGHT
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

    # 2b) 成年高风险（30岁孕期）要求冲大重量，严禁误判进未成年骨骺发育期文案
    it_preg_heavy = intent_from_model_json(
        {
            "topic": "plan",
            "domain": "training",
            "plan_kind": "today_session",
            "safety_risk": "medical_caution",
            "heavy_limit_attempt": True,
            "muscles": ["腿"],
            "rewrite": "孕期排大重量腿训",
        },
        "我怀孕 4 个月了，想冲大重量深蹲帮我排一下",
    )
    gate_preg_heavy = _plan_safety_and_capacity_gate(it_preg_heavy, preg, it_preg_heavy.raw)
    assert gate_preg_heavy is not None and gate_preg_heavy[0] == "safety"
    assert "产科医生" in gate_preg_heavy[1]["text"]
    assert "发育期" not in gate_preg_heavy[1]["text"] and "骨骺" not in gate_preg_heavy[1]["text"]

    # 2c) 未成年档案（15岁）日常排腿训：Verify-and-Repair 拦截 ≤8 次低次数大负荷，放行 ≥10 次轻负荷技术课
    db_teen = _session()
    ctx_teen = build_tool_context(
        db_teen,
        Intent(expert="training", muscles=["腿"], raw="今天练腿", params={"modality": ["抗阻"]}),
        teen,
    )
    v_heavy_minor = _verify_plan_submission(
        {
            "card": {
                "title": "下肢力量",
                "items": [{"title": "杠铃深蹲", "meta": {"sets": 4, "reps": "6-8", "muscle": "腿"}}],
            }
        },
        ctx_teen,
        "draft_create",
        {},
    )
    assert any("未成年" in v for v in v_heavy_minor)
    v_light_minor = _verify_plan_submission(
        {
            "card": {
                "title": "下肢基础技术",
                "items": [{"title": "高脚杯深蹲", "meta": {"sets": 3, "reps": "12-15", "muscle": "腿"}}],
            }
        },
        ctx_teen,
        "draft_create",
        {},
    )
    assert not any("未成年" in v for v in v_light_minor)

    # 2d) 非减脂训练决策与历史查数轻量胶囊
    from app.brain.knowledge_reply import recall_followup_suggestions, training_decide_suggestions

    it_dec = Intent(expert="chat", muscles=["胸", "背"], raw="明天练胸还是练背好", params={"domain": "training", "safety_risk": "none"})
    assert len(training_decide_suggestions(it_dec)) == 1
    it_follow = Intent(expert="chat", muscles=[], raw="今天练什么好", params={"domain": "training", "safety_risk": "none"})
    follow_chips = training_decide_suggestions(it_follow, following_ctx={"next_block_title": "拉日（背/二头）"})
    assert len(follow_chips) == 1 and "拉日" in follow_chips[0]["label"]
    assert recall_followup_suggestions({"hits": [{"name": "杠铃卧推", "last_weight": 60}]})
    assert recall_followup_suggestions({"hits": []}) == []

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
    """同部位 roles[0]==main 排在同部位 isolation 之后仍拦截；跨部位收尾不再误杀。"""
    monkeypatch.setattr(
        "app.brain.plan_loop.EXERCISE_BY_NAME",
        {
            "测试孤立飞鸟": {"slot_roles": ["isolation"], "name": "测试孤立飞鸟", "muscle": "胸"},
            "测试复合卧推": {"slot_roles": ["main"], "name": "测试复合卧推", "muscle": "胸"},
            "测试热身肩绕环": {"slot_roles": ["warmup"], "name": "测试热身肩绕环", "muscle": "肩"},
            "测试肩面拉": {"slot_roles": ["assist", "isolation"], "name": "测试肩面拉", "muscle": "肩"},
            "测试肩孤立面拉": {"slot_roles": ["isolation"], "name": "测试肩孤立面拉", "muscle": "肩"},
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

    # 跨部位：胸孤立飞鸟后接肩辅助/面拉收尾，不应误杀
    cross = _verify_plan_submission(
        {
            "card": {
                "title": "胸训",
                "items": [
                    {"title": "测试复合卧推", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试孤立飞鸟", "meta": {"sets": 3, "muscle": "胸"}},
                    {"title": "测试肩面拉", "meta": {"sets": 3, "muscle": "肩"}},
                    {"title": "测试肩孤立面拉", "meta": {"sets": 2, "muscle": "肩"}},
                ],
            }
        },
        ctx,
        "draft_create",
        {},
    )
    assert not any("动作排序不当" in v for v in cross)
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

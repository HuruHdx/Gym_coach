"""减脂 / 瘦肚子 / 饮食热量咨询：画像注入、饮食兜底、行动胶囊与回放透传。"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from app.brain.eval_runner import _eval_profile
from app.brain.intent_rewrite import intent_from_model_json
from app.brain.knowledge_reply import (
    fat_loss_decide_suggestions,
    is_fat_loss_decide_question,
)
from app.brain.memory import format_profile_for_llm
from app.brain.replay_fixture import profile_to_replay
from app.models import Experience, Goal, Profile
from app.schemas import EvalProfileIn
from app.services.nutrition_calc import compute_profile_nutrition, nutrition_missing_fields


def _full_profile(**overrides):
    base = dict(
        goal=Goal.BULK,
        experience=Experience.INTERMEDIATE,
        weight_kg=75.0,
        height_cm=178.0,
        days_per_week=4,
        gender="男",
        birth_date="1996-06-15",
        activity_level="moderate",
        calorie_target=None,
        protein_target_g=None,
        injuries=[],
        preferences=[],
        avoid_exercises=[],
    )
    base.update(overrides)
    return Profile(**base)


def test_nutrition_missing_fields_labels():
    p = SimpleNamespace(gender=None, birth_date=None, height_cm=None, weight_kg=70)
    assert nutrition_missing_fields(p) == ["性别", "出生日期", "身高"]


def test_format_profile_injects_tdee_and_respects_stored_targets():
    p = _full_profile(calorie_target=2200.0, protein_target_g=140.0)
    nut = compute_profile_nutrition(p, today=date(2026, 12, 3))
    assert nut is not None
    brief = format_profile_for_llm(p)
    # Phase A：干净语义，禁止裸 TDEE / 待补全 / 目标参考黑话
    assert f"每日大概总消耗约{int(nut['tdee'])}大卡" in brief
    assert "按当前增肌目标建议热量约2200大卡" in brief
    # 数据块保持纯事实，不夹带行为指令
    assert "请以" not in brief and "严禁" not in brief
    assert "目标蛋白约140克" in brief
    assert "TDEE" not in brief
    assert "待补全" not in brief
    assert "目标参考" not in brief


def test_nutrition_targets_override_bulk_calories_when_consulting_cut():
    """增肌画像本轮问减脂时，不得把档案增肌盈余热量当减脂目标返回。"""
    from app.brain.memory import Intent
    from app.brain.tools import ToolContext, tool_nutrition_get_daily_targets

    p = _full_profile(calorie_target=3200.0, protein_target_g=140.0)
    nut = compute_profile_nutrition(p, today=date(2026, 12, 3))
    assert nut is not None
    burn = int(nut["tdee"])
    bmr = int(nut["bmr"])
    intent = Intent(
        expert="chat",
        raw="减脂每天吃多少",
        params={"goal": "减脂", "goal_source": "utterance"},
    )
    ctx = ToolContext(session=None, profile=p, intent=intent)  # type: ignore[arg-type]

    out = tool_nutrition_get_daily_targets(ctx, {"goal": "减脂"})
    assert out["ready"] is True
    assert out["effective_goal"] == "减脂"
    assert out["target_kcal"] == max(bmr, burn - 400)
    assert out["target_kcal"] != 3200
    assert out["suggested_kcal_range"] == {
        "low": max(bmr, burn - 500),
        "high": max(max(bmr, burn - 500), burn - 300),
    }
    assert "增肌" in (out.get("hint") or "")

    # 档案本身就是减脂，或本轮未改目标：仍可用档案存档热量
    cut_p = _full_profile(goal=Goal.CUT, calorie_target=1900.0, protein_target_g=130.0)
    cut_ctx = ToolContext(
        session=None,
        profile=cut_p,
        intent=Intent(expert="chat", raw="今天吃多少", params={"goal": "减脂"}),
    )  # type: ignore[arg-type]
    cut_out = tool_nutrition_get_daily_targets(cut_ctx, {})
    assert cut_out["target_kcal"] == 1900

    bulk_ctx = ToolContext(
        session=None,
        profile=p,
        intent=Intent(expert="chat", raw="增肌吃多少", params={"goal": "增肌"}),
    )  # type: ignore[arg-type]
    bulk_out = tool_nutrition_get_daily_targets(bulk_ctx, {})
    assert bulk_out["target_kcal"] == 3200


def test_format_profile_marks_missing_nutrition_fields():
    p = Profile(goal=Goal.CUT, experience=Experience.NOVICE, weight_kg=70, days_per_week=4)
    brief = format_profile_for_llm(p)
    assert "暂未填写" in brief
    assert "性别" in brief and "出生日期" in brief and "身高" in brief
    assert "待补全" not in brief


def test_nutrition_soft_reply_with_and_without_profile():
    from app.brain.graph import _nutrition_soft_reply

    # _full_profile 默认增肌：兜底话术必须跟目标走，绝不再写死「减脂」
    with_data = _nutrition_soft_reply(_full_profile())
    assert "大卡" in with_data
    assert "每天大概总消耗" in with_data
    assert "增肌" in with_data
    assert "减脂" not in with_data
    assert "训练这边" in with_data
    assert "营养师还没上线" not in with_data
    assert "按你档案粗算" not in with_data
    assert "正在开发中" not in with_data
    assert "TDEE" not in with_data

    missing = _nutrition_soft_reply(Profile(goal=Goal.CUT, experience=Experience.NOVICE, days_per_week=3))
    assert "1.6～1.8" in missing or "1.6~1.8" in missing
    assert "减脂" in missing
    assert "暂未填写" in missing or "还缺" in missing
    assert "营养师还没上线" not in missing
    assert "待补全" not in missing


def test_fat_loss_decide_chips_skip_calorie_when_already_asked():
    assert is_fat_loss_decide_question("我想瘦肚子", goal=None) is True
    assert is_fat_loss_decide_question("深蹲怎么安排", goal=None) is False
    assert is_fat_loss_decide_question("从哪开始", goal="减脂") is True

    general = fat_loss_decide_suggestions("我想减脂不知道从哪开始")
    assert 2 <= len(general) <= 3
    assert any("吃多少" in c["label"] for c in general)

    asked = fat_loss_decide_suggestions("结合档案减脂期每天该吃多少热量和蛋白")
    assert all("吃多少" not in c["label"] for c in asked)
    assert len(asked) == 3


def test_profile_goal_does_not_attach_fat_loss_chips_on_pure_training_decide():
    """档案 goal=减脂（goal_source=profile）问纯训练决定，不应挂减脂胶囊。"""
    question = "周末先练肩还是先练手臂好"
    params = {"goal": "减脂", "goal_source": "profile", "qa_kind": "decide"}
    utterance_goal = (
        params.get("goal") if params.get("goal_source") == "utterance" else None
    )
    assert utterance_goal is None
    assert is_fat_loss_decide_question(question, goal=utterance_goal) is False

    # 本句明确点名减脂时仍应命中
    utter_params = {"goal": "减脂", "goal_source": "utterance"}
    utter_goal = (
        utter_params.get("goal")
        if utter_params.get("goal_source") == "utterance"
        else None
    )
    assert is_fat_loss_decide_question("我想减脂不知道从哪开始", goal=utter_goal) is True


def test_intent_examples_align_fat_loss_routes():
    belly = intent_from_model_json(
        {
            "topic": "qa",
            "qa_kind": "decide",
            "domain": "training",
            "muscles": ["核心"],
            "focus_exercises": ["卷腹"],
            "rewrite": "咨询每天做100个卷腹能否瘦肚子",
        },
        "我想瘦肚子，每天做100个卷腹有用吗",
    )
    assert belly.params.get("topic") == "qa"
    assert belly.params.get("qa_kind") == "decide"
    assert belly.params.get("domain") == "training"

    start = intent_from_model_json(
        {
            "topic": "qa",
            "qa_kind": "decide",
            "domain": "training",
            "goal": "减脂",
            "rewrite": "咨询减脂从哪开始",
        },
        "我想减脂，不知道从哪开始",
    )
    assert start.params.get("topic") == "qa"
    assert start.params.get("goal") == "减脂"
    assert start.params.get("plan_kind") is None

    meal = intent_from_model_json(
        {
            "topic": "plan",
            "domain": "nutrition",
            "goal": "减脂",
            "rewrite": "安排一周减脂饮食计划",
        },
        "帮我写一份一周减脂饮食计划",
    )
    assert meal.params.get("topic") == "plan"
    assert meal.params.get("domain") == "nutrition"

    plan = intent_from_model_json(
        {
            "topic": "plan",
            "plan_kind": "recommend_plan",
            "domain": "training",
            "goal": "减脂",
            "rewrite": "想要一套新手减脂向可跟计划",
        },
        "推荐一套适合新手的减脂训练计划",
    )
    assert plan.params.get("plan_kind") == "recommend_plan"
    assert plan.params.get("goal") == "减脂"


def test_recommend_fat_loss_hit_intro_mentions_diet_gap():
    from app.brain.plan_recommend import recommend_plans_reply

    cut = {
        "id": "cut1",
        "title": "新手减脂循环",
        "subtitle": "力量+HIIT",
        "split_summary": "减脂塑形",
        "scene_tag": "减脂塑形",
        "muscle_tags": ["全身"],
        "days_per_week": 3,
        "level": "beginner",
        "level_label": "新手",
        "minutes_label": "40 分钟",
        "block_count": 1,
        "sort_order": 0,
        "cover_url": None,
    }
    intent = SimpleNamespace(
        raw="推荐一套适合新手的减脂训练计划",
        muscles=[],
        params={"plan_kind": "recommend_plan", "goal": "减脂"},
    )
    with patch("app.brain.plan_recommend.list_published_plans", return_value=[cut]):
        with patch("app.tenancy.get_current_profile", return_value=None):
            out = recommend_plans_reply(None, intent)  # type: ignore[arg-type]
    text = out["blocks"][0]["text"]
    assert "保肌" in text
    assert "热量缺口" in text
    assert any(b.get("card_type") == "plan_recommend" for b in out["blocks"] if isinstance(b, dict))


def test_eval_and_replay_passthrough_body_fields():
    raw = EvalProfileIn(
        goal="减脂",
        experience="进阶",
        weight_kg=72.5,
        height_cm=176.0,
        days_per_week=4,
        gender="女",
        birth_date="1998-03-01",
    )
    profile = _eval_profile(raw)
    assert profile.height_cm == 176.0
    assert profile.gender == "女"
    assert profile.birth_date == "1998-03-01"
    assert profile.weight_kg == 72.5

    fixture = profile_to_replay(profile)
    assert fixture is not None
    assert fixture["height_cm"] == 176.0
    assert fixture["gender"] == "女"
    assert fixture["birth_date"] == "1998-03-01"
    assert fixture["weight_kg"] == 72.5

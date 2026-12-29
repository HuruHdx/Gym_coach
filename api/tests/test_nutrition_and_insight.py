from datetime import date
from types import SimpleNamespace

from sqlmodel import Session, SQLModel, create_engine

from app.models import Goal, Profile, TrainingSession, TrainingSetLog
from app.services.insight_service import build_session_insight_facts, rule_fallback_insight
from app.services.nutrition_calc import (
    calc_age,
    compute_profile_nutrition,
    estimate_session_kcal_range,
    infer_activity_level,
    normalize_birth_date,
)
from app.services.session_service import complete_session, set_exercise_feedback
from app.tenancy import set_current_user_id


def test_nutrition_requires_complete_body_fields():
    p = SimpleNamespace(
        goal=Goal.BULK,
        weight_kg=72.0,
        height_cm=175.0,
        days_per_week=4,
        gender=None,
        birth_date="1998-05-01",
        activity_level=None,
    )
    assert compute_profile_nutrition(p, today=date(2026, 12, 3)) is None


def test_nutrition_bmr_tdee_and_macros():
    p = SimpleNamespace(
        goal=Goal.CUT,
        weight_kg=75.0,
        height_cm=178.0,
        days_per_week=4,
        gender="男",
        birth_date="1996-06-15",
        activity_level="moderate",
    )
    res = compute_profile_nutrition(p, today=date(2026, 12, 3))
    assert res is not None
    assert res["age"] == 30
    # 10*75 + 6.25*178 - 5*30 + 5 = 750 + 1112.5 - 150 + 5 = 1717.5 -> 1718
    assert res["bmr"] == 1718
    assert res["tdee"] == round(1718 * 1.55)
    assert res["target_kcal"] == res["tdee"] - 400
    assert res["protein_g"] == round(75 * 1.8)
    assert res["fat_g"] == round(75 * 0.9)
    assert res["carbs_g"] >= 50
    assert res["activity_label"] == "中度活跃"


def test_infer_activity_level_and_birth_validation():
    assert infer_activity_level(0) == "sedentary"
    assert infer_activity_level(2) == "light"
    assert infer_activity_level(4) == "moderate"
    assert infer_activity_level(6) == "high"
    assert calc_age("2000-01-01", today=date(2026, 12, 3)) == 26
    assert normalize_birth_date("1999-03-09") == "1999-03-09"


def test_session_kcal_range_scales_with_muscle_type():
    leg_sets = [SimpleNamespace(completed=True, is_warmup=False, muscle="腿", exercise_name="深蹲")] * 4
    core_sets = [SimpleNamespace(completed=True, is_warmup=False, muscle="核心", exercise_name="卷腹")] * 4
    leg_min, leg_max = estimate_session_kcal_range(70, 60, leg_sets)
    core_min, core_max = estimate_session_kcal_range(70, 60, core_sets)
    assert leg_min is not None and leg_max is not None
    assert core_min is not None and core_max is not None
    assert leg_min > core_min
    assert leg_max > core_max
    assert estimate_session_kcal_range(None, 60, leg_sets) == (None, None)


def test_insight_isolates_user_and_excludes_warmup():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Profile(user_id=1, goal=Goal.BULK, weight_kg=70))
        # Other user's massive PR should never leak into user 1's comparison
        other_sess = TrainingSession(user_id=2, session_date=date(2026, 12, 1), split_label="胸训", status="done")
        db.add(other_sess)
        db.flush()
        db.add(
            TrainingSetLog(
                session_id=other_sess.id or 0,
                exercise_name="杠铃卧推",
                muscle="胸",
                set_index=1,
                actual_weight=140,
                actual_reps=5,
                completed=True,
                is_warmup=False,
            )
        )
        # User 1's previous session
        prev_u1 = TrainingSession(user_id=1, session_date=date(2026, 11, 29), split_label="胸训", status="done")
        db.add(prev_u1)
        db.flush()
        db.add(
            TrainingSetLog(
                session_id=prev_u1.id or 0,
                exercise_name="杠铃卧推",
                muscle="胸",
                set_index=1,
                actual_weight=60,
                actual_reps=8,
                completed=True,
                is_warmup=False,
            )
        )
        # User 1's current session (includes 1 warmup + 1 working PR set)
        curr_u1 = TrainingSession(user_id=1, session_date=date(2026, 12, 3), split_label="胸训", status="active")
        db.add(curr_u1)
        db.flush()
        db.add(
            TrainingSetLog(
                session_id=curr_u1.id or 0,
                exercise_name="杠铃卧推",
                muscle="胸",
                set_index=1,
                actual_weight=40,
                actual_reps=10,
                completed=True,
                is_warmup=True,
            )
        )
        db.add(
            TrainingSetLog(
                session_id=curr_u1.id or 0,
                exercise_name="杠铃卧推",
                muscle="胸",
                set_index=2,
                actual_weight=65,
                actual_reps=8,
                completed=True,
                is_warmup=False,
            )
        )
        db.commit()

        set_current_user_id(1)
        try:
            out = set_exercise_feedback(
                db,
                curr_u1.id or 0,
                "杠铃卧推",
                feeling="合适",
                has_feeling=True,
                note="推得稳",
                has_note=True,
            )
            working = [s for s in out.sets if not s.is_warmup]
            warmup = [s for s in out.sets if s.is_warmup]
            assert working[0].feeling == "合适"
            assert working[0].note == "推得稳"
            assert warmup[0].feeling is None

            metrics, facts = build_session_insight_facts(db, curr_u1.id or 0, uid=1)
            assert metrics["pr_count"] == 1
            assert metrics["pr_lifts"][0]["value"] == 65.0
            assert "140" not in facts
            # Working volume = 65*8 = 520 (warmup 40*10 excluded) vs prev 60*8 = 480 (+8%)
            assert metrics["working_volume_kg"] == 520.0
            assert metrics["volume_delta_pct"] == 8

            completed = complete_session(db, curr_u1.id or 0, duration_minutes=45)
            assert completed.insight is not None
            assert completed.insight.headline
            assert completed.estimated_kcal_min is not None
            fallback = rule_fallback_insight(metrics, curr_u1)
            assert fallback.get("headline")
            assert fallback.get("comment")
            assert "**" in fallback["comment"]
            assert fallback.get("points") == []
            assert "判定:" not in facts
        finally:
            set_current_user_id(None)


def test_cache_degrades_gracefully_without_redis(monkeypatch):
    from app import cache
    from app.config import settings

    # 本机若配了不可达 REDIS_URL，status 会变 degraded；单测强制无 Redis
    monkeypatch.setattr(settings, "redis_url", "")
    cache.reset_cache_client()
    assert cache.cache_status() == "disabled"
    assert cache.get_json("gym:dash:u1:week") is None
    assert cache.set_json("gym:dash:u1:week", {"ok": True}) is False
    assert cache.acquire_lock("gym:lock:insight:1") is True
    assert cache.allow_rate_limit("gym:rate:chat:1", limit=2) is True


def test_insight_prompt_first_affirm_and_advanced_bodyweight_progression():
    """首次肯定与进阶自重轻松进阶变式口径并存、不打架。"""
    from app.services.insight_service import INSIGHT_SYSTEM_PROMPT

    assert "首次" in INSIGHT_SYSTEM_PROMPT
    assert "肯定" in INSIGHT_SYSTEM_PROMPT
    assert "未突破" in INSIGHT_SYSTEM_PROMPT or "扫兴" in INSIGHT_SYSTEM_PROMPT
    assert "进阶" in INSIGHT_SYSTEM_PROMPT and "老炮" in INSIGHT_SYSTEM_PROMPT
    assert "轻松" in INSIGHT_SYSTEM_PROMPT
    assert "单腿蹲" in INSIGHT_SYSTEM_PROMPT or "保加利亚" in INSIGHT_SYSTEM_PROMPT
    assert "离心" in INSIGHT_SYSTEM_PROMPT or "下斜俯卧撑" in INSIGHT_SYSTEM_PROMPT
    assert "不冲突" in INSIGHT_SYSTEM_PROMPT
    assert "公斤" in INSIGHT_SYSTEM_PROMPT or "kg" in INSIGHT_SYSTEM_PROMPT.lower()

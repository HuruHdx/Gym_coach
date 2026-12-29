"""Deterministic nutrition (BMR / TDEE / macro targets) & session kcal range estimation."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Iterable, Optional

from app.time_utils import today_cn

ACTIVITY_LEVELS: dict[str, tuple[float, str]] = {
    "sedentary": (1.2, "久坐为主"),
    "light": (1.375, "轻度活动"),
    "moderate": (1.55, "中度活跃"),
    "high": (1.725, "高频/体力"),
}

GOAL_DELTAS: dict[str, int] = {
    "增肌": 250,
    "力量": 150,
    "塑形": -200,
    "减脂": -400,
}

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def normalize_birth_date(raw: str | None) -> str | None:
    """Validate YYYY-MM-DD and ensure a plausible birth year."""
    if not raw:
        return None
    s = raw.strip()
    m = _DATE_RE.match(s)
    if not m:
        raise ValueError("出生日期格式应为 YYYY-MM-DD")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        dt = date(y, mo, d)
    except ValueError as exc:
        raise ValueError("无效的出生日期") from exc
    if dt > today_cn() or y < 1920:
        raise ValueError("出生日期超出合理范围")
    return dt.isoformat()


def calc_age(birth_date: str | None, today: date | None = None) -> int | None:
    """Compute integer age from YYYY-MM-DD; returns None if missing or out of [10, 100]."""
    if not birth_date:
        return None
    m = _DATE_RE.match(birth_date.strip())
    if not m:
        return None
    try:
        born = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    ref = today or today_cn()
    age = ref.year - born.year - ((ref.month, ref.day) < (born.month, born.day))
    if age < 10 or age > 100:
        return None
    return age


def infer_activity_level(days_per_week: int | None) -> str:
    """Default PAL bucket from weekly training frequency when activity_level is unset."""
    d = int(days_per_week or 0)
    if d <= 0:
        return "sedentary"
    if d <= 2:
        return "light"
    if d <= 5:
        return "moderate"
    return "high"


def nutrition_missing_fields(profile: Any, today: date | None = None) -> list[str]:
    """Return Chinese labels of body fields still needed for BMR/TDEE."""
    if profile is None:
        return ["性别", "出生日期", "身高", "体重"]
    missing: list[str] = []
    if getattr(profile, "gender", None) not in ("男", "女"):
        missing.append("性别")
    if calc_age(getattr(profile, "birth_date", None), today=today) is None:
        missing.append("出生日期")
    height_cm = getattr(profile, "height_cm", None)
    if height_cm is None or height_cm <= 0:
        missing.append("身高")
    weight_kg = getattr(profile, "weight_kg", None)
    if weight_kg is None or weight_kg <= 0:
        missing.append("体重")
    return missing


def compute_profile_nutrition(
    profile: Any,
    today: date | None = None,
) -> dict[str, Any] | None:
    """Compute BMR, TDEE, daily target kcal and macros from Profile fields.

    Returns None when any required field (gender, birth_date/age, weight_kg, height_cm) is missing.
    """
    if profile is None:
        return None
    gender = getattr(profile, "gender", None)
    if gender not in ("男", "女"):
        return None
    age = calc_age(getattr(profile, "birth_date", None), today=today)
    weight_kg = getattr(profile, "weight_kg", None)
    height_cm = getattr(profile, "height_cm", None)
    if age is None or weight_kg is None or height_cm is None:
        return None
    if weight_kg <= 0 or height_cm <= 0:
        return None

    # Mifflin-St Jeor
    base = 10.0 * float(weight_kg) + 6.25 * float(height_cm) - 5.0 * float(age)
    bmr = round(base + (5.0 if gender == "男" else -161.0))

    raw_level = getattr(profile, "activity_level", None)
    days = getattr(profile, "days_per_week", 4)
    level = raw_level if raw_level in ACTIVITY_LEVELS else infer_activity_level(days)
    pal_factor, activity_label = ACTIVITY_LEVELS[level]

    tdee = round(bmr * pal_factor)
    raw_goal = getattr(profile, "goal", "增肌")
    goal_val = raw_goal.value if hasattr(raw_goal, "value") else str(raw_goal or "增肌")
    delta = GOAL_DELTAS.get(goal_val, 0)
    # 减脂也不低于基础代谢太多，避免过度节食
    target_kcal = max(bmr, tdee + delta) if delta < 0 else tdee + delta

    protein_g = max(40, round(float(weight_kg) * 1.8))
    fat_g = max(30, round(float(weight_kg) * 0.9))
    remaining_kcal = target_kcal - protein_g * 4 - fat_g * 9
    carbs_g = max(50, round(remaining_kcal / 4))

    return {
        "bmr": bmr,
        "tdee": tdee,
        "target_kcal": target_kcal,
        "protein_g": protein_g,
        "carbs_g": carbs_g,
        "fat_g": fat_g,
        "activity_level": level,
        "activity_label": activity_label,
        "pal_factor": pal_factor,
        "goal_delta_kcal": target_kcal - tdee,
        "age": age,
        "formula_note": "Mifflin-St Jeor 估算，实际建议结合 2～4 周体重变化微调",
    }


def sync_profile_nutrition_targets(profile: Any) -> dict[str, Any] | None:
    """Recompute nutrition and persist calorie_target / protein_target_g on Profile."""
    res = compute_profile_nutrition(profile)
    if res is not None:
        profile.calorie_target = float(res["target_kcal"])
        profile.protein_target_g = float(res["protein_g"])
    else:
        profile.calorie_target = None
        profile.protein_target_g = None
    return res


DEFAULT_WATER_TARGET_ML = 2000


def compute_nutrition_targets(
    profile: Any,
    today: date | None = None,
) -> dict[str, Any]:
    """合并公式目标与 Profile 自定义覆盖，供饮食日汇总 / 画像展示。

    缺身体资料时不抛错：targets_ready=False，目标字段可为 None。
    自定义列优先；未覆盖字段回退公式（公式不可用则保持 None）。
    """
    formula = compute_profile_nutrition(profile, today=today)
    missing = nutrition_missing_fields(profile, today=today)
    custom_kcal = getattr(profile, "custom_calorie_target", None) if profile is not None else None
    custom_protein = getattr(profile, "custom_protein_target_g", None) if profile is not None else None
    custom_carbs = getattr(profile, "custom_carbs_target_g", None) if profile is not None else None
    custom_fat = getattr(profile, "custom_fat_target_g", None) if profile is not None else None
    custom_water = getattr(profile, "custom_water_target_ml", None) if profile is not None else None

    has_any_custom = any(
        v is not None for v in (custom_kcal, custom_protein, custom_carbs, custom_fat, custom_water)
    )

    target_kcal = int(custom_kcal) if custom_kcal is not None else (int(formula["target_kcal"]) if formula else None)
    protein_g = (
        int(custom_protein) if custom_protein is not None else (int(formula["protein_g"]) if formula else None)
    )
    carbs_g = int(custom_carbs) if custom_carbs is not None else (int(formula["carbs_g"]) if formula else None)
    fat_g = int(custom_fat) if custom_fat is not None else (int(formula["fat_g"]) if formula else None)
    water_ml = int(custom_water) if custom_water is not None else DEFAULT_WATER_TARGET_ML

    targets_ready = target_kcal is not None and protein_g is not None and carbs_g is not None and fat_g is not None

    return {
        "targets_ready": targets_ready,
        "is_custom": bool(has_any_custom),
        "missing_fields": missing,
        "calorie_target": target_kcal,
        "protein_target_g": protein_g,
        "carbs_target_g": carbs_g,
        "fat_target_g": fat_g,
        "water_target_ml": water_ml,
        "formula_reference": formula,
        # 兼容 NutritionTargetsOut：有公式时带齐字段，并用有效值覆盖展示目标
        **(
            {
                **formula,
                "target_kcal": target_kcal if target_kcal is not None else formula["target_kcal"],
                "protein_g": protein_g if protein_g is not None else formula["protein_g"],
                "carbs_g": carbs_g if carbs_g is not None else formula["carbs_g"],
                "fat_g": fat_g if fat_g is not None else formula["fat_g"],
            }
            if formula
            else {}
        ),
    }


def _met_for_set(muscle: Optional[str], modality: Optional[str] = None) -> float:
    mod = (modality or "").strip()
    if mod == "HIIT":
        return 8.0
    if mod == "有氧":
        return 7.0
    if mod == "灵活性":
        return 2.5
    m = (muscle or "").strip()
    if m in ("腿", "臀", "全身"):
        return 5.5
    if m == "核心":
        return 3.5
    return 4.5


def estimate_session_kcal_range(
    weight_kg: Optional[float],
    duration_minutes: Optional[int],
    sets: Iterable[Any],
    modalities_by_name: Optional[dict[str, str]] = None,
    split_label: Optional[str] = None,
) -> tuple[Optional[int], Optional[int]]:
    """Estimate session energy expenditure range (min, max) using weighted METs.

    Returns (None, None) when body weight or duration is missing.
    """
    if weight_kg is None or weight_kg <= 0:
        return None, None
    if duration_minutes is None or duration_minutes < 1:
        return None, None

    done_working = [
        s for s in sets if getattr(s, "completed", False) and not getattr(s, "is_warmup", False)
    ]
    sample = done_working or [s for s in sets if getattr(s, "completed", False)]
    if sample:
        mod_map = modalities_by_name or {}
        mets = [
            _met_for_set(
                getattr(s, "muscle", None),
                mod_map.get(getattr(s, "exercise_name", "") or ""),
            )
            for s in sample
        ]
        avg_met = sum(mets) / len(mets)
    else:
        avg_met = 4.5

    label_up = (split_label or "").upper()
    if "HIIT" in label_up:
        avg_met = max(avg_met, 8.0)
    elif "有氧" in label_up:
        avg_met = max(avg_met, 6.8)

    mid = avg_met * float(weight_kg) * (float(duration_minutes) / 60.0)
    low = max(10, int(round((mid * 0.85) / 5.0) * 5))
    high = max(low + 10, int(round((mid * 1.15) / 5.0) * 5))
    return low, high

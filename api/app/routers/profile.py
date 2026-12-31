from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import delete as sa_delete
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.auth import AuthContext, bind_auth, bind_request_tenant
from app.config import settings
from app.db import get_session
from app.cache_keys import invalidate_nutrition_day_cache
from app.models import Profile, ProfileHistory, utcnow
from app.schemas import (
    BodyMeasurementCreate,
    BodyMeasurementOut,
    BodyMetricsImportIn,
    BodyMetricsOut,
    NutritionTargetsOut,
    ProfileCreate,
    ProfileOut,
    ProfileUpdate,
    WeightLogIn,
    WeightPoint,
)
from app.services import body_metrics_service
from app.services.nutrition_calc import (
    compute_nutrition_targets,
    infer_activity_level,
    normalize_birth_date,
    sync_profile_nutrition_targets,
)
from app.time_utils import utc_iso

router = APIRouter(prefix="/api/profile", tags=["profile"])

_PG_INT_MAX = 2_147_483_647
MAX_PROFILE_TAGS = 30
MAX_PROFILE_TAG_LEN = 32

SCALAR_FIELDS = (
    "goal",
    "experience",
    "weight_kg",
    "target_weight_kg",
    "height_cm",
    "gender",
    "birth_date",
    "activity_level",
    "days_per_week",
    "session_minutes",
    "protein_target_g",
    "calorie_target",
)

NULLABLE_SCALARS = (
    "height_cm",
    "weight_kg",
    "target_weight_kg",
    "session_minutes",
    "gender",
    "birth_date",
    "activity_level",
)

ALLOWED_EQUIPMENT = {
    "杠铃",
    "哑铃",
    "壶铃",
    "史密斯",
    "固定器械",
    "绳索",
    "自重",
    "弹力带与小器械",
    "有氧器械",
    # 兼容旧 4 类标签
    "器械",
    "自由重量",
}


def _as_str_list(value: Any) -> list[str]:
    """SQLite / 旧 TEXT 列有时把 JSON 读成字符串 '[]'，这里统一成 list。"""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return [raw] if raw not in ("[]", "null") else []
        if isinstance(parsed, list):
            return [str(x) for x in parsed if str(x).strip()]
        return []
    return []


def _out(p: Profile) -> ProfileOut:
    """只读序列化：严禁原地修改 ORM 字段，避免意外触发脏写。"""
    # 有效口径与 /api/nutrition/day 一致：自定义覆盖优先，公式为底；reset 后回退公式值。
    # calorie_target / protein_target_g 顶层字段同步展示有效值（不写脏 ORM）。
    merged = compute_nutrition_targets(p)
    nutrition_out = None
    if merged.get("bmr") is not None:
        nutrition_out = NutritionTargetsOut(
            bmr=int(merged["bmr"]),
            tdee=int(merged["tdee"]),
            target_kcal=int(merged["target_kcal"]),
            protein_g=int(merged["protein_g"]),
            carbs_g=int(merged["carbs_g"]),
            fat_g=int(merged["fat_g"]),
            activity_level=str(merged["activity_level"]),
            activity_label=str(merged["activity_label"]),
            pal_factor=float(merged["pal_factor"]),
            goal_delta_kcal=int(merged["goal_delta_kcal"]),
            age=int(merged["age"]),
            formula_note=str(merged["formula_note"]),
        )
    eff_kcal = merged.get("calorie_target")
    eff_protein = merged.get("protein_target_g")
    return ProfileOut(
        id=p.id or 0,
        goal=p.goal,
        experience=p.experience,
        weight_kg=p.weight_kg,
        target_weight_kg=getattr(p, "target_weight_kg", None),
        height_cm=p.height_cm,
        gender=p.gender,
        birth_date=p.birth_date,
        activity_level=p.activity_level,
        days_per_week=p.days_per_week,
        session_minutes=p.session_minutes,
        injuries=_as_str_list(p.injuries),
        preferences=_as_str_list(p.preferences),
        avoid_exercises=_as_str_list(getattr(p, "avoid_exercises", None)),
        avoid_foods=_as_str_list(p.avoid_foods),
        protein_target_g=float(eff_protein) if eff_protein is not None else p.protein_target_g,
        calorie_target=float(eff_kcal) if eff_kcal is not None else p.calorie_target,
        nutrition=nutrition_out,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _clean_tags(items: list[str] | None) -> list[str]:
    out: list[str] = []
    for x in items or []:
        v = str(x).strip()
        if not v:
            continue
        if len(v) > MAX_PROFILE_TAG_LEN:
            v = v[:MAX_PROFILE_TAG_LEN]
        if v not in out:
            out.append(v)
        if len(out) >= MAX_PROFILE_TAGS:
            break
    return out


def _clean_equipment(items: list[str] | None) -> list[str]:
    return [x for x in _clean_tags(items) if x in ALLOWED_EQUIPMENT]


def _merge_list(current: Any, add: list[str], remove: list[str]) -> list[str]:
    s = _as_str_list(current)
    for x in add:
        v = str(x).strip()
        if not v:
            continue
        if len(v) > MAX_PROFILE_TAG_LEN:
            v = v[:MAX_PROFILE_TAG_LEN]
        if v not in s:
            s.append(v)
    remove_set = {str(r).strip() for r in remove}
    return [x for x in s if x not in remove_set][:MAX_PROFILE_TAGS]


def _get_profile(session: Session, auth: AuthContext) -> Profile | None:
    if auth.user_id is not None:
        return session.exec(select(Profile).where(Profile.user_id == auth.user_id)).first()
    if (settings.app_env or "dev").strip().lower() == "prod":
        return None
    return session.exec(select(Profile).limit(1)).first()


@router.get("", response_model=ProfileOut | None)
def get_profile(session: Session = Depends(get_session), auth: AuthContext = Depends(bind_auth)):
    bind_request_tenant(auth, require_user_in_prod=True)
    p = _get_profile(session, auth)
    return _out(p) if p else None


@router.post("", response_model=ProfileOut)
def create_profile(
    body: ProfileCreate,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    existing = _get_profile(session, auth)
    if existing:
        raise HTTPException(status_code=409, detail="Profile already exists; use PATCH")
    data = body.model_dump()
    if data.get("birth_date"):
        try:
            data["birth_date"] = normalize_birth_date(data["birth_date"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    if not data.get("activity_level"):
        data["activity_level"] = infer_activity_level(data.get("days_per_week"))
    data["preferences"] = _clean_equipment(data.get("preferences"))
    data["injuries"] = _clean_tags(data.get("injuries"))
    data["avoid_foods"] = _clean_tags(data.get("avoid_foods"))
    data["avoid_exercises"] = _clean_tags(data.get("avoid_exercises") or [])
    if auth.user_id is not None:
        data["user_id"] = auth.user_id
    p = Profile(**data)
    if p.calorie_target is None or p.protein_target_g is None:
        sync_profile_nutrition_targets(p)
    session.add(p)
    try:
        session.flush()
        if p.weight_kg is not None:
            session.add(
                ProfileHistory(
                    user_id=auth.user_id,
                    field="weight_kg",
                    old_value="",
                    new_value=str(p.weight_kg),
                )
            )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="Profile already exists; use PATCH") from None
    session.refresh(p)
    invalidate_nutrition_day_cache(auth.user_id)
    return _out(p)


@router.patch("", response_model=ProfileOut)
def update_profile(
    body: ProfileUpdate,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    p = _get_profile(session, auth)
    if not p:
        raise HTTPException(status_code=404, detail="No profile")

    data = body.model_dump(exclude_unset=True)
    if "birth_date" in data and data["birth_date"]:
        try:
            data["birth_date"] = normalize_birth_date(data["birth_date"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    now = utcnow()

    for field in SCALAR_FIELDS:
        # 身体/个人基础信息允许显式清空为 null；其余标量忽略 None
        if field not in data:
            continue
        if data[field] is None and field not in NULLABLE_SCALARS:
            continue
        old = getattr(p, field)
        new = data[field]
        if old != new:
            session.add(
                ProfileHistory(
                    user_id=auth.user_id,
                    field=field,
                    old_value=str(getattr(old, "value", old)),
                    new_value=str(getattr(new, "value", new)),
                )
            )
            setattr(p, field, new)

    if body.avoid_exercises is not None:
        p.avoid_exercises = _clean_tags(body.avoid_exercises)

    if body.injuries is not None:
        p.injuries = _clean_tags(body.injuries)
    else:
        p.injuries = _merge_list(p.injuries, body.injuries_add, body.injuries_remove)

    if body.preferences is not None:
        p.preferences = _clean_equipment(body.preferences)
    else:
        p.preferences = _clean_equipment(
            _merge_list(p.preferences, body.preferences_add, body.preferences_remove)
        )

    if body.avoid_foods is not None:
        p.avoid_foods = _clean_tags(body.avoid_foods)
    else:
        p.avoid_foods = _merge_list(p.avoid_foods, body.avoid_foods_add, body.avoid_foods_remove)
    if "calorie_target" not in data and "protein_target_g" not in data:
        sync_profile_nutrition_targets(p)
    p.updated_at = now
    session.add(p)
    session.commit()
    session.refresh(p)
    invalidate_nutrition_day_cache(auth.user_id)
    return _out(p)


@router.get("/history")
def profile_history(session: Session = Depends(get_session), auth: AuthContext = Depends(bind_auth)):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        return []
    q = select(ProfileHistory).where(ProfileHistory.user_id == uid)
    rows = session.exec(q.order_by(ProfileHistory.id.desc()).limit(50)).all()
    return [
        {"id": r.id, "field": r.field, "old_value": r.old_value, "new_value": r.new_value, "created_at": r.created_at}
        for r in rows
    ]


@router.post("/weight", response_model=ProfileOut)
def log_weight(
    body: WeightLogIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """记一笔体重：覆盖当前体重并写入变更历史（供趋势图）。"""
    bind_request_tenant(auth, require_user_in_prod=True)
    p = _get_profile(session, auth)
    if not p:
        raise HTTPException(status_code=404, detail="No profile")
    old = p.weight_kg
    new = round(float(body.weight_kg), 1)
    if old != new:
        session.add(
            ProfileHistory(
                user_id=auth.user_id,
                field="weight_kg",
                old_value=str(old),
                new_value=str(new),
            )
        )
        p.weight_kg = new
        sync_profile_nutrition_targets(p)
        p.updated_at = utcnow()
        session.add(p)
        session.commit()
        session.refresh(p)
        invalidate_nutrition_day_cache(auth.user_id)
    return _out(p)


@router.get("/weight-history", response_model=list[WeightPoint])
def weight_history(
    limit: int = Query(14, ge=1, le=60),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """体重曲线点：取历史入账，时间正序。"""
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    lim = max(3, min(limit, 60))
    hist_q = select(ProfileHistory).where(ProfileHistory.field == "weight_kg")
    if uid is not None:
        hist_q = hist_q.where(ProfileHistory.user_id == uid)
    else:
        # dev 下 APP_TOKEN 仅查无归属测试记录，禁止裸查全表串号
        hist_q = hist_q.where(ProfileHistory.user_id == None)  # noqa: E711
    rows = session.exec(hist_q.order_by(ProfileHistory.id.desc()).limit(lim)).all()
    points: list[WeightPoint] = []
    for r in reversed(rows):
        try:
            w = float(r.new_value)
        except (TypeError, ValueError):
            continue
        points.append(WeightPoint(weight_kg=w, recorded_at=utc_iso(r.created_at) or r.created_at))
    # 无历史时仅在已填体重时垫一点，避免空图；未填不伪造
    if not points:
        p = _get_profile(session, auth)
        if p and p.weight_kg is not None:
            points.append(WeightPoint(weight_kg=p.weight_kg, recorded_at=utc_iso(p.updated_at) or p.updated_at))
    return points


@router.delete("")
def delete_profile(session: Session = Depends(get_session), auth: AuthContext = Depends(bind_auth)):
    """Clear profile so onboarding can run again (dev / reset)."""
    if (settings.app_env or "dev").strip().lower() == "prod":
        raise HTTPException(status_code=403, detail="生产环境禁止删除个人画像")
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    p = _get_profile(session, auth)
    if p:
        session.delete(p)
    if uid is not None:
        session.exec(sa_delete(ProfileHistory).where(ProfileHistory.user_id == uid))
    else:
        session.exec(sa_delete(ProfileHistory).where(ProfileHistory.user_id == None))  # noqa: E711
    session.commit()
    invalidate_nutrition_day_cache(uid)
    return {"ok": True}


@router.get("/body-metrics", response_model=BodyMetricsOut)
def get_body_metrics(
    limit: int = Query(60, ge=1, le=200),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        raise HTTPException(status_code=403, detail="需要用户登录")
    return body_metrics_service.get_body_metrics(session, uid, limit=limit)


@router.post("/body-metrics", response_model=BodyMeasurementOut)
def create_body_measurement(
    body: BodyMeasurementCreate,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        raise HTTPException(status_code=403, detail="需要用户登录")
    return body_metrics_service.create_body_measurement(session, uid, body)


@router.delete("/body-metrics/{measurement_id}")
def delete_body_measurement(
    measurement_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        raise HTTPException(status_code=403, detail="需要用户登录")
    body_metrics_service.delete_body_measurement(session, uid, measurement_id)
    return {"ok": True}


@router.post("/body-metrics/import", response_model=BodyMetricsOut)
def import_body_metrics(
    body: BodyMetricsImportIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        raise HTTPException(status_code=403, detail="需要用户登录")
    return body_metrics_service.import_body_metrics(session, uid, body)

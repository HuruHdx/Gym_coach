"""二期营养 · /api/nutrition/* 路由（bind_request_tenant + user_id IDOR 隔离）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query
from sqlmodel import Session

from app.auth import AuthContext, bind_auth, bind_request_tenant
from app.db import get_session
from typing import Literal, Optional

from app.schemas_nutrition import (
    FoodOut,
    FoodSearchOut,
    MealEntriesBatchIn,
    MealEntriesBatchOut,
    MealEntryOut,
    MealEntryPatchIn,
    MealPresetApplyIn,
    MealPresetCreateIn,
    MealPresetOut,
    MealPresetPatchIn,
    NutritionDayOut,
    NutritionPeriodSummaryOut,
    NutritionTargetsPatchIn,
    RecentFoodOut,
    WaterIn,
    WaterOut,
)
from app.cache_keys import invalidate_nutrition_day_cache
from app.services import nutrition_service as svc
from app.tenancy import current_user_id

router = APIRouter(prefix="/api/nutrition", tags=["nutrition"])

_PG_INT_MAX = 2_147_483_647


def _bind(auth: AuthContext) -> int | None:
    return bind_request_tenant(auth, require_user_in_prod=True)


@router.get("/foods", response_model=FoodSearchOut)
def search_foods(
    q: str | None = Query(default=None, max_length=80),
    category: str | None = Query(default=None, max_length=32),
    core_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind(auth)
    return svc.search_foods(
        session, q=q, category=category, core_only=core_only, limit=limit, offset=offset
    )


@router.get("/foods/{food_id}", response_model=FoodOut)
def get_food(
    food_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind(auth)
    return svc.get_food(session, food_id)


@router.get("/recent-foods", response_model=list[RecentFoodOut])
def recent_foods(
    limit: int = Query(default=10, ge=1, le=30),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    if uid is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="需要用户登录")
    return svc.get_recent_foods(session, uid, limit=limit)


@router.get("/day", response_model=NutritionDayOut)
def nutrition_day(
    date: str | None = Query(default=None, description="YYYY-MM-DD，缺省东八区今日"),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind(auth)
    return svc.get_day_summary(session, log_date=date)


@router.get("/summary", response_model=NutritionPeriodSummaryOut)
def nutrition_period_summary(
    period: Literal["day", "week", "month"] = Query(default="day"),
    date: Optional[str] = Query(default=None, description="窗口结束日 YYYY-MM-DD，缺省东八区今日"),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    if uid is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="需要用户登录")
    return svc.get_nutrition_period_summary(session, uid, period=period, end_date=date)


@router.post("/entries/batch", response_model=MealEntriesBatchOut)
def create_entries_batch(
    body: MealEntriesBatchIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    payload = body.model_dump()
    out = svc.create_entries_batch(session, payload)
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.patch("/entries/{entry_id}", response_model=MealEntryOut)
def patch_entry(
    body: MealEntryPatchIn,
    entry_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.patch_entry(session, entry_id, body.model_dump(exclude_unset=True))
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.delete("/entries/{entry_id}")
def delete_entry(
    entry_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.delete_entry(session, entry_id)
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.post("/water", response_model=WaterOut)
def post_water(
    body: WaterIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.upsert_water(session, body.model_dump(exclude_unset=True))
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.patch("/targets")
def patch_targets(
    body: NutritionTargetsPatchIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.patch_targets(session, body.model_dump(exclude_unset=True))
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.get("/presets", response_model=list[MealPresetOut])
def list_presets(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind(auth)
    return svc.list_presets(session)


@router.post("/presets", response_model=MealPresetOut)
def create_preset(
    body: MealPresetCreateIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.create_preset(session, body.model_dump())
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.patch("/presets/{preset_id}", response_model=MealPresetOut)
def update_preset(
    body: MealPresetPatchIn,
    preset_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.update_preset(session, preset_id, body.model_dump(exclude_unset=True))
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.delete("/presets/{preset_id}")
def delete_preset(
    preset_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.delete_preset(session, preset_id)
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out


@router.post("/presets/{preset_id}/apply", response_model=MealEntriesBatchOut)
def apply_preset(
    body: MealPresetApplyIn,
    preset_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = _bind(auth)
    out = svc.apply_preset(session, preset_id, body.model_dump(exclude_unset=True))
    invalidate_nutrition_day_cache(uid if uid is not None else current_user_id())
    return out

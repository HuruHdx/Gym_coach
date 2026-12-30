"""管理后台 · 极简食物库（全部 require_admin）。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlmodel import Session

from app.auth import require_admin
from app.db import get_session
from app.schemas_nutrition import (
    AdminFoodCreateIn,
    AdminFoodListOut,
    AdminFoodPatchIn,
    FoodOut,
)
from app.services import admin_foods as svc

router = APIRouter(prefix="/api/admin/foods", tags=["admin-foods"])


@router.get("", response_model=AdminFoodListOut)
def list_foods(
    q: str | None = Query(default=None, max_length=80),
    category: str | None = Query(default=None, max_length=32),
    scope: Literal["all", "core", "extended", "custom"] = Query(default="all"),
    cook_state: Literal["raw", "cooked", "ready"] | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=30, ge=1, le=100),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return svc.list_admin_foods(
        session,
        q=q,
        category=category,
        scope=scope,
        cook_state=cook_state,
        page=page,
        page_size=page_size,
    )


@router.get("/{food_id}", response_model=FoodOut)
def get_food(
    food_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return svc.get_admin_food(session, food_id)


@router.post("", response_model=FoodOut)
def create_food(
    body: AdminFoodCreateIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return svc.create_admin_food(session, body.model_dump())


@router.patch("/{food_id}", response_model=FoodOut)
def patch_food(
    food_id: int,
    body: AdminFoodPatchIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    # exclude_unset：局部更新，未传字段不动
    return svc.patch_admin_food(session, food_id, body.model_dump(exclude_unset=True))


@router.post("/{food_id}/image", response_model=FoodOut)
async def upload_food_image(
    food_id: int,
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return await svc.upload_admin_food_image(session, food_id, file)


@router.delete("/{food_id}/image", response_model=FoodOut)
def delete_food_image(
    food_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return svc.delete_admin_food_image(session, food_id)


@router.delete("/{food_id}")
def delete_food(
    food_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
):
    return svc.delete_admin_food(session, food_id)

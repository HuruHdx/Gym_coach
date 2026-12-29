"""H5 计划模板只读 + 按板块展开 + 周跟练 + 用户自建「我的计划」。"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.auth import AuthContext, bind_auth, bind_request_tenant
from app.db import get_session
from app.services import plan_service

router = APIRouter(prefix="/api/plans", tags=["plans"])

_PG_INT_MAX = 2_147_483_647


class ExpandBody(BaseModel):
    block_id: int = Field(..., ge=1, le=_PG_INT_MAX)


class CustomPlanExerciseIn(BaseModel):
    exercise_id: Optional[str] = Field(default=None, max_length=32)
    exercise_name: str = Field(..., min_length=1, max_length=60)
    target_muscle: Optional[str] = Field(default=None, max_length=16)
    target_sets: int = Field(default=3, ge=1, le=10)
    target_reps: str = Field(default="8-12", min_length=1, max_length=32)


class CustomPlanBlockIn(BaseModel):
    id: Optional[int] = Field(default=None, ge=1, le=_PG_INT_MAX)
    title: str = Field(..., min_length=1, max_length=40)
    exercises: list[CustomPlanExerciseIn] = Field(..., min_length=1, max_length=20)


class CustomPlanUpsertIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=60)
    subtitle: Optional[str] = Field(default=None, max_length=160)
    blocks: list[CustomPlanBlockIn] = Field(..., min_length=1, max_length=7)


@router.get("")
def list_plans(
    type: str | None = Query(default=None, description="framework | fixed"),
    scene: str | None = Query(default=None, description="场景标签：三分化/四分化/博主同款…"),
    muscle: str | None = Query(default=None),
    level: str | None = Query(default=None),
    scope: Literal["official", "mine"] = Query(
        default="official",
        description="official=官方已发布；mine=当前用户自建计划",
    ),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=(scope == "mine"))
    items = plan_service.list_published_plans(
        session,
        template_type=type,
        scene_tag=scene,
        muscle=muscle,
        level=level,
        scope=scope,
    )
    return {"items": items, "total": len(items)}


@router.get("/following")
def following_progress(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """当前跟练计划 + 本周进度（自然周推算）。"""
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.get_following_progress(session)


@router.delete("/follow")
def unfollow_plan(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.unfollow_plan(session)


# 个人自定义计划 CRUD：必须注册在 /{plan_id} 之前
@router.post("/custom")
def create_custom_plan(
    body: CustomPlanUpsertIn,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.create_custom_plan(session, body.model_dump())


@router.patch("/custom/{plan_id}")
def update_custom_plan(
    body: CustomPlanUpsertIn,
    plan_id: str,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.update_custom_plan(session, plan_id, body.model_dump())


@router.delete("/custom/{plan_id}")
def delete_custom_plan(
    plan_id: str,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.delete_custom_plan(session, plan_id)


@router.get("/exercises/{row_id}")
def plan_exercise_public(
    row_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """已发布计划的单行公开展示。必须写在 /{plan_id} 之前，避免被当成计划 id。"""
    bind_request_tenant(auth)
    return plan_service.get_plan_exercise_public(session, row_id)


@router.get("/{plan_id}")
def plan_detail(
    plan_id: str,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth)
    return plan_service.get_plan_detail(session, plan_id)


@router.post("/{plan_id}/follow")
def follow_plan(
    plan_id: str,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return plan_service.follow_plan(session, plan_id)


@router.post("/{plan_id}/expand")
def expand_plan(
    plan_id: str,
    body: ExpandBody,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth)
    return plan_service.expand_plan_block(session, plan_id, body.block_id)

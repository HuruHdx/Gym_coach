"""H5 计划模板只读 + 按板块展开 + 周跟练。"""

from __future__ import annotations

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


@router.get("")
def list_plans(
    type: str | None = Query(default=None, description="framework | fixed"),
    scene: str | None = Query(default=None, description="场景标签：三分化/四分化/博主同款…"),
    muscle: str | None = Query(default=None),
    level: str | None = Query(default=None),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth)
    items = plan_service.list_published_plans(
        session,
        template_type=type,
        scene_tag=scene,
        muscle=muscle,
        level=level,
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

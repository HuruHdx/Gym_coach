"""按请求绑定当前用户，供 service / brain 层过滤数据。"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

from sqlmodel import col, select

if TYPE_CHECKING:
    from sqlmodel import Session

    from app.models import Profile

_current_user_id: ContextVar[int | None] = ContextVar("gym_current_user_id", default=None)


def set_current_user_id(user_id: int | None) -> None:
    _current_user_id.set(user_id)


def current_user_id() -> int | None:
    return _current_user_id.get()


def get_current_profile(session: Session | None) -> Profile | None:
    """JWT 用户只读自己的画像；APP_TOKEN 仅在非 prod 下回退第一条（prod 下绝不跨租户读/改真实用户）。"""
    from app.config import settings
    from app.models import Profile

    if session is None:
        return None
    uid = current_user_id()
    if uid is not None:
        return session.exec(select(Profile).where(Profile.user_id == uid)).first()
    if (settings.app_env or "dev").strip().lower() == "prod":
        return session.exec(
            select(Profile)
            .where(Profile.user_id == None)  # noqa: E711
            .order_by(col(Profile.id))
            .limit(1)
        ).first()
    return session.exec(select(Profile).order_by(col(Profile.id)).limit(1)).first()
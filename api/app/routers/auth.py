from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import cache
from app.auth import (
    AuthContext,
    bind_auth,
    hash_password,
    issue_access_token,
    require_user,
    validate_password,
    validate_phone,
    verify_password,
)
from app.config import settings
from app.db import get_session
from app.models import User
from app.schemas import AuthLoginIn, AuthRegisterIn, AuthTokenOut, UserOut, UserUpdate
from app.time_utils import today_cn

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_ip(request: Request | None) -> str:
    if request is None or request.client is None or not request.client.host:
        return "unknown"
    return str(request.client.host)


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id or 0, phone=user.phone, display_name=user.display_name)


def _token_out(user: User, access_token: str) -> AuthTokenOut:
    return AuthTokenOut(access_token=access_token, token_type="bearer", user=_user_out(user))


@router.post("/register", response_model=UserOut)
def register(
    body: AuthRegisterIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """只建账号，不发 JWT；注册成功后须再调 /login。

    新账号不接管旧画像 / 旧训练——每人自己走 onboarding。
    """
    phone = validate_phone(body.phone)
    password = validate_password(body.password)
    ip = _client_ip(request)
    reg_key = f"rl:auth:register:{ip}:{today_cn().isoformat()}"
    if not cache.allow_rate_limit(reg_key, limit=5, window_sec=86400):
        raise HTTPException(status_code=429, detail="今日注册次数过多，请明天再试")
    existing = session.exec(select(User).where(User.phone == phone)).first()
    if existing:
        raise HTTPException(status_code=409, detail="该手机号已注册，请直接登录")

    name = (body.display_name or "").strip() or None
    user = User(phone=phone, password_hash=hash_password(password), display_name=name)
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="该手机号已注册，请直接登录") from None
    session.refresh(user)
    return _user_out(user)


@router.post("/login", response_model=AuthTokenOut)
def login(
    body: AuthLoginIn,
    request: Request,
    session: Session = Depends(get_session),
):
    phone = validate_phone(body.phone)
    ip = _client_ip(request)
    login_key = f"rl:auth:login:{ip}:{phone}"
    if not cache.allow_rate_limit(login_key, limit=8, window_sec=60):
        raise HTTPException(status_code=429, detail="登录尝试过于频繁，请 1 分钟后再试")

    user = session.exec(select(User).where(User.phone == phone)).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="手机号或密码不对")
    assert user.id is not None
    return _token_out(user, issue_access_token(user.id))


@router.post("/logout")
def logout(_: AuthContext = Depends(bind_auth)):
    """JWT 无服务端会话；客户端丢弃 token 即可。此接口用于统一约定。"""
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(require_user)):
    return _user_out(user)


@router.patch("/me", response_model=UserOut)
def update_me(
    body: UserUpdate,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
):
    if "display_name" in body.model_fields_set:
        name = (body.display_name or "").strip() or None
        if name and len(name) > 40:
            raise HTTPException(status_code=400, detail="昵称最多 40 字")
        user.display_name = name
        session.add(user)
        session.commit()
        session.refresh(user)
    return _user_out(user)


@router.get("/verify")
def verify(auth: AuthContext = Depends(bind_auth)):
    return {
        "ok": True,
        "app": settings.app_name,
        "user_id": auth.user_id,
    }

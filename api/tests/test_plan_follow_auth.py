from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

from app.auth import hash_password, issue_access_token, require_auth
from app.db import get_session
from app.main import app
from app.models import Experience, Goal, PlanBlock, PlanTemplate, Profile, TrainingSession, User
from app.services import plan_service
from app.tenancy import set_current_user_id


def _client_with_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def _session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides.pop(require_auth, None)
    return TestClient(app), engine


def test_follow_plan_sync_routes_bind_authenticated_user():
    """sync 路由通过 async Depends(bind_auth) 正确把 JWT user_id 传进线程池，不写串到别的用户。"""
    client, engine = _client_with_engine()
    try:
        with Session(engine) as s:
            u1 = User(phone="13800000001", password_hash=hash_password("pw123456"), display_name="A")
            u2 = User(phone="13800000002", password_hash=hash_password("pw123456"), display_name="B")
            s.add(u1)
            s.add(u2)
            s.commit()
            s.refresh(u1)
            s.refresh(u2)
            s.add(Profile(user_id=u1.id, goal=Goal.BULK, experience=Experience.INTERMEDIATE))
            s.add(Profile(user_id=u2.id, goal=Goal.CUT, experience=Experience.INTERMEDIATE))
            tpl = PlanTemplate(id="tpl-back-test", title="背部计划", is_published=True, template_type="fixed")
            s.add(tpl)
            s.flush()
            s.add(PlanBlock(template_id=tpl.id, order_index=0, title="热身", muscles=["背"]))
            s.add(PlanBlock(template_id=tpl.id, order_index=1, title="主练", muscles=["背"]))
            s.commit()
            uid1, uid2 = int(u1.id), int(u2.id)

        h1 = {"Authorization": f"Bearer {issue_access_token(uid1)}"}
        h2 = {"Authorization": f"Bearer {issue_access_token(uid2)}"}

        resp = client.post("/api/plans/tpl-back-test/follow", headers=h2)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["active_plan_id"] == "tpl-back-test"

        # 确认只有 u2 被写入跟练，u1 未受影响
        assert client.get("/api/plans/following", headers=h1).json()["active_plan_id"] is None
        assert client.get("/api/plans/following", headers=h2).json()["active_plan_id"] == "tpl-back-test"

        with Session(engine) as s:
            p1 = s.exec(select(Profile).where(Profile.user_id == uid1)).first()
            p2 = s.exec(select(Profile).where(Profile.user_id == uid2)).first()
            assert p1 is not None and p1.active_plan_id is None
            assert p2 is not None and p2.active_plan_id == "tpl-back-test"

        unfollow = client.delete("/api/plans/follow", headers=h2)
        assert unfollow.status_code == 200
        assert unfollow.json()["active_plan_id"] is None
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)


def test_single_block_follow_after_local_midnight_does_not_wipe_from_yesterday_session():
    """本地刚过零点加入单板块跟练（naive UTC 仍是昨天）时，不误把昨天旧记录算成本轮已完成而秒清。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    today = date.today()
    yesterday = today - timedelta(days=1)
    # 模拟本地今天 00:10 转存为 naive UTC（在东八区对应昨天 16:10）
    local_midnight_plus = datetime(today.year, today.month, today.day, 0, 10).astimezone(timezone.utc).replace(
        tzinfo=None
    )

    with Session(engine) as s:
        u = User(phone="13800000003", password_hash=hash_password("pw123456"), display_name="C")
        s.add(u)
        s.commit()
        s.refresh(u)
        uid = int(u.id)

        tpl = PlanTemplate(id="tpl-single", title="单日", is_published=True, template_type="fixed")
        s.add(tpl)
        s.flush()
        blk = PlanBlock(template_id=tpl.id, order_index=0, title="背", muscles=["背"])
        s.add(blk)
        s.flush()
        s.add(
            Profile(
                user_id=uid,
                goal=Goal.BULK,
                experience=Experience.INTERMEDIATE,
                active_plan_id=tpl.id,
                active_plan_started_at=local_midnight_plus,
            )
        )
        s.add(
            TrainingSession(
                user_id=uid,
                session_date=yesterday,
                split_label="背",
                source="adopted",
                status="done",
                plan_template_id=tpl.id,
                plan_block_id=blk.id,
            )
        )
        s.commit()

        set_current_user_id(uid)
        try:
            prog = plan_service.get_following_progress(s, day=today)
            assert prog["active_plan_id"] == tpl.id
        finally:
            set_current_user_id(None)


def test_following_progress_reports_today_block_order_for_active_block():
    """第 1 板块正在 active 执行时，today_block_order 仍标为 1（即使 next_block 已指到第 2 块）。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    today = date.today()
    with Session(engine) as s:
        u = User(phone="13800000004", password_hash=hash_password("pw123456"), display_name="D")
        s.add(u)
        s.commit()
        s.refresh(u)
        uid = int(u.id)

        tpl = PlanTemplate(id="tpl-two-blocks", title="两板块", is_published=True, template_type="fixed")
        s.add(tpl)
        s.flush()
        b1 = PlanBlock(template_id=tpl.id, order_index=0, title="热身激活", muscles=["背"])
        b2 = PlanBlock(template_id=tpl.id, order_index=1, title="背", muscles=["背"])
        s.add(b1)
        s.add(b2)
        s.flush()
        s.add(
            Profile(
                user_id=uid,
                goal=Goal.BULK,
                experience=Experience.INTERMEDIATE,
                active_plan_id=tpl.id,
            )
        )
        s.add(
            TrainingSession(
                user_id=uid,
                session_date=today,
                split_label="热身激活",
                source="adopted",
                status="active",
                plan_template_id=tpl.id,
                plan_block_id=b1.id,
            )
        )
        s.commit()

        set_current_user_id(uid)
        try:
            prog = plan_service.get_following_progress(s, day=today)
            assert prog["week"]["today_block_id"] == b1.id
            assert prog["week"]["today_block_order"] == 1
            assert prog["week"]["total_blocks"] == 2
        finally:
            set_current_user_id(None)

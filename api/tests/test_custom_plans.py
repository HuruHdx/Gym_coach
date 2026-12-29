"""用户自建「我的计划」：CRUD、scope 隔离、IDOR 404、admin/AI 不泄露、跟练闭环。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

from app.auth import hash_password, issue_access_token, issue_admin_token
from app.brain.plan_recommend import retrieve_plans
from app.db import get_session
from app.main import app
from app.models import (
    Exercise,
    Experience,
    Goal,
    PlanBlock,
    PlanExercise,
    PlanTemplate,
    Profile,
    User,
    utcnow,
)
from app.services.plan_seed import ensure_plan_seeds
from app.tenancy import set_current_user_id


def _engine_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def _override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = _override
    return TestClient(app), engine


def _seed_users_and_catalog(engine) -> tuple[int, int]:
    with Session(engine) as s:
        u1 = User(phone="13910000001", password_hash=hash_password("pw123456"), display_name="U1")
        u2 = User(phone="13910000002", password_hash=hash_password("pw123456"), display_name="U2")
        s.add(u1)
        s.add(u2)
        s.commit()
        s.refresh(u1)
        s.refresh(u2)
        s.add(Profile(user_id=u1.id, goal=Goal.BULK, experience=Experience.INTERMEDIATE))
        s.add(Profile(user_id=u2.id, goal=Goal.CUT, experience=Experience.INTERMEDIATE))
        s.add(
            Exercise(
                id="cp-bench",
                name_en="dumbbell bench",
                name_zh="哑铃卧推",
                muscle="胸",
                gear="哑铃",
                modality="抗阻",
                is_valid_exercise=True,
                updated_at=utcnow(),
            )
        )
        s.add(
            Exercise(
                id="cp-squat",
                name_en="barbell squat",
                name_zh="杠铃深蹲",
                muscle="腿",
                gear="杠铃",
                modality="抗阻",
                is_valid_exercise=True,
                updated_at=utcnow(),
            )
        )
        ensure_plan_seeds(s)
        s.commit()
        return int(u1.id), int(u2.id)


def _auth(uid: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(uid)}"}


def _single_block_payload(**overrides):
    body = {
        "title": "我的推日",
        "subtitle": "自建胸肩",
        "blocks": [
            {
                "title": "胸肩日",
                "exercises": [
                    {
                        "exercise_id": "cp-bench",
                        "exercise_name": "占位名会被回填",
                        "target_muscle": "臂",
                        "target_sets": 4,
                        "target_reps": "8-10",
                    },
                    {
                        "exercise_name": "自制弹力带飞鸟",
                        "target_muscle": "胸",
                        "target_sets": 3,
                        "target_reps": "12-15",
                    },
                ],
            }
        ],
    }
    body.update(overrides)
    return body


def _multi_block_payload():
    return {
        "title": "我的三分化",
        "blocks": [
            {
                "title": "推",
                "exercises": [
                    {
                        "exercise_id": "cp-bench",
                        "exercise_name": "哑铃卧推",
                        "target_sets": 3,
                        "target_reps": "8-12",
                    }
                ],
            },
            {
                "title": "拉",
                "exercises": [
                    {
                        "exercise_name": "自创划船",
                        "target_muscle": "背",
                        "target_sets": 3,
                        "target_reps": "10",
                    }
                ],
            },
            {
                "title": "腿",
                "exercises": [
                    {
                        "exercise_id": "cp-squat",
                        "exercise_name": "杠铃深蹲",
                        "target_sets": 4,
                        "target_reps": "6-8",
                    }
                ],
            },
        ],
    }


def test_create_single_and_multi_block_custom_plans():
    client, engine = _engine_client()
    try:
        uid1, _uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)

        single = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert single.status_code == 200, single.text
        plan = single.json()
        assert plan["is_custom"] is True
        assert plan["template_type"] == "fixed"
        assert plan["days_per_week"] == 1
        assert plan["title"] == "我的推日"
        assert len(plan["blocks"]) == 1
        exs = plan["blocks"][0]["exercises"]
        assert len(exs) == 2
        # 绑定库动作：回填标准名与肌群
        assert exs[0]["exercise_id"] == "cp-bench"
        assert exs[0]["exercise_name"] == "哑铃卧推"
        assert exs[0]["target_muscle"] == "胸"
        # 手写动作：exercise_id 为空
        assert exs[1]["exercise_id"] is None
        assert exs[1]["exercise_name"] == "自制弹力带飞鸟"
        assert "胸" in (plan.get("muscle_tags") or [])

        multi = client.post("/api/plans/custom", headers=h1, json=_multi_block_payload())
        assert multi.status_code == 200, multi.text
        m = multi.json()
        assert m["is_custom"] is True
        assert m["days_per_week"] == 3
        assert len(m["blocks"]) == 3
        assert m["split_summary"] == "推 · 拉 · 腿"
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_patch_preserves_block_id_and_delete():
    client, engine = _engine_client()
    try:
        uid1, _uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)

        created = client.post("/api/plans/custom", headers=h1, json=_multi_block_payload())
        assert created.status_code == 200, created.text
        plan = created.json()
        plan_id = plan["id"]
        block_ids = [b["id"] for b in plan["blocks"]]
        assert len(block_ids) == 3
        keep_id = block_ids[0]

        patched = client.patch(
            f"/api/plans/custom/{plan_id}",
            headers=h1,
            json={
                "title": "我的两分化",
                "blocks": [
                    {
                        "id": keep_id,
                        "title": "推日改名",
                        "exercises": [
                            {
                                "exercise_id": "cp-bench",
                                "exercise_name": "哑铃卧推",
                                "target_sets": 5,
                                "target_reps": "6-8",
                            }
                        ],
                    },
                    {
                        "title": "新增腿日",
                        "exercises": [
                            {
                                "exercise_id": "cp-squat",
                                "exercise_name": "杠铃深蹲",
                                "target_sets": 3,
                                "target_reps": "8-10",
                            }
                        ],
                    },
                ],
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["title"] == "我的两分化"
        assert body["days_per_week"] == 2
        assert len(body["blocks"]) == 2
        assert body["blocks"][0]["id"] == keep_id
        assert body["blocks"][0]["title"] == "推日改名"
        assert body["blocks"][0]["exercises"][0]["target_sets"] == 5
        new_ids = {b["id"] for b in body["blocks"]}
        assert block_ids[1] not in new_ids
        assert block_ids[2] not in new_ids

        # 2 → 1：被删板块下 PlanExercise 须显式清空（无孤儿行）
        drop_id = body["blocks"][1]["id"]
        with Session(engine) as s:
            before = s.exec(select(PlanExercise).where(PlanExercise.block_id == drop_id)).all()
            assert len(before) >= 1
        shrunk = client.patch(
            f"/api/plans/custom/{plan_id}",
            headers=h1,
            json={
                "title": "只留推日",
                "blocks": [
                    {
                        "id": keep_id,
                        "title": "推日改名",
                        "exercises": [
                            {
                                "exercise_id": "cp-bench",
                                "exercise_name": "哑铃卧推",
                                "target_sets": 4,
                                "target_reps": "8-10",
                            }
                        ],
                    }
                ],
            },
        )
        assert shrunk.status_code == 200, shrunk.text
        assert len(shrunk.json()["blocks"]) == 1
        assert shrunk.json()["blocks"][0]["id"] == keep_id
        with Session(engine) as s:
            assert s.get(PlanBlock, drop_id) is None
            orphans = s.exec(select(PlanExercise).where(PlanExercise.block_id == drop_id)).all()
            assert orphans == []

        deleted = client.delete(f"/api/plans/custom/{plan_id}", headers=h1)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["ok"] is True
        assert client.get(f"/api/plans/{plan_id}", headers=h1).status_code == 404
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_scope_official_vs_mine_isolation():
    client, engine = _engine_client()
    try:
        uid1, uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)
        h2 = _auth(uid2)

        created = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert created.status_code == 200, created.text
        mine_id = created.json()["id"]

        official = client.get("/api/plans", headers=h1, params={"scope": "official"})
        assert official.status_code == 200
        official_ids = {i["id"] for i in official.json()["items"]}
        assert mine_id not in official_ids
        assert "three-split-classic" in official_ids
        assert all(i.get("is_custom") is False for i in official.json()["items"])

        mine = client.get("/api/plans", headers=h1, params={"scope": "mine"})
        assert mine.status_code == 200
        mine_items = mine.json()["items"]
        assert {i["id"] for i in mine_items} == {mine_id}
        assert mine_items[0]["is_custom"] is True

        other_mine = client.get("/api/plans", headers=h2, params={"scope": "mine"})
        assert other_mine.status_code == 200
        assert other_mine.json()["items"] == []
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_cross_user_idor_returns_404():
    client, engine = _engine_client()
    try:
        uid1, uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)
        h2 = _auth(uid2)

        created = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert created.status_code == 200, created.text
        plan = created.json()
        plan_id = plan["id"]
        block_id = plan["blocks"][0]["id"]
        row_id = plan["blocks"][0]["exercises"][0]["id"]

        assert client.get(f"/api/plans/{plan_id}", headers=h2).status_code == 404
        assert (
            client.patch(
                f"/api/plans/custom/{plan_id}",
                headers=h2,
                json=_single_block_payload(title="偷改"),
            ).status_code
            == 404
        )
        assert client.delete(f"/api/plans/custom/{plan_id}", headers=h2).status_code == 404
        assert client.post(f"/api/plans/{plan_id}/follow", headers=h2).status_code == 404
        assert (
            client.post(
                f"/api/plans/{plan_id}/expand",
                headers=h2,
                json={"block_id": block_id},
            ).status_code
            == 404
        )
        assert client.get(f"/api/plans/exercises/{row_id}", headers=h2).status_code == 404

        # 本人仍可访问
        assert client.get(f"/api/plans/{plan_id}", headers=h1).status_code == 200
        assert client.get(f"/api/plans/exercises/{row_id}", headers=h1).status_code == 200
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_admin_and_retrieve_plans_never_leak_custom():
    client, engine = _engine_client()
    try:
        uid1, _uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)
        created = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert created.status_code == 200, created.text
        mine_id = created.json()["id"]

        admin_h = {"Authorization": f"Bearer {issue_admin_token('admin')}"}
        listed = client.get("/api/admin/plans", headers=admin_h)
        assert listed.status_code == 200, listed.text
        admin_ids = {i["id"] for i in listed.json()["items"]}
        assert mine_id not in admin_ids

        with Session(engine) as s:
            set_current_user_id(uid1)
            hits = retrieve_plans(s, muscles=["胸"], limit=5)
            set_current_user_id(None)
        hit_ids = {h["id"] for h in hits}
        assert mine_id not in hit_ids
        assert all(not h.get("is_custom") for h in hits)
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_expand_follow_and_delete_clears_active_pointer():
    client, engine = _engine_client()
    try:
        uid1, _uid2 = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)

        created = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert created.status_code == 200, created.text
        plan = created.json()
        plan_id = plan["id"]
        block_id = plan["blocks"][0]["id"]

        expanded = client.post(
            f"/api/plans/{plan_id}/expand",
            headers=h1,
            json={"block_id": block_id},
        )
        assert expanded.status_code == 200, expanded.text
        card = expanded.json()["card"]
        assert card["card_type"] == "training_draft"
        assert card["meta"]["plan_template_id"] == plan_id
        assert card["meta"]["plan_block_id"] == block_id
        assert any(it.get("title") for it in card["items"])

        followed = client.post(f"/api/plans/{plan_id}/follow", headers=h1)
        assert followed.status_code == 200, followed.text
        assert followed.json()["active_plan_id"] == plan_id

        with Session(engine) as s:
            profile = s.exec(select(Profile).where(Profile.user_id == uid1)).first()
            assert profile is not None
            assert profile.active_plan_id == plan_id

        deleted = client.delete(f"/api/plans/custom/{plan_id}", headers=h1)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["cleared_follow"] is True

        with Session(engine) as s:
            profile = s.exec(select(Profile).where(Profile.user_id == uid1)).first()
            assert profile is not None
            assert profile.active_plan_id is None
            assert profile.active_plan_started_at is None
            # 计划行已删除
            assert s.get(PlanTemplate, plan_id) is None
            assert (
                s.exec(select(PlanBlock).where(PlanBlock.template_id == plan_id)).first()
                is None
            )

        following = client.get("/api/plans/following", headers=h1)
        assert following.status_code == 200
        assert following.json()["active_plan_id"] is None
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()


def test_owner_user_id_column_ensured_on_model():
    """模型字段与 create_all 存在 owner_user_id。"""
    client, engine = _engine_client()
    try:
        uid1, _ = _seed_users_and_catalog(engine)
        h1 = _auth(uid1)
        created = client.post("/api/plans/custom", headers=h1, json=_single_block_payload())
        assert created.status_code == 200
        plan_id = created.json()["id"]
        with Session(engine) as s:
            tpl = s.get(PlanTemplate, plan_id)
            assert tpl is not None
            assert tpl.owner_user_id == uid1
            official = s.get(PlanTemplate, "three-split-classic")
            assert official is not None
            assert official.owner_user_id is None
    finally:
        app.dependency_overrides.clear()
        set_current_user_id(None)
        engine.dispose()

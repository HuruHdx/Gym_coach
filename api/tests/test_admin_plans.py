"""后台计划模板 CRUD 冒烟。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.auth import issue_admin_token
from app.config import settings
from app.db import get_session
from app.main import app


def _client():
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
    client = TestClient(app)
    return client, engine


def _admin_headers() -> dict[str, str]:
    # 直接签发 admin JWT，避免依赖本地 admin 密码配置
    token = issue_admin_token("admin")
    return {"Authorization": f"Bearer {token}"}


def test_admin_plan_crud_and_block_exercise():
    client, engine = _client()
    try:
        headers = _admin_headers()
        created = client.post(
            "/api/admin/plans",
            headers=headers,
            json={
                "id": "admin-test-split",
                "title": "后台测试三分化",
                "template_type": "framework",
                "days_per_week": 3,
                "muscle_tags": ["胸", "背", "腿"],
                "is_published": False,
            },
        )
        assert created.status_code == 200, created.text
        plan = created.json()
        assert plan["id"] == "admin-test-split"

        listed = client.get("/api/admin/plans", headers=headers)
        assert listed.status_code == 200
        assert any(item["id"] == "admin-test-split" for item in listed.json()["items"])

        block = client.post(
            "/api/admin/plans/admin-test-split/blocks",
            headers=headers,
            json={"title": "胸肩", "muscles": ["胸", "肩"]},
        )
        assert block.status_code == 200, block.text
        block_id = block.json()["id"]

        ex = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={
                "role": "main",
                "lock_level": "slot",
                "target_sets": 4,
                "target_reps": "8-12",
                "warmup_sets": 1,
            },
        )
        assert ex.status_code == 200, ex.text
        assert ex.json()["pending"] is True

        published = client.put(
            "/api/admin/plans/admin-test-split",
            headers=headers,
            json={"is_published": True, "sort_order": 5},
        )
        assert published.status_code == 200
        assert published.json()["is_published"] is True

        deleted = client.delete("/api/admin/plans/admin-test-split", headers=headers)
        assert deleted.status_code == 200
        assert client.get("/api/admin/plans/admin-test-split", headers=headers).status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_issue_admin_token_smoke():
    assert settings.admin_password or True
    token = issue_admin_token("admin")
    assert token.count(".") == 2


def test_merge_blocks_and_reorder_exercises():
    client, engine = _client()
    try:
        headers = _admin_headers()
        created = client.post(
            "/api/admin/plans",
            headers=headers,
            json={
                "id": "merge-plan",
                "title": "合并测试",
                "template_type": "fixed",
                "days_per_week": 2,
                "is_published": False,
            },
        )
        assert created.status_code == 200, created.text

        b1 = client.post(
            "/api/admin/plans/merge-plan/blocks",
            headers=headers,
            json={"title": "正式", "muscles": ["胸"]},
        )
        b2 = client.post(
            "/api/admin/plans/merge-plan/blocks",
            headers=headers,
            json={"title": "热身块", "muscles": ["肩"]},
        )
        assert b1.status_code == 200 and b2.status_code == 200
        main_id = b1.json()["id"]
        warm_id = b2.json()["id"]

        e_main = client.post(
            f"/api/admin/plan-blocks/{main_id}/exercises",
            headers=headers,
            json={"role": "main", "exercise_name": "卧推", "lock_level": "fixed"},
        )
        e_warm = client.post(
            f"/api/admin/plan-blocks/{warm_id}/exercises",
            headers=headers,
            json={"role": "warmup", "exercise_name": "肩环绕", "lock_level": "fixed"},
        )
        e_warm2 = client.post(
            f"/api/admin/plan-blocks/{warm_id}/exercises",
            headers=headers,
            json={"role": "warmup", "exercise_name": "猫牛", "lock_level": "fixed"},
        )
        assert e_main.status_code == 200
        assert e_warm.status_code == 200
        assert e_warm2.status_code == 200
        warm_ex_id = e_warm.json()["id"]
        warm2_ex_id = e_warm2.json()["id"]
        main_ex_id = e_main.json()["id"]

        # 同板块调序：把猫牛提到肩环绕前
        reordered = client.post(
            f"/api/admin/plan-blocks/{warm_id}/exercises/reorder",
            headers=headers,
            json={"exercise_ids": [warm2_ex_id, warm_ex_id]},
        )
        assert reordered.status_code == 200, reordered.text
        names = [x["exercise_name"] for x in reordered.json()["exercises"]]
        assert names == ["猫牛", "肩环绕"]

        # 单条改 role
        flipped = client.put(
            f"/api/admin/plan-exercises/{warm_ex_id}",
            headers=headers,
            json={"role": "main"},
        )
        assert flipped.status_code == 200
        assert flipped.json()["role"] == "main"

        # 校验：同源同目标 / 不同计划
        bad_same = client.post(
            f"/api/admin/plans/merge-plan/blocks/{main_id}/merge",
            headers=headers,
            json={"target_block_id": main_id},
        )
        assert bad_same.status_code == 400

        merged = client.post(
            f"/api/admin/plans/merge-plan/blocks/{warm_id}/merge",
            headers=headers,
            json={"target_block_id": main_id},
        )
        assert merged.status_code == 200, merged.text
        plan = merged.json()
        assert plan["block_count"] == 1
        assert len(plan["blocks"]) == 1
        block = plan["blocks"][0]
        assert block["id"] == main_id
        assert block["order_index"] == 0
        # 热身在前：猫牛(warmup) → 卧推(target main) → 肩环绕(source，已改成 main)
        assert [x["exercise_name"] for x in block["exercises"]] == ["猫牛", "卧推", "肩环绕"]
        assert block["muscles"] == ["胸", "肩"]
        assert plan["days_per_week"] == 1
        # 合并后保留原 role（肩环绕已被单条改成 main；猫牛仍 warmup）
        by_name = {x["exercise_name"]: x for x in block["exercises"]}
        assert by_name["卧推"]["role"] == "main"
        assert by_name["猫牛"]["role"] == "warmup"
        assert by_name["肩环绕"]["role"] == "main"
        assert [x["order_index"] for x in block["exercises"]] == [0, 1, 2]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_expand_warmup_blank_defaults_not_working_sets():
    """热身空组次采纳后是 1×30秒，正式空组次仍是 3×8-12。"""
    client, engine = _client()
    try:
        headers = _admin_headers()
        created = client.post(
            "/api/admin/plans",
            headers=headers,
            json={
                "id": "warmup-default-plan",
                "title": "热身兜底",
                "template_type": "fixed",
                "days_per_week": 1,
                "is_published": True,
            },
        )
        assert created.status_code == 200, created.text

        block = client.post(
            "/api/admin/plans/warmup-default-plan/blocks",
            headers=headers,
            json={"title": "推", "muscles": ["胸"]},
        )
        assert block.status_code == 200, block.text
        block_id = block.json()["id"]

        warm = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={"role": "warmup", "exercise_name": "开合跳", "lock_level": "fixed"},
        )
        kept = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={
                "role": "warmup",
                "exercise_name": "开合跳计时",
                "lock_level": "fixed",
                "target_reps": "15秒",
            },
        )
        main = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={"role": "main", "exercise_name": "卧推", "lock_level": "fixed"},
        )
        assert warm.status_code == 200, warm.text
        assert kept.status_code == 200, kept.text
        assert main.status_code == 200, main.text
        assert warm.json()["target_sets"] is None
        assert warm.json()["target_reps"] is None

        phone = "13900002222"
        client.post("/api/auth/register", json={"phone": phone, "password": "abcdef"})
        login = client.post("/api/auth/login", json={"phone": phone, "password": "abcdef"})
        assert login.status_code == 200, login.text
        user_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        expanded = client.post(
            "/api/plans/warmup-default-plan/expand",
            headers=user_headers,
            json={"block_id": block_id},
        )
        assert expanded.status_code == 200, expanded.text
        by_title = {item["title"]: item for item in expanded.json()["card"]["items"]}
        assert by_title["开合跳"]["meta"]["sets"] == 1
        assert by_title["开合跳"]["meta"]["reps"] == "30秒"
        assert "1×30秒" in by_title["开合跳"]["subtitle"]
        assert by_title["开合跳计时"]["meta"]["sets"] == 1
        assert by_title["开合跳计时"]["meta"]["reps"] == "15秒"
        assert by_title["卧推"]["meta"]["sets"] == 3
        assert by_title["卧推"]["meta"]["reps"] == "8-12"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_expand_warmup_before_main_even_if_order_index_reversed():
    """历史 order_index 把正式排在热身前时，展开今日草稿仍热身在前。"""
    client, engine = _client()
    try:
        headers = _admin_headers()
        created = client.post(
            "/api/admin/plans",
            headers=headers,
            json={
                "id": "warmup-order-plan",
                "title": "热身顺序",
                "template_type": "fixed",
                "days_per_week": 1,
                "scene_tag": "女性专项",
                "is_published": True,
            },
        )
        assert created.status_code == 200, created.text
        block = client.post(
            "/api/admin/plans/warmup-order-plan/blocks",
            headers=headers,
            json={"title": "肩臂日", "muscles": ["肩", "臂"]},
        )
        assert block.status_code == 200, block.text
        block_id = block.json()["id"]
        main = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={"role": "main", "exercise_name": "侧平举", "lock_level": "fixed", "order_index": 0},
        )
        warm = client.post(
            f"/api/admin/plan-blocks/{block_id}/exercises",
            headers=headers,
            json={"role": "warmup", "exercise_name": "肩环绕", "lock_level": "fixed", "order_index": 5},
        )
        assert main.status_code == 200 and warm.status_code == 200

        phone = "13900003333"
        client.post("/api/auth/register", json={"phone": phone, "password": "abcdef"})
        login = client.post("/api/auth/login", json={"phone": phone, "password": "abcdef"})
        assert login.status_code == 200, login.text
        user_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        expanded = client.post(
            "/api/plans/warmup-order-plan/expand",
            headers=user_headers,
            json={"block_id": block_id},
        )
        assert expanded.status_code == 200, expanded.text
        titles = [item["title"] for item in expanded.json()["card"]["items"]]
        assert titles[0] == "肩环绕"
        assert titles[-1] == "侧平举"

        listed = client.get("/api/plans", headers=user_headers)
        assert listed.status_code == 200, listed.text
        card = next(item for item in listed.json()["items"] if item["id"] == "warmup-order-plan")
        assert card["block_titles"] == ["肩臂日"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_merge_keeps_manual_days_per_week():
    client, engine = _client()
    try:
        headers = _admin_headers()
        created = client.post(
            "/api/admin/plans",
            headers=headers,
            json={
                "id": "manual-days",
                "title": "手工天数",
                "template_type": "fixed",
                "days_per_week": 5,
                "is_published": False,
            },
        )
        assert created.status_code == 200, created.text
        b1 = client.post(
            "/api/admin/plans/manual-days/blocks",
            headers=headers,
            json={"title": "正式", "muscles": ["胸"]},
        )
        b2 = client.post(
            "/api/admin/plans/manual-days/blocks",
            headers=headers,
            json={"title": "热身", "muscles": ["肩"]},
        )
        assert b1.status_code == 200 and b2.status_code == 200
        merged = client.post(
            f"/api/admin/plans/manual-days/blocks/{b2.json()['id']}/merge",
            headers=headers,
            json={"target_block_id": b1.json()["id"]},
        )
        assert merged.status_code == 200, merged.text
        assert merged.json()["days_per_week"] == 5
        assert merged.json()["blocks"][0]["muscles"] == ["胸", "肩"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_list_admin_plans_filters_scene_and_split():
    client, engine = _client()
    try:
        headers = _admin_headers()

        def _make(plan_id: str, scene: str, titles: list[str]) -> None:
            created = client.post(
                "/api/admin/plans",
                headers=headers,
                json={
                    "id": plan_id,
                    "title": plan_id,
                    "template_type": "fixed",
                    "scene_tag": scene,
                    "days_per_week": max(1, len(titles)),
                    "is_published": True,
                },
            )
            assert created.status_code == 200, created.text
            for title in titles:
                block = client.post(
                    f"/api/admin/plans/{plan_id}/blocks",
                    headers=headers,
                    json={"title": title, "muscles": ["胸"]},
                )
                assert block.status_code == 200, block.text

        _make("female-single", "女性专项", ["臀腿"])
        _make("female-multi", "女性专项", ["推日", "拉日"])
        _make("hot-multi", "热门计划", ["胸", "背"])

        multi = client.get(
            "/api/admin/plans",
            headers=headers,
            params={"scene_tag": "女性专项", "split_kind": "multi"},
        )
        assert multi.status_code == 200, multi.text
        assert [item["id"] for item in multi.json()["items"]] == ["female-multi"]

        single = client.get(
            "/api/admin/plans",
            headers=headers,
            params={"scene_tag": "女性专项", "split_kind": "single"},
        )
        assert single.status_code == 200, single.text
        assert [item["id"] for item in single.json()["items"]] == ["female-single"]

        bad = client.get("/api/admin/plans", headers=headers, params={"split_kind": "nope"})
        assert bad.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

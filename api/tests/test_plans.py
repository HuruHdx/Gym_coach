"""计划模板列表 / 详情 / 展开。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.db import get_session
from app.main import app
from app.models import PlanBlock, PlanExercise, PlanTemplate
from app.services.admin_plans import _as_str_list as admin_as_str_list
from app.services.plan_seed import ensure_plan_seeds
from app.services.plan_service import _as_str_list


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
    with Session(engine) as session:
        ensure_plan_seeds(session)
    client = TestClient(app)
    return client, engine


def _auth_headers(client: TestClient) -> dict[str, str]:
    phone = "13900001111"
    client.post("/api/auth/register", json={"phone": phone, "password": "abcdef"})
    login = client.post("/api/auth/login", json={"phone": phone, "password": "abcdef"})
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_list_and_detail_and_expand_fixed():
    client, engine = _client()
    try:
        headers = _auth_headers(client)
        listed = client.get("/api/plans", headers=headers)
        assert listed.status_code == 200
        body = listed.json()
        assert body["total"] >= 3
        ids = {item["id"] for item in body["items"]}
        assert "three-split-classic" in ids
        assert "five-split-classic" in ids
        assert "fixed-push-strength" in ids

        detail = client.get("/api/plans/fixed-push-strength", headers=headers)
        assert detail.status_code == 200
        plan = detail.json()
        assert plan["template_type"] == "fixed"
        assert plan["blocks"]
        block_id = plan["blocks"][0]["id"]

        expanded = client.post(
            "/api/plans/fixed-push-strength/expand",
            headers=headers,
            json={"block_id": block_id},
        )
        assert expanded.status_code == 200
        card = expanded.json()["card"]
        assert card["card_type"] == "training_draft"
        assert card["meta"]["plan_template_id"] == "fixed-push-strength"
        assert card["meta"]["plan_block_id"] == block_id
        assert any(it["title"] for it in card["items"])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_expand_framework_fills_slots():
    client, engine = _client()
    try:
        headers = _auth_headers(client)
        detail = client.get("/api/plans/three-split-classic", headers=headers)
        assert detail.status_code == 200
        plan = detail.json()
        block = plan["blocks"][0]
        # 详情预览就应配好动作名，不能甩空「槽位·主项」
        preview_named = [ex for ex in block["exercises"] if ex.get("exercise_name")]
        assert len(preview_named) >= 1
        assert any(ex.get("preview_filled") for ex in block["exercises"])

        expanded = client.post(
            "/api/plans/three-split-classic/expand",
            headers=headers,
            json={"block_id": block["id"]},
        )
        assert expanded.status_code == 200
        items = expanded.json()["card"]["items"]
        assert len(items) >= 3
        # 框架型应尽量填上动作，而不是全空槽
        filled = [it for it in items if it.get("selected") and it.get("title")]
        assert len(filled) >= 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_as_str_list_parses_json_text_without_splitting_chars():
    raw = '["\\u80a9\\u80db\\u4e0b\\u6c89", "手肘微屈"]'
    assert list(raw)[0] == "["
    parsed = ["肩胛下沉", "手肘微屈"]
    assert _as_str_list(raw) == parsed
    assert admin_as_str_list(raw) == parsed
    # 双重编码：loads 一次仍是字符串，不能按字符拆开
    assert _as_str_list(json.dumps(raw)) == ["肩胛下沉", "手肘微屈"]
    assert _as_str_list(["已经是列表"]) == ["已经是列表"]
    assert _as_str_list(None) == []
    assert _as_str_list("[]") == []


def test_plan_row_public_for_unbound_exercise():
    client, engine = _client()
    try:
        headers = _auth_headers(client)
        with Session(engine) as session:
            tpl = PlanTemplate(
                id="row-public",
                title="仅本计划",
                template_type="fixed",
                is_published=True,
                days_per_week=1,
            )
            hidden = PlanTemplate(
                id="row-hidden",
                title="未发布",
                template_type="fixed",
                is_published=False,
                days_per_week=1,
            )
            session.add(tpl)
            session.add(hidden)
            session.commit()
            block = PlanBlock(template_id=tpl.id, order_index=0, title="肩", muscles=["肩"])
            hidden_block = PlanBlock(
                template_id=hidden.id, order_index=0, title="胸", muscles=["胸"]
            )
            session.add(block)
            session.add(hidden_block)
            session.commit()
            session.refresh(block)
            session.refresh(hidden_block)
            row = PlanExercise(
                block_id=block.id,
                exercise_id=None,
                exercise_name="弹力带侧平举",
                role="isolation",
                target_muscle="肩",
                demo_url="/static/plans/demo.mp4",
                highlight_url="/static/plans/teach.mp4",
                note="慢放",
                cues_zh=["肩胛下沉"],
                common_mistakes_zh=["耸肩"],
            )
            hidden_row = PlanExercise(
                block_id=hidden_block.id,
                exercise_name="未发布动作",
                role="main",
            )
            session.add(row)
            session.add(hidden_row)
            session.commit()
            session.refresh(row)
            session.refresh(hidden_row)
            # 模拟 Postgres TEXT 列：ORM 读回仍是 JSON 字符串
            row.cues_zh = '["\\u80a9\\u80db\\u4e0b\\u6c89", "手肘微屈"]'
            row.common_mistakes_zh = '["耸肩"]'
            session.add(row)
            session.commit()
            row_id = row.id
            hidden_id = hidden_row.id

        got = client.get(f"/api/plans/exercises/{row_id}", headers=headers)
        assert got.status_code == 200
        body = got.json()
        assert body["exercise_id"] is None
        assert body["exercise_name"] == "弹力带侧平举"
        assert body["target_muscle"] == "肩"
        assert body["role"] == "isolation"
        assert body["role_label"] == "孤立"
        assert body["demo_url"] == "/static/plans/demo.mp4"
        assert body["highlight_url"] == "/static/plans/teach.mp4"
        assert body["note"] == "慢放"
        assert body["cues_zh"] == ["肩胛下沉", "手肘微屈"]
        assert body["cues_zh"][0] != "["
        assert body["common_mistakes_zh"] == ["耸肩"]

        missing = client.get("/api/plans/exercises/999999", headers=headers)
        assert missing.status_code == 404
        unpublished = client.get(f"/api/plans/exercises/{hidden_id}", headers=headers)
        assert unpublished.status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

"""C1 · 身体围度 / 目标体重 / 体脂落库与按需 AI 回流 L0 确定性单测。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.auth import AuthContext, bind_auth
from app.brain.memory import (
    Intent,
    format_profile_for_llm,
    profile_should_include_body_metrics,
)
from app.brain.replay_fixture import profile_to_replay
from app.db import get_session
from app.main import app
from app.models import BodyMeasurement, Experience, Goal, Profile, utcnow


def _mem_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def test_body_metrics_crud_last_non_null_merge_and_idor():
    eng = _mem_engine()
    with Session(eng) as s:
        s.add(Profile(user_id=1, goal=Goal.CUT, experience=Experience.INTERMEDIATE, weight_kg=75.0))
        s.add(Profile(user_id=2, goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=65.0))
        s.commit()

    def _override_session():
        with Session(eng) as s:
            yield s

    active_uid = [1]
    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=active_uid[0])
    try:
        client = TestClient(app)

        # 1. PATCH /api/profile 更新目标体重
        r = client.patch("/api/profile", json={"target_weight_kg": 70.0})
        assert r.status_code == 200
        assert r.json()["target_weight_kg"] == 70.0

        # 2. 记录第 1 条快照：胸围 + 腰围 + 体脂
        t1 = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        r1 = client.post(
            "/api/profile/body-metrics",
            json={
                "measured_at": t1,
                "body_fat_pct": 18.2,
                "body_fat_source": "manual",
                "measurements": {"chest": 98.5, "waist": 83.0, "arm_left": 35.0},
            },
        )
        assert r1.status_code == 200, r1.text
        id1 = r1.json()["id"]

        # 3. 记录第 2 条快照：仅单记腰围 → Last-Non-Null Merge 不能冲空 chest / arm_left / body_fat
        t2 = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        r2 = client.post(
            "/api/profile/body-metrics",
            json={
                "measured_at": t2,
                "measurements": {"waist": 81.2},
            },
        )
        assert r2.status_code == 200, r2.text
        id2 = r2.json()["id"]

        got = client.get("/api/profile/body-metrics").json()
        assert got["target_weight_kg"] == 70.0
        assert got["latest_body_fat_pct"] == 18.2
        assert got["latest_body_fat_source"] == "manual"
        assert got["latest_measurements"]["waist"] == 81.2
        assert got["latest_measurements"]["chest"] == 98.5
        assert got["latest_measurements"]["arm_left"] == 35.0
        assert len(got["items"]) == 2

        # 4. 跨用户删除 404（IDOR 防护）
        active_uid[0] = 2
        assert client.delete(f"/api/profile/body-metrics/{id2}").status_code == 404

        # 5. 本人删除第 2 条后，waist 回退到第 1 条的 83.0
        active_uid[0] = 1
        assert client.delete(f"/api/profile/body-metrics/{id2}").status_code == 200
        after_del = client.get("/api/profile/body-metrics").json()
        assert after_del["latest_measurements"]["waist"] == 83.0
        assert len(after_del["items"]) == 1
        assert after_del["items"][0]["id"] == id1

        # 6. 清空目标体重
        r_clear = client.patch("/api/profile", json={"target_weight_kg": None})
        assert r_clear.status_code == 200
        assert r_clear.json()["target_weight_kg"] is None
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(bind_auth, None)


def test_body_metrics_validation_and_import_idempotent():
    eng = _mem_engine()
    with Session(eng) as s:
        s.add(Profile(user_id=3, goal=Goal.CUT, experience=Experience.NOVICE, weight_kg=72.0))
        s.commit()

    def _override_session():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=3)
    try:
        client = TestClient(app)
        # 非法数值 / 白名单外键 / 空快照均 422
        assert client.post("/api/profile/body-metrics", json={"measurements": {}}).status_code == 422
        assert (
            client.post("/api/profile/body-metrics", json={"measurements": {"unknown_key": 80}}).status_code
            == 422
        )
        assert (
            client.post("/api/profile/body-metrics", json={"measurements": {"waist": 350}}).status_code
            == 422
        )
        assert client.post("/api/profile/body-metrics", json={"body_fat_pct": 1.5}).status_code == 422

        payload = {
            "target_weight_kg": 66.5,
            "body_fat_pct": 16.5,
            "body_fat_estimated": True,
            "entries": [
                {"key": "waist", "value": 80.5, "recorded_at": "2026-12-20T08:00:00Z"},
                {"key": "chest", "value": 96.0, "recorded_at": "2026-12-20T08:00:00Z"},
                {"key": "body_fat", "value": 16.5, "recorded_at": "2026-12-21T08:00:00Z"},
            ],
        }
        r_imp1 = client.post("/api/profile/body-metrics/import", json=payload)
        assert r_imp1.status_code == 200, r_imp1.text
        d1 = r_imp1.json()
        assert d1["target_weight_kg"] == 66.5
        assert d1["latest_body_fat_pct"] == 16.5
        assert d1["latest_body_fat_source"] == "navy"
        assert d1["latest_measurements"]["waist"] == 80.5
        assert d1["latest_measurements"]["chest"] == 96.0
        assert len(d1["items"]) == 2  # 同时间戳聚合为 1 条

        # 幂等重复导入：条数不变
        r_imp2 = client.post("/api/profile/body-metrics/import", json=payload)
        assert r_imp2.status_code == 200
        assert len(r_imp2.json()["items"]) == 2
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(bind_auth, None)


def test_ai_context_injection_ttl_and_zero_drift():
    eng = _mem_engine()
    now = utcnow()
    with Session(eng) as s:
        p_empty = Profile(
            user_id=10,
            goal=Goal.BULK,
            experience=Experience.INTERMEDIATE,
            weight_kg=75.0,
            days_per_week=4,
        )
        p_rich = Profile(
            user_id=11,
            goal=Goal.CUT,
            experience=Experience.INTERMEDIATE,
            weight_kg=78.0,
            target_weight_kg=72.0,
            days_per_week=4,
        )
        s.add(p_empty)
        s.add(p_rich)
        # 用户 11：新鲜体脂（10天前）+ 两条新鲜腰围（20天前 83 → 5天前 81）+ 其余围度（胸/臂/腿）
        s.add(
            BodyMeasurement(
                user_id=11,
                measured_at=now - timedelta(days=20),
                measurements_json={"waist": 83.0, "chest": 100.0, "arm_left": 37.0, "thigh_left": 58.0},
            )
        )
        s.add(
            BodyMeasurement(
                user_id=11,
                measured_at=now - timedelta(days=10),
                body_fat_pct=16.8,
                body_fat_source="manual",
                measurements_json={},
            )
        )
        s.add(
            BodyMeasurement(
                user_id=11,
                measured_at=now - timedelta(days=5),
                measurements_json={"waist": 81.0},
            )
        )
        # 用户 12：超过 30 天的陈旧体脂/腰围（45 天前），必须自动静默降级
        p_stale = Profile(
            user_id=12,
            goal=Goal.CUT,
            experience=Experience.NOVICE,
            weight_kg=80.0,
            target_weight_kg=74.0,
            days_per_week=3,
        )
        s.add(p_stale)
        s.add(
            BodyMeasurement(
                user_id=12,
                measured_at=now - timedelta(days=45),
                body_fat_pct=24.0,
                body_fat_source="manual",
                measurements_json={"waist": 90.0},
            )
        )
        s.commit()

        # 1. 意图门禁：纯排课不注；营养/决策/分析才注
        plan_intent = Intent(expert="training", muscles=["胸"], params={"topic": "plan", "domain": "training"})
        decide_intent = Intent(expert="training", muscles=[], params={"topic": "qa", "qa_kind": "decide"})
        nut_intent = Intent(expert="nutrition", muscles=[], params={"topic": "qa", "domain": "nutrition"})
        assert profile_should_include_body_metrics(plan_intent) is False
        assert profile_should_include_body_metrics(decide_intent) is True
        assert profile_should_include_body_metrics(nut_intent) is True

        # 2. 未填字段的存量用户：include_body_metrics=True 与 False 输出一字节不差（存量 75 题 0 波动）
        base_txt = format_profile_for_llm(p_empty, session=s, include_nutrition=False, include_body_metrics=False)
        with_flag_txt = format_profile_for_llm(p_empty, session=s, include_nutrition=False, include_body_metrics=True)
        assert base_txt == with_flag_txt

        # 3. 营养/决策注入目标体重 + 新鲜体脂 + 腰围趋势，且不泄漏其余 10 项围度
        rich_txt = format_profile_for_llm(p_rich, session=s, include_nutrition=False, include_body_metrics=True)
        assert "目标体重：72kg" in rich_txt
        assert "最近体脂：16.8%（10天前）" in rich_txt
        assert "近期腰围：83→81cm" in rich_txt
        assert "胸围" not in rich_txt and "100" not in rich_txt
        assert "37" not in rich_txt and "58" not in rich_txt

        # 4. 普通排课（include_body_metrics=False）：已填目标体重常驻档案，但体脂/腰围不注入
        plan_txt = format_profile_for_llm(p_rich, session=s, include_nutrition=False, include_body_metrics=False)
        assert "目标体重：72kg" in plan_txt
        assert "最近体脂" not in plan_txt
        assert "近期腰围" not in plan_txt

        # 5. 超 30 天体脂/腰围静默降级，仅保留目标体重
        stale_txt = format_profile_for_llm(p_stale, session=s, include_nutrition=False, include_body_metrics=True)
        assert "目标体重：74kg" in stale_txt
        assert "最近体脂" not in stale_txt
        assert "近期腰围" not in stale_txt

        # 6. replay_fixture 透传 target_weight_kg
        snap = profile_to_replay(p_rich)
        assert snap is not None and snap["target_weight_kg"] == 72.0

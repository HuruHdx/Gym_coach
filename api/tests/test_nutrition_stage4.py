"""二期营养 · 阶段 4：后台食物库 CRUD + 周期报告饮食静默边界。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from io import BytesIO

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.auth import AuthContext, bind_auth, issue_access_token, issue_admin_token, require_admin
from app.db import get_session
from app.main import app
from app.models import Experience, Food, Goal, MealEntry, Profile, TrainingSession, TrainingSetLog
from app.services import nutrition_service as nsvc
from app.services import report_service
from app.tenancy import set_current_user_id
from app.time_utils import today_cn


def _mem_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def _client(eng, *, uid: int | None = 1, admin: bool = False):
    def _override_session():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    if admin:
        app.dependency_overrides.pop(bind_auth, None)
        # require_admin 走真实 JWT
    else:
        app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=uid)
    return TestClient(app)


def _cleanup():
    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(bind_auth, None)
    app.dependency_overrides.pop(require_admin, None)
    nsvc.reload_foods_cache(None)
    set_current_user_id(None)


def _admin_h() -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_admin_token('admin')}"}


def _user_h(uid: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(uid)}"}


def _seed_food(
    s: Session,
    *,
    name: str = "测试鸡胸",
    code: str = "T001",
    category: str = "肉蛋水产",
    is_core: bool = True,
    is_customized: bool = False,
    source: str = "cn_v6",
    kcal: float = 133.0,
) -> Food:
    food = Food(
        food_code=code,
        name_zh=name,
        aliases=["鸡胸"],
        category=category,
        cook_state="raw",
        kcal=kcal,
        protein_g=19.4,
        carb_g=2.5,
        fat_g=5.0,
        is_core=is_core,
        icon_key="cut_of_meat",
        source=source,
        is_customized=is_customized,
    )
    s.add(food)
    s.commit()
    s.refresh(food)
    return food


def _png_bytes() -> bytes:
    # 1x1 PNG
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def _jpeg_bytes() -> bytes:
    return (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t"
        b"\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a"
        b"\x1f\x1e\x1d\x1a\x1c\x1c $.\' \",#\x1c\x1c(7),01444\x1f\'9=82<.342"
        b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
        b"\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\x00\x00\x00\x00\x08"
        b"\xff\xc4\x00\x14\x10\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\x00\x00\x00\x00\x00"
        b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00\x7f\x00\xff\xd9"
    )


def _webp_bytes() -> bytes:
    # 最小 RIFF/WEBP 头（魔数校验足够）
    return b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def _seed_done_session(db: Session, *, uid: int, days_ago: int, label: str = "胸训") -> None:
    today = today_cn()
    sess = TrainingSession(
        user_id=uid,
        session_date=today - timedelta(days=days_ago),
        split_label=label,
        source="adopted",
        status="done",
        duration_minutes=40,
    )
    db.add(sess)
    db.flush()
    db.add(
        TrainingSetLog(
            session_id=sess.id or 0,
            exercise_name="杠铃卧推",
            muscle="胸",
            exercise_order=1,
            set_index=1,
            target_reps="8-10",
            target_weight=60.0,
            actual_weight=60.0,
            actual_reps=8,
            completed=True,
            is_warmup=False,
        )
    )
    db.commit()


def _seed_meal(db: Session, *, uid: int, days_ago: int, kcal: float = 1800.0, food_id: int | None = None) -> MealEntry:
    log_date = (today_cn() - timedelta(days=days_ago)).isoformat()
    e = MealEntry(
        user_id=uid,
        log_date=log_date,
        meal_type="lunch",
        food_id=food_id,
        food_name="测试餐",
        grams=200.0,
        kcal=kcal,
        protein_g=120.0,
        carb_g=180.0,
        fat_g=50.0,
        source="manual",
    )
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


# ---------- 后台鉴权 ----------


def test_admin_foods_auth_rejects_anonymous_and_user():
    eng = _mem_engine()
    client = _client(eng, admin=True)
    try:
        bare = client.get("/api/admin/foods")
        assert bare.status_code == 401

        user_tok = issue_access_token(1)
        user_r = client.get("/api/admin/foods", headers={"Authorization": f"Bearer {user_tok}"})
        assert user_r.status_code in (401, 403)
    finally:
        _cleanup()
        eng.dispose()


# ---------- 列表筛选 / CRUD / 热生效 / 快照 ----------


def test_admin_foods_list_scope_create_patch_and_public_hot_reload():
    eng = _mem_engine()
    client = _client(eng, uid=1)
    try:
        with Session(eng) as s:
            _seed_food(s, name="核心米饭", code="C001", category="主食谷薯", is_core=True)
            _seed_food(s, name="扩展燕麦", code="E001", category="主食谷薯", is_core=False)
            _seed_food(
                s,
                name="旧自定义",
                code="X001",
                category="饮品补剂",
                is_core=False,
                is_customized=True,
                source="admin_custom",
                kcal=50,
            )
            nsvc.reload_foods_cache(s)

        h = _admin_h()
        listed = client.get("/api/admin/foods?scope=all&page=1&page_size=30", headers=h)
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["counts"]["all"] == 3
        assert body["counts"]["core"] == 1
        assert body["counts"]["extended"] == 2
        assert body["counts"]["custom"] >= 1
        assert "主食谷薯" in body["categories"]

        core = client.get("/api/admin/foods?scope=core", headers=h).json()
        assert core["total"] == 1
        assert core["items"][0]["is_core"] is True

        custom = client.get("/api/admin/foods?scope=custom", headers=h).json()
        assert custom["total"] >= 1
        assert all(it["is_customized"] or it["source"] == "admin_custom" for it in custom["items"])

        created = client.post(
            "/api/admin/foods",
            headers=h,
            json={
                "name_zh": "后台自建蛋白棒",
                "aliases": ["蛋白条"],
                "category": "饮品补剂",
                "cook_state": "ready",
                "kcal": 380,
                "protein_g": 30,
                "carb_g": 25,
                "fat_g": 12,
                "is_core": True,
                "servings": [{"unit": "根", "grams": 55, "hint": "1根"}],
            },
        )
        assert created.status_code == 200, created.text
        item = created.json()
        assert item["source"] == "admin_custom"
        assert item["is_customized"] is True
        assert item["food_code"].startswith("custom_")
        assert item["servings"][0]["grams"] == 55
        food_id = item["id"]

        # 公开食物库立即读到
        pub = client.get("/api/nutrition/foods?q=后台自建蛋白棒")
        assert pub.status_code == 200
        assert any(x["id"] == food_id for x in pub.json()["items"])

        # 记一笔历史流水
        with Session(eng) as s:
            entry = _seed_meal(s, uid=1, days_ago=0, kcal=200.0, food_id=food_id)
            snap_kcal = entry.kcal
            entry_id = entry.id

        patched = client.patch(
            f"/api/admin/foods/{food_id}",
            headers=h,
            json={"kcal": 999, "name_zh": "后台自建蛋白棒Pro"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["kcal"] == 999
        assert patched.json()["is_customized"] is True

        pub2 = client.get(f"/api/nutrition/foods/{food_id}")
        assert pub2.status_code == 200
        assert pub2.json()["kcal"] == 999
        assert pub2.json()["name_zh"] == "后台自建蛋白棒Pro"

        # 历史快照不变
        with Session(eng) as s:
            again = s.get(MealEntry, entry_id)
            assert again is not None
            assert again.kcal == snap_kcal
    finally:
        _cleanup()
        eng.dispose()


def test_admin_foods_image_magic_upload_and_delete():
    eng = _mem_engine()
    client = _client(eng, uid=1)
    try:
        with Session(eng) as s:
            food = _seed_food(s, name="可上传图", code="IMG1", source="admin_custom", is_customized=True)
            food_id = food.id
            nsvc.reload_foods_cache(s)

        h = _admin_h()
        # 伪造非图片
        bad = client.post(
            f"/api/admin/foods/{food_id}/image",
            headers=h,
            files={"file": ("fake.png", BytesIO(b"not-an-image"), "image/png")},
        )
        assert bad.status_code == 400

        for name, data, mime in (
            ("a.png", _png_bytes(), "image/png"),
            ("b.jpg", _jpeg_bytes(), "image/jpeg"),
            ("c.webp", _webp_bytes(), "image/webp"),
        ):
            ok = client.post(
                f"/api/admin/foods/{food_id}/image",
                headers=h,
                files={"file": (name, BytesIO(data), mime)},
            )
            assert ok.status_code == 200, ok.text
            body = ok.json()
            assert body["custom_image_url"]
            assert body["is_customized"] is True
            assert body["icon_url"] == body["custom_image_url"]

        deleted = client.delete(f"/api/admin/foods/{food_id}/image", headers=h)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["custom_image_url"] is None
        assert deleted.json()["icon_url"].startswith("/foods/3d/")
    finally:
        _cleanup()
        eng.dispose()


def test_admin_foods_delete_seed_forbidden_but_custom_ok_keeps_snapshot():
    eng = _mem_engine()
    client = _client(eng, uid=1)
    try:
        with Session(eng) as s:
            seed = _seed_food(s, name="国标种子", code="CN001", source="cn_v6", is_customized=False)
            custom = _seed_food(
                s,
                name="可删自建",
                code="custom_deadbeef",
                source="admin_custom",
                is_customized=True,
                is_core=True,
            )
            entry = _seed_meal(s, uid=1, days_ago=1, kcal=350.0, food_id=custom.id)
            entry_id = entry.id
            snap = (entry.food_name, entry.kcal, entry.protein_g)
            seed_id, custom_id = seed.id, custom.id
            nsvc.reload_foods_cache(s)

        h = _admin_h()
        refuse = client.delete(f"/api/admin/foods/{seed_id}", headers=h)
        assert refuse.status_code == 400

        ok = client.delete(f"/api/admin/foods/{custom_id}", headers=h)
        assert ok.status_code == 200, ok.text

        with Session(eng) as s:
            assert s.get(Food, custom_id) is None
            assert s.get(Food, seed_id) is not None
            e = s.get(MealEntry, entry_id)
            assert e is not None
            assert e.food_id is None
            assert (e.food_name, e.kcal, e.protein_g) == snap
    finally:
        _cleanup()
        eng.dispose()


# ---------- 周期报告饮食边界 ----------


def test_period_report_nutrition_silent_under_3_days(monkeypatch):
    monkeypatch.setattr(report_service, "get_llm", lambda: None)

    async def _run(days: int) -> None:
        eng = _mem_engine()
        try:
            with Session(eng) as db:
                db.add(
                    Profile(
                        user_id=1,
                        goal=Goal.BULK,
                        experience=Experience.INTERMEDIATE,
                        weight_kg=75,
                        height_cm=178,
                        gender="男",
                        birth_date="1995-01-01",
                        activity_level="moderate",
                        days_per_week=4,
                        calorie_target=2200,
                        protein_target_g=150,
                    )
                )
                db.commit()
                for i in range(3):
                    _seed_done_session(db, uid=1, days_ago=i, label=f"训{i}")
                for i in range(days):
                    _seed_meal(db, uid=1, days_ago=i, kcal=2000.0)

                set_current_user_id(1)
                captured: dict[str, str] = {}

                class _CapLLM:
                    async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
                        captured["system"] = system
                        captured["user"] = user
                        return {
                            "headline": "节奏不错",
                            "volume_comment": "三场都完成了",
                            "balance_comment": "胸背腿都有",
                            "progress_comment": "负荷起步稳妥",
                            "next_period_focus": "继续记录体感",
                            "nutrition_comment": "不该出现",
                        }

                monkeypatch.setattr(report_service, "get_llm", lambda: _CapLLM())
                report = await report_service.get_or_build_period_report(
                    db, period="week", offset=0, sync_ai=True
                )
                assert report["nutrition"] is None
                assert "饮食" not in captured.get("user", "")
                assert "【本周期饮食概况】" not in captured.get("user", "")
                assert "未记录" not in captured.get("user", "")
                assert report["ai_summary"].get("nutrition_comment") is None
        finally:
            set_current_user_id(None)
            eng.dispose()

    asyncio.run(_run(0))
    asyncio.run(_run(2))


def test_period_report_nutrition_aggregates_from_3_days(monkeypatch):
    captured: dict[str, str] = {}

    class _CapLLM:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            captured["system"] = system
            captured["user"] = user
            return {
                "headline": "训练与饮食都稳",
                "volume_comment": "本周三场节奏好",
                "balance_comment": "部位覆盖均衡",
                "progress_comment": "卧推负荷清晰",
                "next_period_focus": "记录体感再小幅加",
                "nutrition_comment": "日均热量贴近目标，蛋白执行不错，继续稳住即可。",
            }

    monkeypatch.setattr(report_service, "get_llm", lambda: _CapLLM())

    async def _run() -> None:
        eng = _mem_engine()
        try:
            with Session(eng) as db:
                db.add(
                    Profile(
                        user_id=1,
                        goal=Goal.CUT,
                        experience=Experience.INTERMEDIATE,
                        weight_kg=70,
                        height_cm=175,
                        gender="男",
                        birth_date="1994-06-01",
                        activity_level="moderate",
                        days_per_week=4,
                        calorie_target=2000,
                        protein_target_g=140,
                        custom_calorie_target=2000,
                        custom_protein_target_g=140,
                    )
                )
                db.commit()
                for i in range(3):
                    _seed_done_session(db, uid=1, days_ago=i)
                # 三天都落在目标 ±15%（2000±300）
                _seed_meal(db, uid=1, days_ago=0, kcal=1900.0)
                _seed_meal(db, uid=1, days_ago=1, kcal=2100.0)
                _seed_meal(db, uid=1, days_ago=2, kcal=2000.0)

                set_current_user_id(1)
                report = await report_service.get_or_build_period_report(
                    db, period="week", offset=0, sync_ai=True
                )
                nutri = report["nutrition"]
                assert nutri is not None
                assert nutri["recorded_days"] == 3
                assert nutri["period_days"] == 7
                assert nutri["avg_kcal"] == 2000
                assert abs(float(nutri["avg_protein_g"]) - 120.0) < 0.01
                assert nutri["calorie_target"] == 2000
                assert nutri["target_hit_rate_pct"] == 100

                assert "【本周期饮食概况】" in captured["user"]
                assert "日均热量 2000 kcal" in captured["user"]
                assert "未记录饮食" not in captured["user"]
                assert "nutrition_comment" in captured["system"]
                assert report["ai_summary"]["nutrition_comment"]
                assert "黑话" not in (report["ai_summary"]["nutrition_comment"] or "")
        finally:
            set_current_user_id(None)
            eng.dispose()

    asyncio.run(_run())


def test_report_system_prompt_nutrition_gate():
    prompt = report_service.REPORT_SYSTEM_PROMPT
    assert "【本周期饮食概况】" in prompt
    assert "nutrition_comment" in prompt
    assert "禁黑话" in prompt or "禁" in prompt

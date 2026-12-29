"""二期营养 · 阶段 2A L0 确定性单测（种子 / 搜索 / 记餐快照 / IDOR / 边界）。"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, col, create_engine, select

from app.auth import AuthContext, bind_auth
from app.db import get_session, seed_foods_from_json
from app.main import app
from app.models import Experience, Food, Goal, MealEntry, Profile, WaterLog, utcnow
from app.services import nutrition_service as nsvc
from app.time_utils import today_cn


def _mem_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def _client(eng, uid: int):
    def _override_session():
        with Session(eng) as s:
            yield s

    active = [uid]
    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=active[0])
    return TestClient(app), active


def _cleanup():
    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(bind_auth, None)
    nsvc.reload_foods_cache(None)


# ---------- 1. 种子库幂等 ----------


def _seed_item_count() -> int:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "assets" / "foods_seed.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    return len(items)


def test_seed_foods_idempotent_and_respects_customized():
    eng = _mem_engine()
    expected = _seed_item_count()
    assert expected >= 1802  # 含 C136–C145 等高频补种
    with Session(eng) as s:
        r1 = seed_foods_from_json(s)
        assert r1["inserted"] == expected
        assert r1["total"] == expected
        core = s.exec(select(Food).where(Food.is_core == True)).all()  # noqa: E712
        assert len(core) >= 318

        # 新增高频条目已落库
        for code, name in (
            ("C136", "蓝莓"),
            ("C137", "牛油果"),
            ("C138", "水煮鸡蛋"),
            ("C139", "即食燕麦片"),
        ):
            row = s.exec(select(Food).where(Food.food_code == code)).first()
            assert row is not None and row.name_zh == name

        r2 = seed_foods_from_json(s)
        assert r2["inserted"] == 0
        assert r2["updated"] == 0  # 二次调用字段无差异 → 0 次 DB 写入
        assert s.exec(select(Food)).all().__len__() == expected

        food = s.exec(select(Food).where(Food.name_zh.contains("鸡胸"))).first()
        assert food is not None
        original_kcal = food.kcal
        food.kcal = original_kcal + 99
        food.is_customized = True
        s.add(food)
        s.commit()
        food_code = food.food_code

        r3 = seed_foods_from_json(s)
        assert r3["inserted"] == 0
        assert r3["updated"] == 0
        assert r3["skipped_customized"] >= 1
        again = s.exec(select(Food).where(Food.food_code == food_code)).first()
        assert again is not None
        assert again.kcal == original_kcal + 99
        assert again.is_customized is True

        # 非定制行字段被改脏后，再跑种子应只更新该行
        dirty = s.exec(
            select(Food).where(Food.is_customized == False, Food.food_code != food_code)  # noqa: E712
        ).first()
        assert dirty is not None
        seed_kcal = float(dirty.kcal)
        dirty_code = dirty.food_code
        dirty.kcal = seed_kcal + 1
        s.add(dirty)
        s.commit()
        r4 = seed_foods_from_json(s)
        assert r4["inserted"] == 0
        assert r4["updated"] == 1
        fixed = s.exec(select(Food).where(Food.food_code == dirty_code)).first()
        assert fixed is not None
        assert abs(float(fixed.kcal) - seed_kcal) < 1e-6
        r5 = seed_foods_from_json(s)
        assert r5["inserted"] == 0 and r5["updated"] == 0

        # 增量补插：删掉一条后再跑种子应只补回该 food_code，不覆盖手工行
        berry = s.exec(select(Food).where(Food.food_code == "C136")).first()
        assert berry is not None
        s.delete(berry)
        s.commit()
        r6 = seed_foods_from_json(s)
        assert r6["inserted"] == 1
        assert r6["skipped_customized"] >= 1
        restored = s.exec(select(Food).where(Food.food_code == "C136")).first()
        assert restored is not None and restored.name_zh == "蓝莓"
        still_custom = s.exec(select(Food).where(Food.food_code == food_code)).first()
        assert still_custom is not None
        assert still_custom.kcal == original_kcal + 99


# ---------- 2. 搜索排序 ----------


def test_food_search_ranking_core_and_aliases():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)

    client, _ = _client(eng, 1)
    try:
        with Session(eng) as s:
            s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE))
            s.commit()

        # 新补插高频食物：缓存热清后立即可搜
        for q, code in (("蓝莓", "C136"), ("牛油果", "C137")):
            hit = client.get("/api/nutrition/foods", params={"q": q, "limit": 5})
            assert hit.status_code == 200, hit.text
            names = [i["name_zh"] for i in hit.json()["items"]]
            codes = [i["food_code"] for i in hit.json()["items"]]
            assert q in names and code in codes

        queries = ["鸡胸肉", "红薯", "米饭", "蛋白粉", "番茄炒蛋", "香蕉", "酸奶"]
        for q in queries:
            r = client.get("/api/nutrition/foods", params={"q": q, "limit": 5})
            assert r.status_code == 200, r.text
            items = r.json()["items"]
            assert items, f"no hit for {q}"
            top3 = [x["name_zh"] for x in items[:3]]
            # Top1～3 须能看到查询词（名或别名命中后的核心品）
            blob = " ".join(top3)
            assert any(q in (it["name_zh"] + " " + " ".join(it.get("aliases") or [])) for it in items[:3]) or q in blob, (
                f"{q} not in top3: {top3}"
            )
            # 有命中时核心应置顶（同词多个命中）
            if len(items) >= 2 and items[0]["is_core"] is False:
                # 允许唯一命中非核心；多命中时第一应为核心
                if any(x["is_core"] for x in items):
                    assert items[0]["is_core"], f"{q} core not topped: {top3}"
            assert items[0]["icon_url"].startswith("/foods/3d/") or items[0].get("custom_image_url")
    finally:
        _cleanup()


# ---------- 3. 餐食全链路 + 快照隔离 ----------


def test_meal_entries_batch_idempotent_patch_delete_snapshot():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        s.add(
            Profile(
                user_id=1,
                goal=Goal.CUT,
                experience=Experience.INTERMEDIATE,
                gender="男",
                birth_date="1995-06-15",
                height_cm=175,
                weight_kg=75,
                days_per_week=4,
            )
        )
        s.commit()
        food = s.exec(select(Food).where(Food.name_zh == "鸡胸肉（生）")).first()
        if food is None:
            food = s.exec(select(Food).where(col(Food.name_zh).contains("鸡胸肉"))).first()
        assert food is not None
        food_id = food.id
        food_kcal_per_100 = float(food.kcal)

    client, _ = _client(eng, 1)
    try:
        today = today_cn().isoformat()
        body = {
            "log_date": today,
            "client_batch_id": "batch-test-001",
            "items": [
                {"meal_type": "lunch", "food_id": food_id, "grams": 150},
                {
                    "meal_type": "lunch",
                    "food_name": "自制沙拉",
                    "grams": 200,
                    "kcal": 180,
                    "protein_g": 12,
                    "carb_g": 10,
                    "fat_g": 8,
                },
            ],
        }
        r1 = client.post("/api/nutrition/entries/batch", json=body)
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["idempotent"] is False
        assert len(d1["entries"]) == 2
        entry_a = d1["entries"][0]
        entry_b = d1["entries"][1]
        expected_kcal = round(food_kcal_per_100 * 1.5, 2)
        assert abs(entry_a["kcal"] - expected_kcal) < 0.02
        snap_kcal = entry_a["kcal"]
        snap_protein = entry_a["protein_g"]
        assert entry_a.get("food_id") is not None
        assert isinstance(entry_a.get("icon_url"), str) and entry_a["icon_url"]

        # 幂等：同 client_batch_id 不双记
        r2 = client.post("/api/nutrition/entries/batch", json=body)
        assert r2.status_code == 200
        assert r2.json()["idempotent"] is True
        assert len(r2.json()["entries"]) == 2

        day = client.get("/api/nutrition/day").json()
        assert day["consumed"]["kcal"] > 0
        assert len(day["meals"]) == 4
        lunch = next(m for m in day["meals"] if m["meal_type"] == "lunch")
        assert len(lunch["entries"]) == 2
        catalog_lunch = next(e for e in lunch["entries"] if e.get("food_id") is not None)
        assert isinstance(catalog_lunch.get("icon_url"), str) and catalog_lunch["icon_url"]

        # 改克数按快照比例
        r_patch = client.patch(
            f"/api/nutrition/entries/{entry_a['id']}",
            json={"grams": 300},
        )
        assert r_patch.status_code == 200, r_patch.text
        patched = r_patch.json()
        assert patched["grams"] == 300
        assert abs(patched["kcal"] - snap_kcal * 2) < 0.05
        assert abs(patched["protein_g"] - snap_protein * 2) < 0.05

        # 快照隔离：改 foods 热量后历史不变，再改克数仍按原快照比例
        with Session(eng) as s:
            f = s.get(Food, food_id)
            assert f is not None
            f.kcal = float(f.kcal) + 500
            s.add(f)
            s.commit()
            nsvc.reload_foods_cache(s)

        with Session(eng) as s:
            hist = s.get(MealEntry, entry_a["id"])
            assert hist is not None
            # 当前已是 300g 的快照值
            before = hist.kcal
            # 再改回 150g，应按当前条目快照（300g→150g = 半）
            pass

        r_patch2 = client.patch(
            f"/api/nutrition/entries/{entry_a['id']}",
            json={"grams": 150},
        )
        assert r_patch2.status_code == 200
        back = r_patch2.json()
        assert abs(back["kcal"] - snap_kcal) < 0.05  # 回到原 150g 快照，不受 foods+500 影响

        # 删除自定义那条
        assert client.delete(f"/api/nutrition/entries/{entry_b['id']}").status_code == 200
        day2 = client.get("/api/nutrition/day").json()
        lunch2 = next(m for m in day2["meals"] if m["meal_type"] == "lunch")
        assert len(lunch2["entries"]) == 1
    finally:
        _cleanup()


# ---------- 4. IDOR ----------


def test_nutrition_idor_isolation():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
        s.add(Profile(user_id=2, goal=Goal.CUT, experience=Experience.NOVICE, weight_kg=60))
        s.commit()
        food = s.exec(select(Food).where(col(Food.is_core) == True)).first()  # noqa: E712
        assert food is not None
        food_id = food.id

    client, active = _client(eng, 1)
    try:
        r = client.post(
            "/api/nutrition/entries/batch",
            json={"items": [{"meal_type": "dinner", "food_id": food_id, "grams": 100}]},
        )
        assert r.status_code == 200, r.text
        entry_id = r.json()["entries"][0]["id"]

        preset = client.post(
            "/api/nutrition/presets",
            json={
                "name": "A的组合",
                "default_meal_type": "breakfast",
                "items": [
                    {
                        "food_id": food_id,
                        "food_name": "x",
                        "grams": 100,
                        "kcal": 100,
                        "protein_g": 10,
                        "carb_g": 5,
                        "fat_g": 2,
                    }
                ],
            },
        )
        assert preset.status_code == 200, preset.text
        preset_id = preset.json()["id"]

        active[0] = 2
        assert client.patch(f"/api/nutrition/entries/{entry_id}", json={"grams": 200}).status_code == 404
        assert client.delete(f"/api/nutrition/entries/{entry_id}").status_code == 404
        assert client.delete(f"/api/nutrition/presets/{preset_id}").status_code == 404
        assert (
            client.post(
                f"/api/nutrition/presets/{preset_id}/apply",
                json={"meal_type": "lunch"},
            ).status_code
            == 404
        )

        active[0] = 1
        assert client.delete(f"/api/nutrition/entries/{entry_id}").status_code == 200
    finally:
        _cleanup()


# ---------- 5. 边界校验 ----------


def test_nutrition_validation_boundaries():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE))
        s.commit()
        food = s.exec(select(Food).where(col(Food.is_core) == True)).first()  # noqa: E712
        food_id = food.id

    client, _ = _client(eng, 1)
    try:
        assert (
            client.post(
                "/api/nutrition/entries/batch",
                json={"items": [{"meal_type": "lunch", "food_id": food_id, "grams": 0}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/nutrition/entries/batch",
                json={"items": [{"meal_type": "lunch", "food_id": food_id, "grams": 5001}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/nutrition/entries/batch",
                json={"items": [{"meal_type": "brunch", "food_id": food_id, "grams": 100}]},
            ).status_code
            == 422
        )
        future = (today_cn() + timedelta(days=1)).isoformat()
        assert (
            client.post(
                "/api/nutrition/entries/batch",
                json={
                    "log_date": future,
                    "items": [{"meal_type": "lunch", "food_id": food_id, "grams": 100}],
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/nutrition/entries/batch",
                json={
                    "items": [
                        {
                            "meal_type": "snack",
                            "food_name": "怪味",
                            "grams": 50,
                            "kcal": 20000,
                            "protein_g": 0,
                            "carb_g": 0,
                            "fat_g": 0,
                        }
                    ]
                },
            ).status_code
            == 422
        )
        assert client.get("/api/nutrition/day", params={"date": "not-a-date"}).status_code == 422
        assert client.get("/api/nutrition/day", params={"date": future}).status_code == 422
    finally:
        _cleanup()


# ---------- 6. 饮水 / 目标 / 冷启动 / 跨日 ----------


def test_water_targets_cold_start_and_cn_date():
    eng = _mem_engine()
    with Session(eng) as s:
        # 缺身体资料冷启动
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE))
        s.commit()

    client, _ = _client(eng, 1)
    try:
        r = client.get("/api/nutrition/day")
        assert r.status_code == 200, r.text
        day = r.json()
        assert day["targets"]["targets_ready"] is False
        assert "身高" in "".join(day["targets"]["missing_fields"]) or len(day["targets"]["missing_fields"]) >= 1
        assert day["water"]["ml"] == 0
        assert day["water"]["target_ml"] == 2000
        assert day["remaining"] is None
        assert len(day["meals"]) == 4

        w1 = client.post("/api/nutrition/water", json={"delta_ml": 250})
        assert w1.status_code == 200
        assert w1.json()["ml"] == 250
        w2 = client.post("/api/nutrition/water", json={"delta_ml": -500})
        assert w2.status_code == 200
        assert w2.json()["ml"] == 0  # 不低于 0
        w3 = client.post("/api/nutrition/water", json={"set_ml": 1500})
        assert w3.status_code == 200
        assert w3.json()["ml"] == 1500

        # 完整资料后目标可用
        with Session(eng) as s:
            p = s.exec(select(Profile).where(Profile.user_id == 1)).first()
            assert p is not None
            p.gender = "男"
            p.birth_date = "1990-01-01"
            p.height_cm = 178
            p.weight_kg = 80
            p.days_per_week = 4
            s.add(p)
            s.commit()

        day2 = client.get("/api/nutrition/day").json()
        assert day2["targets"]["targets_ready"] is True
        formula_kcal = day2["targets"]["calorie_target"]
        assert formula_kcal and formula_kcal > 1000

        patch = client.patch(
            "/api/nutrition/targets",
            json={"calorie_target": 2200, "protein_target_g": 160, "water_target_ml": 3000},
        )
        assert patch.status_code == 200, patch.text
        assert patch.json()["is_custom"] is True
        assert patch.json()["calorie_target"] == 2200

        day3 = client.get("/api/nutrition/day").json()
        assert day3["targets"]["calorie_target"] == 2200
        assert day3["targets"]["is_custom"] is True
        assert day3["water"]["target_ml"] == 3000

        # profile 顶层 + nutrition 有效口径一致
        prof = client.get("/api/profile").json()
        assert prof["nutrition"]["target_kcal"] == 2200
        assert prof["nutrition"]["protein_g"] == 160
        assert prof["calorie_target"] == 2200
        assert prof["protein_target_g"] == 160

        reset = client.patch("/api/nutrition/targets", json={"reset": True})
        assert reset.status_code == 200
        assert reset.json()["is_custom"] is False
        assert reset.json()["calorie_target"] == formula_kcal
        prof2 = client.get("/api/profile").json()
        assert prof2["calorie_target"] == formula_kcal
        assert prof2["nutrition"]["target_kcal"] == formula_kcal
        assert prof2["protein_target_g"] == prof2["nutrition"]["protein_g"]

        # 东八区跨日：查昨天空结构正常
        yday = (today_cn() - timedelta(days=1)).isoformat()
        past = client.get("/api/nutrition/day", params={"date": yday})
        assert past.status_code == 200
        assert past.json()["date"] == yday
        assert past.json()["consumed"]["kcal"] == 0
    finally:
        _cleanup()


# ---------- 7. 常吃组合 + recent-foods ----------


def test_presets_and_recent_foods():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
        s.commit()
        foods = s.exec(select(Food).where(Food.is_core == True).limit(3)).all()  # noqa: E712
        assert len(foods) >= 2
        f1, f2 = foods[0], foods[1]

    client, _ = _client(eng, 1)
    try:
        # 先记几餐制造 recent
        client.post(
            "/api/nutrition/entries/batch",
            json={
                "items": [
                    {"meal_type": "breakfast", "food_id": f1.id, "grams": 120},
                    {"meal_type": "lunch", "food_id": f2.id, "grams": 80},
                    {"meal_type": "dinner", "food_id": f1.id, "grams": 200},  # 同食物去重
                ]
            },
        )
        recent = client.get("/api/nutrition/recent-foods").json()
        assert len(recent) == 2
        assert recent[0]["food_id"] == f1.id  # 最近一次是 dinner f1
        assert recent[0]["grams"] == 200

        preset = client.post(
            "/api/nutrition/presets",
            json={
                "name": "练后蛋白餐",
                "default_meal_type": "snack",
                "items": [
                    {
                        "food_id": f1.id,
                        "food_name": f1.name_zh,
                        "grams": 150,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    }
                ],
            },
        )
        assert preset.status_code == 200, preset.text
        pid = preset.json()["id"]
        listed = client.get("/api/nutrition/presets").json()
        assert any(x["id"] == pid for x in listed)

        applied = client.post(
            f"/api/nutrition/presets/{pid}/apply",
            json={"meal_type": "snack", "client_batch_id": "preset-apply-1"},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["idempotent"] is False
        assert len(applied.json()["entries"]) == 1
        assert applied.json()["entries"][0]["source"] == "preset"

        # 幂等 apply
        again = client.post(
            f"/api/nutrition/presets/{pid}/apply",
            json={"meal_type": "snack", "client_batch_id": "preset-apply-1"},
        )
        assert again.json()["idempotent"] is True

        assert client.delete(f"/api/nutrition/presets/{pid}").status_code == 200
        assert client.get("/api/nutrition/presets").json() == []
    finally:
        _cleanup()


# ---------- 8. 周期汇总 summary ----------


def test_nutrition_period_summary_windows_averages_and_hit():
    eng = _mem_engine()
    today = today_cn()
    d0 = today.isoformat()
    d1 = (today - timedelta(days=1)).isoformat()
    d2 = (today - timedelta(days=2)).isoformat()
    d3 = (today - timedelta(days=3)).isoformat()

    with Session(eng) as s:
        s.add(
            Profile(
                user_id=1,
                goal=Goal.CUT,
                experience=Experience.NOVICE,
                gender="男",
                birth_date="1990-01-01",
                height_cm=178,
                weight_kg=80,
                days_per_week=4,
                custom_calorie_target=2000,
                custom_protein_target_g=150,
                custom_carbs_target_g=200,
                custom_fat_target_g=60,
            )
        )
        # d0: 2000kcal 命中；d1: 1000kcal 未命中；d3: 2100kcal 命中；d2 无餐食
        for log_date, kcal in ((d0, 2000.0), (d1, 1000.0), (d3, 2100.0)):
            s.add(
                MealEntry(
                    user_id=1,
                    log_date=log_date,
                    meal_type="lunch",
                    food_name="聚合测试餐",
                    grams=100,
                    kcal=kcal,
                    protein_g=50,
                    carb_g=40,
                    fat_g=20,
                    fiber_g=5,
                    source="custom",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
        # 未记餐日有饮水，不应计入 logged_days / averages
        s.add(WaterLog(user_id=1, log_date=d2, ml=800, target_ml=2000, updated_at=utcnow()))
        s.add(WaterLog(user_id=1, log_date=d0, ml=1500, target_ml=2000, updated_at=utcnow()))
        s.add(WaterLog(user_id=1, log_date=d1, ml=900, target_ml=2000, updated_at=utcnow()))
        s.commit()

    client, _ = _client(eng, 1)
    try:
        day = client.get("/api/nutrition/summary", params={"period": "day"}).json()
        assert day["period"] == "day"
        assert day["total_days"] == 7
        assert len(day["daily"]) == 7
        assert day["end_date"] == d0
        assert day["start_date"] == (today - timedelta(days=6)).isoformat()
        assert day["logged_days"] == 3
        assert day["selected_day"]["date"] == d0
        assert abs(day["selected_day"]["kcal"] - 2000) < 0.02
        assert day["selected_day"]["water_ml"] == 1500
        # 均值仅按 3 个有餐日：(2000+1000+2100)/3
        assert abs(day["averages"]["kcal"] - (2000 + 1000 + 2100) / 3) < 0.05
        assert day["averages"]["avg_water_ml"] == int(round((1500 + 900 + 0) / 3))
        # 未记餐日 d2 在 daily 中补 0，但不拉低均值
        d2_point = next(p for p in day["daily"] if p["date"] == d2)
        assert d2_point["kcal"] == 0 and d2_point["entry_count"] == 0
        assert d2_point["water_ml"] == 800
        # 命中区间 [1400, 2200] → d0 + d3
        assert day["target_hit_days"] == 2
        assert abs(day["totals"]["kcal"] - 5100) < 0.05

        week = client.get("/api/nutrition/summary", params={"period": "week"}).json()
        assert week["period"] == "week"
        assert week["total_days"] == 7
        assert len(week["daily"]) == 7
        assert week["logged_days"] == 3
        assert week["target_hit_days"] == 2

        month = client.get("/api/nutrition/summary", params={"period": "month"}).json()
        assert month["period"] == "month"
        assert month["total_days"] == 30
        assert len(month["daily"]) == 30
        assert month["start_date"] == (today - timedelta(days=29)).isoformat()
        assert month["logged_days"] == 3
        assert month["target_hit_days"] == 2
    finally:
        _cleanup()


def test_nutrition_period_summary_idor_and_future_date():
    eng = _mem_engine()
    today = today_cn()
    d0 = today.isoformat()

    with Session(eng) as s:
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE))
        s.add(Profile(user_id=2, goal=Goal.BULK, experience=Experience.NOVICE))
        s.add(
            MealEntry(
                user_id=1,
                log_date=d0,
                meal_type="dinner",
                food_name="用户1专属",
                grams=200,
                kcal=888,
                protein_g=30,
                carb_g=20,
                fat_g=10,
                source="custom",
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        s.add(
            MealEntry(
                user_id=2,
                log_date=d0,
                meal_type="dinner",
                food_name="用户2专属",
                grams=200,
                kcal=1111,
                protein_g=40,
                carb_g=30,
                fat_g=15,
                source="custom",
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        s.commit()

    client, active = _client(eng, 1)
    try:
        u1 = client.get("/api/nutrition/summary", params={"period": "day"}).json()
        assert u1["logged_days"] == 1
        assert abs(u1["selected_day"]["kcal"] - 888) < 0.02
        assert abs(u1["totals"]["kcal"] - 888) < 0.02

        active[0] = 2
        u2 = client.get("/api/nutrition/summary", params={"period": "week"}).json()
        assert u2["logged_days"] == 1
        assert abs(u2["selected_day"]["kcal"] - 1111) < 0.02
        assert abs(u2["totals"]["kcal"] - 1111) < 0.02
        # 不得串到用户 1
        assert all(abs(p["kcal"] - 888) > 0.5 for p in u2["daily"] if p["kcal"] > 0)

        future = (today + timedelta(days=1)).isoformat()
        assert (
            client.get("/api/nutrition/summary", params={"period": "day", "date": future}).status_code
            == 422
        )
        assert client.get("/api/nutrition/summary", params={"period": "day", "date": "bad"}).status_code == 422
    finally:
        _cleanup()


# ---------- 9. servings 落库透出 + 整日多餐 preset ----------


def test_food_servings_persisted_and_exposed():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        egg = s.exec(select(Food).where(Food.food_code == "C138")).first()
        assert egg is not None
        assert egg.servings and egg.servings[0]["unit"] == "个"
        assert float(egg.servings[0]["grams"]) == 50
        avo = s.exec(select(Food).where(Food.food_code == "C137")).first()
        assert avo is not None and avo.servings
        # 定制行 servings 不被种子覆盖
        avo.servings = [{"unit": "半个", "grams": 60, "hint": "手工"}]
        avo.is_customized = True
        s.add(avo)
        s.commit()
        seed_foods_from_json(s)
        again = s.exec(select(Food).where(Food.food_code == "C137")).first()
        assert again is not None
        assert again.servings[0]["unit"] == "半个"
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE))
        s.commit()
        egg_id = int(egg.id)

    client, _ = _client(eng, 1)
    try:
        detail = client.get(f"/api/nutrition/foods/{egg_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["servings"]
        assert body["servings"][0]["unit"] == "个"
        assert body["servings"][0]["grams"] == 50

        listed = client.get("/api/nutrition/foods", params={"q": "水煮鸡蛋", "limit": 3})
        assert listed.status_code == 200
        hit = next(i for i in listed.json()["items"] if i["food_code"] == "C138")
        assert hit["servings"] and hit["servings"][0]["unit"] == "个"
    finally:
        _cleanup()


def test_multi_meal_preset_patch_apply_and_idor():
    eng = _mem_engine()
    with Session(eng) as s:
        seed_foods_from_json(s)
        nsvc.reload_foods_cache(s)
        s.add(Profile(user_id=1, goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
        s.add(Profile(user_id=2, goal=Goal.CUT, experience=Experience.NOVICE, weight_kg=60))
        foods = s.exec(select(Food).where(Food.is_core == True).limit(3)).all()  # noqa: E712
        assert len(foods) >= 3
        f1, f2, f3 = foods[0], foods[1], foods[2]
        s.commit()
        ids = [int(f1.id), int(f2.id), int(f3.id)]
        names = [f1.name_zh, f2.name_zh, f3.name_zh]

    client, active = _client(eng, 1)
    try:
        created = client.post(
            "/api/nutrition/presets",
            json={
                "name": "增肌全日",
                "default_meal_type": "lunch",
                "items": [
                    {
                        "meal_type": "breakfast",
                        "food_id": ids[0],
                        "food_name": names[0],
                        "grams": 100,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                    {
                        "meal_type": "lunch",
                        "food_id": ids[1],
                        "food_name": names[1],
                        "grams": 150,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                    {
                        "meal_type": "dinner",
                        "food_id": ids[2],
                        "food_name": names[2],
                        "grams": 180,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                ],
            },
        )
        assert created.status_code == 200, created.text
        preset = created.json()
        pid = preset["id"]
        assert [it.get("meal_type") for it in preset["items"]] == [
            "breakfast",
            "lunch",
            "dinner",
        ]

        patched = client.patch(
            f"/api/nutrition/presets/{pid}",
            json={
                "name": "增肌全日·改",
                "items": [
                    {
                        "meal_type": "breakfast",
                        "food_id": ids[0],
                        "food_name": names[0],
                        "grams": 120,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                    {
                        "meal_type": "snack",
                        "food_id": ids[1],
                        "food_name": names[1],
                        "grams": 80,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                ],
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["name"] == "增肌全日·改"
        assert len(patched.json()["items"]) == 2
        assert patched.json()["items"][1]["meal_type"] == "snack"

        # 跨用户 PATCH / apply / DELETE → 404
        active[0] = 2
        assert client.patch(f"/api/nutrition/presets/{pid}", json={"name": "偷"}).status_code == 404
        assert client.post(f"/api/nutrition/presets/{pid}/apply", json={}).status_code == 404
        assert client.delete(f"/api/nutrition/presets/{pid}").status_code == 404

        active[0] = 1
        applied = client.post(
            f"/api/nutrition/presets/{pid}/apply",
            json={"client_batch_id": "day-plan-1"},
        )
        assert applied.status_code == 200, applied.text
        entries = applied.json()["entries"]
        assert len(entries) == 2
        assert {e["meal_type"] for e in entries} == {"breakfast", "snack"}

        # 向下兼容：旧单餐 apply 仍可用 body.meal_type 覆盖
        single = client.post(
            "/api/nutrition/presets",
            json={
                "name": "练后蛋白",
                "default_meal_type": "snack",
                "items": [
                    {
                        "food_id": ids[0],
                        "food_name": names[0],
                        "grams": 150,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    }
                ],
            },
        )
        assert single.status_code == 200, single.text
        sid = single.json()["id"]
        app2 = client.post(
            f"/api/nutrition/presets/{sid}/apply",
            json={"meal_type": "dinner", "client_batch_id": "single-compat"},
        )
        assert app2.status_code == 200, app2.text
        assert app2.json()["entries"][0]["meal_type"] == "dinner"
        app3 = client.post(
            f"/api/nutrition/presets/{sid}/apply",
            json={"client_batch_id": "single-default"},
        )
        assert app3.status_code == 200, app3.text
        assert app3.json()["entries"][0]["meal_type"] == "snack"
    finally:
        _cleanup()


def test_foods_seed_servings_full_catalog_invariants():
    """全库 1800+ 食物日常单位不变量巡检：防复合成品/干粉/坚果被单原料词劫持。"""
    import json
    import re
    from pathlib import Path

    from app.services.food_servings import infer_default_servings

    path = Path(__file__).resolve().parents[1] / "assets" / "foods_seed.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload

    for row in items:
        name = row["name_zh"]
        servs = row.get("servings")
        # 种子文件须与 infer_default_servings 保持完全一致
        assert servs == infer_default_servings(
            name, row.get("category"), cook_state=row.get("cook_state")
        ), f"seed drift: {name}"
        if not servs:
            continue
        u, g = servs[0]["unit"], servs[0]["grams"]
        # 1) 干粉严禁被标成液态盒/杯/碗
        if re.search(r"奶粉|豆浆粉|豆奶粉|咖啡粉|奶茶粉|藕粉", name):
            assert u == "勺" and g <= 35, f"dry powder hijacked: {name} -> {servs}"
        # 2) 汉堡/鸡腿堡/牛肉堡/三明治（非肉类切片火腿）严禁低于 150g
        if re.search(r"汉堡|鸡腿堡|牛肉堡|鱼堡|虾堡|三明治", name) and row.get("category") != "肉蛋水产":
            assert u == "个" and g >= 150, f"burger too small: {name} -> {servs}"
        # 3) 坚果（杏仁/核桃等）严禁被水果「杏/桃」劫持成 80g/180g 个装
        if re.search(r"杏仁|核桃|腰果|巴旦木|开心果|榛子|松子", name) and not re.search(r"奶|露|饮|糊|油|酱", name):
            assert u == "把" and g <= 30, f"nut hijacked by fruit: {name} -> {servs}"
        # 4) 蛋白棒/能量棒严禁被饮品补剂分类劫持成 350ml 杯装
        if re.search(r"蛋白棒|能量棒", name):
            assert u == "根" and 40 <= g <= 80, f"bar hijacked: {name} -> {servs}"
        # 5) 复合套饭/炖炒菜严禁被单原料词劫持成 1 个土豆/1 个鸡腿
        if re.search(r"鸡腿饭|牛肉饭|卤肉饭|黄焖鸡米饭|土豆炖牛腩", name):
            assert u == "份" and g >= 200, f"dish hijacked: {name} -> {servs}"
        # 6) 菜品（如可乐鸡翅）严禁被饮品词劫持成杯装
        if "可乐鸡翅" in name:
            assert u != "杯", f"dish hijacked as drink: {name} -> {servs}"
        # 7) 固体奶酪严禁被低脂奶/牛奶劫持成 250ml 盒装
        if re.search(r"奶酪|芝士", name):
            assert u != "盒", f"cheese hijacked as milk: {name} -> {servs}"
        # 8) 寿司严禁被三文鱼劫持成 150g 鱼排
        if "寿司" in name:
            assert u == "个" and g <= 60, f"sushi hijacked: {name} -> {servs}"
        # 9) 生/干面条与干玉米粒严禁被标成 250g 熟碗 / 180g 鲜玉米棒（允许油条 50g 根装）
        if row.get("category") == "主食谷薯" and row.get("cook_state") == "raw" and float(row["kcal"]) >= 240:
            assert not (u in ("碗", "根") and g >= 120), f"dry/raw staple given cooked/fresh unit: {name} -> {servs}"
        # 10) 叶菜（红薯叶等）严禁被红薯劫持成 150g 个装
        if row.get("category") == "蔬菜菌菇" and re.search(r"叶|苗|芽", name):
            assert u != "个", f"leafy green hijacked: {name} -> {servs}"
        # 11) 蔬菜菌菇（除小番茄类外）严禁被水果「桃/梨」或「汤」劫持成 180g 个 / 250g 碗
        if row.get("category") == "蔬菜菌菇" and not re.search(r"圣女果|小番茄|樱桃番茄", name):
            assert u not in ("个", "碗"), f"veg hijacked by fruit/soup: {name} -> {servs}"
        # 12) 多字水果严禁被单字「桃/梨/葡萄」劫持
        if "樱桃" in name and row.get("category") == "水果":
            assert u == "把" and g == 50, f"cherry hijacked by peach: {name} -> {servs}"
        if "猕猴桃" in name:
            assert u == "个" and g == 80, f"kiwi hijacked by peach: {name} -> {servs}"
        if "鳄梨" in name or "牛油果" in name:
            assert u == "个" and g == 120, f"avocado hijacked by pear: {name} -> {servs}"
        if "葡萄柚" in name:
            assert u == "个" and g == 180, f"grapefruit hijacked by grape: {name} -> {servs}"
        # 13) 蛋粉严禁按「个」计数
        if re.search(r"鸡蛋粉|蛋黄粉", name):
            assert u != "个", f"egg powder hijacked as whole egg: {name} -> {servs}"
        # 14) 脱水薯丁/玉米笋罐头严禁按鲜整根/整薯计数
        if re.search(r"脱水|玉米笋", name):
            assert u not in ("个", "根"), f"dehydrated/baby-corn hijacked: {name} -> {servs}"
        # 15) 油炸/奶油香坚果严禁被食用油规则劫持成 10g 勺
        if row.get("category") == "坚果油脂" and re.search(r"油炸|过油|奶油香", name):
            assert u == "把" and g == 15, f"flavored nut hijacked as cooking oil: {name} -> {servs}"

    # 16) 关键回归锚点：无糖/微糖豆浆、零乳糖/草莓味调制乳、三明治火腿、鸡蛋粉、汤菜、马铃薯丁（脱水）
    by_name = {row["name_zh"]: row for row in items}
    for must_milk in ("无糖豆浆", "微糖豆浆", "调制乳（全脂，蒙牛珍养型零乳糖牛奶）", "调制乳（全脂，草莓味，卡夫牌）"):
        assert must_milk in by_name
        assert by_name[must_milk].get("servings") == [{"unit": "盒", "grams": 250, "hint": "1盒约250ml"}], must_milk
    for must_none in ("三明治火腿", "鸡蛋粉", "鸡蛋黄粉", "汤菜（鲜）", "马铃薯丁（脱水）", "玉米笋（罐头）", "棠梨花", "樱桃萝卜"):
        assert must_none in by_name
        assert by_name[must_none].get("servings") is None, f"should have no servings: {must_none}"

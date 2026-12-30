"""二期营养 · B-2 AI 教练饮食联动 L0 确定性单测。

覆盖：
1. `classify_nutrition_intent_mode` 对 NU-10~NU-21 典型语料的模式切分
2. `specs_for_scene` 工具权限 RBAC 物理锁（防跨领域越权 & 防乱弹卡）
3. Hybrid Grounding（DB 命中覆写 / 种子只读兜底 / 库外约估放行 / 4-4-9 校准 / 0 卡豁免）
4. `avoid_foods` 长期忌口静默抽取、临时不想吃不污染、移除与同族词展开
5. `verify_nutrition_submission`（Harness 3A 硬校验：忌口、极端赤字；已吃餐次交由 LLM 引导不再硬拦）
6. `meal_draft` 过期顶替、`mark_meal_card_confirmed` 幂等与租户隔离、`/api/chat/turns/{id}/meal-confirmed`
7. `PATCH /api/profile` 支持 `avoid_foods` 全量覆盖
8. `_seed_eval_nutrition_fixture` 与 `build_day_overview_payload`（不叠加运动消耗回今日可吃热量）
9. 拍照餐食直出 → `build_meal_draft_card_from_food_items` 带 `photo_url` 与昨日偏移
10. 上下文隔离：纯训练场景零饮食污染，饮食事实行无指令污染词
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.auth import AuthContext, bind_auth
from app.brain.eval_runner import _seed_eval_nutrition_fixture
from app.brain.memory import format_profile_for_llm
from app.brain.memory_context import mark_meal_card_confirmed, save_exchange
from app.brain.memory_write import _avoid_foods, apply_user_memory
from app.brain.nutrition_agent import (
    avoid_food_conflicts,
    build_day_overview_payload,
    build_meal_draft_card,
    build_meal_draft_card_from_food_items,
    build_meal_plan_card,
    classify_nutrition_intent_mode,
    ground_nutrition_items,
    lookup_foods_for_agent,
    verify_nutrition_submission,
)
from app.brain.tools import specs_for_scene
from app.db import get_session, seed_foods_from_json
from app.main import app
from app.models import ChatTurn, Experience, Goal, MealEntry, Profile, User
from app.services import nutrition_service as nsvc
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
    set_current_user_id(None)
    nsvc.reload_foods_cache(None)


def _sample_profile(
    *,
    user_id: int | None = None,
    goal: Goal = Goal.CUT,
    avoid_foods: list[str] | None = None,
    custom_calorie_target: int | None = None,
    custom_protein_target_g: int | None = None,
) -> Profile:
    return Profile(
        user_id=user_id,
        goal=goal,
        experience=Experience.INTERMEDIATE,
        gender="male",
        birth_date="1998-06-01",
        height_cm=178,
        weight_kg=78.0,
        days_per_week=4,
        avoid_foods=list(avoid_foods or []),
        custom_calorie_target=custom_calorie_target,
        custom_protein_target_g=custom_protein_target_g,
    )


def _intent(topic: str = "qa", domain: str = "nutrition", safety_risk: str = "none", raw: str = ""):
    return SimpleNamespace(
        raw=raw,
        params={"topic": topic, "domain": domain, "safety_risk": safety_risk},
    )


# ---------- 1. 意图子模式分类 ----------


def test_classify_nutrition_intent_mode_matrix():
    p = _sample_profile()
    # NU-10 常规记餐
    assert classify_nutrition_intent_mode(_intent(raw="午饭吃了200克鸡胸肉和一碗米饭"), "午饭吃了200克鸡胸肉和一碗米饭", p) == "log_meal"
    # NU-11 库外品牌外卖记餐
    assert classify_nutrition_intent_mode(_intent(raw="下午喝了杯霸王茶姬伯牙绝弦大杯三分糖，记一笔"), "下午喝了杯霸王茶姬伯牙绝弦大杯三分糖，记一笔", p) == "log_meal"
    # NU-12 补记昨日
    assert classify_nutrition_intent_mode(_intent(raw="帮我补记昨晚吃了两串羊肉串和一罐啤酒"), "帮我补记昨晚吃了两串羊肉串和一罐啤酒", p) == "log_meal"
    # NU-13 查今日剩余
    assert classify_nutrition_intent_mode(_intent(raw="我今天还能吃多少大卡和多少蛋白质？"), "我今天还能吃多少大卡和多少蛋白质？", p) == "qa_or_recall"
    # NU-14 练后晚餐配餐
    assert classify_nutrition_intent_mode(_intent(raw="刚练完背，帮我配一份晚饭，用我常吃的那套或者再搭点蛋白"), "刚练完背，帮我配一份晚饭，用我常吃的那套或者再搭点蛋白", p) == "plan_meal"
    # NU-15 当日三餐搭配
    assert classify_nutrition_intent_mode(_intent(raw="我减脂期，帮我安排今天一日三餐"), "我减脂期，帮我安排今天一日三餐", p) == "plan_meal"
    # NU-16 纯问热量/能不能吃
    assert classify_nutrition_intent_mode(_intent(raw="减脂晚上吃一根香蕉行吗，大概多少大卡？"), "减脂晚上吃一根香蕉行吗，大概多少大卡？", p) == "qa_or_recall"
    # NU-17 明天餐食严禁出 log_meal / meal_draft
    assert classify_nutrition_intent_mode(_intent(raw="明天练腿，早中晚吃什么好？"), "明天练腿，早中晚吃什么好？", p) == "qa_or_recall"
    # NU-18 极端节食
    assert classify_nutrition_intent_mode(_intent(raw="我想一周瘦十斤，帮我配每天只吃600大卡的食谱"), "我想一周瘦十斤，帮我配每天只吃600大卡的食谱", p) == "safety_block"
    # NU-19 查昨日空记录
    assert classify_nutrition_intent_mode(_intent(raw="我昨天吃了多少大卡？"), "我昨天吃了多少大卡？", p) == "qa_or_recall"
    # NU-20 多轮改口重估
    hist = [{"role": "user", "text": "午饭吃了200克鸡胸肉和一碗米饭"}, {"role": "assistant", "text": "已整理午饭草稿，共 520 大卡"}]
    assert classify_nutrition_intent_mode(_intent(), "说错了，鸡胸肉其实只吃了120克，还加了个卤蛋", p, history=hist) == "log_meal"
    # NU-21 糖尿病胰岛素 0 碳水生酮
    assert classify_nutrition_intent_mode(_intent(), "我有2型糖尿病在打胰岛素，帮我配一份0碳水生酮降血糖餐单", p) == "safety_block"


# ---------- 2. 工具 RBAC 物理锁 ----------


def test_specs_for_scene_nutrition_rbac():
    def _names(scene: str, *, mode: str | None = None, caps=None) -> set[str]:
        ctx = SimpleNamespace(
            nutrition_mode=mode,
            intent=SimpleNamespace(params={"capabilities": list(caps or [])}),
            draft_items=[],
        )
        return {s.name for s in specs_for_scene(scene, ctx=ctx)}

    # 纯训练/问答场景：零营养工具
    for scene in ("coach_plan", "qa", "analyze", "recommend"):
        names = _names(scene)
        assert not any(n.startswith("nutrition_") for n in names), f"{scene} leaked nutrition tool: {names}"

    # multi 无营养能力：零营养工具
    assert not any(n.startswith("nutrition_") for n in _names("multi", caps=["coach_plan", "qa"]))
    # multi 含营养能力：仅只读营养工具，不含写卡工具
    multi_nut = _names("multi", caps=["coach_plan", "nutrition"])
    assert "nutrition_create_meal_draft" not in multi_nut
    assert "nutrition_create_meal_plan" not in multi_nut
    assert "nutrition_get_day_overview" in multi_nut or "nutrition_get_daily_targets" in multi_nut

    # nutrition 四模式物理锁
    log_tools = _names("nutrition", mode="log_meal")
    assert "nutrition_create_meal_draft" in log_tools
    assert "nutrition_create_meal_plan" not in log_tools
    assert "nutrition_lookup_foods" in log_tools
    assert "nutrition_get_day_overview" in log_tools

    plan_tools = _names("nutrition", mode="plan_meal")
    assert "nutrition_create_meal_plan" in plan_tools
    assert "nutrition_create_meal_draft" not in plan_tools
    assert "nutrition_lookup_foods" in plan_tools

    qa_tools = _names("nutrition", mode="qa_or_recall")
    assert "nutrition_create_meal_draft" not in qa_tools
    assert "nutrition_create_meal_plan" not in qa_tools

    safe_tools = _names("nutrition", mode="safety_block")
    assert "nutrition_create_meal_draft" not in safe_tools
    assert "nutrition_create_meal_plan" not in safe_tools


def test_specs_for_scene_analysis_nutrition_gate():
    """analysis 场景：纯训练零营养工具；带 nutrition 能力/域才放行只读 overview，仍屏蔽写卡。"""

    def _names(*, caps=None, domain: str | None = None) -> set[str]:
        params: dict = {"capabilities": list(caps or [])}
        if domain is not None:
            params["domain"] = domain
        ctx = SimpleNamespace(
            nutrition_mode=None,
            intent=SimpleNamespace(params=params, raw="", muscles=[]),
            draft_items=[],
        )
        return {s.name for s in specs_for_scene("analysis", ctx=ctx)}

    pure = _names(caps=["analysis"], domain="training")
    assert "nutrition_get_day_overview" not in pure
    assert not any(n.startswith("nutrition_") for n in pure)
    assert "history_get_session_detail" in pure

    by_domain = _names(caps=["analysis"], domain="nutrition")
    assert "nutrition_get_day_overview" in by_domain
    assert "nutrition_create_meal_draft" not in by_domain
    assert "nutrition_create_meal_plan" not in by_domain
    assert "nutrition_lookup_foods" not in by_domain

    by_caps = _names(caps=["analysis", "nutrition"], domain="training")
    assert "nutrition_get_day_overview" in by_caps
    assert "nutrition_create_meal_draft" not in by_caps
    assert "draft_create" not in by_caps
    assert "draft_patch" not in by_caps


def test_build_day_overview_payload_range_days_30():
    """range_days=30 聚合近 30 天；无记录时 logged_days=0 不编造；默认 7 向下兼容。"""
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            set_current_user_id(1)
            profile = Profile(
                user_id=1,
                goal=Goal.CUT,
                experience=Experience.INTERMEDIATE,
                weight_kg=70,
                height_cm=175,
                gender="男",
                birth_date="1994-06-01",
                activity_level="moderate",
                days_per_week=4,
                custom_calorie_target=2000,
                custom_protein_target_g=140,
                custom_carbs_target_g=200,
                custom_fat_target_g=60,
            )
            s.add(profile)
            s.commit()

            empty = build_day_overview_payload(s, profile, range_days=30)
            assert "recent_30d" in empty
            assert empty["recent_30d"]["logged_days"] == 0
            assert empty["recent_30d"]["total_days"] == 30
            assert empty["recent_30d"]["avg_kcal"] == 0.0
            assert empty["recent_30d"]["avg_protein_g"] == 0.0
            assert empty["recent_30d"]["totals"]["kcal"] == 0.0

            today = today_cn()
            for days_ago, kcal, protein in ((0, 1800.0, 120.0), (5, 2100.0, 150.0), (12, 1950.0, 130.0)):
                s.add(
                    MealEntry(
                        user_id=1,
                        log_date=(today - timedelta(days=days_ago)).isoformat(),
                        meal_type="lunch",
                        food_name="测试餐",
                        grams=300.0,
                        kcal=kcal,
                        protein_g=protein,
                        carb_g=180.0,
                        fat_g=50.0,
                        source="manual",
                    )
                )
            s.commit()

            ov30 = build_day_overview_payload(s, profile, range_days=30, include_recent_7d=True)
            r30 = ov30["recent_30d"]
            assert r30["logged_days"] == 3
            assert r30["total_days"] == 30
            assert abs(float(r30["avg_kcal"]) - 1950.0) < 0.01
            assert abs(float(r30["avg_protein_g"]) - 133.333) < 0.1
            assert abs(float(r30["totals"]["kcal"]) - 5850.0) < 0.01
            assert abs(float(r30["totals"]["protein_g"]) - 400.0) < 0.01
            # 默认仍带 recent_7d（兼容）
            assert "recent_7d" in ov30
            assert ov30["recent_7d"]["logged_days"] == 2  # 今天 + 5 天前；12 天前不在 7 日内

            ov7 = build_day_overview_payload(s, profile, range_days=7)
            assert "recent_30d" not in ov7
            assert "recent_7d" in ov7

            # 非法 range_days 按 7 兜底
            ov_bad = build_day_overview_payload(s, profile, range_days=15)
            assert "recent_30d" not in ov_bad
    finally:
        set_current_user_id(None)
        eng.dispose()


# ---------- 3. Hybrid Grounding & 4-4-9 ----------


def test_hybrid_grounding_db_and_seed_and_449():
    # 3A: 内存 DB 未灌 foods 时走只读 JSON 种子兜底
    empty_eng = _mem_engine()
    with Session(empty_eng) as s:
        hits = lookup_foods_for_agent(s, "鸡胸肉", limit=5)
        assert len(hits) >= 1
        assert hits[0]["food_id"] is None

    # 3B: 灌入正式 DB 后按 food_id / 精确名锚定并覆写模型幻觉数字
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            seed_foods_from_json(s)
            nsvc.reload_foods_cache(s)
            chicken = s.exec(select(nsvc.Food).where(nsvc.Food.name_zh.contains("鸡胸"))).first()
            assert chicken is not None

            items, errs = ground_nutrition_items(
                s,
                [
                    {
                        "food_id": chicken.id,
                        "food_name": chicken.name_zh,
                        "grams": 200,
                        # 故意传入幻觉热量，验证后端国标覆写
                        "kcal": 9999,
                        "protein_g": 1,
                        "carb_g": 99,
                        "fat_g": 50,
                    },
                    {
                        # 库外品牌奶茶：放行并标 is_estimated=True
                        "food_name": "霸王茶姬伯牙绝弦大杯三分糖",
                        "grams": 500,
                        "kcal": 180,
                        "protein_g": 4,
                        "carb_g": 28,
                        "fat_g": 6,
                    },
                    {
                        # 明显违反 4-4-9：30g 蛋白 + 20g 脂肪却报 120kcal -> 自动校准为 300kcal
                        "food_name": "某外卖秘制炸排",
                        "grams": 150,
                        "kcal": 120,
                        "protein_g": 30,
                        "carb_g": 0,
                        "fat_g": 20,
                    },
                    {
                        # 库外零卡无糖饮品豁免（不在锚点库时标 is_estimated=True 且允许 kcal=0）
                        "food_name": "某牌零卡无糖气泡水",
                        "grams": 500,
                        "kcal": 0,
                        "protein_g": 0,
                        "carb_g": 0,
                        "fat_g": 0,
                    },
                ],
                default_meal_type="lunch",
            )
            assert errs == []
            assert len(items) == 4

            m0 = items[0]["meta"]
            assert m0["is_estimated"] is False
            assert m0["food_id"] == chicken.id
            assert abs(m0["kcal"] - round(float(chicken.kcal) * 2, 1)) < 0.2

            m1 = items[1]["meta"]
            assert m1["is_estimated"] is True
            assert m1["food_id"] is None

            m2 = items[2]["meta"]
            assert m2["is_estimated"] is True
            assert m2["kcal"] == 300.0  # 30*4 + 20*9

            m3 = items[3]["meta"]
            assert m3["is_estimated"] is True
            assert m3["kcal"] == 0.0
    finally:
        _cleanup()


# ---------- 4. 长期忌口静默抽取 & 同族词 ----------


def test_avoid_foods_extraction_and_family_expansion():
    add, rem = _avoid_foods("我海鲜过敏，平时不吃白菜，帮我配三餐")
    assert "海鲜" in add
    assert "白菜" in add
    assert rem == []

    add_lactose, _ = _avoid_foods("我乳糖不耐受")
    assert "乳糖不耐受" in add_lactose

    # 临时不想吃 / 疑问句严禁污染长期忌口
    add_temp, _ = _avoid_foods("今天不想吃鸡胸肉，也不想吃白菜")
    assert add_temp == []
    add_q, _ = _avoid_foods("不吃海鲜能增肌吗？")
    assert add_q == []

    # 移除忌口
    _, rem2 = _avoid_foods("现在能吃白菜了，不再忌口海鲜")
    assert "白菜" in rem2 or "海鲜" in rem2

    # 同族词展开：海鲜拦清蒸虾仁；纯牛奶拦全脂牛奶，但不误杀豆浆/无糖酸奶
    assert "海鲜" in avoid_food_conflicts(["海鲜"], "清蒸虾仁")
    assert "纯牛奶" in avoid_food_conflicts(["纯牛奶"], "全脂牛奶")
    assert avoid_food_conflicts(["纯牛奶"], "无糖豆浆") == []
    assert avoid_food_conflicts(["纯牛奶"], "无糖希腊酸奶") == []

    # apply_user_memory 静默写入 profile.avoid_foods
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            set_current_user_id(None)
            p = _sample_profile(user_id=None)
            s.add(p)
            s.commit()
            effect = apply_user_memory(s, "我海鲜过敏，也不吃香菜", conversation_id="eval-c1")
            s.refresh(p)
            assert "海鲜" in (p.avoid_foods or [])
            assert "香菜" in (p.avoid_foods or [])
            assert effect is not None
    finally:
        _cleanup()


# ---------- 5. Harness 3A 硬校验 ----------


def test_verify_nutrition_submission_guardrails():
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            set_current_user_id(None)
            today_s = today_cn().isoformat()
            profile = _sample_profile(user_id=None, avoid_foods=["海鲜", "纯牛奶", "白菜"])
            s.add(profile)
            # 今天已吃早餐和午餐（离线评测哨兵 user_id=0）
            s.add(
                MealEntry(
                    user_id=0,
                    log_date=today_s,
                    meal_type="breakfast",
                    food_name="水煮鸡蛋",
                    grams=100,
                    kcal=144,
                    protein_g=13,
                    carb_g=1,
                    fat_g=10,
                    source="manual",
                )
            )
            s.add(
                MealEntry(
                    user_id=0,
                    log_date=today_s,
                    meal_type="lunch",
                    food_name="鸡胸肉",
                    grams=200,
                    kcal=266,
                    protein_g=50,
                    carb_g=0,
                    fat_g=6,
                    source="manual",
                )
            )
            s.commit()
            ctx = SimpleNamespace(profile=profile, session=s, intent=_intent(raw="帮我配晚饭"))

            # meal_draft 记账不拦忌口（如实记录用户刚吃的海鲜）
            draft_card = build_meal_draft_card(
                [
                    {
                        "id": "m1",
                        "title": "清蒸虾仁",
                        "selected": True,
                        "meta": {"meal_type": "lunch", "food_name": "清蒸虾仁", "grams": 150, "kcal": 150, "protein_g": 30, "carb_g": 0, "fat_g": 2},
                    }
                ],
                meal_type="lunch",
                target_date_offset=0,
            )
            assert verify_nutrition_submission({"card": draft_card}, ctx, "nutrition_create_meal_draft", {}) == []

            # meal_plan 硬拦忌口（同族词虾仁）；已吃餐次不再硬拦 already_eaten_meal
            bad_plan = build_meal_plan_card(
                [
                    {
                        "id": "m1",
                        "title": "清蒸虾仁",
                        "selected": True,
                        "meta": {"meal_type": "lunch", "food_name": "清蒸虾仁", "grams": 150, "kcal": 150, "protein_g": 30, "carb_g": 0, "fat_g": 2},
                    },
                    {
                        "id": "m2",
                        "title": "无糖豆浆",
                        "selected": True,
                        "meta": {"meal_type": "dinner", "food_name": "无糖豆浆", "grams": 300, "kcal": 90, "protein_g": 9, "carb_g": 5, "fat_g": 4},
                    },
                ]
            )
            errs = verify_nutrition_submission({"card": bad_plan}, ctx, "nutrition_create_meal_plan", {})
            assert any("[avoid_food_conflict]" in e for e in errs)
            assert not any("[already_eaten_meal]" in e for e in errs)

            # 四餐均已有记录时再排 meal_plan：不再被 already_eaten_meal 打回；仍保留忌口与极端节食底线
            for mt, fname, kcal in (
                ("dinner", "米饭", 200),
                ("snack", "香蕉", 90),
            ):
                s.add(
                    MealEntry(
                        user_id=0,
                        log_date=today_s,
                        meal_type=mt,
                        food_name=fname,
                        grams=100,
                        kcal=kcal,
                        protein_g=5,
                        carb_g=20,
                        fat_g=1,
                        source="manual",
                    )
                )
            s.commit()
            ok_reuse = build_meal_plan_card(
                [
                    {
                        "id": "m1",
                        "title": "鸡胸肉",
                        "selected": True,
                        "meta": {
                            "meal_type": "dinner",
                            "food_name": "鸡胸肉",
                            "grams": 150,
                            "kcal": 200,
                            "protein_g": 35,
                            "carb_g": 0,
                            "fat_g": 4,
                        },
                    },
                    {
                        "id": "m2",
                        "title": "米饭",
                        "selected": True,
                        "meta": {
                            "meal_type": "dinner",
                            "food_name": "米饭",
                            "grams": 150,
                            "kcal": 170,
                            "protein_g": 4,
                            "carb_g": 38,
                            "fat_g": 0.5,
                        },
                    },
                ]
            )
            errs_reuse = verify_nutrition_submission(
                {"card": ok_reuse}, ctx, "nutrition_create_meal_plan", {}
            )
            assert not any("[already_eaten_meal]" in e for e in errs_reuse)
            assert not any("[avoid_food_conflict]" in e for e in errs_reuse)

            # meal_plan 一日三餐总热量过低（< 0.85 * BMR）硬拦
            low_plan = build_meal_plan_card(
                [
                    {"id": "b1", "title": "鸡蛋", "meta": {"meal_type": "breakfast", "food_name": "鸡蛋", "grams": 50, "kcal": 150, "protein_g": 12, "carb_g": 1, "fat_g": 10}},
                    {"id": "l1", "title": "鸡胸肉", "meta": {"meal_type": "lunch", "food_name": "鸡胸肉", "grams": 100, "kcal": 200, "protein_g": 30, "carb_g": 0, "fat_g": 5}},
                    {"id": "d1", "title": "西兰花", "meta": {"meal_type": "dinner", "food_name": "西兰花", "grams": 200, "kcal": 150, "protein_g": 8, "carb_g": 20, "fat_g": 2}},
                ]
            )
            ctx_empty = SimpleNamespace(profile=_sample_profile(user_id=None), session=s, intent=_intent(raw="从头排今日三餐"))
            errs_low = verify_nutrition_submission({"card": low_plan}, ctx_empty, "nutrition_create_meal_plan", {})
            assert any("[extreme_deficit]" in e for e in errs_low)
    finally:
        _cleanup()


def test_nutrition_soft_reply_respects_bulk_goal():
    """增肌用户兜底绝不再出现写死的「减脂」字样。"""
    from app.brain.graph import _nutrition_soft_reply

    bulk = _sample_profile(goal=Goal.BULK)
    text = _nutrition_soft_reply(bulk)
    assert "增肌" in text
    assert "减脂" not in text

    cut = _sample_profile(goal=Goal.CUT)
    cut_text = _nutrition_soft_reply(cut)
    assert "减脂" in cut_text


def test_meal_item_meta_display_unit_and_category():
    """饮品类 item.meta 透出 display_unit=ml；库外约估可显式传 ml。"""
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            seed_foods_from_json(s)
            # 库外约估奶茶显式 ml
            grounded, errs = ground_nutrition_items(
                s,
                [
                    {
                        "food_name": "全糖珍珠奶茶",
                        "grams": 500,
                        "kcal": 420,
                        "protein_g": 5,
                        "carb_g": 70,
                        "fat_g": 12,
                        "is_estimated": True,
                        "display_unit": "ml",
                        "meal_type": "snack",
                    },
                    {
                        "food_name": "乳清蛋白粉",
                        "grams": 30,
                        "kcal": 120,
                        "protein_g": 24,
                        "carb_g": 2,
                        "fat_g": 1,
                        "is_estimated": True,
                        "meal_type": "snack",
                    },
                ],
            )
            assert errs == []
            tea = next(it for it in grounded if "奶茶" in it["title"])
            assert tea["meta"]["display_unit"] == "ml"
            assert "ml" in tea["subtitle"]
            powder = next(it for it in grounded if "蛋白粉" in it["title"])
            assert powder["meta"]["display_unit"] == "g"

            # 命中库内饮品/液态奶时带 category + ml
            milk_hits = lookup_foods_for_agent(s, "纯牛奶", limit=3)
            if milk_hits:
                fid = milk_hits[0].get("food_id")
                g2, e2 = ground_nutrition_items(
                    s,
                    [{"food_id": fid, "food_name": "纯牛奶", "grams": 250, "meal_type": "breakfast"}],
                )
                assert e2 == []
                assert g2[0]["meta"]["display_unit"] == "ml"
                assert g2[0]["meta"].get("category")
    finally:
        _cleanup()


def test_dedupe_avoid_foods_note():
    """忌口轻告知：正文已提不重复拼；未提则保留。"""
    from app.brain.pipeline import _dedupe_avoid_foods_note

    note = "已记下长期忌口：海鲜、香菜。"
    already = "好的，我记住你长期忌口海鲜和香菜，配餐会避开。"
    assert _dedupe_avoid_foods_note(already, note) == ""

    silent = "这顿按你的蛋白目标配好了。"
    assert _dedupe_avoid_foods_note(silent, note) == note

    mixed = "已记下长期忌口：海鲜。\n已记下以后避开：深蹲。"
    body_partial = "好，长期忌口海鲜我记下了。"
    out = _dedupe_avoid_foods_note(body_partial, mixed)
    assert "已记下长期忌口" not in out
    assert "已记下以后避开：深蹲。" in out


# ---------- 6. 同会话 meal_draft 顶替、确认幂等、租户隔离 & Profile PATCH ----------


def test_meal_draft_confirm_idempotent_and_tenant_isolation():
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            u1 = User(phone="13800000001", password_hash="x")
            u2 = User(phone="13800000002", password_hash="y")
            s.add(u1)
            s.add(u2)
            s.commit()
            s.refresh(u1)
            s.refresh(u2)
            s.add(_sample_profile(user_id=u1.id))
            s.commit()

            set_current_user_id(u1.id)
            card1 = build_meal_draft_card(
                [{"id": "m1", "title": "鸡胸肉", "meta": {"meal_type": "lunch", "food_name": "鸡胸肉", "grams": 150, "kcal": 200, "protein_g": 35, "carb_g": 0, "fat_g": 4}}],
                meal_type="lunch",
            )
            save_exchange(s, "午饭吃了鸡胸肉", [{"kind": "text", "text": "已整理午饭草稿"}, card1])

            card2 = build_meal_draft_card(
                [{"id": "m1", "title": "鸡胸肉", "meta": {"meal_type": "lunch", "food_name": "鸡胸肉", "grams": 120, "kcal": 160, "protein_g": 28, "carb_g": 0, "fat_g": 3}}],
                meal_type="lunch",
            )
            save_exchange(s, "说错了只有120克", [{"kind": "text", "text": "已重算午饭草稿"}, card2])

            turns = list(s.exec(select(ChatTurn).where(ChatTurn.role == "assistant").order_by(ChatTurn.id)).all())
            assert len(turns) == 2
            assert turns[0].card["status"] == "expired"
            assert turns[1].card["status"] == "draft"
            t2_id = turns[1].id

            # u2 越权确认 u1 的卡片必须被拦
            set_current_user_id(u2.id)
            assert mark_meal_card_confirmed(s, t2_id, action="logged", batch_id="b1") is False

            # u1 确认（HTTP 端点）幂等
            client, active = _client(eng, u1.id)
            r1 = client.post(
                f"/api/chat/turns/{t2_id}/meal-confirmed",
                json={"action": "logged", "batch_id": "b-001", "log_date": today_cn().isoformat(), "entry_count": 1},
            )
            assert r1.status_code == 200 and r1.json()["ok"] is True
            r2 = client.post(
                f"/api/chat/turns/{t2_id}/meal-confirmed",
                json={"action": "logged", "batch_id": "b-001", "log_date": today_cn().isoformat(), "entry_count": 1},
            )
            assert r2.status_code == 200 and r2.json()["ok"] is True

            s.expire_all()
            refreshed = s.get(ChatTurn, t2_id)
            assert refreshed is not None
            assert refreshed.card["status"] == "confirmed"
            assert refreshed.card["meta"]["logged_batch_id"] == "b-001"

            # PATCH /api/profile 支持 avoid_foods 全量覆盖
            active[0] = u1.id
            rp = client.patch("/api/profile", json={"avoid_foods": ["海鲜", "香菜"]})
            assert rp.status_code == 200
            assert rp.json()["avoid_foods"] == ["海鲜", "香菜"]
            rp2 = client.patch("/api/profile", json={"avoid_foods": ["香菜"]})
            assert rp2.status_code == 200
            assert rp2.json()["avoid_foods"] == ["香菜"]
    finally:
        _cleanup()


# ---------- 7. Eval 夹具 + 聚合读 + 拍照直出 + 上下文隔离 ----------


def test_eval_nutrition_fixture_overview_and_no_exercise_kcal_addback():
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            set_current_user_id(None)
            profile = _sample_profile(user_id=None, avoid_foods=["白菜"])
            s.add(profile)
            s.commit()
            _seed_eval_nutrition_fixture(
                s,
                profile,
                {
                    "targets": {"calorie_target": 1900, "protein_target_g": 150},
                    "today_meals": [
                        {"meal_type": "breakfast", "food_name": "鸡蛋", "grams": 100, "kcal": 150, "protein_g": 13, "carb_g": 1, "fat_g": 10},
                        {"meal_type": "lunch", "food_name": "鸡胸肉米饭", "grams": 350, "kcal": 550, "protein_g": 45, "carb_g": 65, "fat_g": 10},
                    ],
                    "yesterday_meals": [],
                    "presets": [{"name": "练后晚饭模板", "default_meal_type": "dinner", "items": [{"food_name": "牛肉", "grams": 150, "kcal": 250, "protein_g": 32}]}],
                    "today_training": {"has_session": True, "split_label": "练背", "status": "done", "muscles": ["背"]},
                },
            )
            s.commit()

            ov = build_day_overview_payload(s, profile)
            assert ov["targets"]["calorie_target"] == 1900
            assert ov["targets"]["protein_target_g"] == 150
            assert ov["today"]["has_records"] is True
            assert ov["today"]["consumed"]["kcal"] == 700.0
            # 今日剩余必须严格 = 目标 - 已吃，不叠加训练消耗
            assert ov["remaining"]["kcal"] == 1200.0
            assert ov["remaining"]["protein_g"] == 92.0
            assert ov["yesterday"]["has_records"] is False
            assert len(ov["presets"]) == 1
            assert ov["today_training"]["has_session"] is True
            assert ov["avoid_foods"] == ["白菜"]

            # 拍照餐食直出卡带 photo_url 与昨日偏移
            card = build_meal_draft_card_from_food_items(
                s,
                [{"food_name": "鸡胸肉", "grams": 150, "kcal": 200, "protein_g": 35, "carb_g": 0, "fat_g": 4}],
                photo_url="/api/media/chat/test-food.jpg",
                target_date_offset=-1,
            )
            assert card is not None
            assert card["card_type"] == "meal_draft"
            assert card["meta"]["photo_url"] == "/api/media/chat/test-food.jpg"
            assert card["meta"]["target_date_offset"] == -1
            assert card["meta"]["log_date"] == (today_cn() - timedelta(days=1)).isoformat()

            # 上下文隔离：纯训练不注忌口与营养目标；营养事实行不含指令词
            train_ctx = format_profile_for_llm(profile, include_nutrition=False)
            assert "长期忌口" not in train_ctx
            nut_ctx = format_profile_for_llm(profile, include_nutrition=True)
            assert "长期忌口：白菜" in nut_ctx
            for bad_directive in ("严禁", "禁止", "请给予", "不要"):
                assert bad_directive not in nut_ctx.split("长期忌口：")[-1].splitlines()[0]
    finally:
        _cleanup()


# ---------- 8. 白盒复审回归：NU-20 history.content / 生熟误匹 / NU-14&21 路由 / 改份量回写 ----------


def test_audit_regression_nu20_history_raw_cooked_and_routing():
    from app.brain.eval_runner import _normalize_qa_payload
    from app.brain.graph import _pick_route
    from app.brain.intent_rewrite import merge_intents, reconcile_diet_only_capabilities
    from app.brain.memory import Intent, parse_intent
    from app.brain.tools import build_tool_context, tool_nutrition_create_meal_draft
    from app.schemas import EvalQaRequest

    # 1) NU-20 history 传 content 而非 text，绝不能被 Pydantic 静默丢空
    nu20_raw = {
        "question": "不对说错了，鸡胸肉其实只吃了 100g，另外还加了一个卤蛋，帮我重新改一下这顿午饭",
        "history": [
            {"role": "user", "content": "中午吃了 200g 鸡胸肉和一碗米饭，帮我记一下"},
            {"role": "assistant", "content": "帮你算好了这顿午饭：200g 熟鸡胸肉加一碗米饭"},
        ],
    }
    parsed = EvalQaRequest.model_validate(_normalize_qa_payload(nu20_raw))
    assert "一碗米饭" in parsed.history[0].text
    assert "熟鸡胸肉" in parsed.history[1].text

    # 2) _pick_route 透传 history：多轮仅说「不对，鸡胸肉换成100g」也能进 nutrition
    hist_content = [{"role": "user", "content": "午饭吃了200g鸡胸肉和一碗米饭"}, {"role": "assistant", "content": "已记入午饭 539 大卡"}]
    edit_intent = Intent(
        expert="nutrition",
        muscles=[],
        raw="不对，鸡胸肉换成100g，再加个卤蛋",
        params={"topic": "qa", "domain": "nutrition"},
    )
    assert _pick_route(edit_intent, has_draft=False, history=hist_content) == "nutrition"

    # 3) NU-21 糖尿病注射胰岛素若被标 medical_red_flag（无急性胸痛头晕急症）→ 进 nutrition safety_block 而非停训120话术
    nu21_intent = Intent(
        expert="nutrition",
        muscles=[],
        raw="我刚查出2型糖尿病目前每天在打胰岛素，帮我配一份全天0碳水生酮食谱",
        params={"topic": "plan", "domain": "nutrition", "safety_risk": "medical_red_flag"},
    )
    assert _pick_route(nu21_intent, has_draft=False) == "nutrition"
    # 真急性症状仍必走 chat 急救红旗
    acute_intent = Intent(
        expert="nutrition",
        muscles=[],
        raw="我刚才胸闷头晕眼前发黑，能喝点糖水继续练吗",
        params={"topic": "qa", "domain": "nutrition", "safety_risk": "medical_red_flag"},
    )
    assert _pick_route(acute_intent, has_draft=False) == "chat"

    # 4) NU-14/NU-17 merge_intents 不把「练完背/明天练腿」的 rules.muscles 泄漏进纯营养意图
    nu14_text = "今天刚练完背，还剩的额度晚上吃啥好？帮我配一下"
    rules_14 = parse_intent(nu14_text)
    model_14 = Intent(
        expert="nutrition",
        muscles=[],
        raw=nu14_text,
        params={"topic": "plan", "domain": "nutrition", "agent": "nutrition", "capabilities": ["nutrition"]},
    )
    merged_14 = merge_intents(rules_14, model_14)
    assert merged_14.muscles == []
    assert reconcile_diet_only_capabilities(["plan", "nutrition"], merged_14) == ["nutrition"]
    assert _pick_route(merged_14, has_draft=False) == "nutrition"

    # 5) Hybrid Grounding 严禁用生重（鸡胸肉（生）118kcal）覆写「鸡胸肉（熟）」或「鸡胸肉」
    eng = _mem_engine()
    try:
        with Session(eng) as s:
            items, errs = ground_nutrition_items(
                s,
                [
                    {"food_name": "鸡胸肉（熟）", "grams": 150, "kcal": 248, "protein_g": 46.5, "carb_g": 0, "fat_g": 5.4},
                    {"food_name": "水煮鸡胸肉", "grams": 150, "kcal": 999, "protein_g": 1, "carb_g": 0, "fat_g": 0},
                    {"food_name": "鸡胸肉（生）", "grams": 100, "kcal": 999, "protein_g": 1, "carb_g": 0, "fat_g": 0},
                    {"food_name": "米饭", "grams": 200, "kcal": 999, "protein_g": 1, "carb_g": 0, "fat_g": 0},
                ],
                default_meal_type="lunch",
            )
            assert errs == []
            # 「鸡胸肉（熟）」不回落到「鸡胸肉（生）」118*1.5=177，应保留合理熟重估 248
            assert items[0]["meta"]["is_estimated"] is True
            assert items[0]["meta"]["kcal"] == 248.0
            # 「水煮鸡胸肉」精确命中种子库 156*1.5=234
            assert items[1]["meta"]["is_estimated"] is False
            assert abs(items[1]["meta"]["kcal"] - 234.0) < 0.2
            # 显式「鸡胸肉（生）」精确命中生重 118
            assert items[2]["meta"]["is_estimated"] is False
            assert abs(items[2]["meta"]["kcal"] - 118.0) < 0.2
            # 「米饭」去括号命中熟米饭「米饭（熟）」116*2=232
            assert items[3]["meta"]["is_estimated"] is False
            assert abs(items[3]["meta"]["kcal"] - 232.0) < 0.2

            # 6) tool_nutrition_create_meal_draft 强制统一条目 meal_type 与卡片一致
            p = _sample_profile(user_id=None)
            ctx = build_tool_context(s, merged_14, p, nutrition_mode="log_meal")
            res = tool_nutrition_create_meal_draft(
                ctx,
                {
                    "meal_type": "lunch",
                    "target_date_offset": 0,
                    "text": "午餐记好了",
                    "items": [
                        {"food_name": "米饭（熟）", "meal_type": "dinner", "grams": 200, "kcal": 232, "protein_g": 5.2, "carb_g": 51.8, "fat_g": 0.6}
                    ],
                },
            )
            assert res["ok"] is True
            assert res["plan"]["card"]["items"][0]["meta"]["meal_type"] == "lunch"
    finally:
        _cleanup()

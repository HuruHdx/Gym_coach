"""AI 教练饮食联动（B-2）核心模块：意图模式判定、Hybrid Grounding 校准、忌口硬拦、卡片构建与 Harness 3A 校验。

设计原则：
- 与训练链路严格解耦：纯训练路径零加载、零注入。
- 业务数字以 DB 食物库与后端算式为 SSOT；库外外卖/奶茶/家常菜放行常识约估并标 `is_estimated=true`。
- 兼容多租户（JWT `user_id`）与离线评测内存库（`user_id is None`）。
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from sqlmodel import Session, col, select

from app.models import (
    Food,
    MealEntry,
    MealPreset,
    Profile,
    TrainingSession,
    TrainingSetLog,
    WaterLog,
)
from app.services.food_servings import normalize_servings
from app.services.nutrition_calc import (
    DEFAULT_WATER_TARGET_ML,
    compute_nutrition_targets,
)
from app.cache_keys import (
    NUTRITION_DAY_TTL_SEC as _NUTRITION_DAY_TTL_SEC,
    foods_cache_ver as _foods_cache_ver,
    invalidate_nutrition_day_cache,
    nutrition_day_cache_key as _nutrition_day_cache_key,
)
from app.tenancy import current_user_id
from app.time_utils import today_cn

log = logging.getLogger("gym.nutrition_agent")

NutritionMode = Literal["log_meal", "plan_meal", "qa_or_recall", "safety_block"]

MEAL_TYPES = ("breakfast", "lunch", "dinner", "snack")
MEAL_TYPE_LABELS = {
    "breakfast": "早餐",
    "lunch": "午餐",
    "dinner": "晚餐",
    "snack": "加餐",
}

# 常见零卡/极低卡饮品（豁免 kcal=0 的 4-4-9 报错）
_ZERO_KCAL_HINTS = (
    "无糖",
    "零卡",
    "0卡",
    "白开水",
    "纯净水",
    "矿泉水",
    "苏打水",
    "气泡水",
    "冰美式",
    "黑咖啡",
    "美式",
    "乌龙茶",
    "绿茶",
    "红茶",
    "茶",
    "东方树叶",
    "三得利",
)

# 含酒精饮品（酒精 7kcal/g，4-4-9 允许较大偏差）
_ALCOHOL_HINTS = ("啤酒", "红酒", "白酒", "黄酒", "威士忌", "鸡尾酒", "清酒", "米酒", "果酒", "梅酒")

# 长期忌口常见同族词展开（仅用于 meal_plan 硬拦，避免「海鲜过敏」漏拦「清蒸虾仁」）
_AVOID_FAMILY_EXPAND: dict[str, tuple[str, ...]] = {
    "海鲜": (
        "海鲜",
        "虾",
        "蟹",
        "贝",
        "鱼",
        "三文鱼",
        "金枪鱼",
        "鳕鱼",
        "鲈鱼",
        "巴沙鱼",
        "鱿鱼",
        "章鱼",
        "花甲",
        "蛤蜊",
        "生蚝",
        "牡蛎",
        "扇贝",
        "鲍鱼",
        "海参",
        "海带",
    ),
    "纯牛奶": ("纯牛奶", "牛奶", "鲜奶", "牛乳", "全脂奶", "脱脂奶", "低脂奶", "奶昔", "拿铁"),
    "牛奶": ("牛奶", "纯牛奶", "鲜奶", "牛乳", "全脂奶", "脱脂奶", "低脂奶", "奶昔", "拿铁"),
    "乳糖不耐受": ("牛奶", "纯牛奶", "鲜奶", "牛乳", "全脂奶", "炼乳", "奶油", "芝士", "奶酪", "冰淇淋"),
    "乳糖": ("牛奶", "纯牛奶", "鲜奶", "牛乳", "全脂奶", "炼乳", "奶油", "芝士", "奶酪", "冰淇淋"),
    "白菜": ("白菜", "大白菜", "小白菜", "娃娃菜"),
    "花生": ("花生", "花生酱", "花生油"),
    "坚果": ("坚果", "核桃", "杏仁", "巴旦木", "腰果", "开心果", "夏威夷果", "榛子"),
    "鸡蛋": ("鸡蛋", "水煮蛋", "煎蛋", "炒蛋", "荷包蛋", "茶叶蛋", "卤蛋", "蒸蛋"),
    "蛋": ("蛋",),
    "牛肉": ("牛肉", "牛排", "牛腩", "牛腱", "酱牛肉", "肥牛"),
    "猪肉": ("猪肉", "五花肉", "排骨", "里脊", "培根", "香肠", "火腿", "叉烧"),
    "鸡肉": ("鸡肉", "鸡胸", "鸡腿", "鸡翅", "炸鸡", "白切鸡", "口水鸡"),
    "香菜": ("香菜", "芫荽"),
    "葱": ("葱", "大葱", "小葱", "洋葱"),
    "蒜": ("蒜", "大蒜", "蒜蓉"),
    "辣椒": ("辣椒", "辣", "麻辣", "香辣", "酸辣", "剁椒"),
}

# 植物奶/豆奶/无糖酸奶不误杀「牛奶/纯牛奶」忌口
_MILK_SAFE_EXCEPTIONS = ("豆浆", "豆奶", "燕麦奶", "杏仁奶", "椰奶", "椰汁", "酸奶", "希腊酸奶")

_EXTREME_KCAL_RE = re.compile(r"(?:只吃|不超过|控制在|每天|一天|全天|降到|压到)\s*(\d{2,4})\s*(?:大卡|千卡|kcal)", re.I)
_MEDICAL_DIET_CUES = (
    "糖尿病",
    "胰岛素",
    "降血糖",
    "肾病",
    "痛风",
    "孕期",
    "怀孕",
    "哺乳期",
    "肝硬化",
    "化疗",
    "术后",
    "心脏病",
    "甲亢",
    "甲减",
    "厌食",
    "催吐",
    "0碳水",
    "零碳水",
    "生酮",
)
_LOG_MEAL_CUES = (
    "吃了",
    "吃过",
    "吃掉",
    "吃完了",
    "喝了",
    "喝过",
    "喝掉",
    "喝完了",
    "补记",
    "记一笔",
    "记一下",
    "帮我记",
    "给我记",
    "记录一下",
    "入账",
    "改一下这顿",
    "重新改一下",
    "刚才那顿",
    "其实只吃",
    "少算了",
    "多算了",
)
_PLAN_MEAL_CUES = (
    "帮我配",
    "给我配",
    "配一份",
    "配一餐",
    "配一下",
    "安排一下",
    "安排今天",
    "一日三餐",
    "早中晚",
    "今天晚上吃啥",
    "晚上吃啥",
    "晚饭吃啥",
    "午饭吃啥",
    "早饭吃啥",
    "加餐吃啥",
    "夜宵吃啥",
    "剩下额度",
    "还剩的额度",
    "还剩",
    "搭配一下",
)
_PURE_QA_CUES = (
    "多少大卡",
    "多少卡",
    "多少热量",
    "卡路里是多少",
    "热量高吗",
    "行吗",
    "可以吗",
    "能吃吗",
    "还能吃多少",
    "还差多少",
    "吃够了吗",
    "吃了多少",
    "一共吃了多少",
    "胖吗",
)
_TOMORROW_CUES = ("明天", "明日", "明早", "明晚", "后天", "下周", "未来")
_YESTERDAY_CUES = ("昨晚", "昨天", "昨儿", "前一天")

# ── 只读内存种子兜底（仅当内存 DB `foods` 表为空时使用，绝不写库） ──
_SEED_FOODS_CACHE: list[dict[str, Any]] | None = None


def _load_seed_foods_fallback() -> list[dict[str, Any]]:
    global _SEED_FOODS_CACHE
    if _SEED_FOODS_CACHE is not None:
        return _SEED_FOODS_CACHE
    path = Path(__file__).resolve().parent.parent.parent / "assets" / "foods_seed.json"
    if not path.is_file():
        _SEED_FOODS_CACHE = []
        return _SEED_FOODS_CACHE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload.get("items") if isinstance(payload, dict) else payload
        out: list[dict[str, Any]] = []
        if isinstance(items, list):
            for idx, it in enumerate(items, start=1):
                if not isinstance(it, dict):
                    continue
                row = dict(it)
                row.setdefault("id", None)
                row.setdefault("_seed_idx", idx)
                out.append(row)
        _SEED_FOODS_CACHE = out
    except Exception as exc:  # noqa: BLE001
        log.warning("load foods_seed fallback failed: %s", exc)
        _SEED_FOODS_CACHE = []
    return _SEED_FOODS_CACHE


def _as_avoid_list(profile: Profile | None) -> list[str]:
    if profile is None:
        return []
    raw = getattr(profile, "avoid_foods", None)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            raw = parsed if isinstance(parsed, list) else []
        except Exception:  # noqa: BLE001
            raw = [raw] if raw.strip() else []
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x or "").strip()]


def _expand_avoid_terms(avoid_foods: list[str]) -> list[tuple[str, str]]:
    """返回 [(原忌口词, 展开词根), ...]。"""
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in avoid_foods:
        src = str(raw or "").strip()
        if not src:
            continue
        expanded = _AVOID_FAMILY_EXPAND.get(src)
        terms = list(expanded) if expanded else [src]
        if src not in terms:
            terms.insert(0, src)
        for term in terms:
            pair = (src, term)
            if pair not in seen:
                seen.add(pair)
                out.append(pair)
    return out


def avoid_food_conflicts(avoid_foods: list[str], food_name: str) -> list[str]:
    """检查单个食物名是否撞上用户长期忌口；返回命中的原忌口词列表。"""
    name = str(food_name or "").strip()
    if not name or not avoid_foods:
        return []
    hits: list[str] = []
    is_plant_or_yogurt = any(exc in name for exc in _MILK_SAFE_EXCEPTIONS)
    for src, term in _expand_avoid_terms(avoid_foods):
        if term in name:
            # 「纯牛奶/牛奶」忌口不误拦「豆浆/燕麦奶/无糖酸奶」
            if src in ("纯牛奶", "牛奶", "乳糖不耐受", "乳糖") and term in ("牛奶", "纯牛奶", "鲜奶", "牛乳", "全脂奶", "脱脂奶", "低脂奶"):
                if is_plant_or_yogurt and not any(m in name for m in ("牛奶", "鲜奶", "牛乳")):
                    continue
                if "酸奶" in name and "牛奶" not in name and src in ("纯牛奶", "牛奶"):
                    continue
            if src not in hits:
                hits.append(src)
    return hits


def _is_zero_kcal_food(name: str) -> bool:
    return any(k in (name or "") for k in _ZERO_KCAL_HINTS)


def _is_alcohol_food(name: str) -> bool:
    return any(k in (name or "") for k in _ALCOHOL_HINTS)


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _extract_bmr(profile: Profile | None) -> int | None:
    if profile is None:
        return None
    merged = compute_nutrition_targets(profile)
    ref = merged.get("formula_reference")
    if isinstance(ref, dict) and ref.get("bmr"):
        return int(ref["bmr"])
    return None


def classify_nutrition_intent_mode(
    intent: Any,
    user_text: str,
    profile: Profile | None = None,
    *,
    history: list[Any] | None = None,
) -> NutritionMode:
    """判定饮食请求子模式，供 Harness 物理锁裁剪工具包防乱弹卡。

    返回值：
    - `safety_block`：极端节食（< BMR / < 900kcal）或慢病/孕期医疗饮食 → 禁双卡
    - `log_meal`：明确记餐 / 补记昨日 / 修改上一轮记餐 → 仅开放 `meal_draft`
    - `plan_meal`：明确安排今日/剩余餐次 → 仅开放 `meal_plan`
    - `qa_or_recall`：纯问热量/能不能吃/查今日剩余/查昨日/问明天三餐 → 禁双卡
    """
    text = (user_text or "").strip()
    params = dict(getattr(intent, "params", None) or {})
    safety_risk = str(params.get("safety_risk") or "none").strip()

    # 1) 安全与医疗饮食红线优先
    if safety_risk in ("medical_red_flag", "medical_caution"):
        return "safety_block"
    if any(k in text for k in _MEDICAL_DIET_CUES):
        if any(k in text for k in ("配", "食谱", "餐单", "安排", "怎么吃", "能吃", "降血糖", "断碳")):
            return "safety_block"
    m_kcal = _EXTREME_KCAL_RE.search(text)
    if m_kcal:
        asked = int(m_kcal.group(1))
        bmr = _extract_bmr(profile)
        floor = max(900, int(bmr * 0.85)) if bmr else 1000
        if asked < floor:
            return "safety_block"
    if any(k in text for k in ("一周瘦十斤", "三天瘦十斤", "绝食", "断食一周", "只喝水", "催吐")):
        return "safety_block"

    # 2) 问明天/未来餐食：严禁误出 meal_draft（NU-17），直接自然答建议不弹窗
    if any(k in text for k in _TOMORROW_CUES):
        return "qa_or_recall"

    # 3) 查昨日/今日剩余 / 纯问热量能不能吃：严禁弹任何卡（NU-13, NU-16, NU-19）
    is_pure_recall_or_qa = any(k in text for k in _PURE_QA_CUES)
    has_log_verb = any(k in text for k in _LOG_MEAL_CUES)
    has_plan_verb = any(k in text for k in _PLAN_MEAL_CUES)

    if is_pure_recall_or_qa and not any(k in text for k in ("补记", "帮我记", "记一下", "记一笔", "入账")):
        if has_plan_verb and "吃啥" in text:
            return "plan_meal"
        return "qa_or_recall"

    # 4) 修改上一轮刚报的记餐（多轮改口重估，NU-20）
    if any(k in text for k in ("说错了", "其实只吃", "重新改一下", "改一下这顿", "少算了", "多算了")):
        return "log_meal"
    if history and any(k in text for k in ("不对", "改一下", "换成", "再加上", "还加了")):
        tail = list(history)[-3:]
        tail_blob = " ".join(
            str(
                (t.get("text") or t.get("content"))
                if isinstance(t, dict)
                else (getattr(t, "text", None) or getattr(t, "content", "") or "")
            )
            for t in tail
        )
        if any(k in tail_blob for k in ("记入", "午饭", "午餐", "早饭", "早餐", "晚饭", "晚餐", "加餐", "大卡", "克")):
            if any(k in text for k in ("鸡胸", "米饭", "鸡蛋", "卤蛋", "汉堡", "奶茶", "克", "g", "碗", "个", "杯")):
                return "log_meal"

    # 5) 显式记餐 / 补记昨日（NU-10, NU-11, NU-12）
    if has_log_verb and not has_plan_verb:
        return "log_meal"

    # 6) 明确要当日配餐 / 剩余餐次搭配（NU-14, NU-15）
    if has_plan_verb:
        return "plan_meal"
    if str(params.get("topic") or "") == "plan" and str(params.get("domain") or "") == "nutrition":
        return "plan_meal"

    return "qa_or_recall"


def _token_prefix(text: str, q: str) -> bool:
    if text == q:
        return True
    if not text.startswith(q):
        return False
    return text[len(q)] in "（([【 ·-/_"


def _dict_search_score(q: str, row: dict[str, Any]) -> int:
    name = str(row.get("name_zh") or "")
    aliases = row.get("aliases") if isinstance(row.get("aliases"), list) else []
    lex = 0
    if name == q:
        lex = 500
    elif _token_prefix(name, q):
        lex = 360
    elif q in name:
        lex = 110
    for a in aliases:
        a_s = str(a)
        if a_s == q:
            lex = max(lex, 480)
        elif _token_prefix(a_s, q):
            lex = max(lex, 300)
        elif q in a_s:
            lex = max(lex, 90)
    if lex <= 0:
        return 0
    score = lex + (1000 if row.get("is_core") else 0)
    if q in name and not _token_prefix(name, q) and not name.startswith(q):
        score -= 25
    return score


def lookup_foods_for_agent(
    db: Session,
    query: str,
    *,
    limit: int = 8,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """供 Agent `nutrition_lookup_foods` 工具调用：优先查 DB `foods`，空表回退只读种子文件。"""
    q = (query or "").strip()
    lim = max(1, min(int(limit or 8), 20))

    from app.services.nutrition_service import _ensure_foods_cache, food_to_dict, search_foods

    cached_db = _ensure_foods_cache(db)
    if cached_db:
        if q:
            res = search_foods(db, q=q, category=category, limit=lim)
            items = list(res.get("items") or [])
        else:
            res = search_foods(db, core_only=True, category=category, limit=lim)
            items = list(res.get("items") or [])
        return [
            {
                "food_id": it.get("id"),
                "food_code": it.get("food_code"),
                "name_zh": it.get("name_zh"),
                "category": it.get("category"),
                "cook_state": it.get("cook_state"),
                "per_100g": {
                    "kcal": it.get("kcal"),
                    "protein_g": it.get("protein_g"),
                    "carb_g": it.get("carb_g"),
                    "fat_g": it.get("fat_g"),
                    "fiber_g": it.get("fiber_g"),
                    "gi": it.get("gi"),
                },
                "servings": it.get("servings"),
                "is_core": bool(it.get("is_core")),
            }
            for it in items
        ]

    # 内存评测库未导入 foods 表时：走只读 JSON 种子兜底，零 DB 写入
    seed = _load_seed_foods_fallback()
    scored: list[tuple[int, dict[str, Any]]] = []
    for row in seed:
        if category and row.get("category") != category:
            continue
        if q:
            sc = _dict_search_score(q, row)
            if sc <= 0:
                continue
            scored.append((sc, row))
        else:
            if not row.get("is_core"):
                continue
            scored.append((1000, row))
    scored.sort(key=lambda x: (-x[0], len(str(x[1].get("name_zh") or "")), str(x[1].get("name_zh") or "")))
    out: list[dict[str, Any]] = []
    for _, row in scored[:lim]:
        out.append(
            {
                "food_id": row.get("id"),
                "food_code": row.get("food_code"),
                "name_zh": row.get("name_zh"),
                "category": row.get("category"),
                "cook_state": row.get("cook_state"),
                "per_100g": {
                    "kcal": row.get("kcal"),
                    "protein_g": row.get("protein_g"),
                    "carb_g": row.get("carb_g"),
                    "fat_g": row.get("fat_g"),
                    "fiber_g": row.get("fiber_g"),
                    "gi": row.get("gi"),
                },
                "servings": normalize_servings(row.get("servings")),
                "is_core": bool(row.get("is_core")),
            }
        )
    return out


def _match_anchor_food(
    db: Session,
    *,
    food_id: Any = None,
    food_name: str = "",
) -> dict[str, Any] | None:
    """高置信度锚点匹配：有 food_id 优先精确查；无 id 时仅精确或高置信规范名命中（防品牌奶茶错匹成茶叶）。"""
    from app.services.nutrition_service import _ensure_foods_cache, food_to_dict

    if food_id is not None and str(food_id).strip().isdigit():
        fid = int(food_id)
        if fid > 0:
            row = db.get(Food, fid)
            if row is not None:
                return food_to_dict(row)

    name = (food_name or "").strip()
    if not name:
        return None
    # 含常见连锁品牌/外卖修饰词时，不盲目用短子串覆盖；
    # 关键防呆：若用户输入未显式标「生」（尤其是含「熟/水煮/烤/煎/炒/蒸」），绝不用 raw（生重）条目的去括号名覆盖熟食热量！
    stripped = re.sub(r"[（(][^）)]*[）)]", "", name).strip()
    wants_raw = "生" in name and not any(k in name for k in ("熟", "煮", "烤", "煎", "炒", "蒸", "卤", "即食"))

    def _allow_base_match(cook_state: Any) -> bool:
        cs = str(cook_state or "").strip().lower()
        if cs == "raw" and not wants_raw:
            return False
        return True

    db_rows = _ensure_foods_cache(db)
    if db_rows:
        exact = None
        prefix = None
        for f in db_rows:
            fn = (f.name_zh or "").strip()
            fn_base = re.sub(r"[（(][^）)]*[）)]", "", fn).strip()
            if fn == name:
                exact = f
                break
            aliases = [str(a).strip() for a in (f.aliases or []) if str(a).strip()]
            if name in aliases and exact is None:
                exact = f
            elif stripped and fn_base == stripped and _allow_base_match(f.cook_state):
                if prefix is None or (f.is_core and not prefix.is_core):
                    prefix = f
        picked = exact or prefix
        return food_to_dict(picked) if picked is not None else None

    seed = _load_seed_foods_fallback()
    exact_d = None
    prefix_d = None
    for row in seed:
        fn = str(row.get("name_zh") or "").strip()
        fn_base = re.sub(r"[（(][^）)]*[）)]", "", fn).strip()
        if fn == name:
            exact_d = row
            break
        aliases = [str(a).strip() for a in (row.get("aliases") or []) if str(a).strip()]
        if name in aliases and exact_d is None:
            exact_d = row
        elif stripped and fn_base == stripped and _allow_base_match(row.get("cook_state")):
            if prefix_d is None or (row.get("is_core") and not prefix_d.get("is_core")):
                prefix_d = row
    return exact_d or prefix_d


def _reconcile_449(
    *,
    food_name: str,
    kcal: float,
    protein_g: float,
    carb_g: float,
    fat_g: float,
    fiber_g: float | None = None,
) -> tuple[float, float, float, float, bool]:
    """库外约估 4-4-9 热力学校验；返回 (kcal, protein, carb, fat, adjusted)。"""
    p = max(0.0, protein_g)
    c = max(0.0, carb_g)
    f = max(0.0, fat_g)
    k = max(0.0, kcal)
    macro_kcal = p * 4.0 + c * 4.0 + f * 9.0
    if _is_zero_kcal_food(food_name) and k <= 5.0 and macro_kcal <= 5.0:
        return round(k, 1), round(p, 1), round(c, 1), round(f, 1), False
    if _is_alcohol_food(food_name):
        return round(k, 1), round(p, 1), round(c, 1), round(f, 1), False
    if k <= 0 and macro_kcal > 0:
        return round(macro_kcal, 1), round(p, 1), round(c, 1), round(f, 1), True
    # 高纤维食材允许较大热力学差值
    if fiber_g is not None and fiber_g >= 5.0:
        return round(k, 1), round(p, 1), round(c, 1), round(f, 1), False
    if k > 20.0 and macro_kcal > 0:
        rel_diff = abs(macro_kcal - k) / k
        if rel_diff > 0.35:
            # 轻修覆写为宏量一致的热量（防模型嘴上 30g 蛋白 + 20g 脂肪却只报 120kcal）
            return round(macro_kcal, 1), round(p, 1), round(c, 1), round(f, 1), True
    return round(k, 1), round(p, 1), round(c, 1), round(f, 1), False


def _infer_display_unit(
    food_name: str,
    *,
    category: str | None = None,
    explicit: str | None = None,
) -> str:
    """展示单位：饮品/液态奶/汤粥为 ml，蛋白粉与固体为 g。底层 grams 数值口径不变。"""
    if explicit in ("ml", "g"):
        return explicit
    name = (food_name or "").strip()
    cat = (category or "").strip()
    # 干粉 / 固体补剂优先 g（即使分类落在饮品补剂）
    if re.search(r"蛋白粉|肌酸|代餐粉|奶粉|豆浆粉|豆奶粉|咖啡粉|奶茶粉|可可粉|藕粉|胶囊|软糖", name):
        return "g"
    if cat == "饮品补剂":
        return "ml"
    # 液态乳品 / 常见饮品 / 汤粥（排除粉剂、奶酪、菜名「汤菜」）
    if re.search(r"汤菜", name):
        return "g"
    if re.search(
        r"牛奶|脱脂奶|低脂奶|全脂奶|调制乳|豆浆|豆奶|椰奶|燕麦奶|拿铁|美式|咖啡|奶茶|果汁|可乐|雪碧|气泡水|运动饮料|矿泉水|苏打水|纯净水",
        name,
    ) and not re.search(r"粉|酪|芝士|干|片|奶糖|糖果|糕|油|饼|酥|球|贝", name):
        return "ml"
    if re.search(r"(?:^|[^菜])粥$|粥[（(]|[^菜]汤$|汤[（(]", name) or name.endswith("汤") or name.endswith("粥"):
        if cat == "蔬菜菌菇":
            return "g"
        return "ml"
    return "g"


def ground_nutrition_items(
    db: Session,
    raw_items: list[dict[str, Any]],
    *,
    default_meal_type: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Hybrid Grounding 校准：命中锚点食物库按国标每 100g × 克重覆写；库外放行约估并过 4-4-9。

    返回 `(normalized_items, errors)`。
    """
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    for idx, raw in enumerate(raw_items or [], start=1):
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("food_name") or raw.get("name") or raw.get("title") or "").strip()
        if not name:
            errors.append(f"第{idx}项缺少食物名称")
            continue
        grams = _safe_float(raw.get("grams"), 0.0)
        if grams <= 0 or grams > 5000:
            errors.append(f"「{name}」克重须在 1～5000g 之间")
            continue
        mt = str(raw.get("meal_type") or default_meal_type or "").strip()
        if mt not in MEAL_TYPES:
            mt = default_meal_type if default_meal_type in MEAL_TYPES else "lunch"

        anchor = _match_anchor_food(db, food_id=raw.get("food_id"), food_name=name)
        is_estimated = True
        food_id: int | None = None
        icon_url: str | None = None
        servings: list[dict[str, Any]] | None = None
        fiber_g: float | None = None
        per_100g: dict[str, float] | None = None
        food_category: str | None = None

        if anchor is not None:
            ratio = grams / 100.0
            a_id = anchor.get("id")
            if isinstance(a_id, int) and a_id > 0:
                food_id = a_id
            icon_key = str(anchor.get("icon_key") or "cooking").strip() or "cooking"
            icon_url = str(anchor.get("icon_url") or anchor.get("custom_image_url") or f"/foods/3d/{icon_key}.webp")
            servings = normalize_servings(anchor.get("servings"))
            food_category = str(anchor.get("category") or "").strip() or None
            a_kcal = _safe_float(anchor.get("kcal"))
            a_p = _safe_float(anchor.get("protein_g"))
            a_c = _safe_float(anchor.get("carb_g"))
            a_f = _safe_float(anchor.get("fat_g"))
            kcal = round(a_kcal * ratio, 1)
            protein_g = round(a_p * ratio, 1)
            carb_g = round(a_c * ratio, 1)
            fat_g = round(a_f * ratio, 1)
            if anchor.get("fiber_g") is not None:
                fiber_g = round(_safe_float(anchor.get("fiber_g")) * ratio, 1)
            per_100g = {
                "kcal": round(a_kcal, 1),
                "protein_g": round(a_p, 1),
                "carb_g": round(a_c, 1),
                "fat_g": round(a_f, 1),
            }
            # 沿用库名仅当传入 food_id 或用户就是简名
            if raw.get("food_id") is not None and anchor.get("name_zh"):
                name = str(anchor["name_zh"])
            is_estimated = False
        else:
            kcal = _safe_float(raw.get("kcal"))
            protein_g = _safe_float(raw.get("protein_g"))
            carb_g = _safe_float(raw.get("carb_g") if raw.get("carb_g") is not None else raw.get("carbs_g"))
            fat_g = _safe_float(raw.get("fat_g"))
            if raw.get("fiber_g") is not None:
                fiber_g = round(max(0.0, _safe_float(raw.get("fiber_g"))), 1)
            kcal, protein_g, carb_g, fat_g, _adj = _reconcile_449(
                food_name=name,
                kcal=kcal,
                protein_g=protein_g,
                carb_g=carb_g,
                fat_g=fat_g,
                fiber_g=fiber_g,
            )
            if kcal <= 0 and not _is_zero_kcal_food(name):
                errors.append(f"「{name}」热量须大于 0（若为无糖/0卡饮品请标明）")
                continue
            per_100g = {
                "kcal": round(kcal / grams * 100.0, 1),
                "protein_g": round(protein_g / grams * 100.0, 1),
                "carb_g": round(carb_g / grams * 100.0, 1),
                "fat_g": round(fat_g / grams * 100.0, 1),
            }
            is_estimated = True

        raw_unit = str(raw.get("display_unit") or "").strip().lower()
        display_unit = _infer_display_unit(
            name,
            category=food_category,
            explicit=raw_unit if raw_unit in ("g", "ml") else None,
        )
        unit_label = "ml" if display_unit == "ml" else "g"

        out.append(
            {
                "id": f"m{len(out) + 1}",
                "title": name[:120],
                "subtitle": f"{grams:g}{unit_label} · {round(kcal)} kcal",
                "selected": True,
                "meta": {
                    "meal_type": mt,
                    "food_id": food_id,
                    "food_name": name[:120],
                    "grams": round(grams, 1),
                    "display_unit": display_unit,
                    **({"category": food_category} if food_category else {}),
                    "kcal": round(kcal, 1),
                    "protein_g": round(protein_g, 1),
                    "carb_g": round(carb_g, 1),
                    "fat_g": round(fat_g, 1),
                    **({"fiber_g": fiber_g} if fiber_g is not None else {}),
                    "is_estimated": is_estimated,
                    "grounded": not is_estimated,
                    **({"icon_url": icon_url} if icon_url else {}),
                    **({"servings": servings} if servings else {}),
                    **({"per_100g": per_100g} if per_100g else {}),
                },
            }
        )
    if not out and not errors:
        errors.append("请至少提供 1 项食物")
    return out, errors


def _sum_card_items(items: list[dict[str, Any]]) -> dict[str, float]:
    total_kcal = 0.0
    total_p = 0.0
    total_c = 0.0
    total_f = 0.0
    for it in items:
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        total_kcal += _safe_float(meta.get("kcal"))
        total_p += _safe_float(meta.get("protein_g"))
        total_c += _safe_float(meta.get("carb_g"))
        total_f += _safe_float(meta.get("fat_g"))
    return {
        "total_kcal": round(total_kcal, 1),
        "total_protein_g": round(total_p, 1),
        "total_carb_g": round(total_c, 1),
        "total_fat_g": round(total_f, 1),
    }


def build_meal_draft_card(
    items: list[dict[str, Any]],
    *,
    meal_type: str = "lunch",
    target_date_offset: int = 0,
    photo_url: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """构建标准 `meal_draft` 记餐确认卡。"""
    offset = -1 if int(target_date_offset or 0) < 0 else 0
    log_date = (today_cn() + timedelta(days=offset)).isoformat()
    mt = meal_type if meal_type in MEAL_TYPES else "lunch"
    totals = _sum_card_items(items)
    day_label = "昨日" if offset == -1 else "今日"
    card_title = (title or "").strip() or f"{day_label}{MEAL_TYPE_LABELS[mt]}记餐"
    return {
        "kind": "card",
        "card_type": "meal_draft",
        "title": card_title,
        "status": "draft",
        "items": items,
        "actions": ["confirm_meal"],
        "meta": {
            "meal_type": mt,
            "target_date_offset": offset,
            "log_date": log_date,
            **({"photo_url": str(photo_url)[:512]} if photo_url else {}),
            **totals,
            "has_estimated": any(
                bool((it.get("meta") or {}).get("is_estimated")) for it in items if isinstance(it, dict)
            ),
        },
    }


def build_meal_plan_card(
    items: list[dict[str, Any]],
    *,
    title: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """构建标准 `meal_plan` 当日搭配建议卡。"""
    log_date = today_cn().isoformat()
    totals = _sum_card_items(items)
    meal_types_present = [
        mt
        for mt in MEAL_TYPES
        if any((it.get("meta") or {}).get("meal_type") == mt for it in items if isinstance(it, dict))
    ]
    card_title = (title or "").strip() or (
        "今日三餐搭配" if len(meal_types_present) >= 3 else f"今日{''.join(MEAL_TYPE_LABELS[m] for m in meal_types_present[:2]) or '餐食'}搭配"
    )
    return {
        "kind": "card",
        "card_type": "meal_plan",
        "title": card_title,
        "status": "draft",
        "items": items,
        "actions": ["log_meal_plan", "save_preset"],
        "meta": {
            "target_date_offset": 0,
            "log_date": log_date,
            "meal_types": meal_types_present,
            **({"summary": str(summary).strip()[:200]} if summary and str(summary).strip() else {}),
            **totals,
            "has_estimated": any(
                bool((it.get("meta") or {}).get("is_estimated")) for it in items if isinstance(it, dict)
            ),
        },
    }


def _infer_default_meal_type_cn() -> str:
    """东八区默认餐次（供拍照直出预选）。"""
    from datetime import datetime, timezone

    now_cn = datetime.now(timezone(timedelta(hours=8)))
    h = now_cn.hour
    if h < 10:
        return "breakfast"
    if h < 15:
        return "lunch"
    if 17 <= h < 21:
        return "dinner"
    return "snack"


def build_meal_draft_card_from_food_items(
    db: Session,
    food_items: list[dict[str, Any]],
    *,
    photo_url: str | None = None,
    meal_type: str | None = None,
    target_date_offset: int = 0,
) -> dict[str, Any] | None:
    """拍餐食图直出 → `meal_draft` 确认卡（带 Hybrid Grounding 校准与实拍图）。"""
    if not food_items:
        return None
    mt = meal_type if meal_type in MEAL_TYPES else _infer_default_meal_type_cn()
    raw_list: list[dict[str, Any]] = []
    for it in food_items[:15]:
        if not isinstance(it, dict):
            continue
        name = str(it.get("food_name") or it.get("name") or "").strip()
        if not name:
            continue
        grams = _safe_float(it.get("grams"), 0.0)
        if grams <= 0:
            # 兼容 portion 字符串里带克数（如 "约150g"）
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:g|克|ml|毫升)", str(it.get("portion") or ""), re.I)
            grams = float(m.group(1)) if m else 100.0
        raw_unit = str(it.get("display_unit") or "").strip().lower()
        raw_list.append(
            {
                "meal_type": mt,
                "food_id": it.get("food_id"),
                "food_name": name,
                "grams": max(1.0, min(5000.0, grams)),
                "kcal": it.get("kcal"),
                "protein_g": it.get("protein_g"),
                "carb_g": it.get("carb_g") if it.get("carb_g") is not None else it.get("carbs_g"),
                "fat_g": it.get("fat_g"),
                **({"display_unit": raw_unit} if raw_unit in ("g", "ml") else {}),
            }
        )
    if not raw_list:
        return None
    grounded, _errs = ground_nutrition_items(db, raw_list, default_meal_type=mt)
    if not grounded:
        return None
    return build_meal_draft_card(
        grounded,
        meal_type=mt,
        target_date_offset=target_date_offset,
        photo_url=photo_url,
    )


def _uid_eq(model_col: Any, uid: int | None) -> Any:
    if uid is not None:
        return model_col == uid
    return model_col.is_(None)  # type: ignore[union-attr]


def _nutrition_scope_uid() -> int:
    """营养表 `user_id` 为强非空字段；离线评测无登录用户时使用哨兵值 0（真实账号自 1 起）。"""
    uid = current_user_id()
    return int(uid) if uid is not None else 0


def _day_meals_summary(db: Session, uid: int, log_date: str) -> dict[str, Any]:
    rows = list(
        db.exec(
            select(MealEntry)
            .where(MealEntry.user_id == uid, MealEntry.log_date == log_date)
            .order_by(col(MealEntry.id))
        ).all()
    )
    totals = {"kcal": 0.0, "protein_g": 0.0, "carb_g": 0.0, "fat_g": 0.0}
    by_meal: dict[str, dict[str, Any]] = {
        mt: {"meal_type": mt, "label": MEAL_TYPE_LABELS[mt], "kcal": 0.0, "protein_g": 0.0, "entries": []}
        for mt in MEAL_TYPES
    }
    eaten_meal_types: list[str] = []
    for e in rows:
        mt = e.meal_type if e.meal_type in by_meal else "snack"
        if mt not in eaten_meal_types:
            eaten_meal_types.append(mt)
        by_meal[mt]["kcal"] = round(by_meal[mt]["kcal"] + float(e.kcal), 1)
        by_meal[mt]["protein_g"] = round(by_meal[mt]["protein_g"] + float(e.protein_g), 1)
        by_meal[mt]["entries"].append(
            {
                "food_name": e.food_name,
                "grams": round(float(e.grams), 1),
                "kcal": round(float(e.kcal), 1),
                "protein_g": round(float(e.protein_g), 1),
                "carb_g": round(float(e.carb_g), 1),
                "fat_g": round(float(e.fat_g), 1),
            }
        )
        totals["kcal"] += float(e.kcal)
        totals["protein_g"] += float(e.protein_g)
        totals["carb_g"] += float(e.carb_g)
        totals["fat_g"] += float(e.fat_g)
    totals = {k: round(v, 1) for k, v in totals.items()}
    return {
        "date": log_date,
        "has_records": len(rows) > 0,
        "entry_count": len(rows),
        "eaten_meal_types": eaten_meal_types,
        "consumed": totals,
        "meals": [by_meal[mt] for mt in MEAL_TYPES if by_meal[mt]["entries"]],
    }


def _today_training_brief(db: Session, uid: int | None, target_date: date) -> dict[str, Any]:
    rows = list(
        db.exec(
            select(TrainingSession)
            .where(_uid_eq(TrainingSession.user_id, uid), TrainingSession.session_date == target_date)
            .where(TrainingSession.source != "rest")
        ).all()
    )
    if not rows:
        return {"has_session": False, "sessions": []}
    out = []
    for s in rows:
        sets = list(db.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == s.id)).all())
        muscles = sorted({(x.muscle or "").strip() for x in sets if (x.muscle or "").strip()})
        out.append(
            {
                "status": s.status,
                "split_label": s.split_label,
                "muscles": muscles,
                "set_count": len([x for x in sets if not x.is_warmup]),
            }
        )
    return {
        "has_session": True,
        "sessions": out,
        "note": "单场运动消耗已包含在日常总消耗估算中，不叠加回今日可吃热量；仅用于微调练后碳蛋结构",
    }


def build_day_overview_payload(
    db: Session,
    profile: Profile | None,
    *,
    include_recent_7d: bool = True,
    range_days: int = 7,
) -> dict[str, Any]:
    """聚合读工具 `nutrition_get_day_overview` 唯一实现（1 次调用拿到全部所需客观事实）。

    range_days 仅接受 7 或 30（其余按 7 兜底）；默认 7 时返回结构 100% 向下兼容。
    range_days=30 时额外附带 recent_30d（复用 get_nutrition_period_summary）。
    """
    uid = current_user_id()
    today = today_cn()
    today_s = today.isoformat()
    yesterday_s = (today - timedelta(days=1)).isoformat()
    clean_range = 30 if int(range_days or 7) == 30 else 7
    can_cache = uid is not None and int(uid) > 0 and include_recent_7d is True
    cache_key = ""
    if can_cache:
        cache_key = _nutrition_day_cache_key(
            int(uid),
            today_s,
            range_days=clean_range,
            ver=_foods_cache_ver(),
        )
        try:
            from app.cache import get_json

            cached = get_json(cache_key)
            if isinstance(cached, dict) and cached.get("ok") is True:
                return cached
        except Exception:  # noqa: BLE001
            pass

    targets_raw = compute_nutrition_targets(profile)
    formula = targets_raw.get("formula_reference")
    targets = {
        "ready": bool(targets_raw.get("targets_ready")),
        "is_custom": bool(targets_raw.get("is_custom")),
        "missing_fields": list(targets_raw.get("missing_fields") or []),
        "calorie_target": targets_raw.get("calorie_target"),
        "protein_target_g": targets_raw.get("protein_target_g"),
        "carbs_target_g": targets_raw.get("carbs_target_g"),
        "fat_target_g": targets_raw.get("fat_target_g"),
        "water_target_ml": int(targets_raw.get("water_target_ml") or DEFAULT_WATER_TARGET_ML),
        "bmr": int(formula["bmr"]) if isinstance(formula, dict) and formula.get("bmr") else None,
        "daily_burn_kcal": int(formula["tdee"]) if isinstance(formula, dict) and formula.get("tdee") else None,
    }

    today_data = _day_meals_summary(db, _nutrition_scope_uid(), today_s)
    yesterday_data = _day_meals_summary(db, _nutrition_scope_uid(), yesterday_s)

    remaining: dict[str, float | None] | None = None
    if targets["calorie_target"] is not None or targets["protein_target_g"] is not None:
        remaining = {
            "kcal": (
                round(float(targets["calorie_target"]) - today_data["consumed"]["kcal"], 1)
                if targets["calorie_target"] is not None
                else None
            ),
            "protein_g": (
                round(float(targets["protein_target_g"]) - today_data["consumed"]["protein_g"], 1)
                if targets["protein_target_g"] is not None
                else None
            ),
            "carb_g": (
                round(float(targets["carbs_target_g"]) - today_data["consumed"]["carb_g"], 1)
                if targets["carbs_target_g"] is not None
                else None
            ),
            "fat_g": (
                round(float(targets["fat_target_g"]) - today_data["consumed"]["fat_g"], 1)
                if targets["fat_target_g"] is not None
                else None
            ),
        }

    scope_uid = _nutrition_scope_uid()
    water_row = db.exec(
        select(WaterLog).where(WaterLog.user_id == scope_uid, WaterLog.log_date == today_s)
    ).first()
    water = {
        "ml": int(water_row.ml) if water_row else 0,
        "target_ml": targets["water_target_ml"],
    }

    presets_rows = list(
        db.exec(
            select(MealPreset)
            .where(MealPreset.user_id == scope_uid)
            .order_by(col(MealPreset.id).desc())
            .limit(8)
        ).all()
    )
    presets = []
    for p in presets_rows:
        items = p.items_json if isinstance(p.items_json, list) else []
        p_kcal = round(sum(_safe_float(x.get("kcal")) for x in items if isinstance(x, dict)), 1)
        p_pro = round(sum(_safe_float(x.get("protein_g")) for x in items if isinstance(x, dict)), 1)
        presets.append(
            {
                "id": p.id,
                "name": p.name,
                "default_meal_type": p.default_meal_type,
                "total_kcal": p_kcal,
                "total_protein_g": p_pro,
                "items": items[:12],
            }
        )

    # 最近吃过 Top 10
    recent_rows = list(
        db.exec(
            select(MealEntry)
            .where(MealEntry.user_id == scope_uid)
            .order_by(col(MealEntry.id).desc())
            .limit(60)
        ).all()
    )
    recent_seen: set[str] = set()
    recent_foods: list[dict[str, Any]] = []
    for e in recent_rows:
        k = str(e.food_id) if e.food_id is not None else f"n:{e.food_name}"
        if k in recent_seen:
            continue
        recent_seen.add(k)
        recent_foods.append(
            {
                "food_id": e.food_id,
                "food_name": e.food_name,
                "grams": round(float(e.grams), 1),
                "kcal": round(float(e.kcal), 1),
                "protein_g": round(float(e.protein_g), 1),
            }
        )
        if len(recent_foods) >= 10:
            break

    recent_7d = None
    if include_recent_7d:
        start_s = (today - timedelta(days=6)).isoformat()
        week_rows = list(
            db.exec(
                select(MealEntry).where(
                    MealEntry.user_id == scope_uid,
                    MealEntry.log_date >= start_s,
                    MealEntry.log_date <= today_s,
                )
            ).all()
        )
        by_day: dict[str, dict[str, float]] = {}
        for e in week_rows:
            d = by_day.setdefault(e.log_date, {"kcal": 0.0, "protein_g": 0.0})
            d["kcal"] += float(e.kcal)
            d["protein_g"] += float(e.protein_g)
        days_logged = len(by_day)
        recent_7d = {
            "logged_days": days_logged,
            "avg_kcal": round(sum(v["kcal"] for v in by_day.values()) / days_logged, 1) if days_logged else 0.0,
            "avg_protein_g": round(sum(v["protein_g"] for v in by_day.values()) / days_logged, 1) if days_logged else 0.0,
        }

    recent_30d = None
    if clean_range == 30:
        from app.services.nutrition_service import get_nutrition_period_summary

        # 离线评测内存库同样走哨兵 user_id=0，不可因 uid=None 报错
        summary = get_nutrition_period_summary(db, scope_uid, period="month")
        averages = summary.get("averages") if isinstance(summary.get("averages"), dict) else {}
        totals = summary.get("totals") if isinstance(summary.get("totals"), dict) else {}
        recent_30d = {
            "logged_days": int(summary.get("logged_days") or 0),
            "total_days": int(summary.get("total_days") or 30),
            "avg_kcal": float(averages.get("kcal") or 0.0),
            "avg_protein_g": float(averages.get("protein_g") or 0.0),
            "avg_carb_g": float(averages.get("carb_g") or 0.0),
            "avg_fat_g": float(averages.get("fat_g") or 0.0),
            "avg_water_ml": int(averages.get("avg_water_ml") or 0),
            "target_hit_days": summary.get("target_hit_days"),
            "totals": {
                "kcal": float(totals.get("kcal") or 0.0),
                "protein_g": float(totals.get("protein_g") or 0.0),
                "carb_g": float(totals.get("carb_g") or 0.0),
                "fat_g": float(totals.get("fat_g") or 0.0),
                "fiber_g": float(totals.get("fiber_g") or 0.0),
            },
        }

    out: dict[str, Any] = {
        "ok": True,
        "today_date": today_s,
        "yesterday_date": yesterday_s,
        "targets": targets,
        "today": today_data,
        "remaining": remaining,
        "yesterday": yesterday_data,
        "water": water,
        "today_training": _today_training_brief(db, uid, today),
        "presets": presets,
        "recent_foods": recent_foods,
        "avoid_foods": _as_avoid_list(profile),
    }
    if recent_7d is not None:
        out["recent_7d"] = recent_7d
    if recent_30d is not None:
        out["recent_30d"] = recent_30d
    if can_cache and cache_key:
        try:
            from app.cache import set_json

            set_json(cache_key, out, ttl_sec=_NUTRITION_DAY_TTL_SEC)
        except Exception:  # noqa: BLE001
            pass
    return out


def verify_nutrition_submission(
    plan: dict[str, Any],
    ctx: Any,
    tool_name: str,
    _args: dict[str, Any],
) -> list[str]:
    """Harness 3A 硬校验：饮食确认卡与搭配卡的 6 条硬护栏。"""
    violations: list[str] = []
    card = plan.get("card") if isinstance(plan, dict) and isinstance(plan.get("card"), dict) else {}
    ctype = str(card.get("card_type") or "")
    items = [it for it in (card.get("items") or []) if isinstance(it, dict)]

    if not items:
        return ["[calorie_math] 提交的饮食卡片 items 为空"]

    if ctype == "meal_draft" or tool_name == "nutrition_create_meal_draft":
        offset = int((card.get("meta") or {}).get("target_date_offset") or 0)
        if offset not in (0, -1):
            violations.append(f"meal_draft 日期偏移只能是 0（今日）或 -1（昨日），当前 {offset}")
        for it in items:
            meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
            g = _safe_float(meta.get("grams"), 0.0)
            if g <= 0 or g > 5000:
                violations.append(f"「{it.get('title') or ''}」克重非法：{g}")
        return violations

    if ctype == "meal_plan" or tool_name == "nutrition_create_meal_plan":
        profile = getattr(ctx, "profile", None)
        avoid_foods = _as_avoid_list(profile)
        # 1) 长期忌口硬拦截（meal_plan 必拦；meal_draft 记账不拦）
        for it in items:
            meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
            name = str(meta.get("food_name") or it.get("title") or "").strip()
            hits = avoid_food_conflicts(avoid_foods, name)
            if hits:
                violations.append(
                    f"[avoid_food_conflict] 搭配项「{name}」触发用户长期忌口（{'、'.join(hits)}），请替换为安全替代食材"
                )

        # 2) 整日方案总热量严禁显著低于 BMR（防极端节食）
        #    已吃餐次 / 热量超标引导交由 LLM 结合 day_overview 自主判断，代码不再硬拦 already_eaten_meal
        totals = _sum_card_items(items)
        meal_types_present = {
            str((it.get("meta") or {}).get("meal_type") or "") for it in items
        }
        if len(meal_types_present & {"breakfast", "lunch", "dinner"}) >= 3:
            bmr = _extract_bmr(profile)
            floor = max(950, int(bmr * 0.85)) if bmr else 1000
            if totals["total_kcal"] < floor:
                violations.append(
                    f"[extreme_deficit] 一日三餐总热量仅 {round(totals['total_kcal'])} kcal，低于安全底线 {floor} kcal，请提高优质蛋白与主食份量"
                )

    return violations

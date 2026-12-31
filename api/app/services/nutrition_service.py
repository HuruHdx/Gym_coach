"""二期营养 · 饮食闭环业务服务（东八区自然日 / 快照防篡改 / user_id 隔离）。"""

from __future__ import annotations

import math
import re
import threading
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.models import (
    Food,
    MealEntry,
    MealPreset,
    Profile,
    TrainingSession,
    TrainingSetLog,
    WaterLog,
    utcnow,
)
from app.services.nutrition_calc import (
    DEFAULT_WATER_TARGET_ML,
    compute_nutrition_targets,
)
from app.tenancy import current_user_id
from app.time_utils import today_cn

MEAL_TYPES = frozenset({"breakfast", "lunch", "dinner", "snack"})
MEAL_TYPE_ORDER = ("breakfast", "lunch", "dinner", "snack")
FOOD_CATEGORIES = frozenset(
    {
        "主食谷薯",
        "肉蛋水产",
        "豆奶乳品",
        "蔬菜菌菇",
        "水果",
        "坚果油脂",
        "饮品补剂",
        "常见熟食外食",
    }
)
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
MAX_BATCH_ITEMS = 30
MAX_LOOKBACK_DAYS = 365
DEFAULT_WATER_ML = 0

_PG_INT_MAX = 2_147_483_647

_foods_cache_lock = threading.Lock()
_foods_cache: list[Food] | None = None
_foods_cache_by_id: dict[int, Food] = {}
_foods_cache_version: int = 0  # 种子/后台写库后递增，防搜不到新补食物


def _require_uid() -> int:
    uid = current_user_id()
    if uid is None:
        raise HTTPException(status_code=403, detail="需要用户登录")
    return int(uid)


def _finite(value: float, *, field: str) -> float:
    if not math.isfinite(value):
        raise HTTPException(status_code=422, detail=f"{field} 必须为有限数值")
    return float(value)


def _clamp_int(value: int, *, field: str, lo: int, hi: int) -> int:
    if value < lo or value > hi:
        raise HTTPException(status_code=422, detail=f"{field} 超出合理范围 [{lo}, {hi}]")
    if abs(value) > _PG_INT_MAX:
        raise HTTPException(status_code=422, detail=f"{field} 超出整数边界")
    return int(value)


def parse_log_date(raw: str | None, *, allow_future: bool = False) -> str:
    """校验 YYYY-MM-DD；默认不允许大于 today_cn()；补记窗口近 365 天。"""
    today = today_cn()
    if not raw or not str(raw).strip():
        return today.isoformat()
    s = str(raw).strip()
    m = DATE_RE.match(s)
    if not m:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        dt = date(y, mo, d)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="无效日期") from exc
    if not allow_future and dt > today:
        raise HTTPException(status_code=422, detail="不允许记录未来日期")
    if dt < today - timedelta(days=MAX_LOOKBACK_DAYS):
        raise HTTPException(status_code=422, detail=f"仅支持近 {MAX_LOOKBACK_DAYS} 天内补记")
    return dt.isoformat()


def _token_prefix(text: str, q: str) -> bool:
    if text == q:
        return True
    if not text.startswith(q):
        return False
    if len(text) == len(q):
        return True
    return text[len(q)] in "（([【 ·-/_"


def _search_score(q: str, food: Food) -> int:
    name = food.name_zh or ""
    aliases = food.aliases if isinstance(food.aliases, list) else []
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
    s = lex + (1000 if food.is_core else 0)
    if q in name and not _token_prefix(name, q) and not name.startswith(q):
        s -= 25
    return s


def food_icon_url(food: Food) -> str:
    custom = (food.custom_image_url or "").strip()
    if custom:
        return custom
    key = (food.icon_key or "cooking").strip() or "cooking"
    return f"/foods/3d/{key}.webp"


def food_to_dict(food: Food) -> dict[str, Any]:
    from app.services.food_servings import normalize_servings

    servings = normalize_servings(getattr(food, "servings", None))
    return {
        "id": food.id,
        "food_code": food.food_code,
        "name_zh": food.name_zh,
        "aliases": list(food.aliases or []) if isinstance(food.aliases, list) else [],
        "category": food.category,
        "cook_state": food.cook_state,
        "kcal": food.kcal,
        "protein_g": food.protein_g,
        "carb_g": food.carb_g,
        "fat_g": food.fat_g,
        "fiber_g": food.fiber_g,
        "gi": food.gi,
        "sodium_mg": food.sodium_mg,
        "is_core": bool(food.is_core),
        "icon_key": food.icon_key,
        "icon_url": food_icon_url(food),
        "custom_image_url": food.custom_image_url,
        "source": food.source,
        "is_customized": bool(food.is_customized),
        "servings": servings,
    }


def _bump_foods_ver() -> None:
    try:
        from app.cache_keys import bump_foods_ver

        bump_foods_ver()
    except Exception:  # noqa: BLE001
        return


def reload_foods_cache(db: Session | None = None) -> int:
    """热重载进程内食物缓存（种子补插 / 后台改库后调用）。"""
    global _foods_cache, _foods_cache_by_id, _foods_cache_version
    if db is None:
        with _foods_cache_lock:
            _foods_cache = None
            _foods_cache_by_id = {}
            _foods_cache_version += 1
        _bump_foods_ver()
        return 0
    rows = list(db.exec(select(Food).order_by(col(Food.id))).all())
    # 预读字段并 detach，避免 Session 关闭 / commit expire 后搜到 DetachedInstanceError
    for r in rows:
        _ = (
            r.id,
            r.food_code,
            r.name_zh,
            r.aliases,
            r.category,
            r.cook_state,
            r.kcal,
            r.protein_g,
            r.carb_g,
            r.fat_g,
            r.fiber_g,
            r.gi,
            r.sodium_mg,
            r.is_core,
            r.icon_key,
            r.custom_image_url,
            r.source,
            r.is_customized,
            getattr(r, "servings", None),
        )
        try:
            db.expunge(r)
        except Exception:
            pass
    by_id = {int(r.id): r for r in rows if r.id is not None}
    with _foods_cache_lock:
        _foods_cache = rows
        _foods_cache_by_id = by_id
        _foods_cache_version += 1
    _bump_foods_ver()
    return len(rows)


def _ensure_foods_cache(db: Session) -> list[Food]:
    """带行数校验的读穿：库内条数变了（种子增量补插）自动失效旧缓存。"""
    with _foods_cache_lock:
        cached = _foods_cache
    if cached is not None:
        try:
            db_count = int(db.exec(select(func.count()).select_from(Food)).one() or 0)
        except Exception:
            db_count = -1
        if db_count < 0 or db_count == len(cached):
            return cached
    reload_foods_cache(db)
    with _foods_cache_lock:
        return list(_foods_cache or [])


def search_foods(
    db: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    core_only: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    offset = max(0, min(int(offset), 100_000))
    if category and category not in FOOD_CATEGORIES:
        raise HTTPException(status_code=422, detail="非法食物分类")

    foods = _ensure_foods_cache(db)
    query = (q or "").strip()

    scored: list[tuple[int, Food]] = []
    for food in foods:
        if core_only and not food.is_core:
            continue
        if category and food.category != category:
            continue
        if query:
            score = _search_score(query, food)
            if score <= 0:
                continue
            scored.append((score, food))
        else:
            # 无关键词：核心置顶，再按名称
            scored.append((1000 if food.is_core else 0, food))

    if query:
        scored.sort(key=lambda x: (-x[0], len(x[1].name_zh or ""), x[1].name_zh or ""))
    else:
        scored.sort(key=lambda x: (-x[0], x[1].name_zh or ""))

    total = len(scored)
    page = scored[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [food_to_dict(f) for _, f in page],
    }


def get_food(db: Session, food_id: int) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")
    return food_to_dict(food)


def get_recent_foods(db: Session, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 30))
    rows = db.exec(
        select(MealEntry)
        .where(MealEntry.user_id == user_id)
        .order_by(col(MealEntry.created_at).desc(), col(MealEntry.id).desc())
        .limit(200)
    ).all()
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for e in rows:
        key = str(e.food_id) if e.food_id else f"name:{e.food_name}"
        if key in seen:
            continue
        seen.add(key)
        food_dict = None
        if e.food_id:
            food = db.get(Food, e.food_id)
            if food:
                food_dict = food_to_dict(food)
        out.append(
            {
                "food_id": e.food_id,
                "food_name": e.food_name,
                "grams": e.grams,
                "kcal_per_100g": round(e.kcal / e.grams * 100, 2) if e.grams else None,
                "food": food_dict,
            }
        )
        if len(out) >= limit:
            break
    return out


def _macros_from_food(food: Food, grams: float) -> dict[str, float | None]:
    ratio = grams / 100.0
    fiber = None if food.fiber_g is None else round(float(food.fiber_g) * ratio, 2)
    return {
        "kcal": round(float(food.kcal) * ratio, 2),
        "protein_g": round(float(food.protein_g) * ratio, 2),
        "carb_g": round(float(food.carb_g) * ratio, 2),
        "fat_g": round(float(food.fat_g) * ratio, 2),
        "fiber_g": fiber,
    }


def _foods_by_ids(db: Session, food_ids: set[int]) -> dict[int, Food]:
    """从进程缓存取食物；缺失 id 再批量查表，避免 N+1。"""
    if not food_ids:
        return {}
    _ensure_foods_cache(db)
    with _foods_cache_lock:
        by_id = {fid: _foods_cache_by_id[fid] for fid in food_ids if fid in _foods_cache_by_id}
    missing = [fid for fid in food_ids if fid not in by_id]
    if missing:
        rows = db.exec(select(Food).where(col(Food.id).in_(missing))).all()
        for r in rows:
            if r.id is not None:
                by_id[int(r.id)] = r
    return by_id


def _entry_to_dict(
    e: MealEntry,
    *,
    foods_by_id: dict[int, Food] | None = None,
) -> dict[str, Any]:
    icon: str | None = None
    if e.food_id is not None:
        food = None
        if foods_by_id is not None:
            food = foods_by_id.get(int(e.food_id))
        if food is None:
            with _foods_cache_lock:
                food = _foods_cache_by_id.get(int(e.food_id))
        if food is not None:
            icon = food_icon_url(food)
    return {
        "id": e.id,
        "user_id": e.user_id,
        "log_date": e.log_date,
        "meal_type": e.meal_type,
        "food_id": e.food_id,
        "food_name": e.food_name,
        "grams": e.grams,
        "kcal": e.kcal,
        "protein_g": e.protein_g,
        "carb_g": e.carb_g,
        "fat_g": e.fat_g,
        "fiber_g": e.fiber_g,
        "source": e.source,
        "photo_url": e.photo_url,
        "icon_url": icon,
        "chat_turn_id": e.chat_turn_id,
        "batch_id": e.batch_id,
        "created_at": e.created_at.isoformat() + "Z" if e.created_at else None,
        "updated_at": e.updated_at.isoformat() + "Z" if e.updated_at else None,
    }


def _entries_to_dicts(db: Session, entries: list[MealEntry]) -> list[dict[str, Any]]:
    food_ids = {int(e.food_id) for e in entries if e.food_id is not None}
    foods_by_id = _foods_by_ids(db, food_ids)
    return [_entry_to_dict(e, foods_by_id=foods_by_id) for e in entries]


def _validate_grams(grams: float) -> float:
    g = _finite(grams, field="grams")
    if g <= 0 or g > 5000:
        raise HTTPException(status_code=422, detail="grams 须满足 0 < grams <= 5000")
    return g


def _validate_meal_type(meal_type: str) -> str:
    mt = (meal_type or "").strip()
    if mt not in MEAL_TYPES:
        raise HTTPException(status_code=422, detail="meal_type 须为 breakfast|lunch|dinner|snack")
    return mt


def _build_entry_from_item(
    db: Session,
    *,
    user_id: int,
    log_date: str,
    item: dict[str, Any],
    batch_id: str | None,
    default_source: str = "manual",
) -> MealEntry:
    meal_type = _validate_meal_type(str(item.get("meal_type") or ""))
    grams = _validate_grams(float(item.get("grams")))
    food_id = item.get("food_id")
    source = str(item.get("source") or default_source).strip() or default_source
    if source not in ("manual", "ai", "preset", "custom"):
        source = default_source

    photo_url = item.get("photo_url")
    chat_turn_id = item.get("chat_turn_id")
    if chat_turn_id is not None:
        chat_turn_id = _clamp_int(int(chat_turn_id), field="chat_turn_id", lo=1, hi=_PG_INT_MAX)

    now = utcnow()
    if food_id is not None:
        fid = _clamp_int(int(food_id), field="food_id", lo=1, hi=_PG_INT_MAX)
        food = db.get(Food, fid)
        if not food:
            raise HTTPException(status_code=422, detail=f"食物不存在: food_id={fid}")
        macros = _macros_from_food(food, grams)
        food_name = str(item.get("food_name") or food.name_zh).strip() or food.name_zh
        return MealEntry(
            user_id=user_id,
            log_date=log_date,
            meal_type=meal_type,
            food_id=fid,
            food_name=food_name[:120],
            grams=grams,
            kcal=float(macros["kcal"] or 0),
            protein_g=float(macros["protein_g"] or 0),
            carb_g=float(macros["carb_g"] or 0),
            fat_g=float(macros["fat_g"] or 0),
            fiber_g=macros["fiber_g"],
            source=source if source != "custom" else "manual",
            photo_url=str(photo_url)[:512] if photo_url else None,
            chat_turn_id=chat_turn_id,
            batch_id=batch_id,
            created_at=now,
            updated_at=now,
        )

    # 自定义记一笔
    food_name = str(item.get("food_name") or "").strip()
    if not food_name:
        raise HTTPException(status_code=422, detail="自定义记餐须提供 food_name")
    kcal = _finite(float(item.get("kcal", 0)), field="kcal")
    if kcal < 0 or kcal > 10000:
        raise HTTPException(status_code=422, detail="kcal 须在 [0, 10000]")
    protein_g = _finite(float(item.get("protein_g", 0)), field="protein_g")
    carb_g = _finite(float(item.get("carb_g", 0)), field="carb_g")
    fat_g = _finite(float(item.get("fat_g", 0)), field="fat_g")
    if protein_g < 0 or carb_g < 0 or fat_g < 0:
        raise HTTPException(status_code=422, detail="宏量营养素不可为负")
    fiber_raw = item.get("fiber_g")
    fiber_g = None if fiber_raw is None else _finite(float(fiber_raw), field="fiber_g")
    if fiber_g is not None and fiber_g < 0:
        raise HTTPException(status_code=422, detail="fiber_g 不可为负")

    return MealEntry(
        user_id=user_id,
        log_date=log_date,
        meal_type=meal_type,
        food_id=None,
        food_name=food_name[:120],
        grams=grams,
        kcal=round(kcal, 2),
        protein_g=round(protein_g, 2),
        carb_g=round(carb_g, 2),
        fat_g=round(fat_g, 2),
        fiber_g=None if fiber_g is None else round(fiber_g, 2),
        source=source if source in ("ai", "preset", "custom") else "custom",
        photo_url=str(photo_url)[:512] if photo_url else None,
        chat_turn_id=chat_turn_id,
        batch_id=batch_id,
        created_at=now,
        updated_at=now,
    )


def create_entries_batch(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    log_date = parse_log_date(body.get("log_date"))
    client_batch_id = body.get("client_batch_id")
    batch_id = str(client_batch_id).strip()[:64] if client_batch_id else None

    if batch_id:
        existing = list(
            db.exec(
                select(MealEntry).where(
                    MealEntry.user_id == uid,
                    MealEntry.batch_id == batch_id,
                )
            ).all()
        )
        if existing:
            return {
                "idempotent": True,
                "batch_id": batch_id,
                "log_date": log_date,
                "entries": _entries_to_dicts(db, existing),
            }

    items = body.get("items")
    if items is None and (body.get("food_name") is not None or body.get("food_id") is not None):
        # 单条简写：把顶层字段当作一条
        items = [body]
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=422, detail="items 不能为空")
    if len(items) > MAX_BATCH_ITEMS:
        raise HTTPException(status_code=422, detail=f"单次最多记入 {MAX_BATCH_ITEMS} 条")

    created: list[MealEntry] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise HTTPException(status_code=422, detail="items 每项须为对象")
        # 顶层 log_date / meal_type 可下沉
        item = dict(raw)
        if "meal_type" not in item and body.get("meal_type"):
            item["meal_type"] = body["meal_type"]
        entry = _build_entry_from_item(
            db,
            user_id=uid,
            log_date=log_date,
            item=item,
            batch_id=batch_id,
        )
        db.add(entry)
        created.append(entry)

    db.commit()
    for e in created:
        db.refresh(e)
    return {
        "idempotent": False,
        "batch_id": batch_id,
        "log_date": log_date,
        "entries": _entries_to_dicts(db, created),
    }


def _get_owned_entry(db: Session, entry_id: int, user_id: int) -> MealEntry:
    entry = db.get(MealEntry, entry_id)
    if not entry or entry.user_id != user_id:
        raise HTTPException(status_code=404, detail="餐食记录不存在")
    return entry


def patch_entry(db: Session, entry_id: int, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    entry = _get_owned_entry(db, entry_id, uid)
    changed = False

    if "log_date" in body and body["log_date"] is not None:
        entry.log_date = parse_log_date(str(body["log_date"]))
        changed = True
    if "meal_type" in body and body["meal_type"] is not None:
        entry.meal_type = _validate_meal_type(str(body["meal_type"]))
        changed = True

    new_grams = body.get("grams")
    if new_grams is not None:
        g = _validate_grams(float(new_grams))
        old_g = float(entry.grams) or 1.0
        # 按原条目自身单克快照比例重算（不被 foods 后续修改污染）
        ratio = g / old_g
        entry.grams = g
        entry.kcal = round(float(entry.kcal) * ratio, 2)
        entry.protein_g = round(float(entry.protein_g) * ratio, 2)
        entry.carb_g = round(float(entry.carb_g) * ratio, 2)
        entry.fat_g = round(float(entry.fat_g) * ratio, 2)
        if entry.fiber_g is not None:
            entry.fiber_g = round(float(entry.fiber_g) * ratio, 2)
        changed = True

        # custom 且显式传宏量时同步覆盖（改克数后的绝对值）
        if entry.source == "custom":
            if body.get("kcal") is not None:
                kcal = _finite(float(body["kcal"]), field="kcal")
                if kcal < 0 or kcal > 10000:
                    raise HTTPException(status_code=422, detail="kcal 须在 [0, 10000]")
                entry.kcal = round(kcal, 2)
            for field in ("protein_g", "carb_g", "fat_g"):
                if body.get(field) is not None:
                    v = _finite(float(body[field]), field=field)
                    if v < 0:
                        raise HTTPException(status_code=422, detail=f"{field} 不可为负")
                    setattr(entry, field, round(v, 2))
            if "fiber_g" in body:
                if body["fiber_g"] is None:
                    entry.fiber_g = None
                else:
                    fv = _finite(float(body["fiber_g"]), field="fiber_g")
                    if fv < 0:
                        raise HTTPException(status_code=422, detail="fiber_g 不可为负")
                    entry.fiber_g = round(fv, 2)

    if not changed and not any(k in body for k in ("grams", "meal_type", "log_date", "kcal", "protein_g", "carb_g", "fat_g", "fiber_g")):
        raise HTTPException(status_code=422, detail="无可更新字段")

    entry.updated_at = utcnow()
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return _entries_to_dicts(db, [entry])[0]


def delete_entry(db: Session, entry_id: int) -> dict[str, Any]:
    uid = _require_uid()
    entry = _get_owned_entry(db, entry_id, uid)
    db.delete(entry)
    db.commit()
    return {"ok": True, "id": entry_id}


def _empty_macros() -> dict[str, float]:
    return {"kcal": 0.0, "protein_g": 0.0, "carb_g": 0.0, "fat_g": 0.0, "fiber_g": 0.0}


def _training_hint(db: Session, user_id: int, log_date: str) -> dict[str, Any] | None:
    """只读轻提示：当日训练摘要。严禁叠加回可吃热量。"""
    try:
        day = date.fromisoformat(log_date)
    except ValueError:
        return None
    sessions = list(
        db.exec(
            select(TrainingSession).where(
                TrainingSession.user_id == user_id,
                TrainingSession.session_date == day,
            )
        ).all()
    )
    if not sessions:
        return {"has_session": False, "sessions": []}
    out_sessions = []
    for s in sessions:
        sets = list(
            db.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == s.id)).all()
        )
        muscles = sorted({(x.muscle or "").strip() for x in sets if (x.muscle or "").strip()})
        working = [x for x in sets if not x.is_warmup]
        out_sessions.append(
            {
                "id": s.id,
                "status": s.status,
                "split_label": s.split_label,
                "muscles": muscles,
                "set_count": len(working),
            }
        )
    return {
        "has_session": True,
        "sessions": out_sessions,
        "note": "训练消耗已含于每日总消耗估算，不叠加回今日可吃热量",
    }


def get_day_summary(db: Session, *, log_date: str | None = None) -> dict[str, Any]:
    uid = _require_uid()
    day = parse_log_date(log_date, allow_future=False)
    # 查往日允许；未来仍拒（parse 已拦）

    profile = db.exec(select(Profile).where(Profile.user_id == uid)).first()
    targets_payload = compute_nutrition_targets(profile)

    entries = list(
        db.exec(
            select(MealEntry)
            .where(MealEntry.user_id == uid, MealEntry.log_date == day)
            .order_by(col(MealEntry.id))
        ).all()
    )

    consumed = _empty_macros()
    meals: dict[str, dict[str, Any]] = {
        mt: {
            "meal_type": mt,
            "subtotal_kcal": 0.0,
            "subtotal_protein_g": 0.0,
            "subtotal_carb_g": 0.0,
            "subtotal_fat_g": 0.0,
            "entries": [],
        }
        for mt in MEAL_TYPE_ORDER
    }
    entry_dicts = _entries_to_dicts(db, entries)
    for e, ed in zip(entries, entry_dicts):
        mt = e.meal_type if e.meal_type in meals else "snack"
        bucket = meals[mt]
        bucket["entries"].append(ed)
        bucket["subtotal_kcal"] = round(bucket["subtotal_kcal"] + float(e.kcal), 2)
        bucket["subtotal_protein_g"] = round(bucket["subtotal_protein_g"] + float(e.protein_g), 2)
        bucket["subtotal_carb_g"] = round(bucket["subtotal_carb_g"] + float(e.carb_g), 2)
        bucket["subtotal_fat_g"] = round(bucket["subtotal_fat_g"] + float(e.fat_g), 2)
        consumed["kcal"] += float(e.kcal)
        consumed["protein_g"] += float(e.protein_g)
        consumed["carb_g"] += float(e.carb_g)
        consumed["fat_g"] += float(e.fat_g)
        if e.fiber_g is not None:
            consumed["fiber_g"] += float(e.fiber_g)

    for k in consumed:
        consumed[k] = round(consumed[k], 2)

    remaining = None
    if targets_payload["targets_ready"]:
        remaining = {
            "kcal": round(float(targets_payload["calorie_target"]) - consumed["kcal"], 2),
            "protein_g": round(float(targets_payload["protein_target_g"]) - consumed["protein_g"], 2),
            "carb_g": round(float(targets_payload["carbs_target_g"]) - consumed["carb_g"], 2),
            "fat_g": round(float(targets_payload["fat_target_g"]) - consumed["fat_g"], 2),
        }

    water_row = db.exec(
        select(WaterLog).where(WaterLog.user_id == uid, WaterLog.log_date == day)
    ).first()
    water_target = int(targets_payload["water_target_ml"] or DEFAULT_WATER_TARGET_ML)
    # 展示口径：饮水目标跟当前画像（含自定义覆盖），ml 取当日流水
    if water_row:
        water = {
            "log_date": day,
            "ml": int(water_row.ml),
            "target_ml": water_target,
            "updated_at": water_row.updated_at.isoformat() + "Z" if water_row.updated_at else None,
        }
    else:
        water = {
            "log_date": day,
            "ml": DEFAULT_WATER_ML,
            "target_ml": water_target,
            "updated_at": None,
        }

    formula = targets_payload.get("formula_reference")
    targets_out = {
        "targets_ready": targets_payload["targets_ready"],
        "is_custom": targets_payload["is_custom"],
        "missing_fields": targets_payload["missing_fields"],
        "calorie_target": targets_payload["calorie_target"],
        "protein_target_g": targets_payload["protein_target_g"],
        "carbs_target_g": targets_payload["carbs_target_g"],
        "fat_target_g": targets_payload["fat_target_g"],
        "water_target_ml": targets_payload["water_target_ml"],
        "formula_reference": (
            {
                "bmr": formula["bmr"],
                "tdee": formula["tdee"],
                "target_kcal": formula["target_kcal"],
                "protein_g": formula["protein_g"],
                "carbs_g": formula["carbs_g"],
                "fat_g": formula["fat_g"],
                "formula_note": formula.get("formula_note"),
            }
            if formula
            else None
        ),
    }

    return {
        "date": day,
        "targets": targets_out,
        "consumed": {
            "kcal": consumed["kcal"],
            "protein_g": consumed["protein_g"],
            "carb_g": consumed["carb_g"],
            "fat_g": consumed["fat_g"],
            "fiber_g": consumed["fiber_g"],
        },
        "remaining": remaining,
        "water": water,
        "meals": [meals[mt] for mt in MEAL_TYPE_ORDER],
        "training_hint": _training_hint(db, uid, day),
    }


def _period_window(period: str, end: date) -> tuple[date, date, int]:
    """返回 (start, end, total_days)。day/week → 7 天；month → 30 天。"""
    if period in ("day", "week"):
        total = 7
        start = end - timedelta(days=6)
    elif period == "month":
        total = 30
        start = end - timedelta(days=29)
    else:
        raise HTTPException(status_code=422, detail="period 须为 day / week / month")
    return start, end, total


def _empty_daily_point(d: str) -> dict[str, Any]:
    return {
        "date": d,
        "kcal": 0.0,
        "protein_g": 0.0,
        "carb_g": 0.0,
        "fat_g": 0.0,
        "fiber_g": 0.0,
        "water_ml": 0,
        "entry_count": 0,
    }


def get_nutrition_period_summary(
    db: Session,
    user_id: int,
    period: str = "day",
    end_date: str | None = None,
) -> dict[str, Any]:
    """周期饮食聚合：1 次 GROUP BY meal_entries + 1 次区间查 water_logs。"""
    period_key = (period or "day").strip().lower()
    if period_key not in ("day", "week", "month"):
        raise HTTPException(status_code=422, detail="period 须为 day / week / month")

    end_s = parse_log_date(end_date, allow_future=False)
    end = date.fromisoformat(end_s)
    start, end, total_days = _period_window(period_key, end)
    start_s = start.isoformat()

    profile = db.exec(select(Profile).where(Profile.user_id == user_id)).first()
    targets_payload = compute_nutrition_targets(profile)
    formula = targets_payload.get("formula_reference")
    targets_out = {
        "targets_ready": targets_payload["targets_ready"],
        "is_custom": targets_payload["is_custom"],
        "missing_fields": targets_payload["missing_fields"],
        "calorie_target": targets_payload["calorie_target"],
        "protein_target_g": targets_payload["protein_target_g"],
        "carbs_target_g": targets_payload["carbs_target_g"],
        "fat_target_g": targets_payload["fat_target_g"],
        "water_target_ml": targets_payload["water_target_ml"],
        "formula_reference": (
            {
                "bmr": formula["bmr"],
                "tdee": formula["tdee"],
                "target_kcal": formula["target_kcal"],
                "protein_g": formula["protein_g"],
                "carbs_g": formula["carbs_g"],
                "fat_g": formula["fat_g"],
                "formula_note": formula.get("formula_note"),
            }
            if formula
            else None
        ),
    }

    # 1) meal_entries 按日聚合（命中 ix_meal_entries_user_date）
    meal_rows = db.exec(
        select(
            MealEntry.log_date,
            func.count(MealEntry.id),
            func.coalesce(func.sum(MealEntry.kcal), 0),
            func.coalesce(func.sum(MealEntry.protein_g), 0),
            func.coalesce(func.sum(MealEntry.carb_g), 0),
            func.coalesce(func.sum(MealEntry.fat_g), 0),
            func.coalesce(func.sum(MealEntry.fiber_g), 0),
        )
        .where(
            MealEntry.user_id == user_id,
            MealEntry.log_date >= start_s,
            MealEntry.log_date <= end_s,
        )
        .group_by(MealEntry.log_date)
    ).all()
    meals_by_date: dict[str, dict[str, Any]] = {}
    for log_date, cnt, kcal, protein_g, carb_g, fat_g, fiber_g in meal_rows:
        meals_by_date[str(log_date)] = {
            "kcal": float(kcal or 0),
            "protein_g": float(protein_g or 0),
            "carb_g": float(carb_g or 0),
            "fat_g": float(fat_g or 0),
            "fiber_g": float(fiber_g or 0),
            "entry_count": int(cnt or 0),
        }

    # 2) water_logs 区间一次取回
    water_rows = db.exec(
        select(WaterLog).where(
            WaterLog.user_id == user_id,
            WaterLog.log_date >= start_s,
            WaterLog.log_date <= end_s,
        )
    ).all()
    water_by_date = {str(w.log_date): int(w.ml or 0) for w in water_rows}

    daily: list[dict[str, Any]] = []
    cur = start
    while cur <= end:
        ds = cur.isoformat()
        point = _empty_daily_point(ds)
        m = meals_by_date.get(ds)
        if m:
            point.update(m)
        point["water_ml"] = int(water_by_date.get(ds, 0))
        # 宏量保留两位，避免浮点噪声
        for k in ("kcal", "protein_g", "carb_g", "fat_g", "fiber_g"):
            point[k] = round(float(point[k]), 2)
        daily.append(point)
        cur += timedelta(days=1)

    logged = [p for p in daily if int(p["entry_count"]) > 0]
    logged_days = len(logged)

    totals = {
        "kcal": round(sum(p["kcal"] for p in daily), 2),
        "protein_g": round(sum(p["protein_g"] for p in daily), 2),
        "carb_g": round(sum(p["carb_g"] for p in daily), 2),
        "fat_g": round(sum(p["fat_g"] for p in daily), 2),
        "fiber_g": round(sum(p["fiber_g"] for p in daily), 2),
    }

    if logged_days == 0:
        averages = {
            "kcal": 0.0,
            "protein_g": 0.0,
            "carb_g": 0.0,
            "fat_g": 0.0,
            "fiber_g": 0.0,
            "avg_water_ml": 0,
        }
    else:
        averages = {
            "kcal": round(sum(p["kcal"] for p in logged) / logged_days, 2),
            "protein_g": round(sum(p["protein_g"] for p in logged) / logged_days, 2),
            "carb_g": round(sum(p["carb_g"] for p in logged) / logged_days, 2),
            "fat_g": round(sum(p["fat_g"] for p in logged) / logged_days, 2),
            "fiber_g": round(sum(p["fiber_g"] for p in logged) / logged_days, 2),
            "avg_water_ml": int(round(sum(p["water_ml"] for p in logged) / logged_days)),
        }

    calorie_target = targets_payload.get("calorie_target")
    target_hit_days: int | None = None
    if calorie_target is not None and targets_payload.get("targets_ready"):
        lo = 0.7 * float(calorie_target)
        hi = 1.1 * float(calorie_target)
        target_hit_days = sum(1 for p in logged if lo <= float(p["kcal"]) <= hi)

    selected = next((p for p in daily if p["date"] == end_s), _empty_daily_point(end_s))

    return {
        "period": period_key,
        "start_date": start_s,
        "end_date": end_s,
        "total_days": total_days,
        "logged_days": logged_days,
        "targets": targets_out,
        "selected_day": selected,
        "averages": averages,
        "totals": totals,
        "target_hit_days": target_hit_days,
        "daily": daily,
    }


def upsert_water(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    log_date = parse_log_date(body.get("log_date"))
    delta_ml = body.get("delta_ml")
    set_ml = body.get("set_ml")
    if delta_ml is None and set_ml is None:
        raise HTTPException(status_code=422, detail="须提供 delta_ml 或 set_ml")
    if delta_ml is not None and set_ml is not None:
        raise HTTPException(status_code=422, detail="delta_ml 与 set_ml 不可同时传")

    profile = db.exec(select(Profile).where(Profile.user_id == uid)).first()
    targets = compute_nutrition_targets(profile)
    target_ml = int(targets["water_target_ml"] or DEFAULT_WATER_TARGET_ML)

    for _attempt in range(3):
        row = db.exec(
            select(WaterLog).where(WaterLog.user_id == uid, WaterLog.log_date == log_date)
        ).first()
        now = utcnow()
        try:
            if row is None:
                if set_ml is not None:
                    ml = _clamp_int(int(set_ml), field="set_ml", lo=0, hi=20000)
                else:
                    d = _clamp_int(int(delta_ml), field="delta_ml", lo=-5000, hi=5000)
                    ml = max(0, d)
                row = WaterLog(
                    user_id=uid,
                    log_date=log_date,
                    ml=ml,
                    target_ml=target_ml,
                    updated_at=now,
                )
                db.add(row)
                db.commit()
                db.refresh(row)
            else:
                if set_ml is not None:
                    row.ml = _clamp_int(int(set_ml), field="set_ml", lo=0, hi=20000)
                else:
                    d = _clamp_int(int(delta_ml), field="delta_ml", lo=-5000, hi=5000)
                    row.ml = max(0, int(row.ml) + d)
                row.target_ml = target_ml
                row.updated_at = now
                db.add(row)
                db.commit()
                db.refresh(row)
            return {
                "log_date": log_date,
                "ml": int(row.ml),
                "target_ml": int(row.target_ml),
                "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
            }
        except IntegrityError:
            db.rollback()
            continue
    raise HTTPException(status_code=409, detail="饮水更新冲突，请重试")


def patch_targets(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    profile = db.exec(select(Profile).where(Profile.user_id == uid)).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="请先创建画像")

    if body.get("reset") is True:
        profile.custom_calorie_target = None
        profile.custom_protein_target_g = None
        profile.custom_carbs_target_g = None
        profile.custom_fat_target_g = None
        profile.custom_water_target_ml = None
        profile.updated_at = utcnow()
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return compute_nutrition_targets(profile)

    if "calorie_target" in body and body["calorie_target"] is not None:
        profile.custom_calorie_target = _clamp_int(
            int(body["calorie_target"]), field="calorie_target", lo=800, hi=8000
        )
    if "protein_target_g" in body and body["protein_target_g"] is not None:
        profile.custom_protein_target_g = _clamp_int(
            int(body["protein_target_g"]), field="protein_target_g", lo=20, hi=500
        )
    if "carbs_target_g" in body and body["carbs_target_g"] is not None:
        profile.custom_carbs_target_g = _clamp_int(
            int(body["carbs_target_g"]), field="carbs_target_g", lo=20, hi=1000
        )
    if "fat_target_g" in body and body["fat_target_g"] is not None:
        profile.custom_fat_target_g = _clamp_int(
            int(body["fat_target_g"]), field="fat_target_g", lo=10, hi=400
        )
    if "water_target_ml" in body and body["water_target_ml"] is not None:
        profile.custom_water_target_ml = _clamp_int(
            int(body["water_target_ml"]), field="water_target_ml", lo=500, hi=10000
        )

    # 显式传 null 清空单字段
    for field, attr in (
        ("calorie_target", "custom_calorie_target"),
        ("protein_target_g", "custom_protein_target_g"),
        ("carbs_target_g", "custom_carbs_target_g"),
        ("fat_target_g", "custom_fat_target_g"),
        ("water_target_ml", "custom_water_target_ml"),
    ):
        if field in body and body[field] is None:
            setattr(profile, attr, None)

    profile.updated_at = utcnow()
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return compute_nutrition_targets(profile)


def _normalize_preset_items(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=422, detail="items 不能为空")
    if len(raw) > MAX_BATCH_ITEMS:
        raise HTTPException(status_code=422, detail=f"组合最多 {MAX_BATCH_ITEMS} 项")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise HTTPException(status_code=422, detail="组合项须为对象")
        food_name = str(item.get("food_name") or "").strip()
        if not food_name and item.get("food_id") is None:
            raise HTTPException(status_code=422, detail="组合项须含 food_name 或 food_id")
        grams = _validate_grams(float(item.get("grams", 0)))
        row: dict[str, Any] = {
            "food_id": int(item["food_id"]) if item.get("food_id") is not None else None,
            "food_name": food_name or "",
            "grams": grams,
            "kcal": float(item.get("kcal") or 0),
            "protein_g": float(item.get("protein_g") or 0),
            "carb_g": float(item.get("carb_g") or 0),
            "fat_g": float(item.get("fat_g") or 0),
        }
        if item.get("fiber_g") is not None:
            row["fiber_g"] = float(item["fiber_g"])
        # 整日多餐食谱：可选按条目保留 meal_type
        mt_raw = item.get("meal_type")
        if mt_raw is not None and str(mt_raw).strip():
            row["meal_type"] = _validate_meal_type(str(mt_raw))
        out.append(row)
    return out


def _refresh_preset_items(db: Session, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """有 food_id 时按当前库刷新营养快照，完整保留 meal_type。"""
    refreshed: list[dict[str, Any]] = []
    for it in items:
        meal_type = it.get("meal_type")
        if it.get("food_id") is not None:
            food = db.get(Food, int(it["food_id"]))
            if food:
                macros = _macros_from_food(food, float(it["grams"]))
                row: dict[str, Any] = {
                    "food_id": food.id,
                    "food_name": food.name_zh,
                    "grams": it["grams"],
                    "kcal": macros["kcal"],
                    "protein_g": macros["protein_g"],
                    "carb_g": macros["carb_g"],
                    "fat_g": macros["fat_g"],
                    **({"fiber_g": macros["fiber_g"]} if macros["fiber_g"] is not None else {}),
                }
                if meal_type in MEAL_TYPES:
                    row["meal_type"] = meal_type
                refreshed.append(row)
                continue
        refreshed.append(it)
    return refreshed


def _preset_to_dict(p: MealPreset) -> dict[str, Any]:
    return {
        "id": p.id,
        "user_id": p.user_id,
        "name": p.name,
        "default_meal_type": p.default_meal_type,
        "items": list(p.items_json or []) if isinstance(p.items_json, list) else [],
        "created_at": p.created_at.isoformat() + "Z" if p.created_at else None,
        "updated_at": p.updated_at.isoformat() + "Z" if p.updated_at else None,
    }


def list_presets(db: Session) -> list[dict[str, Any]]:
    uid = _require_uid()
    rows = db.exec(
        select(MealPreset)
        .where(MealPreset.user_id == uid)
        .order_by(col(MealPreset.id).desc())
    ).all()
    return [_preset_to_dict(p) for p in rows]


def create_preset(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 80:
        raise HTTPException(status_code=422, detail="name 须为 1～80 字符")
    meal_type = _validate_meal_type(str(body.get("default_meal_type") or "lunch"))
    items = _refresh_preset_items(db, _normalize_preset_items(body.get("items")))

    now = utcnow()
    preset = MealPreset(
        user_id=uid,
        name=name,
        default_meal_type=meal_type,
        items_json=items,
        created_at=now,
        updated_at=now,
    )
    db.add(preset)
    db.commit()
    db.refresh(preset)
    return _preset_to_dict(preset)


def update_preset(db: Session, preset_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """原地更新常吃/整日食谱；强校验归属，跨用户 404。"""
    uid = _require_uid()
    preset = db.get(MealPreset, preset_id)
    if not preset or int(preset.user_id) != int(uid):
        raise HTTPException(status_code=404, detail="常吃组合不存在")

    if "name" in body and body.get("name") is not None:
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 80:
            raise HTTPException(status_code=422, detail="name 须为 1～80 字符")
        preset.name = name
    if "default_meal_type" in body and body.get("default_meal_type") is not None:
        preset.default_meal_type = _validate_meal_type(str(body.get("default_meal_type")))
    if "items" in body and body.get("items") is not None:
        preset.items_json = _refresh_preset_items(
            db, _normalize_preset_items(body.get("items"))
        )
    preset.updated_at = utcnow()
    db.add(preset)
    db.commit()
    db.refresh(preset)
    return _preset_to_dict(preset)


def delete_preset(db: Session, preset_id: int) -> dict[str, Any]:
    uid = _require_uid()
    preset = db.get(MealPreset, preset_id)
    if not preset or preset.user_id != uid:
        raise HTTPException(status_code=404, detail="常吃组合不存在")
    db.delete(preset)
    db.commit()
    return {"ok": True, "id": preset_id}


def _resolve_preset_item_meal_type(
    item: dict[str, Any],
    *,
    body_meal_type: str | None,
    default_meal_type: str,
) -> str:
    """条目自带合法 meal_type 优先；否则 body.meal_type；再回退 preset.default_meal_type。"""
    item_mt = item.get("meal_type")
    if item_mt is not None and str(item_mt).strip() in MEAL_TYPES:
        return str(item_mt).strip()
    if body_meal_type is not None and str(body_meal_type).strip() in MEAL_TYPES:
        return str(body_meal_type).strip()
    return _validate_meal_type(default_meal_type or "lunch")


def apply_preset(db: Session, preset_id: int, body: dict[str, Any]) -> dict[str, Any]:
    uid = _require_uid()
    preset = db.get(MealPreset, preset_id)
    if not preset or preset.user_id != uid:
        raise HTTPException(status_code=404, detail="常吃组合不存在")

    log_date = parse_log_date(body.get("log_date"))
    body_meal_type = body.get("meal_type")
    if body_meal_type is not None and str(body_meal_type).strip():
        body_meal_type = _validate_meal_type(str(body_meal_type))
    else:
        body_meal_type = None
    client_batch_id = body.get("client_batch_id")
    batch_id = str(client_batch_id).strip()[:64] if client_batch_id else None

    if batch_id:
        existing = list(
            db.exec(
                select(MealEntry).where(
                    MealEntry.user_id == uid,
                    MealEntry.batch_id == batch_id,
                )
            ).all()
        )
        if existing:
            return {
                "idempotent": True,
                "batch_id": batch_id,
                "log_date": log_date,
                "entries": _entries_to_dicts(db, existing),
            }

    items = list(preset.items_json or []) if isinstance(preset.items_json, list) else []
    if not items:
        raise HTTPException(status_code=422, detail="组合内容为空")

    created: list[MealEntry] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        meal_type = _resolve_preset_item_meal_type(
            item,
            body_meal_type=body_meal_type,
            default_meal_type=str(preset.default_meal_type or "lunch"),
        )
        item["meal_type"] = meal_type
        item["source"] = "preset"
        # 优先按当前 foods 算最新快照；食物已删回退 preset 存值
        if item.get("food_id") is not None:
            food = db.get(Food, int(item["food_id"]))
            if food:
                grams = _validate_grams(float(item.get("grams") or 0))
                macros = _macros_from_food(food, grams)
                entry = MealEntry(
                    user_id=uid,
                    log_date=log_date,
                    meal_type=meal_type,
                    food_id=food.id,
                    food_name=food.name_zh,
                    grams=grams,
                    kcal=float(macros["kcal"] or 0),
                    protein_g=float(macros["protein_g"] or 0),
                    carb_g=float(macros["carb_g"] or 0),
                    fat_g=float(macros["fat_g"] or 0),
                    fiber_g=macros["fiber_g"],
                    source="preset",
                    batch_id=batch_id,
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
                db.add(entry)
                created.append(entry)
                continue
        # 回退 preset 数值
        food_name = str(item.get("food_name") or "").strip() or "未命名食物"
        grams = _validate_grams(float(item.get("grams") or 0))
        entry = MealEntry(
            user_id=uid,
            log_date=log_date,
            meal_type=meal_type,
            food_id=int(item["food_id"]) if item.get("food_id") is not None else None,
            food_name=food_name[:120],
            grams=grams,
            kcal=round(float(item.get("kcal") or 0), 2),
            protein_g=round(float(item.get("protein_g") or 0), 2),
            carb_g=round(float(item.get("carb_g") or 0), 2),
            fat_g=round(float(item.get("fat_g") or 0), 2),
            fiber_g=None if item.get("fiber_g") is None else float(item["fiber_g"]),
            source="preset",
            batch_id=batch_id,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.add(entry)
        created.append(entry)

    db.commit()
    for e in created:
        db.refresh(e)
    return {
        "idempotent": False,
        "batch_id": batch_id,
        "log_date": log_date,
        "entries": _entries_to_dicts(db, created),
    }

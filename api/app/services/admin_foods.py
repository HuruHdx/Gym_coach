"""管理后台极简食物库：CRUD / 专属图上传 / 热重载缓存。"""

from __future__ import annotations

import math
import uuid
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlmodel import Session, select

from app.models import Food, MealEntry, utcnow
from app.services.food_servings import normalize_servings
from app.services.nutrition_service import (
    FOOD_CATEGORIES,
    food_to_dict,
    reload_foods_cache,
)
from app.config import settings
from app.services.storage import delete_object, save_public_asset

COOK_STATES = frozenset({"raw", "cooked", "ready"})
CATEGORY_FALLBACK_ICON = {
    "主食谷薯": "cooked_rice",
    "肉蛋水产": "cut_of_meat",
    "豆奶乳品": "glass_of_milk",
    "蔬菜菌菇": "leafy_green",
    "水果": "red_apple",
    "坚果油脂": "peanuts",
    "饮品补剂": "cup_with_straw",
    "常见熟食外食": "takeout_box",
}
ADMIN_CUSTOM_SOURCE = "admin_custom"
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _finite(value: float, *, field: str) -> float:
    if not math.isfinite(value):
        raise HTTPException(status_code=422, detail=f"{field} 必须为有限数值")
    return float(value)


def _clean_aliases(raw: list[Any] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text[:80])
        if len(out) >= 32:
            break
    return out


def _default_icon_key(category: str, icon_key: str | None = None) -> str:
    key = (icon_key or "").strip()
    if key:
        return key[:64]
    return CATEGORY_FALLBACK_ICON.get(category, "cooking")


def _assert_unique_name(db: Session, name_zh: str, *, exclude_id: int | None = None) -> None:
    q = select(Food).where(Food.name_zh == name_zh)
    if exclude_id is not None:
        q = q.where(Food.id != exclude_id)
    exists = db.exec(q.limit(1)).first()
    if exists:
        raise HTTPException(status_code=400, detail=f"食物名称已存在：{name_zh}")


def _is_custom_row(food: Food) -> bool:
    return bool(food.is_customized) or (food.source or "") == ADMIN_CUSTOM_SOURCE


def _admin_scope_match(food: Food, scope: str) -> bool:
    if scope == "all":
        return True
    if scope == "core":
        return bool(food.is_core)
    if scope == "extended":
        return not bool(food.is_core)
    if scope == "custom":
        return _is_custom_row(food)
    raise HTTPException(status_code=422, detail="scope 须为 all|core|extended|custom")


def _q_match(food: Food, q: str) -> bool:
    if not q:
        return True
    name = food.name_zh or ""
    code = food.food_code or ""
    if q in name or q in code:
        return True
    aliases = food.aliases if isinstance(food.aliases, list) else []
    return any(q in str(a) for a in aliases)


def _counts(foods: list[Food]) -> dict[str, int]:
    return {
        "all": len(foods),
        "core": sum(1 for f in foods if f.is_core),
        "extended": sum(1 for f in foods if not f.is_core),
        "custom": sum(1 for f in foods if _is_custom_row(f)),
    }


def list_admin_foods(
    db: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    scope: str = "all",
    cook_state: str | None = None,
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    scope_key = (scope or "all").strip().lower() or "all"
    if scope_key not in ("all", "core", "extended", "custom"):
        raise HTTPException(status_code=422, detail="scope 须为 all|core|extended|custom")
    if category and category not in FOOD_CATEGORIES:
        raise HTTPException(status_code=422, detail="非法食物分类")
    if cook_state and cook_state not in COOK_STATES:
        raise HTTPException(status_code=422, detail="cook_state 须为 raw|cooked|ready")

    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 100))
    query = (q or "").strip()

    foods = list(db.exec(select(Food)).all())
    counts = _counts(foods)

    filtered: list[Food] = []
    for food in foods:
        if category and food.category != category:
            continue
        if cook_state and (food.cook_state or "") != cook_state:
            continue
        if not _admin_scope_match(food, scope_key):
            continue
        if not _q_match(food, query):
            continue
        filtered.append(food)

    filtered.sort(
        key=lambda f: (
            0 if f.is_core else 1,
            0 if f.is_customized else 1,
            int(f.id or 0),
        )
    )
    total = len(filtered)
    start = (page - 1) * page_size
    page_rows = filtered[start : start + page_size]
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "counts": counts,
        "categories": sorted(FOOD_CATEGORIES),
        "items": [food_to_dict(f) for f in page_rows],
    }


def get_admin_food(db: Session, food_id: int) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")
    return food_to_dict(food)


def create_admin_food(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    name_zh = str(body.get("name_zh") or "").strip()
    if not name_zh:
        raise HTTPException(status_code=422, detail="name_zh 必填")
    category = str(body.get("category") or "").strip()
    if category not in FOOD_CATEGORIES:
        raise HTTPException(status_code=422, detail="非法食物分类")
    cook_state = str(body.get("cook_state") or "raw").strip() or "raw"
    if cook_state not in COOK_STATES:
        raise HTTPException(status_code=422, detail="cook_state 须为 raw|cooked|ready")

    _assert_unique_name(db, name_zh)
    kcal = _finite(float(body["kcal"]), field="kcal")
    protein_g = _finite(float(body["protein_g"]), field="protein_g")
    carb_g = _finite(float(body["carb_g"]), field="carb_g")
    fat_g = _finite(float(body["fat_g"]), field="fat_g")

    fiber_raw = body.get("fiber_g")
    gi_raw = body.get("gi")
    sodium_raw = body.get("sodium_mg")
    servings = normalize_servings(body.get("servings"))
    if body.get("servings") is not None and servings is None and body.get("servings"):
        raise HTTPException(status_code=422, detail="servings 非法（每项须 unit + grams>0）")

    food_code = f"custom_{uuid.uuid4().hex[:8]}"
    # 极低概率碰撞时再生成一次
    while db.exec(select(Food).where(Food.food_code == food_code).limit(1)).first():
        food_code = f"custom_{uuid.uuid4().hex[:8]}"

    food = Food(
        food_code=food_code,
        name_zh=name_zh[:120],
        aliases=_clean_aliases(body.get("aliases")),
        category=category,
        cook_state=cook_state,
        kcal=kcal,
        protein_g=protein_g,
        carb_g=carb_g,
        fat_g=fat_g,
        fiber_g=None if fiber_raw is None else _finite(float(fiber_raw), field="fiber_g"),
        gi=None if gi_raw is None else _finite(float(gi_raw), field="gi"),
        sodium_mg=None if sodium_raw is None else _finite(float(sodium_raw), field="sodium_mg"),
        is_core=bool(body.get("is_core", True)),
        icon_key=_default_icon_key(category, body.get("icon_key")),
        source=ADMIN_CUSTOM_SOURCE,
        is_customized=True,
        servings=servings,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(food)
    db.commit()
    db.refresh(food)
    reload_foods_cache(db)
    return food_to_dict(food)


def patch_admin_food(db: Session, food_id: int, body: dict[str, Any]) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")

    # exclude_unset 后的局部字段；可选宏量允许显式传 null 清空
    payload = dict(body)

    if "name_zh" in payload and payload["name_zh"] is not None:
        name_zh = str(payload["name_zh"]).strip()
        if not name_zh:
            raise HTTPException(status_code=422, detail="name_zh 不能为空")
        _assert_unique_name(db, name_zh, exclude_id=food_id)
        food.name_zh = name_zh[:120]

    if "aliases" in payload and payload["aliases"] is not None:
        food.aliases = _clean_aliases(payload["aliases"])

    if "category" in payload and payload["category"] is not None:
        category = str(payload["category"]).strip()
        if category not in FOOD_CATEGORIES:
            raise HTTPException(status_code=422, detail="非法食物分类")
        food.category = category

    if "cook_state" in payload and payload["cook_state"] is not None:
        cook_state = str(payload["cook_state"]).strip()
        if cook_state not in COOK_STATES:
            raise HTTPException(status_code=422, detail="cook_state 须为 raw|cooked|ready")
        food.cook_state = cook_state

    for field, lo, hi in (
        ("kcal", 0.0, 1200.0),
        ("protein_g", 0.0, 100.0),
        ("carb_g", 0.0, 100.0),
        ("fat_g", 0.0, 100.0),
        ("fiber_g", 0.0, 100.0),
        ("gi", 0.0, 200.0),
        ("sodium_mg", 0.0, 50000.0),
    ):
        if field not in payload:
            continue
        raw = payload[field]
        if raw is None:
            if field in ("fiber_g", "gi", "sodium_mg"):
                setattr(food, field, None)
            continue
        val = _finite(float(raw), field=field)
        if val < lo or val > hi:
            raise HTTPException(status_code=422, detail=f"{field} 超出合理范围 [{lo:g}, {hi:g}]")
        setattr(food, field, val)

    if "is_core" in payload and payload["is_core"] is not None:
        food.is_core = bool(payload["is_core"])

    if "icon_key" in payload and payload["icon_key"] is not None:
        food.icon_key = _default_icon_key(food.category, str(payload["icon_key"]))

    if "servings" in payload:
        servings_raw = payload["servings"]
        if servings_raw is None:
            food.servings = None
        else:
            servings = normalize_servings(servings_raw)
            if servings is None and servings_raw:
                raise HTTPException(status_code=422, detail="servings 非法（每项须 unit + grams>0）")
            food.servings = servings

    food.is_customized = True
    food.updated_at = utcnow()
    db.add(food)
    db.commit()
    db.refresh(food)
    reload_foods_cache(db)
    return food_to_dict(food)


def _detect_image(data: bytes) -> tuple[str, str]:
    """返回 (content_type, ext)；非法则 400。"""
    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="图片过大（上限 5MB）")
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    raise HTTPException(status_code=400, detail="仅支持 JPEG / PNG / WebP 图片（已按文件魔数校验）")


def _key_from_public_url(url: str) -> str | None:
    u = (url or "").strip()
    if not u:
        return None
    if u.startswith("/static/"):
        key = u[len("/static/") :].lstrip("/")
    else:
        base = (settings.s3_public_base_url or "").rstrip("/")
        if base and u.startswith(base + "/"):
            key = u[len(base) + 1 :].lstrip("/")
        elif u.startswith("foods/custom/"):
            key = u
        else:
            return None
    if ".." in key.split("/"):
        return None
    if not key.startswith("foods/custom/"):
        return None
    return key


def _maybe_delete_custom_image(url: str | None) -> None:
    key = _key_from_public_url(url or "")
    if not key:
        return
    try:
        delete_object(key)
    except Exception:  # noqa: BLE001
        pass


async def upload_admin_food_image(db: Session, food_id: int, file: UploadFile) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")
    raw = await file.read()
    content_type, ext = _detect_image(raw)
    token = uuid.uuid4().hex[:10]
    key = f"foods/custom/{food_id}_{token}{ext}"
    url = save_public_asset(raw, key, content_type)
    old = food.custom_image_url
    food.custom_image_url = url
    food.is_customized = True
    food.updated_at = utcnow()
    db.add(food)
    db.commit()
    db.refresh(food)
    if old and old != url:
        _maybe_delete_custom_image(old)
    reload_foods_cache(db)
    return food_to_dict(food)


def delete_admin_food_image(db: Session, food_id: int) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")
    old = food.custom_image_url
    food.custom_image_url = None
    food.is_customized = True
    food.updated_at = utcnow()
    db.add(food)
    db.commit()
    db.refresh(food)
    _maybe_delete_custom_image(old)
    reload_foods_cache(db)
    return food_to_dict(food)


def delete_admin_food(db: Session, food_id: int) -> dict[str, Any]:
    food = db.get(Food, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="食物不存在")
    if (food.source or "") != ADMIN_CUSTOM_SOURCE:
        raise HTTPException(status_code=400, detail="仅允许删除后台自建食物，国标/内置种子不可删")

    # 关联流水解绑，保留历史 food_name 与营养快照
    entries = list(db.exec(select(MealEntry).where(MealEntry.food_id == food_id)).all())
    for e in entries:
        e.food_id = None
        e.updated_at = utcnow()
        db.add(e)

    old_image = food.custom_image_url
    db.delete(food)
    db.commit()
    _maybe_delete_custom_image(old_image)
    reload_foods_cache(db)
    return {"ok": True, "id": food_id, "unlinked_entries": len(entries)}

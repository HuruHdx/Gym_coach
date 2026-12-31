"""饮食热缓存 Key 与写时失效。路由/服务层只依赖本模块，避免反向导入 brain。"""

from __future__ import annotations

from datetime import date, timedelta

from app.time_utils import today_cn

NUTRITION_DAY_TTL_SEC = 120
FOODS_VER_KEY = "nutr:foods_ver"


def foods_cache_ver() -> int:
    try:
        from app.cache import get_int

        ver = get_int(FOODS_VER_KEY)
        return int(ver) if ver is not None else 0
    except Exception:  # noqa: BLE001
        return 0


def nutrition_day_cache_key(uid: int, day_s: str, *, range_days: int, ver: int) -> str:
    prefix = "nutr:day30" if int(range_days) == 30 else "nutr:day"
    return f"{prefix}:{int(uid)}:{day_s}:v{int(ver)}"


def bump_foods_ver() -> None:
    try:
        from app.cache import incr

        incr(FOODS_VER_KEY)
    except Exception:  # noqa: BLE001
        return


def invalidate_nutrition_day_cache(user_id: int | None, target_date: date | None = None) -> None:
    """写时精准失效今日/昨日饮食概览缓存。评测 uid<=0 或无 Redis 时静默跳过。"""
    if user_id is None or int(user_id) <= 0:
        return
    uid = int(user_id)
    day = target_date or today_cn()
    days = {day, day - timedelta(days=1)}
    ver = foods_cache_ver()
    keys: list[str] = []
    for d in days:
        ds = d.isoformat()
        keys.extend(
            [
                f"nutr:day:{uid}:{ds}",
                f"nutr:day30:{uid}:{ds}",
                nutrition_day_cache_key(uid, ds, range_days=7, ver=ver),
                nutrition_day_cache_key(uid, ds, range_days=30, ver=ver),
            ]
        )
        if ver:
            keys.extend(
                [
                    nutrition_day_cache_key(uid, ds, range_days=7, ver=0),
                    nutrition_day_cache_key(uid, ds, range_days=30, ver=0),
                ]
            )
    try:
        from app.cache import delete

        delete(*keys)
    except Exception:  # noqa: BLE001
        return

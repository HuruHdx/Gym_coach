"""Per-user lock, daily quota, queue backpressure, and live progress.

Redis is preferred. When Redis is absent, a process-local fallback keeps
single-process development and unit tests deterministic.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from app import cache
from app.config import settings
from app.time_utils import today_cn

LOCK_TTL_SEC = 150
PROGRESS_TTL_SEC = 300
QUOTA_TTL_SEC = 60 * 60 * 36

_lock = threading.Lock()
_mem_locks: dict[str, float] = {}
_mem_quota: dict[str, int] = {}
_mem_kv: dict[str, tuple[Any, float]] = {}


def reset_memory_limits() -> None:
    with _lock:
        _mem_locks.clear()
        _mem_quota.clear()
        _mem_kv.clear()


def lock_key(user_id: int) -> str:
    return f"fc:lock:{user_id}"


def quota_key(user_id: int) -> str:
    return f"fc:quota:{user_id}:{today_cn().isoformat()}"


def progress_key(task_id: str) -> str:
    return f"fc:prog:{task_id}"


# Shown to clients when daily quota is disabled (0 / negative) or user is whitelisted.
UNLIMITED_QUOTA_LEFT = 10_000


def daily_quota() -> int:
    """Per-user daily FormCheck cap. ``<= 0`` means unlimited for everyone."""
    try:
        return int(settings.form_check_daily_quota)
    except (TypeError, ValueError):
        return 5


def unlimited_user_ids() -> set[int]:
    """Parse ``FORM_CHECK_UNLIMITED_USER_IDS`` (comma-separated ints)."""
    raw = str(getattr(settings, "form_check_unlimited_user_ids", "") or "").strip()
    if not raw:
        return set()
    out: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.add(int(part))
        except ValueError:
            continue
    return out


def is_quota_unlimited(user_id: int) -> bool:
    if daily_quota() <= 0:
        return True
    return int(user_id) in unlimited_user_ids()


def queue_limit() -> int:
    return max(1, int(settings.form_check_queue_limit or 20))


def acquire_user_lock(user_id: int) -> bool:
    key = lock_key(user_id)
    if cache.cache_status() == "enabled":
        return cache.acquire_lock(key, ttl_sec=LOCK_TTL_SEC)
    now = time.time()
    with _lock:
        exp = _mem_locks.get(key)
        if exp and exp > now:
            return False
        _mem_locks[key] = now + LOCK_TTL_SEC
        return True


def release_user_lock(user_id: int) -> None:
    key = lock_key(user_id)
    if cache.cache_status() == "enabled":
        cache.release_lock(key)
        return
    with _lock:
        _mem_locks.pop(key, None)


def quota_used(user_id: int) -> int:
    key = quota_key(user_id)
    if cache.cache_status() == "enabled":
        return int(cache.get_int(key) or 0)
    with _lock:
        return int(_mem_quota.get(key) or 0)


def quota_left(user_id: int) -> int:
    if is_quota_unlimited(user_id):
        return UNLIMITED_QUOTA_LEFT
    limit = daily_quota()
    return max(0, limit - quota_used(user_id))


def consume_quota(user_id: int) -> bool:
    if is_quota_unlimited(user_id):
        return True
    limit = daily_quota()
    key = quota_key(user_id)
    if cache.cache_status() == "enabled":
        count = cache.incr(key, ttl_sec=QUOTA_TTL_SEC)
        if count is None:
            return True
        if count > limit:
            cache.decr_floor(key, floor=0)
            return False
        return True
    with _lock:
        used = int(_mem_quota.get(key) or 0)
        if used >= limit:
            return False
        _mem_quota[key] = used + 1
        return True


def refund_quota(user_id: int) -> None:
    if is_quota_unlimited(user_id):
        return
    key = quota_key(user_id)
    if cache.cache_status() == "enabled":
        cache.decr_floor(key, floor=0)
        return
    with _lock:
        used = int(_mem_quota.get(key) or 0)
        _mem_quota[key] = max(0, used - 1)


def set_progress(task_id: str, payload: dict[str, Any]) -> None:
    key = progress_key(task_id)
    if cache.cache_status() == "enabled":
        cache.set_json(key, payload, ttl_sec=PROGRESS_TTL_SEC, jitter_pct=0)
        return
    with _lock:
        _mem_kv[key] = (payload, time.time() + PROGRESS_TTL_SEC)


def get_progress(task_id: str) -> dict[str, Any] | None:
    key = progress_key(task_id)
    if cache.cache_status() == "enabled":
        data = cache.get_json(key)
        return data if isinstance(data, dict) else None
    with _lock:
        row = _mem_kv.get(key)
        if not row:
            return None
        value, exp = row
        if exp < time.time():
            _mem_kv.pop(key, None)
            return None
        return value if isinstance(value, dict) else None


def clear_progress(task_id: str) -> None:
    key = progress_key(task_id)
    if cache.cache_status() == "enabled":
        cache.delete(key)
        return
    with _lock:
        _mem_kv.pop(key, None)

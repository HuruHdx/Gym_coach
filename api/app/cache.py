"""Optional Redis cache / lock / rate-limit wrapper with graceful degradation.

When `REDIS_URL` is unset, `redis` package is absent, or Redis is unreachable,
all methods fail open without raising so local SQLite/PG development never blocks.
"""

from __future__ import annotations

import json
import logging
import random
import time
from typing import Any, Optional

from app.config import settings

log = logging.getLogger("gym.cache")

_RETRY_COOLDOWN_SEC = 10.0
_WARN_INTERVAL_SEC = 60.0

_client: Any = None
_client_checked = False
_retry_after = 0.0
_last_warn_at = 0.0

_DECR_FLOOR_LUA = """
local fl = tonumber(ARGV[1])
if redis.call('EXISTS', KEYS[1]) == 0 then
    return fl
end
local val = tonumber(redis.call('DECR', KEYS[1]))
if val < fl then
    local ttl = redis.call('TTL', KEYS[1])
    if ttl > 0 then
        redis.call('SET', KEYS[1], tostring(fl), 'EX', ttl)
    else
        redis.call('SET', KEYS[1], tostring(fl))
    end
    return fl
end
return val
"""


def _warn_once(msg: str) -> None:
    """60s 节流告警：既不刷屏日志，也不会挂一次后永久静默。"""
    global _last_warn_at
    now = time.monotonic()
    if _last_warn_at == 0.0 or (now - _last_warn_at) >= _WARN_INTERVAL_SEC:
        log.warning(msg)
        _last_warn_at = now


def _get_client() -> Any | None:
    global _client, _client_checked, _retry_after
    url = (getattr(settings, "redis_url", "") or "").strip()
    if not url:
        return None
    if _client is not None:
        return _client
    now = time.monotonic()
    if _client_checked and now < _retry_after:
        return None
    _client_checked = True
    try:
        import redis  # type: ignore[import-not-found]

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.3,
            socket_timeout=0.3,
        )
        client.ping()
        _client = client
        _retry_after = 0.0
        log.info("redis cache connected: %s", url)
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis unavailable, degrading cleanly to DB-only: {exc}")
        _client = None
        _retry_after = now + _RETRY_COOLDOWN_SEC
    return _client


def reset_cache_client() -> None:
    """Reset cached Redis client (used by tests or after config reload)."""
    global _client, _client_checked, _retry_after, _last_warn_at
    _client = None
    _client_checked = False
    _retry_after = 0.0
    _last_warn_at = 0.0


def cache_status() -> str:
    url = (getattr(settings, "redis_url", "") or "").strip()
    if not url:
        return "disabled"
    return "enabled" if _get_client() is not None else "degraded"


def get_json(key: str) -> Optional[Any]:
    client = _get_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis get_json failed ({key}): {exc}")
        return None


def set_json(key: str, value: Any, *, ttl_sec: int = 600, jitter_pct: float = 0.1) -> bool:
    client = _get_client()
    if client is None:
        return False
    ttl = max(1, int(ttl_sec))
    if jitter_pct > 0 and ttl >= 10:
        delta = max(1, int(ttl * jitter_pct))
        ttl = max(1, ttl + random.randint(-delta, delta))
    try:
        client.setex(key, ttl, json.dumps(value, ensure_ascii=False, default=str))
        return True
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis set_json failed ({key}): {exc}")
        return False


def delete(*keys: str) -> int:
    client = _get_client()
    clean = [k for k in keys if k]
    if client is None or not clean:
        return 0
    try:
        return int(client.delete(*clean))
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis delete failed: {exc}")
        return 0


_RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def acquire_lock(key: str, *, ttl_sec: int = 30, token: str | None = None) -> bool:
    """Distributed mutex via SET NX EX. Fails open (True) when Redis is absent.

    传入 token 时写入该值，释放须带同一 token；不传则保持旧行为（值为 \"1\"）。
    """
    client = _get_client()
    if client is None:
        return True
    value = token if token else "1"
    try:
        return bool(client.set(key, value, nx=True, ex=max(1, int(ttl_sec))))
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis acquire_lock failed ({key}): {exc}")
        return True


def release_lock(key: str, *, token: str | None = None) -> None:
    if not token:
        delete(key)
        return
    client = _get_client()
    if client is None:
        return
    try:
        if hasattr(client, "eval"):
            client.eval(_RELEASE_LOCK_LUA, 1, key, token)
            return
        current = client.get(key)
        if current == token:
            client.delete(key)
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis release_lock failed ({key}): {exc}")


def incr(key: str, *, ttl_sec: int | None = None) -> Optional[int]:
    """INCR a counter. Returns None when Redis is absent."""
    client = _get_client()
    if client is None:
        return None
    try:
        count = int(client.incr(key))
        if count == 1 and ttl_sec:
            client.expire(key, max(1, int(ttl_sec)))
        return count
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis incr failed ({key}): {exc}")
        return None


def decr_floor(key: str, *, floor: int = 0) -> Optional[int]:
    """DECR a counter and clamp at `floor` atomically via Lua. Returns None when Redis is absent."""
    client = _get_client()
    if client is None:
        return None
    try:
        if hasattr(client, "eval"):
            res = client.eval(_DECR_FLOOR_LUA, 1, key, int(floor))
            return int(res)
        count = int(client.decr(key))
        if count < floor:
            client.set(key, str(floor))
            return floor
        return count
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis decr_floor failed ({key}): {exc}")
        return None


def get_int(key: str) -> Optional[int]:
    client = _get_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if raw is None:
            return None
        return int(raw)
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis get_int failed ({key}): {exc}")
        return None


def allow_rate_limit(key: str, *, limit: int = 20, window_sec: int = 60) -> bool:
    """Fixed-window counter via INCR + EXPIRE. Fails open (True) when Redis is absent."""
    client = _get_client()
    if client is None:
        return True
    try:
        count = int(client.incr(key))
        if count == 1:
            client.expire(key, max(1, int(window_sec)))
        return count <= limit
    except Exception as exc:  # noqa: BLE001
        _warn_once(f"redis allow_rate_limit failed ({key}): {exc}")
        return True

"""Time helpers: Asia/Shanghai business dates and UTC ISO serialization."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

CN_TZ = timezone(timedelta(hours=8))


def today_cn() -> date:
    """Return the current calendar date in Asia/Shanghai (UTC+8)."""
    return datetime.now(CN_TZ).date()


def utc_iso(value: datetime | None) -> str | None:
    """Serialize a naive/aware datetime as an explicit UTC ISO-8601 string ending with 'Z'."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.isoformat() + "Z"
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

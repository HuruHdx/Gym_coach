"""L3 后台异步滚动摘要：持久化 ConversationSummary + Redis 热读 + 防重锁。

真实用户（uid > 0）才调度；REDIS_URL 为空或 Redis 故障时直走 DB，绝不抛错。
离线评测（uid is None / uid <= 0）跳过缓存与后台压缩。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.models import ChatTurn, ConversationSummary, utcnow
from app.tenancy import current_user_id

log = logging.getLogger("gym.memory_compaction")

COMPACT_TRIGGER_CHARS = 3500
COMPACT_TRIGGER_TURNS = 10
COMPACT_KEEP_RECENT_TURNS = 6
COMPACT_MIN_NEW_TURNS = 4
L4_FALLBACK_BUDGET_CHARS = 4000
L4_FALLBACK_KEEP_TURNS = 10

_SUMMARY_TTL_SEC = 3600
_LOCK_TTL_SEC = 60
_SUMMARY_MAX_CHARS = 250
_BG_TASKS: set[asyncio.Task[Any]] = set()
_INFLIGHT: set[tuple[int, str]] = set()
_LIVE_DRAFT_TYPES = frozenset({"training_draft", "meal_draft"})

COMPACT_SYSTEM = """你是对话记忆压缩器。把「已有旧摘要 + 新溢出的旧轮次」增量浓缩成不超过 250 字的结构化中文摘要。
只根据给定材料写，绝不编造数字、重量、热量或未出现的结论。
严格按下面 4 点输出，缺项写「无」：
1. 已定方案
2. 关键数字结论
3. 未决事项
4. 本场偏好
只输出 JSON：{"summary":"四点摘要正文"}"""


def _real_uid(uid: int | None) -> bool:
    return uid is not None and uid > 0


def summary_cache_key(uid: int, conversation_id: str) -> str:
    return f"mem:summary:{int(uid)}:{conversation_id}"


def compact_lock_key(uid: int, conversation_id: str) -> str:
    return f"lock:compact:{int(uid)}:{conversation_id}"


def invalidate_summary_cache(uid: int | None, conversation_id: str | None) -> None:
    if not _real_uid(uid):
        return
    cid = (conversation_id or "").strip()
    if not cid:
        return
    try:
        from app.cache import delete

        delete(summary_cache_key(int(uid), cid))
    except Exception:  # noqa: BLE001
        return


def _summary_payload(row: ConversationSummary) -> dict[str, Any]:
    day = row.session_day.isoformat() if hasattr(row.session_day, "isoformat") else str(row.session_day)
    return {
        "id": row.id,
        "user_id": row.user_id,
        "conversation_id": row.conversation_id,
        "session_day": day,
        "covered_until_turn_id": int(row.covered_until_turn_id or 0),
        "covered_turn_count": int(row.covered_turn_count or 0),
        "summary_text": row.summary_text or "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _uid_match(stmt, uid: int | None):  # type: ignore[no-untyped-def]
    if uid is not None:
        return stmt.where(ConversationSummary.user_id == uid)
    return stmt.where(col(ConversationSummary.user_id).is_(None))


def get_conversation_summary(
    session: Session,
    conversation_id: str,
    session_day: date,
    *,
    user_id: int | None = None,
) -> dict[str, Any] | None:
    """先读 Redis（仅真实用户），未命中查表并回填。无 Redis 直走 DB。"""
    cid = (conversation_id or "").strip()
    if not cid:
        return None
    uid = user_id if user_id is not None else current_user_id()
    day_s = session_day.isoformat() if hasattr(session_day, "isoformat") else str(session_day)
    if _real_uid(uid):
        try:
            from app.cache import get_json

            cached = get_json(summary_cache_key(int(uid), cid))
            if (
                isinstance(cached, dict)
                and str(cached.get("session_day") or "") == day_s
                and str(cached.get("summary_text") or "").strip()
            ):
                return cached
        except Exception:  # noqa: BLE001
            pass

    stmt = select(ConversationSummary).where(
        ConversationSummary.conversation_id == cid,
        ConversationSummary.session_day == session_day,
    )
    stmt = _uid_match(stmt, uid)
    row = session.exec(stmt.order_by(col(ConversationSummary.id).desc())).first()
    if row is None:
        return None
    payload = _summary_payload(row)
    if _real_uid(uid) and payload.get("summary_text"):
        try:
            from app.cache import set_json

            set_json(summary_cache_key(int(uid), cid), payload, ttl_sec=_SUMMARY_TTL_SEC)
        except Exception:  # noqa: BLE001
            pass
    return payload


def _load_day_turns(
    session: Session,
    *,
    user_id: int | None,
    conversation_id: str,
    session_day: date,
) -> list[ChatTurn]:
    stmt = (
        select(ChatTurn)
        .where(ChatTurn.conversation_id == conversation_id)
        .where(ChatTurn.session_day == session_day)
        .order_by(ChatTurn.id)
    )
    if user_id is not None:
        stmt = stmt.where(ChatTurn.user_id == user_id)
    else:
        stmt = stmt.where(col(ChatTurn.user_id).is_(None))
    return list(session.exec(stmt).all())


def _card_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    return {}


def _is_live_draft_card(card: Any, card_type: Any = None, card_status: Any = None) -> bool:
    payload = _card_dict(card)
    ctype = str(card_type or payload.get("card_type") or "")
    status = str(card_status or payload.get("status") or "")
    return ctype in _LIVE_DRAFT_TYPES and status == "draft"


def _turn_id(row: Any) -> int:
    if isinstance(row, dict):
        try:
            return int(row.get("id") or 0)
        except (TypeError, ValueError):
            return 0
    try:
        return int(getattr(row, "id", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _turn_text(row: Any) -> str:
    if isinstance(row, dict):
        return str(row.get("text") or "")
    return str(getattr(row, "text", "") or "")


def _row_is_live_draft(row: Any) -> bool:
    if isinstance(row, dict):
        return _is_live_draft_card(row.get("card"), row.get("card_type"), row.get("card_status"))
    return _is_live_draft_card(getattr(row, "card", None))


def _turn_chars(rows: list[Any]) -> int:
    return sum(len(_turn_text(row)) for row in rows)


def _clip_overflow_before_live_draft(uncovered: list[Any], overflow: list[Any]) -> list[Any]:
    live_ids = [_turn_id(row) for row in uncovered if _row_is_live_draft(row) and _turn_id(row) > 0]
    if not live_ids:
        return overflow
    earliest = min(live_ids)
    return [row for row in overflow if _turn_id(row) < earliest]


def _select_overflow(uncovered: list[Any]) -> list[Any]:
    if len(uncovered) <= COMPACT_KEEP_RECENT_TURNS:
        return []
    overflow = uncovered[:-COMPACT_KEEP_RECENT_TURNS]
    return _clip_overflow_before_live_draft(uncovered, overflow)


def _render_turns_for_compact(rows: list[ChatTurn]) -> str:
    from app.brain.memory_context import _row_to_dict, render_turn

    lines: list[str] = []
    for row in rows:
        item = _row_to_dict(row)
        rendered = render_turn(
            str(item.get("role") or "user"),
            str(item.get("text") or ""),
            item.get("card_title"),
            list(item.get("card_items") or []),
            card_type=str(item.get("card_type")) if item.get("card_type") else None,
            compact_card_status=str(item.get("card_status")) if item.get("card_status") else None,
        )
        if rendered:
            lines.append(rendered)
    return "\n".join(lines)


def _clip_summary(text: str) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= _SUMMARY_MAX_CHARS:
        return cleaned
    return cleaned[:_SUMMARY_MAX_CHARS].rstrip()


def _find_summary_row(
    session: Session,
    *,
    user_id: int | None,
    conversation_id: str,
    session_day: date,
) -> ConversationSummary | None:
    stmt = select(ConversationSummary).where(
        ConversationSummary.conversation_id == conversation_id,
        ConversationSummary.session_day == session_day,
    )
    stmt = _uid_match(stmt, user_id)
    return session.exec(stmt.order_by(col(ConversationSummary.id).desc())).first()


def _cas_write_summary(
    engine_bind: Any,
    *,
    user_id: int,
    conversation_id: str,
    session_day: date,
    last_id: int,
    overflow_count: int,
    summary_text: str,
) -> dict[str, Any] | None:
    """短事务 CAS：已覆盖到 last_id 及之后则放弃，避免并发回退。"""
    with Session(engine_bind) as session:
        row = _find_summary_row(
            session,
            user_id=user_id,
            conversation_id=conversation_id,
            session_day=session_day,
        )
        if row is not None and int(row.covered_until_turn_id or 0) >= last_id:
            return None
        now = utcnow()
        prev_count = int(row.covered_turn_count or 0) if row is not None else 0
        if row is None:
            row = ConversationSummary(
                user_id=user_id,
                conversation_id=conversation_id,
                session_day=session_day,
                covered_until_turn_id=last_id,
                covered_turn_count=overflow_count,
                summary_text=summary_text,
                updated_at=now,
            )
        else:
            row.covered_until_turn_id = last_id
            row.covered_turn_count = prev_count + overflow_count
            row.summary_text = summary_text
            row.updated_at = now
            row.user_id = user_id
        session.add(row)
        try:
            session.commit()
            session.refresh(row)
            return _summary_payload(row)
        except IntegrityError:
            session.rollback()
            existing = _find_summary_row(
                session,
                user_id=user_id,
                conversation_id=conversation_id,
                session_day=session_day,
            )
            if existing is None:
                return None
            if int(existing.covered_until_turn_id or 0) >= last_id:
                return None
            existing.covered_until_turn_id = last_id
            existing.covered_turn_count = int(existing.covered_turn_count or 0) + overflow_count
            existing.summary_text = summary_text
            existing.updated_at = utcnow()
            session.add(existing)
            session.commit()
            session.refresh(existing)
            return _summary_payload(existing)


def _load_compact_snapshot(
    engine_bind: Any,
    *,
    user_id: int,
    conversation_id: str,
    session_day: date,
) -> dict[str, Any] | None:
    with Session(engine_bind) as session:
        existing = get_conversation_summary(
            session,
            conversation_id,
            session_day,
            user_id=user_id,
        )
        covered_until = int((existing or {}).get("covered_until_turn_id") or 0)
        turns = _load_day_turns(
            session,
            user_id=user_id,
            conversation_id=conversation_id,
            session_day=session_day,
        )
        uncovered = [row for row in turns if int(row.id or 0) > covered_until]
        overflow = _select_overflow(uncovered)
        if len(overflow) < COMPACT_MIN_NEW_TURNS:
            return None
        overflow_text = _render_turns_for_compact(overflow)
        if not overflow_text:
            return None
        return {
            "old_summary": str((existing or {}).get("summary_text") or "").strip(),
            "overflow_text": overflow_text,
            "last_id": int(overflow[-1].id or 0),
            "overflow_count": len(overflow),
            "prev_count": int((existing or {}).get("covered_turn_count") or 0),
        }


async def _run_compaction(
    engine_bind: Any,
    *,
    user_id: int,
    conversation_id: str,
    session_day: date,
) -> None:
    inflight_key = (int(user_id), conversation_id)
    lock_key = compact_lock_key(user_id, conversation_id)
    token = uuid4().hex
    acquired = False
    _INFLIGHT.add(inflight_key)
    try:
        from app.cache import acquire_lock, release_lock, set_json

        acquired = bool(acquire_lock(lock_key, ttl_sec=_LOCK_TTL_SEC, token=token))
        if not acquired:
            return
        snapshot = await asyncio.to_thread(
            _load_compact_snapshot,
            engine_bind,
            user_id=user_id,
            conversation_id=conversation_id,
            session_day=session_day,
        )
        if not snapshot:
            return

        from app.brain.intent_rewrite import get_intent_llm

        client = get_intent_llm()
        if client is None:
            return
        user_payload = (
            f"已有旧摘要：\n{snapshot['old_summary'] or '（无）'}\n\n"
            f"新溢出旧轮次：\n{snapshot['overflow_text']}\n"
        )
        raw = await client.complete_json(
            COMPACT_SYSTEM,
            user_payload,
            temperature=0.0,
            max_tokens=320,
        )
        summary_text = ""
        if isinstance(raw, dict):
            summary_text = str(raw.get("summary") or raw.get("text") or "").strip()
        summary_text = _clip_summary(summary_text)
        if not summary_text:
            return
        payload = await asyncio.to_thread(
            _cas_write_summary,
            engine_bind,
            user_id=user_id,
            conversation_id=conversation_id,
            session_day=session_day,
            last_id=int(snapshot["last_id"]),
            overflow_count=int(snapshot["overflow_count"]),
            summary_text=summary_text,
        )
        if payload:
            try:
                set_json(
                    summary_cache_key(user_id, conversation_id),
                    payload,
                    ttl_sec=_SUMMARY_TTL_SEC,
                )
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        log.warning("conversation compaction failed: %s", exc)
    finally:
        if acquired:
            try:
                from app.cache import release_lock

                release_lock(lock_key, token=token)
            except Exception:  # noqa: BLE001
                pass
        _INFLIGHT.discard(inflight_key)


def _watermark_ready(
    *,
    existing: dict[str, Any] | None,
    turns: list[Any],
) -> bool:
    covered_until = int((existing or {}).get("covered_until_turn_id") or 0)
    uncovered = [row for row in turns if _turn_id(row) > covered_until]
    chars = _turn_chars(uncovered)
    if chars <= COMPACT_TRIGGER_CHARS and len(uncovered) <= COMPACT_TRIGGER_TURNS:
        return False
    overflow = _select_overflow(uncovered)
    return len(overflow) >= COMPACT_MIN_NEW_TURNS


def maybe_schedule_compaction(
    engine_bind: Any,
    *,
    user_id: int | None,
    conversation_id: str,
    session_day: date,
    today_turns: list[Any] | None = None,
) -> bool:
    """达到水位时后台异步压缩。不阻塞主响应；非真实用户直接跳过。"""
    if not _real_uid(user_id):
        return False
    cid = (conversation_id or "").strip()
    if not cid or engine_bind is None:
        return False
    inflight_key = (int(user_id), cid)
    if inflight_key in _INFLIGHT:
        return False
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    try:
        if today_turns is not None:
            existing = None
            with Session(engine_bind) as session:
                existing = get_conversation_summary(
                    session,
                    cid,
                    session_day,
                    user_id=int(user_id),
                )
            if not _watermark_ready(existing=existing, turns=today_turns):
                return False
        else:
            with Session(engine_bind) as session:
                existing = get_conversation_summary(
                    session,
                    cid,
                    session_day,
                    user_id=int(user_id),
                )
                turns = _load_day_turns(
                    session,
                    user_id=int(user_id),
                    conversation_id=cid,
                    session_day=session_day,
                )
            if not _watermark_ready(existing=existing, turns=turns):
                return False
        _INFLIGHT.add(inflight_key)
        task = asyncio.create_task(
            _run_compaction(
                engine_bind,
                user_id=int(user_id),
                conversation_id=cid,
                session_day=session_day,
            )
        )
        _BG_TASKS.add(task)
        task.add_done_callback(_BG_TASKS.discard)
        return True
    except Exception as exc:  # noqa: BLE001
        _INFLIGHT.discard(inflight_key)
        log.warning("schedule conversation compaction failed: %s", exc)
        return False

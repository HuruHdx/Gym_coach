"""本轮对话的回放夹具：工具读到什么，写 DebugTrace 时就固化什么。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any, Iterator

_MAX_EXERCISE_STATS = 15
_MAX_SESSIONS = 5
_MAX_SETS = 20
_MAX_SEARCH = 5
_MAX_STATS_HITS = 10
_MAX_HISTORY_TURNS = 24

_bag: ContextVar[TurnReplayBag | None] = ContextVar("turn_replay_bag", default=None)


class TurnReplayBag:
    def __init__(self) -> None:
        self.exercise_stats: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        self.search: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.stats_hits: list[dict[str, Any]] = []
        self.read_misses: list[str] = []
        self._stat_names: set[str] = set()
        self._hit_names: set[str] = set()
        self._sessions: dict[int, dict[str, Any]] = {}

    def tool_gap(self) -> bool:
        if self.read_misses:
            return True
        for call in self.tool_calls:
            if not call.get("ok"):
                continue
            name = str(call.get("tool") or "")
            count = call.get("count") or 0
            if name == "history_get_exercise_stats" and count and not self.exercise_stats:
                return True
            if name == "history_get_recent_sets" and count and not self.history:
                return True
            if name == "history_get_session_detail":
                sid = (call.get("args") or {}).get("session_id")
                if sid is None:
                    continue
                try:
                    wanted = int(sid)
                except (TypeError, ValueError):
                    continue
                if not any(int(row.get("id") or -1) == wanted for row in self.history):
                    return True
        return False

    def export(self) -> dict[str, Any]:
        return {
            "exercise_stats": list(self.exercise_stats),
            "history": list(self.history),
            "search": list(self.search),
            "tool_calls": [
                {"tool": call["tool"], "args": call["args"], "ok": call["ok"]}
                for call in self.tool_calls
            ],
            "stats_hits": list(self.stats_hits),
            "partial_tools": self.tool_gap(),
        }


def current_bag() -> TurnReplayBag | None:
    return _bag.get()


@contextmanager
def replay_capture_scope() -> Iterator[TurnReplayBag]:
    bag = TurnReplayBag()
    token = _bag.set(bag)
    try:
        yield bag
    finally:
        _bag.reset(token)


def _muscle_of(name: str) -> str | None:
    try:
        from app.exercises_catalog import roles_of

        roles = [str(role) for role in (roles_of(name) or []) if role and str(role) != "全身"]
    except Exception:  # noqa: BLE001
        return None
    return roles[0] if roles else None


def note_exercise_stats_row(row: Any) -> None:
    bag = current_bag()
    if bag is None or row is None:
        return
    name = str(getattr(row, "exercise_name", "") or "").strip()
    if not name or name in bag._stat_names:
        return
    if len(bag.exercise_stats) >= _MAX_EXERCISE_STATS:
        return
    bag._stat_names.add(name)
    bag.exercise_stats.append(
        {
            "exercise_name": name,
            "muscle": _muscle_of(name),
            "last_weight": getattr(row, "last_weight", None),
            "last_reps": getattr(row, "last_reps", None),
            "best_weight": getattr(row, "best_weight", None),
            "estimate_1rm": getattr(row, "estimate_1rm", None),
            "last_feeling": getattr(row, "last_feeling", None),
            "trend": getattr(row, "trend", None) or "→",
        }
    )


def _set_payload(row: Any) -> dict[str, Any]:
    return {
        "exercise_name": str(getattr(row, "exercise_name", "") or ""),
        "muscle": getattr(row, "muscle", None),
        "exercise_order": getattr(row, "exercise_order", None) or 0,
        "set_index": getattr(row, "set_index", None) or 1,
        "target_reps": getattr(row, "target_reps", None),
        "target_weight": getattr(row, "target_weight", None),
        "actual_weight": getattr(row, "actual_weight", None),
        "actual_reps": getattr(row, "actual_reps", None),
        "completed": bool(getattr(row, "completed", False)),
        "feeling": getattr(row, "feeling", None),
        "note": getattr(row, "note", None),
        "is_warmup": bool(getattr(row, "is_warmup", False)),
    }


def _session_payload(sess: Any, sets: list[Any]) -> dict[str, Any]:
    today = date.today()
    s_date = getattr(sess, "session_date", None)
    days_ago = (today - s_date).days if s_date is not None else 1
    insight = getattr(sess, "insight_json", None)
    return {
        "id": int(sess.id),
        "days_ago": max(int(days_ago), 0),
        "session_date": s_date.isoformat() if s_date is not None else None,
        "split_label": getattr(sess, "split_label", None),
        "status": getattr(sess, "status", None) or "done",
        "duration_minutes": getattr(sess, "duration_minutes", None),
        "session_outcome": getattr(sess, "session_outcome", None),
        "summary": getattr(sess, "summary", None),
        "insight_json": insight if isinstance(insight, dict) else None,
        "sets": [_set_payload(row) for row in list(sets)[:_MAX_SETS]],
    }


def note_history_session(sess: Any, sets: list[Any] | None) -> None:
    bag = current_bag()
    if bag is None or sess is None or getattr(sess, "id", None) is None:
        return
    sid = int(sess.id)
    fixture = _session_payload(sess, list(sets or []))
    existing = bag._sessions.get(sid)
    if existing is not None:
        if len(fixture["sets"]) > len(existing.get("sets") or []):
            existing.clear()
            existing.update(fixture)
        return
    if len(bag.history) >= _MAX_SESSIONS:
        bag.read_misses.append("history_fixture")
        return
    bag.history.append(fixture)
    bag._sessions[sid] = fixture


def note_training_sets(session: Any, logs: list[Any]) -> None:
    if not logs:
        return
    from app.models import TrainingSession

    grouped: dict[int, list[Any]] = {}
    for row in logs:
        sid = getattr(row, "session_id", None)
        if sid is None:
            continue
        grouped.setdefault(int(sid), []).append(row)
    for sid, rows in grouped.items():
        sess = session.get(TrainingSession, sid)
        if sess is not None:
            note_history_session(sess, rows)


def note_search_results(results: list[Any] | None) -> None:
    bag = current_bag()
    if bag is None:
        return
    for item in results or []:
        if len(bag.search) >= _MAX_SEARCH:
            return
        if not isinstance(item, dict):
            continue
        bag.search.append(
            {
                "title": str(item.get("title") or ""),
                "url": str(item.get("url") or ""),
                "snippet": str(item.get("snippet") or ""),
            }
        )


def note_stats_hits(hits: list[Any] | None) -> None:
    bag = current_bag()
    if bag is None:
        return
    for hit in hits or []:
        if len(bag.stats_hits) >= _MAX_STATS_HITS:
            return
        if not isinstance(hit, dict):
            continue
        name = str(hit.get("name") or hit.get("exercise_name") or "").strip()
        if not name or name in bag._hit_names:
            continue
        bag._hit_names.add(name)
        weight = hit.get("last_weight")
        reps = hit.get("last_reps")
        bag.stats_hits.append(
            {
                "name": name,
                "last_weight": float(weight or 0),
                "last_reps": int(reps or 0),
                "trend": str(hit.get("trend") or ""),
            }
        )


def _tool_ok(result: dict[str, Any]) -> bool:
    if result.get("ok") is False:
        return False
    if result.get("error") and result.get("ok") is not True:
        return False
    return True


def _summarize_args(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in list(args.items())[:8]:
        if isinstance(value, str):
            out[str(key)] = value[:80]
        elif isinstance(value, list):
            out[str(key)] = value[:8]
        elif isinstance(value, (int, float, bool)) or value is None:
            out[str(key)] = value
        else:
            out[str(key)] = str(value)[:80]
    return out


def note_tool_call(name: str, args: dict[str, Any] | None, result: dict[str, Any] | None) -> None:
    bag = current_bag()
    if bag is None:
        return
    payload = result if isinstance(result, dict) else {}
    call: dict[str, Any] = {
        "tool": name,
        "args": _summarize_args(args or {}),
        "ok": _tool_ok(payload),
    }
    if "count" in payload:
        call["count"] = payload.get("count")
    bag.tool_calls.append(call)


def _enum_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return value.value if hasattr(value, "value") else str(value)


def profile_to_replay(profile: Any) -> dict[str, Any] | None:
    if profile is None:
        return None
    data: dict[str, Any] = {
        "goal": _enum_text(getattr(profile, "goal", None), "增肌"),
        "experience": _enum_text(getattr(profile, "experience", None), "新手"),
        "days_per_week": int(getattr(profile, "days_per_week", None) or 4),
        "injuries": list(getattr(profile, "injuries", None) or []),
        "avoid_exercises": list(getattr(profile, "avoid_exercises", None) or []),
        "preferences": list(getattr(profile, "preferences", None) or []),
    }
    weight = getattr(profile, "weight_kg", None)
    if weight is not None:
        data["weight_kg"] = weight
    height = getattr(profile, "height_cm", None)
    if height is not None:
        data["height_cm"] = height
    target_w = getattr(profile, "target_weight_kg", None)
    if target_w is not None:
        data["target_weight_kg"] = target_w
    minutes = getattr(profile, "session_minutes", None)
    if minutes is not None:
        data["session_minutes"] = minutes
    gender = getattr(profile, "gender", None)
    if gender:
        data["gender"] = gender
    birth = getattr(profile, "birth_date", None)
    if birth:
        data["birth_date"] = str(birth)
    return data


def _dump_item(item: Any) -> dict[str, Any]:
    if hasattr(item, "model_dump"):
        return item.model_dump(mode="json")
    if isinstance(item, dict):
        return dict(item)
    return {"title": str(getattr(item, "title", "") or "")}


def _history_turns(history: list[Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for turn in list(history or [])[-_MAX_HISTORY_TURNS:]:
        raw = _dump_item(turn) if not isinstance(turn, dict) else turn
        if not isinstance(raw, dict):
            continue
        rows.append(
            {
                "role": raw.get("role") or "user",
                "text": str(raw.get("text") or ""),
                "card_title": raw.get("card_title"),
                "card_items": [str(name) for name in (raw.get("card_items") or [])],
            }
        )
    return rows


def _output_card(blocks: list[Any]) -> dict[str, Any] | None:
    first: dict[str, Any] | None = None
    for block in blocks:
        if not isinstance(block, dict) or block.get("kind") != "card":
            continue
        if first is None:
            first = block
        if str(block.get("card_type") or "") == "training_draft":
            return block
    return first


def _active_plan_snapshot(session: Any, profile: Any) -> dict[str, Any] | None:
    if profile is None or not getattr(profile, "active_plan_id", None):
        return None
    from app.brain.memory import get_following_context
    from app.models import PlanTemplate

    ctx = get_following_context(session, profile) or {}
    tpl = session.get(PlanTemplate, profile.active_plan_id)
    title = str(ctx.get("plan_title") or getattr(tpl, "title", "") or "").strip()
    if not title:
        return None
    return {
        "title": title,
        "days_per_week": int(getattr(tpl, "days_per_week", None) or 3),
        "next_block_title": str(ctx.get("next_block_title") or ""),
        "next_block_muscles": [str(m) for m in (ctx.get("next_block_muscles") or []) if str(m).strip()],
    }


def _context_missing(history_rows: list[dict[str, Any]], chat_mode: str, context_session_id: Any) -> bool:
    if chat_mode != "review_session" or context_session_id is None:
        return False
    try:
        wanted = int(context_session_id)
    except (TypeError, ValueError):
        return True
    return not any(int(row.get("id") or -1) == wanted for row in history_rows)


def build_replay_fixture(
    *,
    session: Any,
    profile: Any,
    user_text: str,
    draft_title: str | None,
    draft_items: list[Any] | None,
    history: list[Any] | None,
    chat_meta: dict[str, Any] | None,
    blocks: list[Any],
    memory_note: str | None,
    langfuse: dict[str, Any] | None,
    capture: dict[str, Any] | None,
    vision_facts: str | None = None,
    image_keys: list[str] | None = None,
    image_urls: list[str] | None = None,
) -> dict[str, Any]:
    """按 §3.1 拼一份可回放现场。画像必须是记忆写入之后的。

    history 与模型看到的短期记忆同源：H5 不传 history，以今天同段 ChatTurn 为准。
    """
    from app.brain.memory_context import split_turns

    meta = chat_meta or {}
    bag = capture or {}
    history_rows = list(bag.get("history") or [])
    chat_mode = str(meta.get("mode") or "coach")
    context_session_id = meta.get("context_session_id")
    today_turns, past = split_turns(session, user_text, history)
    partial = bool(bag.get("partial_tools")) or bool(past)
    if _context_missing(history_rows, chat_mode, context_session_id):
        partial = True
    return {
        "profile": profile_to_replay(profile),
        "input_draft": {
            "title": draft_title,
            "items": [_dump_item(item) for item in (draft_items or [])],
        },
        "output_card": _output_card(blocks),
        "history": _history_turns(today_turns),
        "chat_mode": chat_mode,
        "context_session_id": context_session_id,
        "conversation_id": meta.get("conversation_id"),
        "active_plan": _active_plan_snapshot(session, profile),
        "stats_fixture": list(bag.get("stats_hits") or []),
        "exercise_stats_fixture": list(bag.get("exercise_stats") or []),
        "history_fixture": history_rows,
        "search_fixture": list(bag.get("search") or []),
        "tool_calls": list(bag.get("tool_calls") or []),
        "memory_note_appended": memory_note or None,
        "langfuse": langfuse,
        "replay_fidelity": "partial" if partial else "full",
        **({"vision_facts": vision_facts} if vision_facts else {}),
        **({"image_keys": list(image_keys)} if image_keys else {}),
        **({"image_urls": list(image_urls)} if image_urls else {}),
    }

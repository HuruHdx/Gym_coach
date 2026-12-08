"""把一次请求拼成：长期记忆、今天的短期记忆、按需的更早会话、当前输入。"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlmodel import Session, select
from sqlalchemy.orm.attributes import flag_modified

from app.brain.memory import format_profile_for_llm
from app.exercise_mapping import INJURY_JOINT_KEYS
from app.models import ActiveChat, ChatTurn, Profile, utcnow
from app.tenancy import current_user_id

_PAST_CUES = (
    "昨天",
    "前天",
    "上次",
    "之前说",
    "你说过",
    "还是那个",
    "还是上次",
    "上次聊",
    "前两天",
    "前几天",
    "刚才那",
    "上一版",
    "上一张",
)
_SHORT_TERM_BUDGET = 2200
_KEEP_RECENT_TURNS = 8


def _coerce_json(value: Any) -> Any:
    """Postgres 上后补的 card/suggestions 曾是 TEXT。驱动不会解析，原样返回 JSON 字符串。"""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text or text == "null":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _as_list(value: Any) -> list[Any]:
    parsed = _coerce_json(value)
    return list(parsed) if isinstance(parsed, list) else []


def _as_dict(value: Any) -> dict[str, Any] | None:
    parsed = _coerce_json(value)
    return parsed if isinstance(parsed, dict) else None


def _suggestions(value: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for item in _as_list(value):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        prompt = str(item.get("prompt") or "").strip()
        if not label and not prompt:
            continue
        rows.append({"label": label or prompt, "prompt": prompt or label})
    return rows


def refers_to_earlier_chat(text: str) -> bool:
    return any(cue in (text or "") for cue in _PAST_CUES)


def _item_name(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("title") or "")
    return str(getattr(item, "title", "") or "")


def _plan_block(title: str | None, items: list[Any]) -> str:
    lines = [f"计划《{title or '训练'}》"]
    for index, item in enumerate(items, start=1):
        if isinstance(item, str):
            lines.append(f"{index}. {item}")
            continue
        meta = item.get("meta") if isinstance(item, dict) else getattr(item, "meta", None) or {}
        selected = item.get("selected", True) if isinstance(item, dict) else getattr(item, "selected", True)
        reps = (meta or {}).get("reps") or ""
        flag = "勾选" if selected else "未勾选"
        extra = f"｜{reps}" if reps else ""
        lines.append(f"{index}. [{flag}] {_item_name(item)}{extra}")
    return "\n".join(lines)


def _plan_summary_line(title: str | None, items: list[Any], *, status: str | None) -> str:
    names = [_item_name(item) for item in (items or [])]
    count = len([n for n in names if n])
    label = (title or "训练").strip() or "训练"
    if status == "confirmed":
        return f"（已采纳《{label}》，共 {count} 个动作）"
    if status == "expired":
        return f"（曾给出《{label}》草稿，共 {count} 个动作，已失效）"
    return f"（曾给出《{label}》草稿，共 {count} 个动作）"


def render_turn(
    role: str,
    text: str,
    card_title: str | None,
    card_items: list[Any],
    *,
    card_type: str | None = None,
    compact_card_status: str | None = None,
) -> str:
    who = "用户" if role == "user" else "教练"
    body = (text or "").strip()
    if role == "assistant" and (card_title or card_items):
        if card_type == "exercise_ref":
            names = [_item_name(item) for item in (card_items or []) if _item_name(item)]
            plan = f"（附动作参考：{'、'.join(names[:4])}）" if names else ""
        elif card_type == "plan_recommend":
            names = [_item_name(item) for item in (card_items or []) if _item_name(item)]
            plan = f"（曾推荐计划模板：{'、'.join(names[:4])}）" if names else ""
        elif compact_card_status is not None:
            plan = _plan_summary_line(card_title, list(card_items or []), status=compact_card_status)
        else:
            plan = _plan_block(card_title, list(card_items or []))
        if plan:
            body = f"{body}\n{plan}" if body else plan
    if not body:
        return ""
    return f"{who}：{body}"


def format_short_term(
    turns: list[dict[str, Any]],
    *,
    draft_title: str | None = None,
    draft_items: list[Any] | None = None,
) -> str:
    """当前对话段里、今天的上下文。最新未锁定的草稿保留屏幕状态，已采纳或已失效的旧卡仅一句话带过。"""
    last_draft_idx: int | None = None
    for idx, turn in enumerate(turns):
        if (
            str(turn.get("role") or "user") == "assistant"
            and (turn.get("card_title") or turn.get("card_items"))
            and turn.get("card_type") in (None, "training_draft")
        ):
            last_draft_idx = idx

    rendered: list[str] = []
    for idx, turn in enumerate(turns):
        role = str(turn.get("role") or "user")
        card_type = turn.get("card_type")
        card_status = turn.get("card_status")
        has_card = bool(turn.get("card_title") or turn.get("card_items"))
        compact_status: str | None = None
        if role == "assistant" and has_card and card_type in (None, "training_draft"):
            if card_status in ("confirmed", "expired"):
                compact_status = str(card_status)
            elif last_draft_idx is not None and idx != last_draft_idx:
                compact_status = "expired"
        rendered.append(
            render_turn(
                role,
                str(turn.get("text") or ""),
                turn.get("card_title"),
                list(turn.get("card_items") or []),
                card_type=str(card_type) if card_type else None,
                compact_card_status=compact_status,
            )
        )
    rendered = [line for line in rendered if line]
    if draft_items:
        live = _plan_block(draft_title, draft_items)
        if rendered and rendered[-1].startswith("教练："):
            head = rendered[-1].split("\n计划《", 1)[0]
            rendered[-1] = f"{head}\n{live}" if head.startswith("教练：") else f"教练：\n{live}"
        else:
            rendered.append(f"教练：\n{live}")
    if not rendered:
        return "【短期记忆】\n（本段对话还没有更早的内容）"
    body = "\n".join(rendered)
    if len(body) > _SHORT_TERM_BUDGET and len(rendered) > _KEEP_RECENT_TURNS:
        older = rendered[: -_KEEP_RECENT_TURNS]
        recent = rendered[-_KEEP_RECENT_TURNS :]
        folded = older[-1][:80].replace("\n", " ")
        body = f"更早的本段已折叠，共 {len(older)} 轮。最近一句：{folded}\n" + "\n".join(recent)
    return f"【短期记忆】\n{body}"


def format_past(turns: list[dict[str, Any]]) -> str:
    if not turns:
        return ""
    lines = [
        render_turn(
            str(t.get("role") or "user"),
            str(t.get("text") or ""),
            t.get("card_title"),
            list(t.get("card_items") or []),
            card_type=str(t.get("card_type")) if t.get("card_type") else None,
            compact_card_status=str(t.get("card_status") or "historical"),
        )
        for t in turns
    ]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    clipped = lines[-12:]
    note = f"（共 {len(lines)} 条，这里是最近 {len(clipped)} 条）\n" if len(lines) > len(clipped) else ""
    return "【更早会话】\n" + note + "\n".join(clipped)


def format_current(user_text: str, intent_line: str = "") -> str:
    parts = ["【当前输入】", f"用户本句：{user_text.strip()}"]
    if intent_line:
        parts.append(f"意图：{intent_line}")
    return "\n".join(parts)


_SESSION_MINUTES_RE = re.compile(r"(?:只有|大约|约|控制在|一共|就练|练)\s*(\d{2,3})\s*分钟|(\d{2,3})\s*分钟")
_HALF_HOUR_CUES = ("半小时", "半个小时")
_BODY_STATE_RE = re.compile(
    r"([^，。！？；,\n]{1,18}(?:有点紧|紧绷|发紧|发酸|有点酸|酸痛|不太舒服|不舒服|不适|微痛|隐隐作痛|累瘫了|很累|没劲|只有哑铃|没有龙门架|出差|酒店)[^，。！？；,\n]{0,8})"
)
_DISCOMFORT_CUES = (
    "有点紧",
    "紧绷",
    "发紧",
    "发酸",
    "有点酸",
    "酸痛",
    "不太舒服",
    "不舒服",
    "不适",
    "微痛",
    "隐隐作痛",
    "僵硬",
    "疼",
    "痛",
)
_ORDERED_INJURY_KEYS = tuple(sorted(INJURY_JOINT_KEYS.keys(), key=len, reverse=True))


def extract_session_constraints(
    turns: list[dict[str, Any]],
    user_text: str,
) -> dict[str, Any]:
    """从本场对话提取轻量临时约束便签（仅本场有效，不入长期画像）。"""
    minutes: int | None = None
    notes: list[str] = []
    texts: list[str] = []
    for turn in turns or []:
        if str(turn.get("role") or "user") == "user":
            t = str(turn.get("text") or "").strip()
            if t:
                texts.append(t)
    if (user_text or "").strip():
        texts.append(user_text.strip())

    for text in texts:
        m = _SESSION_MINUTES_RE.search(text)
        if m:
            raw_min = m.group(1) or m.group(2)
            if raw_min:
                val = int(raw_min)
                if 10 <= val <= 180:
                    minutes = val
        elif any(cue in text for cue in _HALF_HOUR_CUES):
            minutes = 30
        for hit in _BODY_STATE_RE.findall(text):
            clean = hit.strip("，。！？ ")
            if clean and clean not in notes:
                notes.append(clean)
    return {"minutes": minutes, "notes": notes[-4:]}


def format_session_constraints(constraints: dict[str, Any]) -> str:
    """渲染常驻本场临时约束便签，防止多轮问答后遗忘。"""
    lines: list[str] = []
    mins = constraints.get("minutes")
    if isinstance(mins, int):
        lines.append(f"- 本场单次时长上限：{mins} 分钟（请精简动作数与总组数，控制在此时长内）")
    for note in constraints.get("notes") or []:
        lines.append(f"- 本场临时状态/限制：{note}")
    if not lines:
        return ""
    return "【本场临时约束便签（仅限本场，全程务必遵守）】\n" + "\n".join(lines)


def extract_session_injuries_from_constraints(constraints: dict[str, Any]) -> list[str]:
    """从本场临时状态便签提取不适部位（仅本场生效，绝不写入长期档案）。"""
    found: list[str] = []
    for note in constraints.get("notes") or []:
        text = str(note or "").strip()
        if not text or not any(cue in text for cue in _DISCOMFORT_CUES):
            continue
        for key in _ORDERED_INJURY_KEYS:
            if key in text:
                if key not in found:
                    found.append(key)
                break
    return found


def extract_session_injuries(
    today_turns: list[dict[str, Any]],
    user_text: str,
) -> list[str]:
    return extract_session_injuries_from_constraints(
        extract_session_constraints(today_turns, user_text)
    )


def extract_session_minutes(
    session: Session,
    user_text: str,
    history: list[Any] | None,
) -> int | None:
    today_turns, _past = split_turns(session, user_text, history)
    return extract_session_constraints(today_turns, user_text).get("minutes")


def _row_to_dict(row: ChatTurn) -> dict[str, Any]:
    card = _as_dict(row.card)
    return {
        "id": row.id,
        "conversation_id": row.conversation_id or "",
        "role": row.role,
        "text": row.text or "",
        "card_title": row.card_title,
        "card_items": [str(item) for item in _as_list(row.card_items) if str(item).strip()],
        "card": card,
        "card_type": card.get("card_type") if isinstance(card, dict) else None,
        "card_status": card.get("status") if isinstance(card, dict) else None,
        "suggestions": _suggestions(row.suggestions),
        "session_day": row.session_day.isoformat(),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _active_chat_q():
    """按当前用户取活跃段。JWT 用户绝不碰 user_id IS NULL 的旧全局行。"""
    stmt = select(ActiveChat)
    uid = current_user_id()
    if uid is not None:
        return stmt.where(ActiveChat.user_id == uid)
    # 评测 APP_TOKEN：内存库里只有无主行
    return stmt.where(ActiveChat.user_id == None)  # noqa: E711


def load_turns(session: Session) -> list[ChatTurn]:
    """按当前用户拉流水。缺 uid 时只取 NULL（评测库），绝不回「全表」。"""
    stmt = select(ChatTurn).order_by(ChatTurn.id)
    uid = current_user_id()
    if uid is not None:
        stmt = stmt.where(ChatTurn.user_id == uid)
    else:
        stmt = stmt.where(ChatTurn.user_id == None)  # noqa: E711
    return list(session.exec(stmt).all())


def get_or_create_active_conversation_id(session: Session) -> str:
    """返回当前活跃 conversation_id；没有则新建，并把今天无归属的旧行挂到新段上。"""
    uid = current_user_id()
    active = session.exec(_active_chat_q().limit(1)).first()
    if active and active.conversation_id:
        return active.conversation_id

    today = date.today()
    orphan_today = [
        row
        for row in load_turns(session)
        if row.session_day == today and not (row.conversation_id or "").strip()
    ]
    cid = str(uuid4())
    for row in orphan_today:
        row.conversation_id = cid
        session.add(row)
    session.add(ActiveChat(user_id=uid, conversation_id=cid, updated_at=utcnow()))
    session.commit()
    return cid


def _is_stale_review(active: ActiveChat | None) -> bool:
    """深聊模式仅当天有效；跨天后自动退出，避免次日进教练页仍卡在复盘深聊欢迎页。"""
    if not active or getattr(active, "mode", None) != "review_session":
        return False
    updated_at = getattr(active, "updated_at", None)
    if updated_at is None:
        return True
    local_day = updated_at.replace(tzinfo=timezone.utc).astimezone().date()
    return local_day < date.today()


def get_active_chat_meta(session: Session) -> dict[str, Any]:
    """返回当前活跃对话 id 与会话模式（coach | review_session）。"""
    cid = get_or_create_active_conversation_id(session)
    active = session.exec(_active_chat_q().limit(1)).first()
    if _is_stale_review(active):
        cid = start_new_conversation(session, mode="coach", context_session_id=None)
        return {
            "conversation_id": cid,
            "mode": "coach",
            "context_session_id": None,
        }
    mode = (getattr(active, "mode", None) or "coach") if active else "coach"
    ctx_sid = getattr(active, "context_session_id", None) if active else None
    return {
        "conversation_id": cid,
        "mode": mode,
        "context_session_id": ctx_sid,
    }


def start_new_conversation(
    session: Session,
    *,
    mode: str = "coach",
    context_session_id: int | None = None,
) -> str:
    """开新对话段：旧流水保留，活跃指针切到新 id（可绑定单场深聊模式）。"""
    uid = current_user_id()
    cid = str(uuid4())
    active = session.exec(_active_chat_q().limit(1)).first()
    now = utcnow()
    clean_mode = mode if mode in ("coach", "review_session") else "coach"
    ctx_id = context_session_id if clean_mode == "review_session" else None
    if active:
        active.conversation_id = cid
        active.mode = clean_mode
        active.context_session_id = ctx_id
        active.updated_at = now
        session.add(active)
    else:
        session.add(
            ActiveChat(
                user_id=uid,
                conversation_id=cid,
                mode=clean_mode,
                context_session_id=ctx_id,
                updated_at=now,
            )
        )
    session.commit()
    return cid


def load_conversation_messages(session: Session, conversation_id: str | None = None) -> dict[str, Any]:
    """当前段里、今天的气泡（给前端渲染）。"""
    meta = get_active_chat_meta(session)
    cid = conversation_id or meta["conversation_id"]
    mode = meta["mode"]
    ctx_sid = meta["context_session_id"]
    context_session = None
    suggested_prompts: list[dict[str, str]] = []
    if mode == "review_session" and ctx_sid is not None:
        from app.brain.analysis import format_compact_session_detail

        brief, _detail, prompts = format_compact_session_detail(
            session, ctx_sid, uid=current_user_id()
        )
        if brief:
            context_session = brief
            suggested_prompts = prompts
        else:
            mode = "coach"
            ctx_sid = None

    today = date.today()
    rows = [
        row
        for row in load_turns(session)
        if row.conversation_id == cid and row.session_day == today
    ]
    messages: list[dict[str, Any]] = []
    for row in rows:
        created = row.created_at.isoformat() if row.created_at else None
        if row.role == "user":
            messages.append(
                {
                    "id": f"db-u-{row.id}",
                    "role": "user",
                    "text": row.text or "",
                    "created_at": created,
                }
            )
            continue
        card = _as_dict(row.card)
        stored_items = [str(item) for item in _as_list(row.card_items) if str(item).strip()]
        if not card and (row.card_title or stored_items):
            items = [
                {
                    "id": f"i{i}",
                    "title": title,
                    "selected": True,
                    "meta": {},
                }
                for i, title in enumerate(stored_items)
            ]
            if items or row.card_title:
                card = {
                    "kind": "card",
                    "card_type": "training_draft",
                    "title": row.card_title or "建议",
                    "status": "draft",
                    "items": items,
                    "actions": ["adopt", "customize"],
                    "meta": {},
                }
        messages.append(
            {
                "id": f"db-a-{row.id}",
                "role": "assistant",
                "text": row.text or "",
                "card": card,
                "suggestions": _suggestions(row.suggestions),
                "created_at": created,
                "turn_id": row.id,
                "trace_id": row.trace_id,
            }
        )
    last_draft_msg_idx: int | None = None
    for idx, msg in enumerate(messages):
        c = msg.get("card")
        if isinstance(c, dict) and c.get("card_type") == "training_draft":
            last_draft_msg_idx = idx
    if last_draft_msg_idx is not None:
        for idx in range(last_draft_msg_idx):
            c = messages[idx].get("card")
            if isinstance(c, dict) and c.get("card_type") == "training_draft" and c.get("status") not in ("confirmed", "expired"):
                c = dict(c)
                c["status"] = "expired"
                c["actions"] = []
                meta = dict(c.get("meta") or {})
                meta.setdefault("expired_reason", "superseded")
                c["meta"] = meta
                messages[idx]["card"] = c
    return {
        "conversation_id": cid,
        "mode": mode,
        "context_session_id": ctx_sid,
        "context_session": context_session,
        "suggested_prompts": suggested_prompts,
        "messages": messages,
    }


def split_turns(
    session: Session,
    user_text: str,
    history: list[Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """短期记忆 = 今天 + 当前 conversation_id。
    库里没有本段记录时，才回落请求带来的 history（评测用）。
    用户指向「昨天/刚才」时，再带更早会话。
    """
    today = date.today()
    stored = load_turns(session)
    cid = get_or_create_active_conversation_id(session)
    today_rows = [
        row
        for row in stored
        if row.session_day == today and (row.conversation_id or "") == cid
    ]
    if today_rows:
        today_turns = [_row_to_dict(row) for row in today_rows]
    else:
        today_turns = []
        for item in history or []:
            if isinstance(item, dict):
                today_turns.append(
                    {
                        "role": item.get("role") or "user",
                        "text": item.get("text") or "",
                        "card_title": item.get("card_title"),
                        "card_items": list(item.get("card_items") or []),
                    }
                )
            else:
                today_turns.append(
                    {
                        "role": getattr(item, "role", None) or "user",
                        "text": getattr(item, "text", "") or "",
                        "card_title": getattr(item, "card_title", None),
                        "card_items": list(getattr(item, "card_items", None) or []),
                    }
                )

    past: list[dict[str, Any]] = []
    if refers_to_earlier_chat(user_text):
        start = today - timedelta(days=3)
        past = [
            _row_to_dict(row)
            for row in stored
            if start <= row.session_day < today
            or (
                row.session_day == today
                and (row.conversation_id or "") != cid
            )
        ]
    return today_turns, past


def build_intent_context(
    session: Session,
    user_text: str,
    history: list[Any] | None,
    draft_title: str | None,
    draft_items: list[Any] | None,
    profile: Profile | None,
    *,
    include_profile: bool = True,
) -> str:
    today_turns, past = split_turns(session, user_text, history)
    parts: list[str] = []
    if include_profile:
        parts.append("【长期记忆】\n" + format_profile_for_llm(profile, session=session))
    past_block = format_past(past)
    if past_block:
        parts.append(past_block)
    parts.append(format_short_term(today_turns, draft_title=draft_title, draft_items=draft_items))
    parts.append(format_current(user_text))
    return "\n\n".join(parts)


def build_worker_context(
    session: Session,
    user_text: str,
    history: list[Any] | None,
    draft_title: str | None,
    draft_items: list[Any] | None,
    long_term_block: str,
    intent_line: str,
) -> str:
    today_turns, past = split_turns(session, user_text, history)
    parts = [long_term_block.strip()]
    constraints_block = format_session_constraints(extract_session_constraints(today_turns, user_text))
    if constraints_block:
        parts.append(constraints_block)
    past_block = format_past(past)
    if past_block:
        parts.append(past_block)
    parts.append(format_short_term(today_turns, draft_title=draft_title, draft_items=draft_items))
    parts.append(format_current(user_text, intent_line))
    return "\n\n".join(parts) + "\n"


def _expire_prior_drafts(
    session: Session,
    *,
    uid: int | None,
    cid: str,
    before_turn_id: int | None = None,
    reason: str = "superseded",
) -> int:
    if not cid:
        return 0
    stmt = (
        select(ChatTurn)
        .where(ChatTurn.conversation_id == cid)
        .where(ChatTurn.role == "assistant")
    )
    if uid is not None:
        stmt = stmt.where(ChatTurn.user_id == uid)
    else:
        stmt = stmt.where(ChatTurn.user_id == None)  # noqa: E711
    if before_turn_id is not None:
        stmt = stmt.where(ChatTurn.id < before_turn_id)

    expired_count = 0
    for row in session.exec(stmt).all():
        card = _as_dict(row.card)
        if not isinstance(card, dict):
            continue
        if card.get("card_type") != "training_draft":
            continue
        if card.get("status") in ("confirmed", "expired"):
            continue
        card["status"] = "expired"
        card["actions"] = []
        meta = dict(card.get("meta") or {})
        meta["expired_reason"] = reason
        card["meta"] = meta
        row.card = card
        flag_modified(row, "card")
        session.add(row)
        expired_count += 1
    return expired_count


def save_exchange(
    session: Session,
    user_text: str,
    blocks: list[Any],
    *,
    suggestions: list[Any] | None = None,
    trace_id: int | None = None,
) -> int | None:
    """一轮来回追加入当前 conversation，不覆盖旧记录。"""
    today = date.today()
    cid = get_or_create_active_conversation_id(session)
    uid = current_user_id()
    session.add(
        ChatTurn(
            user_id=uid,
            conversation_id=cid,
            session_day=today,
            role="user",
            text=user_text,
        )
    )
    text = ""
    card_title = None
    card_items: list[str] = []
    card_payload: dict[str, Any] | None = None
    companion_cards: list[dict[str, Any]] = []
    for block in blocks:
        kind = block.get("kind") if isinstance(block, dict) else getattr(block, "kind", None)
        if kind == "text" and not text:
            text = block.get("text") if isinstance(block, dict) else getattr(block, "text", "")
        if kind != "card":
            continue
        if isinstance(block, dict):
            payload = dict(block)
        else:
            payload = block.model_dump(mode="json") if hasattr(block, "model_dump") else None
        if not isinstance(payload, dict):
            continue
        if card_payload is None:
            card_payload = payload
            card_title = payload.get("title")
            items = payload.get("items") or []
            card_items = [_item_name(item) for item in items if _item_name(item)]
        else:
            companion_cards.append(payload)
    if card_payload is not None and companion_cards:
        meta = dict(card_payload.get("meta") or {})
        meta["companion_cards"] = companion_cards
        card_payload["meta"] = meta
    if isinstance(card_payload, dict) and card_payload.get("card_type") == "training_draft":
        _expire_prior_drafts(session, uid=uid, cid=cid, reason="superseded")
    tip_rows: list[dict[str, Any]] = []
    for tip in suggestions or []:
        if isinstance(tip, dict):
            tip_rows.append({"label": tip.get("label") or "", "prompt": tip.get("prompt") or ""})
        else:
            tip_rows.append(
                {
                    "label": getattr(tip, "label", "") or "",
                    "prompt": getattr(tip, "prompt", "") or "",
                }
            )
    assistant = ChatTurn(
        user_id=uid,
        conversation_id=cid,
        session_day=today,
        role="assistant",
        text=text or "",
        card_title=card_title,
        card_items=card_items,
        card=card_payload,
        suggestions=tip_rows,
        trace_id=trace_id,
    )
    session.add(assistant)
    active = session.exec(_active_chat_q().limit(1)).first()
    if active:
        active.updated_at = utcnow()
        session.add(active)
    session.commit()
    session.refresh(assistant)
    return assistant.id


def mark_card_adopted(
    session: Session,
    turn_id: int,
    adopted_session_id: int,
    *,
    adopted_for_tomorrow: bool = False,
) -> bool:
    """采纳后把这张卡片标成已采纳，并把同段更早的未采纳草稿标成失效。"""
    turn = session.get(ChatTurn, turn_id)
    parsed_card = _as_dict(turn.card) if turn is not None else None
    if turn is None or turn.role != "assistant" or not isinstance(parsed_card, dict):
        return False
    uid = current_user_id()
    if uid is not None and turn.user_id != uid:
        return False
    card = dict(parsed_card)
    meta = dict(card.get("meta") or {})
    meta["adopted_session_id"] = adopted_session_id
    if adopted_for_tomorrow:
        meta["adopted_for_tomorrow"] = True
    card["status"] = "confirmed"
    card["actions"] = []
    card["meta"] = meta
    turn.card = card
    flag_modified(turn, "card")
    session.add(turn)
    _expire_prior_drafts(
        session,
        uid=turn.user_id,
        cid=turn.conversation_id or "",
        before_turn_id=turn.id,
        reason="superseded",
    )
    session.commit()
    return True

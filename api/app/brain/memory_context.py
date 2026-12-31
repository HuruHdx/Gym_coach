"""把一次请求拼成：长期记忆、今天的短期记忆、按需的更早会话、当前输入。"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar, Token
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from sqlmodel import Session, select
from sqlalchemy.orm.attributes import flag_modified

from app.brain.memory import format_profile_for_llm, parse_duration_minutes
from app.exercise_mapping import INJURY_JOINT_KEYS
from app.models import ActiveChat, ChatTurn, Profile, TrainingSession, TrainingSetLog, utcnow
from app.tenancy import current_user_id
from app.time_utils import today_cn, utc_iso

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
_SPLIT_TURNS_REQ: ContextVar[dict[tuple[Any, ...], tuple[list[dict[str, Any]], list[dict[str, Any]]]] | None] = ContextVar(
    "split_turns_req",
    default=None,
)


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


def _meal_summary_block(title: str | None, items: list[Any], *, card_type: str, status: str | None) -> str:
    label = (title or ("记餐确认" if card_type == "meal_draft" else "餐食搭配")).strip()
    if status == "confirmed":
        return f"（已确认入账《{label}》，共 {len(items or [])} 项）"
    if status == "expired":
        return f"（曾给出《{label}》，共 {len(items or [])} 项，已过期）"
    bits: list[str] = []
    for item in (items or [])[:10]:
        if isinstance(item, str):
            bits.append(item)
            continue
        if isinstance(item, dict):
            meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            name = str(meta.get("food_name") or item.get("title") or "").strip()
            g = meta.get("grams")
            kcal = meta.get("kcal")
            if name:
                detail = f"{name}({g:g}g/{round(float(kcal))}kcal)" if g is not None and kcal is not None else name
                bits.append(detail)
    prefix = "记餐确认卡" if card_type == "meal_draft" else "餐食搭配卡"
    return f"（{prefix}《{label}》：{'、'.join(bits)}）" if bits else f"（{prefix}《{label}》）"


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
        elif card_type in ("meal_draft", "meal_plan"):
            plan = _meal_summary_block(
                card_title,
                list(card_items or []),
                card_type=str(card_type),
                status=compact_card_status,
            )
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
    summary: dict[str, Any] | None = None,
) -> str:
    """当前对话段里、今天的上下文。最新未锁定的草稿保留屏幕状态，已采纳或已失效的旧卡仅一句话带过。"""
    from app.brain.memory_compaction import (
        L4_FALLBACK_BUDGET_CHARS,
        L4_FALLBACK_KEEP_TURNS,
    )

    covered_until = 0
    summary_text = ""
    covered_count = 0
    if isinstance(summary, dict):
        try:
            covered_until = int(summary.get("covered_until_turn_id") or 0)
        except (TypeError, ValueError):
            covered_until = 0
        summary_text = str(summary.get("summary_text") or "").strip()
        try:
            covered_count = int(summary.get("covered_turn_count") or 0)
        except (TypeError, ValueError):
            covered_count = 0
    use_summary = covered_until > 0 and bool(summary_text)
    working = list(turns or [])
    if use_summary:
        filtered: list[dict[str, Any]] = []
        for turn in working:
            raw_id = turn.get("id")
            try:
                tid = int(raw_id) if raw_id is not None else 0
            except (TypeError, ValueError):
                tid = 0
            if tid <= 0 or tid > covered_until:
                filtered.append(turn)
        working = filtered

    last_draft_idx: int | None = None
    last_meal_draft_idx: int | None = None
    for idx, turn in enumerate(working):
        if str(turn.get("role") or "user") != "assistant":
            continue
        if not (turn.get("card_title") or turn.get("card_items")):
            continue
        ct = turn.get("card_type")
        if ct in (None, "training_draft"):
            last_draft_idx = idx
        elif ct == "meal_draft":
            last_meal_draft_idx = idx

    rendered: list[str] = []
    for idx, turn in enumerate(working):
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
        elif role == "assistant" and has_card and card_type == "meal_draft":
            if card_status in ("confirmed", "expired"):
                compact_status = str(card_status)
            elif last_meal_draft_idx is not None and idx != last_meal_draft_idx:
                compact_status = "expired"
        card_obj = turn.get("card")
        items_for_render = (
            list(card_obj.get("items") or [])
            if isinstance(card_obj, dict) and card_type in ("meal_draft", "meal_plan") and card_obj.get("items")
            else list(turn.get("card_items") or [])
        )
        rendered.append(
            render_turn(
                role,
                str(turn.get("text") or ""),
                turn.get("card_title"),
                items_for_render,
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
    if not rendered and not use_summary:
        return "【短期记忆】\n（本段对话还没有更早的内容）"
    body = "\n".join(rendered)
    if use_summary:
        header = f"【本段早期滚动摘要（已覆盖前 {covered_count} 条）】\n{summary_text}"
        if body and len(body) > L4_FALLBACK_BUDGET_CHARS and len(rendered) > L4_FALLBACK_KEEP_TURNS:
            older = rendered[:-L4_FALLBACK_KEEP_TURNS]
            recent = rendered[-L4_FALLBACK_KEEP_TURNS:]
            folded = older[-1][:80].replace("\n", " ")
            body = f"更早的本段已折叠，共 {len(older)} 轮。最近一句：{folded}\n" + "\n".join(recent)
        body = f"{header}\n{body}" if body else header
    elif len(body) > L4_FALLBACK_BUDGET_CHARS and len(rendered) > L4_FALLBACK_KEEP_TURNS:
        older = rendered[:-L4_FALLBACK_KEEP_TURNS]
        recent = rendered[-L4_FALLBACK_KEEP_TURNS:]
        folded = older[-1][:80].replace("\n", " ")
        body = f"更早的本段已折叠，共 {len(older)} 轮。最近一句：{folded}\n" + "\n".join(recent)
    if not body:
        return "【短期记忆】\n（本段对话还没有更早的内容）"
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


_TIME_AMPLE_CUES = (
    "时间不紧",
    "不赶时间",
    "时间充裕",
    "时间够",
    "有的是时间",
    "不赶",
)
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

_GOAL_WORD_MAP = {"增肌": "增肌", "减脂": "减脂", "减肥": "减脂", "力量": "力量", "塑形": "塑形"}
# 本场临时目标焦点：用户明确围着某目标聊/排，且与长期档案不同才注入
_TEMP_GOAL_FOCUS_RE = re.compile(
    r"(?:今天|今晚|这周|本周|这回|这次|先|暂时|临时|按|围绕|针对)?"
    r".{0,8}(?:想|要|按|走|聊|看|咨询|安排|排|做)?"
    r".{0,6}(增肌|减脂|减肥|力量|塑形)"
    r"|(增肌|减脂|减肥|力量|塑形)(?:思路|方向|目标|口径|为主)"
)


def _extract_temp_goal(text: str) -> str | None:
    """从单句提取本场临时目标词；知识泛问（怎么瘦肚子）不抽。"""
    t = text or ""
    if re.search(r"(怎么|如何|为什么|为啥).{0,10}(瘦|增肌|减脂|力量|塑形)", t):
        return None
    m = _TEMP_GOAL_FOCUS_RE.search(t)
    if not m:
        return None
    word = next((g for g in m.groups() if g), None)
    return _GOAL_WORD_MAP.get(word or "")


def extract_session_constraints(
    turns: list[dict[str, Any]],
    user_text: str,
    *,
    profile_goal: str | None = None,
    include_current: bool = True,
) -> dict[str, Any]:
    """从本场对话提取轻量临时约束便签（仅本场有效，不入长期画像）。

    缺省静默：未提及的临时目标/时长/不适绝不注入；仅当与长期档案不同时写入临时目标焦点。
    include_current=False 时只从前序 turns 提炼，避免顶部便签复读当前句。
    """
    minutes: int | None = None
    notes: list[str] = []
    temp_goal: str | None = None
    texts: list[str] = []
    for turn in turns or []:
        if str(turn.get("role") or "user") == "user":
            t = str(turn.get("text") or "").strip()
            if t:
                texts.append(t)
    if include_current and (user_text or "").strip():
        texts.append(user_text.strip())

    long_goal = (profile_goal or "").strip()
    for text in texts:
        # 明确否定短时长 → 立刻清掉之前的 minutes 上限
        if any(cue in text for cue in _TIME_AMPLE_CUES):
            minutes = None
        parsed = parse_duration_minutes(text)
        if parsed is not None:
            minutes = parsed
        for hit in _BODY_STATE_RE.findall(text):
            clean = hit.strip("，。！？ ")
            if clean and clean not in notes:
                notes.append(clean)
        spoken_goal = _extract_temp_goal(text)
        if spoken_goal and spoken_goal != long_goal:
            temp_goal = spoken_goal
        elif spoken_goal and spoken_goal == long_goal:
            # 与档案一致则不保留「临时焦点」，避免无意义污染
            temp_goal = None
    out: dict[str, Any] = {"minutes": minutes, "notes": notes[-4:]}
    if temp_goal:
        out["temp_goal"] = temp_goal
        if long_goal:
            out["profile_goal"] = long_goal
    return out


def format_session_constraints(constraints: dict[str, Any]) -> str:
    """渲染常驻本场临时约束便签，防止多轮问答后遗忘。"""
    lines: list[str] = []
    temp_goal = constraints.get("temp_goal")
    profile_goal = constraints.get("profile_goal")
    if isinstance(temp_goal, str) and temp_goal.strip():
        if isinstance(profile_goal, str) and profile_goal.strip() and profile_goal != temp_goal:
            lines.append(
                f"- 本场临时训练焦点：{temp_goal}"
                f"（优先于长期档案「{profile_goal}」，本场后续问答/排课按此口径，禁止未提及时回弹档案默认值）"
            )
        else:
            lines.append(f"- 本场临时训练焦点：{temp_goal}（仅限本场，优先于档案默认）")
    mins = constraints.get("minutes")
    if isinstance(mins, int):
        if mins <= 45:
            lines.append(f"- 本场单次时长上限：{mins} 分钟（请精简动作数与总组数）")
        else:
            lines.append(
                f"- 本场可用时长约 {mins} 分钟（时间充裕，按正常完整容量安排，无需刻意压缩动作数）"
            )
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


def _user_text_with_vision_summary(text: str, attachments_raw: Any) -> str:
    """多轮防失忆：将历史用户轮的有效 vision_summary 拼入文本，防止「只发图不打字」次轮丢失指代。"""
    base = (text or "").strip()
    atts = _as_list(attachments_raw)
    summaries: list[str] = []
    for item in atts:
        if not isinstance(item, dict):
            continue
        s = str(item.get("vision_summary") or "").strip()
        if s and s not in summaries:
            summaries.append(s)
    if not summaries:
        return base
    tag = f"[附图摘要: {'；'.join(summaries[:2])}]"
    return f"{base}\n{tag}" if base else tag


def _row_to_dict(row: ChatTurn) -> dict[str, Any]:
    card = _as_dict(row.card)
    raw_text = row.text or ""
    if row.role == "user":
        raw_text = _user_text_with_vision_summary(raw_text, getattr(row, "attachments_json", None))
    return {
        "id": row.id,
        "conversation_id": row.conversation_id or "",
        "role": row.role,
        "text": raw_text,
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


_REQUEST_CONVERSATION_ID: ContextVar[str | None] = ContextVar(
    "request_conversation_id", default=None
)


def bind_request_conversation(conversation_id: str | None) -> Token:
    """本轮聊天绑定到指定会话。未绑定时读写都落在日常 coach 主会话。"""
    return _REQUEST_CONVERSATION_ID.set((conversation_id or "").strip() or None)


def reset_request_conversation(token: Token) -> None:
    _REQUEST_CONVERSATION_ID.reset(token)


def _list_active_chats(session: Session) -> list[ActiveChat]:
    return list(session.exec(_active_chat_q().order_by(ActiveChat.id)).all())


def _is_coach_row(row: ActiveChat | None) -> bool:
    if row is None:
        return False
    return (getattr(row, "mode", None) or "coach") != "review_session"


def _coach_row(session: Session) -> ActiveChat | None:
    for row in _list_active_chats(session):
        if _is_coach_row(row):
            return row
    return None


def _review_row(session: Session, session_id: int) -> ActiveChat | None:
    for row in _list_active_chats(session):
        if getattr(row, "mode", None) == "review_session" and row.context_session_id == session_id:
            return row
    return None


def _row_by_conversation_id(session: Session, conversation_id: str) -> ActiveChat | None:
    cid = (conversation_id or "").strip()
    if not cid:
        return None
    for row in _list_active_chats(session):
        if row.conversation_id == cid:
            return row
    return None


def get_or_create_active_conversation_id(session: Session) -> str:
    """日常教练主会话。没有则新建；绝不改写已存在的深聊行。"""
    uid = current_user_id()
    active = _coach_row(session)
    if active and active.conversation_id:
        return active.conversation_id

    today = today_cn()
    orphan_today = [
        row
        for row in load_turns(session)
        if row.session_day == today and not (row.conversation_id or "").strip()
    ]
    cid = str(uuid4())
    for row in orphan_today:
        row.conversation_id = cid
        session.add(row)
    session.add(
        ActiveChat(
            user_id=uid,
            conversation_id=cid,
            mode="coach",
            context_session_id=None,
            updated_at=utcnow(),
        )
    )
    session.commit()
    return cid


def get_or_create_review_conversation(session: Session, context_session_id: int) -> str:
    """按 (user, 场次) 复用深聊会话；没有才新建。不碰日常主会话。"""
    uid = current_user_id()
    existing = _review_row(session, context_session_id)
    if existing and existing.conversation_id:
        existing.updated_at = utcnow()
        session.add(existing)
        session.commit()
        return existing.conversation_id
    cid = str(uuid4())
    session.add(
        ActiveChat(
            user_id=uid,
            conversation_id=cid,
            mode="review_session",
            context_session_id=context_session_id,
            updated_at=utcnow(),
        )
    )
    session.commit()
    return cid


def get_active_chat_meta(session: Session, conversation_id: str | None = None) -> dict[str, Any]:
    """默认只返回日常 coach。传入 conversation_id 时返回那一条，不改指针。"""
    if conversation_id:
        row = _row_by_conversation_id(session, conversation_id)
        if row is not None:
            return {
                "conversation_id": row.conversation_id,
                "mode": (row.mode or "coach"),
                "context_session_id": row.context_session_id if row.mode == "review_session" else None,
            }
    cid = get_or_create_active_conversation_id(session)
    active = _coach_row(session)
    return {
        "conversation_id": cid,
        "mode": "coach",
        "context_session_id": None if active is None else None,
    }


def start_new_conversation(
    session: Session,
    *,
    mode: str = "coach",
    context_session_id: int | None = None,
) -> str:
    """coach：只轮换日常主会话。review_session：查找或复用该场深聊，不覆盖日常主会话。"""
    clean_mode = mode if mode in ("coach", "review_session") else "coach"
    if clean_mode == "review_session":
        if context_session_id is None:
            raise ValueError("review_session 需要 context_session_id")
        return get_or_create_review_conversation(session, context_session_id)

    uid = current_user_id()
    cid = str(uuid4())
    active = _coach_row(session)
    old_cid = (active.conversation_id or "") if active else ""
    now = utcnow()
    if active:
        active.conversation_id = cid
        active.mode = "coach"
        active.context_session_id = None
        active.updated_at = now
        session.add(active)
    else:
        session.add(
            ActiveChat(
                user_id=uid,
                conversation_id=cid,
                mode="coach",
                context_session_id=None,
                updated_at=now,
            )
        )
    session.commit()
    clear_split_turns_request_cache()
    try:
        from app.brain.memory_compaction import invalidate_summary_cache

        if old_cid:
            invalidate_summary_cache(uid, old_cid)
        invalidate_summary_cache(uid, cid)
    except Exception:  # noqa: BLE001
        pass
    return cid


def _conversation_id_for_request(session: Session) -> str:
    bound = _REQUEST_CONVERSATION_ID.get()
    if bound:
        return bound
    return get_or_create_active_conversation_id(session)


def load_conversation_messages(
    session: Session,
    conversation_id: str | None = None,
    *,
    session_id: int | None = None,
) -> dict[str, Any]:
    """日常教练只读今天的 coach 气泡。深聊按场次复用，并带上该会话已有气泡。"""
    if session_id is not None and not conversation_id:
        conversation_id = get_or_create_review_conversation(session, session_id)
    meta = get_active_chat_meta(session, conversation_id=conversation_id)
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

    today = today_cn()
    rows = [
        row
        for row in load_turns(session)
        if row.conversation_id == cid and (mode == "review_session" or row.session_day == today)
    ]
    if mode == "review_session" and len(rows) > 40:
        rows = rows[-40:]
    messages: list[dict[str, Any]] = []
    for row in rows:
        created = utc_iso(row.created_at)
        if row.role == "user":
            atts = [
                {"url": str(a.get("url") or ""), "category": a.get("category")}
                for a in _as_list(getattr(row, "attachments_json", None))
                if isinstance(a, dict) and str(a.get("url") or "").strip()
            ]
            msg_u: dict[str, Any] = {
                "id": f"db-u-{row.id}",
                "role": "user",
                "text": row.text or "",
                "created_at": created,
            }
            if atts:
                msg_u["attachments"] = atts
            messages.append(msg_u)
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
    last_meal_draft_msg_idx: int | None = None
    for idx, msg in enumerate(messages):
        c = msg.get("card")
        if isinstance(c, dict):
            ct = c.get("card_type")
            if ct == "training_draft":
                last_draft_msg_idx = idx
            elif ct == "meal_draft":
                last_meal_draft_msg_idx = idx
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
    if last_meal_draft_msg_idx is not None:
        for idx in range(last_meal_draft_msg_idx):
            c = messages[idx].get("card")
            if isinstance(c, dict) and c.get("card_type") == "meal_draft" and c.get("status") not in ("confirmed", "expired"):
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


def clear_split_turns_request_cache() -> None:
    """清掉本请求内 split_turns 轻缓存。请求结束由调用方再清一次。"""
    _SPLIT_TURNS_REQ.set(None)


def _split_turns_request_cache() -> dict[tuple[Any, ...], tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
    cache = _SPLIT_TURNS_REQ.get()
    if cache is None:
        cache = {}
        _SPLIT_TURNS_REQ.set(cache)
    return cache


def _history_fallback_turns(history: list[Any] | None) -> list[dict[str, Any]]:
    today_turns: list[dict[str, Any]] = []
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
    return today_turns


def split_turns(
    session: Session,
    user_text: str,
    history: list[Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """短期记忆 = 今天 + 当前 conversation_id。
    库里没有本段记录时，才回落请求带来的 history（评测用）。
    用户指向「昨天/刚才」时，再带更早会话。
    """
    today = today_cn()
    cid = _conversation_id_for_request(session)
    uid = current_user_id()
    past_needed = refers_to_earlier_chat(user_text)
    cache_key = (uid, cid, today.isoformat(), past_needed)
    req_cache = _split_turns_request_cache()
    cached_pair = req_cache.get(cache_key)
    if cached_pair is not None:
        today_cached, past_cached = cached_pair
        return list(today_cached), list(past_cached)

    stored = load_turns(session)
    today_rows = [
        row
        for row in stored
        if row.session_day == today and (row.conversation_id or "") == cid
    ]
    if today_rows:
        today_turns = [_row_to_dict(row) for row in today_rows]
    else:
        today_turns = _history_fallback_turns(history)

    past: list[dict[str, Any]] = []
    if past_needed:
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
    req_cache[cache_key] = (list(today_turns), list(past))
    return today_turns, past


_BIG_MUSCLES = frozenset({"胸", "背", "肩", "臀", "腿"})
_RECOVERY_MODALITIES = frozenset({"灵活性"})
_NON_RESISTANCE = frozenset({"灵活性", "有氧", "HIIT"})


def _exercise_struct(session: Session, name: str, exercise_id: int | None) -> tuple[str, list[str], str]:
    """只读库字段：modality / slot_roles / muscle。"""
    from app.models import Exercise

    ex = session.get(Exercise, exercise_id) if exercise_id else None
    if ex is None and name:
        ex = session.exec(select(Exercise).where(Exercise.name_zh == name)).first()
    modality = str(getattr(ex, "modality", "") or "")
    roles = [str(r) for r in (getattr(ex, "slot_roles", None) or []) if r]
    muscle = str(getattr(ex, "muscle", "") or "")
    return modality, roles, muscle


def build_today_done_snapshot(session: Session) -> dict[str, Any]:
    """当日已完成场次的客观摘要。0 场返回空行，不占 token。"""
    empty = {
        "count": 0,
        "sessions": [],
        "resistance_sets": 0,
        "total_sets": 0,
        "all_recovery": True,
        "big_muscles": {},
        "line": "",
    }
    if session is None or not hasattr(session, "exec"):
        return empty
    uid = current_user_id()
    today = today_cn()
    stmt = (
        select(TrainingSession)
        .where(TrainingSession.status == "done")
        .where(TrainingSession.source != "rest")
        .where(TrainingSession.session_date == today)
        .order_by(TrainingSession.id)
    )
    if uid is not None:
        stmt = stmt.where(TrainingSession.user_id == uid)
    else:
        stmt = stmt.where(TrainingSession.user_id == None)  # noqa: E711
    rows = list(session.exec(stmt).all())
    if not rows:
        return empty

    sessions_out: list[dict[str, Any]] = []
    big: dict[str, int] = {}
    resistance_total = 0
    set_total = 0
    all_recovery = True
    for sess in rows:
        sets = list(
            session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all()
        )
        working = [s for s in sets if s.completed and not s.is_warmup]
        resist = 0
        recovery_sets = 0
        muscle_counts: dict[str, int] = {}
        for s in working:
            modality, roles, muscle = _exercise_struct(session, s.exercise_name or "", s.exercise_id)
            logged_muscle = (s.muscle or muscle or "").strip()
            is_recovery = modality in _RECOVERY_MODALITIES or ("warmup" in roles and modality not in ("抗阻",))
            is_resist = modality == "抗阻" or (
                modality not in _NON_RESISTANCE and not is_recovery and bool(logged_muscle)
            )
            if is_resist:
                resist += 1
                if logged_muscle in _BIG_MUSCLES:
                    big[logged_muscle] = big.get(logged_muscle, 0) + 1
            elif is_recovery or modality in _NON_RESISTANCE:
                recovery_sets += 1
            if logged_muscle and logged_muscle != "全身":
                muscle_counts[logged_muscle] = muscle_counts.get(logged_muscle, 0) + 1
        recovery_only = len(working) > 0 and resist == 0 and recovery_sets == len(working)
        if not recovery_only:
            all_recovery = False
        label = (sess.split_label or "").strip()
        if not label and muscle_counts:
            label = max(muscle_counts.items(), key=lambda kv: kv[1])[0]
        label = label or "训练"
        minutes = int(sess.duration_minutes or 0)
        set_n = len(working)
        set_total += set_n
        resistance_total += resist
        sessions_out.append(
            {
                "id": sess.id,
                "label": label,
                "sets": set_n,
                "minutes": minutes,
                "resistance_sets": resist,
                "recovery_only": recovery_only,
                "primary_muscle": label if label in _BIG_MUSCLES or label in muscle_counts else None,
            }
        )
    parts = []
    for item in sessions_out:
        if item["minutes"] >= 1:
            parts.append(f"{item['label']}（{item['sets']}组，约{item['minutes']}分钟）")
        else:
            parts.append(f"{item['label']}（{item['sets']}组）")
    line = f"【今日已练】{len(sessions_out)}场：" + "、".join(parts) + f"，累计{set_total}组"
    return {
        "count": len(sessions_out),
        "sessions": sessions_out,
        "resistance_sets": resistance_total,
        "total_sets": set_total,
        "all_recovery": all_recovery and len(sessions_out) > 0,
        "big_muscles": big,
        "line": line,
    }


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
    today_line = str(build_today_done_snapshot(session).get("line") or "")
    if today_line:
        parts.append(today_line)
    past_block = format_past(past)
    if past_block:
        parts.append(past_block)
    summary = None
    try:
        from app.brain.memory_compaction import get_conversation_summary

        summary = get_conversation_summary(
            session,
            _conversation_id_for_request(session),
            today_cn(),
        )
    except Exception:  # noqa: BLE001
        summary = None
    parts.append(
        format_short_term(
            today_turns,
            draft_title=draft_title,
            draft_items=draft_items,
            summary=summary,
        )
    )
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
    *,
    profile_goal: str | None = None,
) -> str:
    today_turns, past = split_turns(session, user_text, history)
    parts = [long_term_block.strip()]
    from app.brain.memory_write import format_pending_profile_facts

    pending_facts = format_pending_profile_facts(session)
    if pending_facts:
        parts.append(pending_facts)
    goal = profile_goal
    if goal is None:
        from app.tenancy import get_current_profile

        profile = get_current_profile(session)
        if profile is not None and getattr(profile, "goal", None) is not None:
            raw = profile.goal
            goal = str(getattr(raw, "value", raw) or "") or None
    constraints_block = format_session_constraints(
        extract_session_constraints(
            today_turns,
            user_text,
            profile_goal=goal,
            include_current=False,
        )
    )
    if constraints_block:
        parts.append(constraints_block)
    today_line = str(build_today_done_snapshot(session).get("line") or "")
    if today_line:
        parts.append(today_line)
    past_block = format_past(past)
    if past_block:
        parts.append(past_block)
    summary = None
    try:
        from app.brain.memory_compaction import get_conversation_summary

        summary = get_conversation_summary(
            session,
            _conversation_id_for_request(session),
            today_cn(),
        )
    except Exception:  # noqa: BLE001
        summary = None
    parts.append(
        format_short_term(
            today_turns,
            draft_title=draft_title,
            draft_items=draft_items,
            summary=summary,
        )
    )
    parts.append(format_current(user_text, intent_line))
    return "\n\n".join(parts) + "\n"


def _expire_prior_drafts(
    session: Session,
    *,
    uid: int | None,
    cid: str,
    before_turn_id: int | None = None,
    reason: str = "superseded",
    card_type: str = "training_draft",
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
        if card.get("card_type") != card_type:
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
    attachments: list[dict[str, Any]] | None = None,
) -> int | None:
    """一轮来回追加入当前 conversation，不覆盖旧记录。"""
    today = today_cn()
    cid = _conversation_id_for_request(session)
    uid = current_user_id()
    session.add(
        ChatTurn(
            user_id=uid,
            conversation_id=cid,
            session_day=today,
            role="user",
            text=user_text,
            attachments_json=list(attachments) if attachments else None,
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
    if isinstance(card_payload, dict) and card_payload.get("card_type") in ("training_draft", "meal_draft"):
        _expire_prior_drafts(
            session,
            uid=uid,
            cid=cid,
            reason="superseded",
            card_type=str(card_payload.get("card_type")),
        )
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
    active = _row_by_conversation_id(session, cid) or _coach_row(session)
    if active:
        active.updated_at = utcnow()
        session.add(active)
    session.commit()
    session.refresh(assistant)
    clear_split_turns_request_cache()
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
    clear_split_turns_request_cache()
    return True


def mark_meal_card_confirmed(
    session: Session,
    turn_id: int,
    *,
    action: str = "logged",
    batch_id: str | None = None,
    log_date: str | None = None,
    entry_count: int | None = None,
    preset_id: int | None = None,
    meal_type: str | None = None,
    total_kcal: float | None = None,
    total_protein_g: float | None = None,
) -> bool:
    """饮食确认卡 / 搭配卡入账或存食谱后幂等回写 ChatTurn 卡状态，防止刷新双记。"""
    turn = session.get(ChatTurn, turn_id)
    parsed_card = _as_dict(turn.card) if turn is not None else None
    if turn is None or turn.role != "assistant" or not isinstance(parsed_card, dict):
        return False
    ctype = str(parsed_card.get("card_type") or "")
    if ctype not in ("meal_draft", "meal_plan"):
        return False
    uid = current_user_id()
    if uid is not None and turn.user_id != uid:
        return False
    card = dict(parsed_card)
    meta = dict(card.get("meta") or {})
    if action == "saved_preset":
        if preset_id is not None:
            meta["saved_preset_id"] = int(preset_id)
        meta["saved_preset"] = True
        card["meta"] = meta
    else:
        if batch_id:
            meta["logged_batch_id"] = str(batch_id)[:64]
        if log_date:
            meta["logged_date"] = str(log_date)[:16]
        if entry_count is not None:
            meta["logged_count"] = int(entry_count)
        if meal_type in ("breakfast", "lunch", "dinner", "snack"):
            meta["meal_type"] = meal_type
        if total_kcal is not None:
            meta["total_kcal"] = round(float(total_kcal), 1)
        if total_protein_g is not None:
            meta["total_protein_g"] = round(float(total_protein_g), 1)
        meta["logged"] = True
        card["status"] = "confirmed"
        card["actions"] = []
        card["meta"] = meta
    turn.card = card
    flag_modified(turn, "card")
    session.add(turn)
    if action == "logged" and ctype == "meal_draft":
        _expire_prior_drafts(
            session,
            uid=turn.user_id,
            cid=turn.conversation_id or "",
            before_turn_id=turn.id,
            reason="superseded",
            card_type="meal_draft",
        )
    session.commit()
    clear_split_turns_request_cache()
    return True


def _patch_profile_confirm_in_card(card: dict[str, Any], status: str, pending_ids: set[int] | None) -> bool:
    """若 card 或其 companion_cards 含匹配的 profile_confirm，回写 status。返回是否改过。"""
    changed = False

    def _match(payload: dict[str, Any]) -> bool:
        if str(payload.get("card_type") or "") != "profile_confirm":
            return False
        if pending_ids is None:
            return True
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        ids = {int(x) for x in (meta.get("pending_ids") or []) if str(x).isdigit() or isinstance(x, int)}
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            im = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            pid = im.get("pending_id")
            if pid is not None:
                try:
                    ids.add(int(pid))
                except (TypeError, ValueError):
                    pass
        return bool(ids & pending_ids)

    if _match(card):
        card["status"] = status
        changed = True
    meta = dict(card.get("meta") or {})
    companions = list(meta.get("companion_cards") or [])
    new_companions: list[Any] = []
    for raw in companions:
        if isinstance(raw, dict) and _match(raw):
            patched = dict(raw)
            patched["status"] = status
            new_companions.append(patched)
            changed = True
        else:
            new_companions.append(raw)
    if changed:
        meta["companion_cards"] = new_companions
        card["meta"] = meta
    return changed


def update_profile_confirm_status(
    session: Session,
    *,
    status: str,
    pending_ids: list[int] | None = None,
    turn_id: int | None = None,
    conversation_id: str | None = None,
) -> int:
    """将 ChatTurn 里的 profile_confirm 卡状态回写为 confirmed/dismissed（文本兜底与按钮共用）。"""
    uid = current_user_id()
    id_set = {int(x) for x in (pending_ids or []) if x is not None}
    updated = 0
    rows: list[ChatTurn] = []
    if turn_id is not None:
        row = session.get(ChatTurn, turn_id)
        if row is not None:
            rows = [row]
    else:
        stmt = select(ChatTurn).where(ChatTurn.role == "assistant")
        if uid is not None:
            stmt = stmt.where(ChatTurn.user_id == uid)
        if conversation_id:
            stmt = stmt.where(ChatTurn.conversation_id == conversation_id)
        rows = list(session.exec(stmt.order_by(ChatTurn.id.desc()).limit(30)).all())

    for turn in rows:
        if uid is not None and turn.user_id != uid:
            continue
        parsed = _as_dict(turn.card)
        if not isinstance(parsed, dict):
            continue
        card = dict(parsed)
        if _patch_profile_confirm_in_card(card, status, id_set or None):
            turn.card = card
            flag_modified(turn, "card")
            session.add(turn)
            updated += 1
            if turn_id is not None:
                break
    if updated:
        session.commit()
        clear_split_turns_request_cache()
    return updated

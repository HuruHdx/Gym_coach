"""对话里出现的事实：列表合并；单值先问再覆盖；只对今天有效的不进档案。

强状态由前端确认卡 / 文本「好/改吧」消费 PendingMemory 后落库；模型绝不直接改库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from app.exercises_catalog import find_catalog_mentions_in_text

from app.models import Experience, Goal, PendingMemory, Profile, ProfileHistory, utcnow
from app.tenancy import current_user_id, get_current_profile

_INJURIES = ("膝盖", "腰", "肩", "手腕", "肘", "踝")
_STANDING_AVOID = (
    "以后都",
    "以后别",
    "以后不",
    "以后不要",
    "一直别",
    "再也不",
    "我们健身房没有",
    "我家健身房没有",
    "这家健身房没有",
    "店里没有",
)
_GOAL_BY_WORD = {"增肌": Goal.BULK, "减脂": Goal.CUT, "减肥": Goal.CUT, "力量": Goal.STRENGTH, "塑形": Goal.SHAPE}
_LEVEL_BY_WORD = {
    "新手": Experience.NOVICE,
    "入门": Experience.NOVICE,
    "进阶": Experience.INTERMEDIATE,
    "老炮": Experience.ADVANCED,
    "多年训练": Experience.ADVANCED,
}
_CONFIRM = {"要", "好", "好的", "改吧", "确认", "对", "是", "是的", "嗯", "行", "可以", "改"}
_REJECT = ("不用", "算了", "别改", "不要改", "先不改", "取消", "暂不")

_FIELD_LABELS = {
    "weight_kg": "体重",
    "goal": "长期目标",
    "experience": "训练经验",
    "days_per_week": "每周天数",
    "session_minutes": "单次时长",
}

# 知识/泛问：不触发长期画像变更
_GOAL_KNOWLEDGE_RE = re.compile(r"(怎么|如何|为什么|为啥|啥叫|是什么|怎样).{0,12}(增肌|减脂|减肥|力量|塑形|瘦)")
# 本场排课/模态诉求：目标词当课型，不改长期档案
_GOAL_SESSION_PLAN_RE = re.compile(
    r"(今天|今晚|现在就|帮我|给我|排|安排|做一套|练一套).{0,16}(增肌|减脂|减肥|力量|塑形|有氧|HIIT|燃脂)"
    r"|(增肌|减脂|减肥|力量|塑形).{0,8}(有氧|HIIT|课|计划|训练|动作)"
)
# 疑问 / 比较 / 咨询：整句不是在确立长期目标
_GOAL_CONSULT_RE = re.compile(r"想问|问一下|了解|咨询|区别|先做哪个|哪个好|还是.+好")
# 「减脂期」是阶段状态，不是改目标
_GOAL_PHASE_RE = re.compile(r"(?:减脂|增肌|减肥|塑形|力量)期")
# 部位或能力描述里的「力量」，不是长期目标
_GOAL_STRENGTH_ABILITY_RE = re.compile(
    r"(?:腿部|核心|上肢|下肢|背部)力量|力量(?:不够|不足|太弱|太小|跟不上|弱|差)"
)
# 个人长期/阶段新状态：意向词必须紧邻目标词，禁止裸目标词命中
_GOAL_PERSONAL_RE = re.compile(
    r"(?:可?我|我现在|我以后|以后我)?"
    r"(?:现在|以后|最近)?"
    r"(?<![不没别无需主必])"
    r"(?:想|要|打算|准备|改成|改为|换成|变成)"
    r"\s*"
    r"(增肌|减脂|减肥|力量|塑形)"
    r"(?!期)"
    r"(?:啊|呀|呢|吧|目标)?"
)
_GOAL_EXPLICIT_RE = re.compile(
    r"(?:长期)?目标(?:改成|改为|换成|是|变成)\s*(增肌|减脂|减肥|力量|塑形)"
    r"|(?:改成|改为|换成)\s*(增肌|减脂|减肥|力量|塑形)(?:目标)?"
)

@dataclass
class PendingProposal:
    pending_id: int
    field: str
    old_value: str
    new_value: str
    old_display: str
    new_display: str


@dataclass
class MemoryEffect:
    note: str = ""
    applied: list[str] = field(default_factory=list)
    proposals: list[PendingProposal] = field(default_factory=list)
    confirmed_pending_ids: list[int] = field(default_factory=list)
    dismissed_pending_ids: list[int] = field(default_factory=list)


def _clean(text: str) -> str:
    return text.strip().strip("。！!？?，, ")


def _is_confirm(text: str) -> bool:
    head = _clean(text)
    if any(mark in head for mark in _REJECT):
        return False
    if head in _CONFIRM:
        return True
    return head.startswith(("要，", "要,", "好的，", "确认，", "改吧"))


def _is_reject(text: str) -> bool:
    return any(mark in text for mark in _REJECT)


def _uid_filter(stmt):  # type: ignore[no-untyped-def]
    uid = current_user_id()
    if uid is not None:
        return stmt.where(PendingMemory.user_id == uid)
    return stmt.where(col(PendingMemory.user_id).is_(None))


def _active_conversation_id(session: Session) -> str:
    try:
        from app.brain.memory_context import get_or_create_active_conversation_id

        return get_or_create_active_conversation_id(session) or ""
    except Exception:  # noqa: BLE001
        return ""


def _list_pending(
    session: Session,
    *,
    conversation_id: str | None = None,
) -> list[PendingMemory]:
    stmt = _uid_filter(select(PendingMemory).where(PendingMemory.status == "pending"))
    if conversation_id is not None:
        from sqlalchemy import or_

        stmt = stmt.where(
            or_(
                PendingMemory.conversation_id == conversation_id,
                PendingMemory.conversation_id == None,  # noqa: E711
                PendingMemory.conversation_id == "",
            )
        )
    return list(session.exec(stmt.order_by(PendingMemory.id.asc())).all())


def _blocked_fields(session: Session, conversation_id: str) -> set[str]:
    """同场已有 pending 或已 dismissed 的字段，本场不再重复弹。"""
    if not conversation_id:
        return set()
    stmt = _uid_filter(
        select(PendingMemory).where(
            PendingMemory.conversation_id == conversation_id,
            col(PendingMemory.status).in_(("pending", "dismissed")),
        )
    )
    return {row.field for row in session.exec(stmt).all()}


def _display_value(field_name: str, raw: str) -> str:
    if not raw:
        return ""
    if field_name == "weight_kg":
        return f"{raw}kg"
    if field_name == "days_per_week":
        return f"每周 {raw} 天"
    if field_name == "session_minutes":
        return f"{raw} 分钟"
    return raw


def format_pending_profile_facts(session: Session) -> str:
    """待确认档案变更的客观事实。不含行为指令。"""
    bits: list[str] = []
    for row in _list_pending(session):
        if row.status != "pending":
            continue
        label = _FIELD_LABELS.get(row.field, row.field)
        old = _display_value(row.field, row.old_value or "")
        new = _display_value(row.field, row.new_value or "")
        if not new:
            continue
        if old:
            bits.append(f"{label}：{old} → {new}（未落库）")
        else:
            bits.append(f"{label}：设为 {new}（未落库）")
    if not bits:
        return ""
    return "【待确认档案变更】" + "；".join(bits)


def _proposal_from_row(row: PendingMemory) -> PendingProposal:
    return PendingProposal(
        pending_id=int(row.id or 0),
        field=row.field,
        old_value=row.old_value or "",
        new_value=row.new_value or "",
        old_display=_display_value(row.field, row.old_value or ""),
        new_display=_display_value(row.field, row.new_value or ""),
    )


def proposal_to_dict(proposal: PendingProposal) -> dict[str, Any]:
    return {
        "pending_id": proposal.pending_id,
        "field": proposal.field,
        "old_value": proposal.old_value,
        "new_value": proposal.new_value,
        "old_display": proposal.old_display,
        "new_display": proposal.new_display,
    }


def proposal_from_dict(raw: dict[str, Any]) -> PendingProposal | None:
    if not isinstance(raw, dict):
        return None
    field_name = str(raw.get("field") or "").strip()
    if not field_name:
        return None
    try:
        pending_id = int(raw.get("pending_id") or 0)
    except (TypeError, ValueError):
        pending_id = 0
    return PendingProposal(
        pending_id=pending_id,
        field=field_name,
        old_value=str(raw.get("old_value") or ""),
        new_value=str(raw.get("new_value") or ""),
        old_display=str(raw.get("old_display") or ""),
        new_display=str(raw.get("new_display") or ""),
    )


def _profile_field_raw(profile: Profile, field_name: str) -> str:
    if field_name == "weight_kg":
        old = profile.weight_kg
        return f"{old:g}" if old is not None else ""
    if field_name == "goal":
        return profile.goal.value if hasattr(profile.goal, "value") else str(profile.goal or "")
    if field_name == "experience":
        return (
            profile.experience.value
            if hasattr(profile.experience, "value")
            else str(profile.experience or "")
        )
    if field_name == "days_per_week":
        return str(profile.days_per_week)
    return ""


def _normalize_profile_update_value(field_name: str, raw: Any) -> str | None:
    """把意图槽位值规范成 PendingMemory 可落库、确认后可写回 Profile 的字符串。"""
    if field_name == "goal":
        word = str(raw or "").strip()
        try:
            return Goal(word).value
        except ValueError:
            return None
    if field_name == "experience":
        word = str(raw or "").strip()
        try:
            return Experience(word).value
        except ValueError:
            return None
    if field_name == "weight_kg":
        try:
            w = float(raw)
        except (TypeError, ValueError):
            return None
        if not (30.0 <= w <= 300.0):
            return None
        return f"{w:g}"
    if field_name == "days_per_week":
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return None
        if not (1 <= n <= 7):
            return None
        return str(n)
    return None


def _values_differ(field_name: str, old: str, new: str) -> bool:
    if field_name == "weight_kg":
        if not old:
            return True
        try:
            return abs(float(new) - float(old)) > 0.05
        except (TypeError, ValueError):
            return old != new
    return (old or "") != (new or "")


def propose_profile_updates(
    session: Session,
    updates: dict[str, Any],
    *,
    conversation_id: str | None = None,
) -> list[PendingProposal]:
    """意图模型识别到的长期档案变更：只写 PendingMemory，绝不直接改 Profile。"""
    if not isinstance(updates, dict) or not updates:
        return []
    profile = get_current_profile(session)
    if profile is None:
        return []
    cid = conversation_id if conversation_id is not None else _active_conversation_id(session)
    blocked = _blocked_fields(session, cid)
    proposals: list[PendingProposal] = []
    seen: set[str] = set()
    for field_name in ("goal", "experience", "weight_kg", "days_per_week"):
        if field_name not in updates or field_name in seen:
            continue
        seen.add(field_name)
        if field_name in blocked:
            continue
        new = _normalize_profile_update_value(field_name, updates.get(field_name))
        if not new:
            continue
        old = _profile_field_raw(profile, field_name)
        if not _values_differ(field_name, old, new):
            continue
        row = _upsert_pending(
            session,
            field_name=field_name,
            old=old,
            new=new,
            conversation_id=cid,
        )
        proposals.append(_proposal_from_row(row))
    return proposals


def _upsert_pending(
    session: Session,
    *,
    field_name: str,
    old: str,
    new: str,
    conversation_id: str,
) -> PendingMemory:
    uid = current_user_id()
    existing = session.exec(
        _uid_filter(
            select(PendingMemory).where(
                PendingMemory.field == field_name,
                PendingMemory.status == "pending",
            )
        )
    ).first()
    if existing is not None:
        existing.old_value = old
        existing.new_value = new
        existing.conversation_id = conversation_id
        existing.user_id = uid
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing
    row = PendingMemory(
        user_id=uid,
        conversation_id=conversation_id,
        field=field_name,
        old_value=old,
        new_value=new,
        status="pending",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _apply_one_pending(session: Session, profile: Profile, row: PendingMemory) -> str | None:
    field_name = row.field
    new_raw = row.new_value
    old_raw = row.old_value
    if field_name == "weight_kg":
        profile.weight_kg = float(new_raw)
    elif field_name == "goal":
        profile.goal = Goal(new_raw)
    elif field_name == "experience":
        profile.experience = Experience(new_raw)
    elif field_name == "days_per_week":
        profile.days_per_week = int(new_raw)
    elif field_name == "session_minutes":
        profile.session_minutes = int(new_raw)
    else:
        row.status = "expired"
        session.add(row)
        return None
    session.add(
        ProfileHistory(
            user_id=current_user_id(),
            field=field_name,
            old_value=old_raw,
            new_value=new_raw,
        )
    )
    row.status = "confirmed"
    session.add(row)
    return field_name


def _sync_nutrition_if_needed(profile: Profile, fields: list[str]) -> None:
    if not any(f in fields for f in ("goal", "weight_kg", "days_per_week", "height_cm")):
        return
    try:
        from app.services.nutrition_calc import sync_profile_nutrition_targets

        sync_profile_nutrition_targets(profile)
    except Exception:  # noqa: BLE001
        pass


def _apply_pending_rows(
    session: Session,
    profile: Profile,
    rows: list[PendingMemory],
) -> MemoryEffect:
    applied: list[str] = []
    confirmed_ids: list[int] = []
    notes: list[str] = []
    for row in rows:
        field_name = _apply_one_pending(session, profile, row)
        if field_name:
            applied.append(field_name)
            if row.id is not None:
                confirmed_ids.append(int(row.id))
            label = _FIELD_LABELS.get(field_name, field_name)
            notes.append(f"已把{label}更新为 {_display_value(field_name, row.new_value) or row.new_value}。")
    if applied:
        _sync_nutrition_if_needed(profile, applied)
        profile.updated_at = utcnow()
        session.add(profile)
    session.commit()
    if applied:
        try:
            from app.cache_keys import invalidate_nutrition_day_cache

            invalidate_nutrition_day_cache(current_user_id())
        except Exception:  # noqa: BLE001
            pass
    return MemoryEffect(
        note="".join(notes),
        applied=applied,
        confirmed_pending_ids=confirmed_ids,
    )


def _dismiss_pending_rows(session: Session, rows: list[PendingMemory]) -> MemoryEffect:
    ids: list[int] = []
    for row in rows:
        row.status = "dismissed"
        session.add(row)
        if row.id is not None:
            ids.append(int(row.id))
    session.commit()
    return MemoryEffect(note="那先不改档案。", dismissed_pending_ids=ids)


_CHRONIC_INJURY_CUES = (
    "旧伤",
    "老毛病",
    "有伤",
    "受伤",
    "拉伤",
    "扭伤",
    "扭到",
    "肌腱炎",
    "筋膜炎",
    "滑膜炎",
    "半月板",
    "韧带",
    "突出",
    "膨出",
    "积液",
    "长期",
    "一直",
    "慢性",
    "确诊",
)
_TRANSIENT_FEELING_CUES = ("有点紧", "紧绷", "发紧", "发酸", "酸痛", "酸胀", "练完", "昨天练", "今天有点")


def _injuries(text: str) -> tuple[list[str], list[str]]:
    """区分长期/确诊伤病与单次肌肉紧酸：单次紧酸不静默污染长期画像。"""
    add: list[str] = []
    remove: list[str] = []
    is_chronic = any(cue in text for cue in _CHRONIC_INJURY_CUES)
    is_transient = any(cue in text for cue in _TRANSIENT_FEELING_CUES) and not is_chronic
    for name in _INJURIES:
        if re.search(rf"{name}.{{0,8}}(彻底好了|完全好了|完全不疼|完全不痛|痊愈|好了|不疼了|不痛了|没事了)", text):
            remove.append(name)
            continue
        if is_transient:
            continue
        if is_chronic and (
            name in text
            or (name == "膝盖" and "膝" in text)
            or (name == "手腕" and "腕" in text)
        ):
            add.append(name)
            continue
        if re.search(rf"(旧伤|有伤|受伤|拉伤|扭了|伤到|伤了).{{0,6}}{name}", text):
            add.append(name)
    return add, remove


def _standing_avoid(text: str) -> list[str]:
    if not any(cue in text for cue in _STANDING_AVOID):
        return []
    return find_catalog_mentions_in_text(text)


_TEMP_FOOD_DISLIKE_CUES = (
    "今天",
    "今晚",
    "今早",
    "中午",
    "晚上",
    "早饭",
    "午饭",
    "晚饭",
    "早餐",
    "午餐",
    "晚餐",
    "这顿",
    "这一顿",
    "刚才",
    "刚刚",
    "暂时",
    "先不",
    "明天",
    "昨晚",
    "吃腻",
    "不想吃",
    "不想喝",
    "不太想吃",
    "有点腻",
)
_STRONG_CHRONIC_AVOID_FOOD_CUES = (
    "过敏",
    "不耐受",
    "忌口",
    "从来不",
    "从不",
    "一直不",
    "以后都不",
    "以后别",
    "长期不",
    "天生不",
    "素食",
    "吃素",
    "清真",
)
_AVOID_FOOD_QUESTION_RE = re.compile(r"[?？]|行吗|可以吗|能吗|好不好|有用吗|吗[？?。！]*$|会掉|会胖|能瘦|怎么")
_AVOID_FOOD_NOISE_WORDS = frozenset(
    {
        "东西",
        "饭",
        "晚饭",
        "早饭",
        "午饭",
        "晚餐",
        "早餐",
        "午餐",
        "正餐",
        "加餐",
        "夜宵",
        "宵夜",
        "主食",
        "碳水",
        "蛋白",
        "蛋白质",
        "脂肪",
        "热量",
        "卡路里",
        "大卡",
        "零食",
        "外卖",
        "太多",
        "太饱",
        "太少",
        "饱",
        "完",
        "亏",
        "药",
        "苦",
        "了",
        "的",
        "这些",
        "那个",
        "这个",
    }
)
_AVOID_FOOD_SPLIT_RE = re.compile(r"[、,，/及和跟还有]+")
_AVOID_FOOD_ALLERGY_RE = re.compile(
    r"(?:我对|对|我)?([\u4e00-\u9fff]{1,10}?)(?:过敏|不耐受)"
)
_AVOID_FOOD_NEG_RE = re.compile(
    r"(?:我|本人)?(?:从来|从|一直|平时|长期|以后都?|天生|绝对)?(?:不吃|不喝|忌口|吃不了|喝不了|受不了|戒了)"
    r"([\u4e00-\u9fff]{1,16})"
)
_AVOID_FOOD_REMOVE_RE = re.compile(
    r"(?:现在|已经)?(?:能吃|可以吃|能喝|可以喝|不再忌口|取消忌口|不怕)([\u4e00-\u9fff]{1,12})"
)


def _clean_food_tokens(raw_span: str) -> list[str]:
    span = re.split(r"(?:了|啊|呀|哦|吧|呢|所以|但是|不过|帮我|给我|排|安排|配)", raw_span or "")[0]
    out: list[str] = []
    for part in _AVOID_FOOD_SPLIT_RE.split(span):
        token = part.strip(" 的了啊呀呢哦吧嘛都也对有是会太很最")
        if not token or len(token) < 1 or len(token) > 10:
            continue
        if token in _AVOID_FOOD_NOISE_WORDS:
            continue
        if any(ch.isdigit() for ch in token):
            continue
        if any(bad in token for bad in ("练", "训", "动作", "深蹲", "卧推", "硬拉", "多少", "什么", "怎么", "卡")):
            continue
        if token not in out:
            out.append(token)
    return out[:6]


def _avoid_foods(text: str) -> tuple[list[str], list[str]]:
    """提取明确的长期忌口/过敏（静默记入 profile.avoid_foods），严禁误收「今天不想吃XX」或饮食泛问。"""
    t = (text or "").strip()
    if not t:
        return [], []
    add: list[str] = []
    remove: list[str] = []

    # 按标点拆分子句且保留末尾标点，防止「不吃海鲜能增肌吗？」被吞掉问号
    clauses = [c.strip() for c in re.split(r"(?<=[，,。！？；\n])", t) if c.strip()]
    for clause in clauses:
        for m in _AVOID_FOOD_REMOVE_RE.finditer(clause):
            for tok in _clean_food_tokens(m.group(1)):
                if tok not in remove:
                    remove.append(tok)

        if _AVOID_FOOD_QUESTION_RE.search(clause):
            continue

        # 1) 过敏 / 不耐受（强长期信号，即使同句带「今天」也记入）
        for m in _AVOID_FOOD_ALLERGY_RE.finditer(clause):
            raw_head = m.group(1)
            suffix = "不耐受" if "不耐受" in m.group(0) else ""
            if suffix == "不耐受" and "乳糖" in raw_head:
                if "乳糖不耐受" not in add:
                    add.append("乳糖不耐受")
                continue
            for tok in _clean_food_tokens(raw_head):
                if tok not in add:
                    add.append(tok)

        # 2) 明确素食
        if any(k in clause for k in ("我吃素", "我是素食", "纯素食")):
            if "素食" not in add:
                add.append("素食")

        # 3) 长期不吃/忌口（若出现临时不想吃语境且无强长期信号，则跳过不入长期画像）
        has_strong = any(k in clause for k in _STRONG_CHRONIC_AVOID_FOOD_CUES)
        has_temp = any(k in clause for k in _TEMP_FOOD_DISLIKE_CUES)
        if has_temp and not has_strong:
            continue
        for m in _AVOID_FOOD_NEG_RE.finditer(clause):
            # 裸「不吃/不喝」若紧跟「了/太多/主食/碳水」等非具体忌口，由 _clean_food_tokens 过滤
            for tok in _clean_food_tokens(m.group(1)):
                if tok not in add:
                    add.append(tok)

    add = [x for x in add if x not in remove]
    return add, remove


_CN_DAY_NUM: dict[str, int] = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
}
_WEEK_DONE_STATS_RE = re.compile(
    r"(这周|本周|上周).{0,10}(练了|已经练|练过|完成).{0,6}([1-7一二两三四五六七])\s*(次|天)"
)
_DAYS_PER_WEEK_RES = (
    re.compile(r"(?:我|现在|以后|改成|改为)?\s*(?:一|每)周\s*([1-7一二两三四五六七])\s*练"),
    re.compile(r"(?:我|现在|以后|改成|改为)?\s*(?:一|每)周\s*练\s*([1-7一二两三四五六七])\s*(?:天|次)"),
    re.compile(r"(?:我|现在|以后|改成|改为)?\s*每周(?:练)?\s*([1-7一二两三四五六七])\s*(?:天|次)"),
)


def _cn_or_digit_day(token: str) -> int | None:
    token = (token or "").strip()
    if token.isdigit():
        val = int(token)
        return val if 1 <= val <= 7 else None
    return _CN_DAY_NUM.get(token)


def _parse_stated_days_per_week(text: str) -> int | None:
    """解析长期周练频率；排除「这周练了2次」这类单周统计。"""
    t = text or ""
    if _WEEK_DONE_STATS_RE.search(t):
        return None
    for pat in _DAYS_PER_WEEK_RES:
        m = pat.search(t)
        if not m:
            continue
        days = _cn_or_digit_day(m.group(1))
        if days is not None:
            return days
    return None


def _goal_scan_text(text: str) -> str:
    """去掉阶段词和部位/能力「力量」，避免误当成长期目标。"""
    cleaned = _GOAL_PHASE_RE.sub("", text or "")
    return _GOAL_STRENGTH_ABILITY_RE.sub("", cleaned)


def _parse_stated_goal(text: str) -> Goal | None:
    """个人长期/阶段目标新状态；排除知识泛问、咨询比较、阶段词与本场排课模态。"""
    t = text or ""
    if _GOAL_KNOWLEDGE_RE.search(t):
        return None
    if _GOAL_CONSULT_RE.search(t):
        return None
    if _GOAL_SESSION_PLAN_RE.search(t) and not re.search(r"(想|打算|目标改|改成|改为)", t):
        return None
    scanned = _goal_scan_text(t)
    m = _GOAL_EXPLICIT_RE.search(scanned)
    if m:
        word = next(g for g in m.groups() if g)
        return _GOAL_BY_WORD.get(word)
    # 「可我想减脂啊」「我现在想增肌」等自然口语。
    # 怎么/如何/为什么 + 目标词已由 _GOAL_KNOWLEDGE_RE 拦住，咨询比较由 _GOAL_CONSULT_RE 拦住；
    # 意向词必须紧邻目标词，纯「怎么瘦肚子 / 局部减脂」不会命中。同句后半的「怎么调整」不再整句丢弃。
    m2 = _GOAL_PERSONAL_RE.search(scanned)
    if not m2:
        return None
    return _GOAL_BY_WORD.get(m2.group(1))


_LIFT_WEIGHT_CONTEXT_RE = re.compile(
    r"(?:卧推|深蹲|硬拉|哑铃|杠铃|史密斯|绳索|器械|推举|划船|下拉|弯举|臂屈伸|腿举|腿屈伸|腿弯举|飞鸟|夹胸|侧平举|配重|杠片|片|组|次|热身|极限|1RM)"
)


def _collect_proposals(text: str, profile: Profile) -> list[tuple[str, str, str]]:
    """返回 [(field, old, new), ...]；多字段同轮可合并。"""
    out: list[tuple[str, str, str]] = []

    weight = re.search(r"(?:体重|重了|瘦到|涨到|掉到|现在体重)\s*(?:是|到|为)?\s*(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|千克)?", text, re.I)
    if weight is None and not _LIFT_WEIGHT_CONTEXT_RE.search(text):
        weight = re.search(r"(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|千克)", text, re.I)
    if weight and (any(mark in text for mark in ("体重", "公斤", "千克", "kg", "KG")) or "体重" in weight.group(0)):
        new = float(weight.group(1))
        if 30.0 < new < 300.0:
            old = profile.weight_kg
            if old is None or abs(new - float(old)) > 0.05:
                old_s = f"{old:g}" if old is not None else ""
                out.append(("weight_kg", old_s, f"{new:g}"))

    chosen_goal = _parse_stated_goal(text)
    if chosen_goal is not None and chosen_goal != profile.goal:
        out.append(("goal", profile.goal.value, chosen_goal.value))

    level = re.search(r"经验(?:改成|改为)\s*(新手|入门|进阶|老炮|多年训练)", text)
    if level:
        chosen_level = _LEVEL_BY_WORD[level.group(1)]
        if chosen_level != profile.experience:
            out.append(("experience", profile.experience.value, chosen_level.value))

    new_days = _parse_stated_days_per_week(text)
    if new_days is not None and new_days != profile.days_per_week:
        out.append(("days_per_week", str(profile.days_per_week), str(new_days)))

    # 单次时长（当天上限，或「平时一次练多久」）只进本场便签，不进长期档案确认。

    # 去重：同字段只留一条
    seen: set[str] = set()
    uniq: list[tuple[str, str, str]] = []
    for item in out:
        if item[0] in seen:
            continue
        seen.add(item[0])
        uniq.append(item)
    return uniq


def apply_user_memory(
    session: Session,
    user_text: str,
    *,
    conversation_id: str | None = None,
) -> MemoryEffect:
    profile = get_current_profile(session)
    if profile is None:
        return MemoryEffect()
    text = user_text.strip()
    cid = conversation_id if conversation_id is not None else _active_conversation_id(session)
    pending_rows = _list_pending(session, conversation_id=cid if cid else None)

    if pending_rows and _is_reject(text):
        return _dismiss_pending_rows(session, pending_rows)
    if pending_rows and _is_confirm(text):
        return _apply_pending_rows(session, profile, pending_rows)

    notes: list[str] = []
    applied: list[str] = []

    add_injuries, remove_injuries = _injuries(text)
    injuries = list(profile.injuries or [])
    changed = False
    for name in remove_injuries:
        if name in injuries:
            injuries = [item for item in injuries if item != name]
            changed = True
            notes.append(f"已从伤痛里去掉{name}。")
    for name in add_injuries:
        if name not in injuries and name not in remove_injuries:
            injuries.append(name)
            changed = True
            notes.append(f"已记上伤痛：{name}。")
    if changed:
        profile.injuries = injuries
        applied.append("injuries")

    avoid = list(profile.avoid_exercises or [])
    avoid_changed = False
    for name in _standing_avoid(text):
        if name not in avoid:
            avoid.append(name)
            avoid_changed = True
            notes.append(f"已记下以后避开：{name}。")
    if avoid_changed:
        profile.avoid_exercises = avoid
        applied.append("avoid_exercises")

    add_foods, remove_foods = _avoid_foods(text)
    avoid_foods = list(getattr(profile, "avoid_foods", None) or [])
    foods_changed = False
    removed_food_hits: list[str] = []
    added_food_hits: list[str] = []
    for name in remove_foods:
        matched = [item for item in avoid_foods if item == name or name in item]
        if matched:
            avoid_foods = [item for item in avoid_foods if item not in matched]
            foods_changed = True
            removed_food_hits.extend(matched)
    for name in add_foods:
        if name not in avoid_foods and name not in remove_foods:
            avoid_foods.append(name)
            foods_changed = True
            added_food_hits.append(name)
    if foods_changed:
        profile.avoid_foods = avoid_foods[:30]
        applied.append("avoid_foods")
        if removed_food_hits:
            notes.append(f"已从长期忌口里去掉：{'、'.join(dict.fromkeys(removed_food_hits))}。")
        if added_food_hits:
            notes.append(f"已记下长期忌口：{'、'.join(dict.fromkeys(added_food_hits))}。")

    if applied:
        profile.updated_at = utcnow()
        session.add(profile)
        session.commit()
        if "avoid_foods" in applied:
            try:
                from app.cache_keys import invalidate_nutrition_day_cache

                invalidate_nutrition_day_cache(current_user_id())
            except Exception:  # noqa: BLE001
                pass

    blocked = _blocked_fields(session, cid)
    proposals: list[PendingProposal] = []
    for field_name, old, new in _collect_proposals(text, profile):
        if field_name in blocked:
            continue
        row = _upsert_pending(
            session,
            field_name=field_name,
            old=old,
            new=new,
            conversation_id=cid,
        )
        proposals.append(_proposal_from_row(row))

    # 确认句不再写入 note：由 profile_confirm 卡承接，避免与正文追问冲突
    return MemoryEffect(note="".join(notes), applied=applied, proposals=proposals)


def build_profile_confirm_card(proposals: list[PendingProposal]) -> dict:
    """构造 profile_confirm 附属卡（不参与主卡互斥仲裁）。"""
    from app.schemas import CardBlock, CardItem, CardStatus, CardType

    items: list[CardItem] = []
    for p in proposals:
        label = _FIELD_LABELS.get(p.field, p.field)
        if p.old_display:
            subtitle = f"{p.old_display} → {p.new_display}"
        else:
            subtitle = f"设为 {p.new_display}"
        items.append(
            CardItem(
                id=f"pending-{p.pending_id}",
                title=label,
                subtitle=subtitle,
                meta={
                    "pending_id": p.pending_id,
                    "field": p.field,
                    "old_value": p.old_value,
                    "new_value": p.new_value,
                    "old_display": p.old_display,
                    "new_display": p.new_display,
                },
            )
        )
    card = CardBlock(
        card_type=CardType.PROFILE_CONFIRM,
        title="同步更新训练档案？",
        status=CardStatus.PENDING,
        items=items,
        actions=["confirm", "dismiss"],
        meta={
            "pending_ids": [p.pending_id for p in proposals],
        },
    )
    return card.model_dump(mode="json")

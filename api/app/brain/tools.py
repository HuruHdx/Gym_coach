"""统一模型工具注册表：按「域 + 动作」命名、标注风险等级、按场景动态裁剪工具包。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from sqlmodel import Session, select

from app.brain.memory import Intent, _format_stat_line, _stats_match_modalities, session_modalities
from app.exercises_catalog import (
    EXERCISE_BY_NAME,
    format_candidates_block,
    retrieve_candidates,
    roles_of,
)
from app.models import ExerciseStats, Profile, TrainingSession, TrainingSetLog
from app.taxonomy import canonicalize_exercise
from app.tenancy import current_user_id

RiskLevel = Literal["read", "draft", "write_confirm"]
ToolDomain = Literal["catalog", "history", "draft"]
SceneName = Literal["plan_fresh", "plan_switch", "plan_revise", "analysis"]

_PURE_TWEAK_REPLACE_HINTS = ("换", "改动作", "加", "补", "新增", "替换", "替代", "换成", "改为")


@dataclass
class ToolContext:
    session: Session
    profile: Profile | None
    intent: Intent
    injuries: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    allow_exercises: list[str] = field(default_factory=list)
    draft_title: str | None = None
    draft_items: list[dict[str, Any]] = field(default_factory=list)
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    harness_meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    domain: ToolDomain
    risk: RiskLevel
    scenes: frozenset[SceneName]
    schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]


def _stats_match_muscles(name: str, muscles: list[str]) -> bool:
    want = [m for m in (muscles or []) if m and m != "全身"]
    if not want:
        return True
    roles = roles_of(name) or []
    return any(m in roles for m in want)


def _default_muscles(ctx: ToolContext, args: dict[str, Any]) -> list[str]:
    raw = args.get("muscles")
    if isinstance(raw, list) and raw:
        return [str(m) for m in raw if m and str(m) != "全身"]
    return [m for m in (ctx.intent.muscles or []) if m != "全身"]


def _default_modalities(ctx: ToolContext, args: dict[str, Any]) -> list[str]:
    raw = args.get("modalities")
    if isinstance(raw, list) and raw:
        return [str(m) for m in raw if m]
    mods = session_modalities(ctx.intent)
    return mods or ["抗阻"]


def tool_catalog_search_exercises(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    muscles = _default_muscles(ctx, args)
    modalities = _default_modalities(ctx, args)
    equipment = args.get("equipment")
    if not isinstance(equipment, list):
        equipment = list(ctx.intent.params.get("equipment") or []) or None
    exclude = list(args.get("exclude") or []) + list(ctx.avoid)
    intent_exclude = list(ctx.intent.params.get("exclude_exercises") or [])
    exclude = list(dict.fromkeys([*exclude, *intent_exclude]))
    focus = list(args.get("focus") or []) or list(ctx.intent.params.get("focus_exercises") or [])
    limit = int(args.get("limit") or 24)
    limit = max(4, min(limit, 40))

    from app.brain.replay_fixture import note_exercise_stats_row

    boost = []
    for s in ctx.session.exec(select(ExerciseStats).limit(60)).all():
        if muscles and not _stats_match_muscles(s.exercise_name, muscles):
            continue
        if not _stats_match_modalities(s.exercise_name, modalities):
            continue
        note_exercise_stats_row(s)
        boost.append(s.exercise_name)
        if len(boost) >= 20:
            break

    candidates = retrieve_candidates(
        muscles=muscles or None,
        modalities=modalities or None,
        equipment=equipment,
        injuries=ctx.injuries,
        exclude=exclude,
        focus=focus,
        boost_names=boost,
        limit=limit,
    )
    have = {c["name"] for c in candidates}
    for name in focus:
        if not name or name in have:
            continue
        detail = EXERCISE_BY_NAME.get(canonicalize_exercise(name))
        if detail:
            candidates.insert(0, detail)
            have.add(detail["name"])

    block = format_candidates_block(candidates)
    return {
        "count": len(candidates),
        "block": block,
        "names": [c["name"] for c in candidates],
    }


def tool_history_get_exercise_stats(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    muscles = _default_muscles(ctx, args)
    modalities = _default_modalities(ctx, args)
    limit = max(1, min(int(args.get("limit") or 6), 12))
    from app.brain.replay_fixture import note_exercise_stats_row

    lines: list[str] = []
    hits: list[dict[str, Any]] = []
    uid = current_user_id()
    stmt = select(ExerciseStats)
    if uid is not None:
        stmt = stmt.where(ExerciseStats.user_id == uid)
    for s in ctx.session.exec(stmt.order_by(ExerciseStats.updated_at.desc()).limit(60)).all():
        if muscles and not _stats_match_muscles(s.exercise_name, muscles):
            continue
        if not _stats_match_modalities(s.exercise_name, modalities):
            continue
        note_exercise_stats_row(s)
        lines.append(_format_stat_line(s))
        hits.append(
            {
                "name": s.exercise_name,
                "last_weight": s.last_weight,
                "last_reps": s.last_reps,
                "best_weight": s.best_weight,
                "trend": s.trend,
                "last_feeling": s.last_feeling,
                "last_outcome": s.last_outcome,
                "estimate_1rm": s.estimate_1rm,
            }
        )
        if len(lines) >= limit:
            break
    return {
        "count": len(lines),
        "lines": lines,
        "hits": hits,
        "text": "\n".join(lines) if lines else "（本堂相关暂无历史重量）",
    }


def tool_history_get_recent_sets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    muscles = _default_muscles(ctx, args)
    modalities = _default_modalities(ctx, args)
    limit = max(1, min(int(args.get("limit") or 5), 12))
    from app.brain.replay_fixture import note_training_sets

    lines: list[str] = []
    matched: list[TrainingSetLog] = []
    uid = current_user_id()
    q = (
        select(TrainingSetLog)
        .join(TrainingSession, TrainingSetLog.session_id == TrainingSession.id)
        .where(TrainingSession.status == "done")
    )
    if uid is not None:
        q = q.where(TrainingSession.user_id == uid)
    if muscles:
        q = q.where(TrainingSetLog.muscle.in_(muscles))  # type: ignore[attr-defined]
    q = q.order_by(TrainingSetLog.id.desc()).limit(40)
    for r in ctx.session.exec(q).all():
        if muscles and r.muscle and r.muscle not in muscles:
            continue
        if not muscles and not _stats_match_modalities(r.exercise_name, modalities):
            continue
        feel = f" feel={r.feeling}" if r.feeling else ""
        if r.target_weight is not None:
            lines.append(
                f"{r.exercise_name} set#{r.set_index} "
                f"计划={r.target_weight}kg×{r.target_reps or '-'} "
                f"实际={r.actual_weight or r.target_weight}kg×{r.actual_reps or '-'} "
                f"done={r.completed}{feel}"
            )
        else:
            lines.append(
                f"{r.exercise_name} set#{r.set_index} "
                f"计划={r.target_reps or '-'} "
                f"实际={r.actual_reps or '-'} "
                f"done={r.completed}{feel}"
            )
        matched.append(r)
        if len(lines) >= limit:
            break
    note_training_sets(ctx.session, matched)
    return {"count": len(lines), "lines": lines, "text": "\n".join(lines) if lines else "（本堂相关暂无组记录）"}


def tool_draft_create(_ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    items = args.get("items") or []
    if not isinstance(items, list):
        items = []
    normalized = []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        meta = dict(it.get("meta") or {})
        normalized.append(
            {
                "id": it.get("id") or f"c{i+1}",
                "title": str(it.get("title") or f"动作{i+1}"),
                "subtitle": "",
                "selected": it.get("selected", True),
                "meta": meta,
            }
        )
    return {
        "ok": True,
        "plan": {
            "text": str(args.get("text") or "按你的情况排好了。"),
            "card": {
                "card_type": "training_draft",
                "title": str(args.get("title") or "训练"),
                "items": normalized,
            },
        },
    }


def _resolve_patch_idx(items: list[dict[str, Any]], op: dict[str, Any]) -> int | None:
    raw_idx = op.get("target_index")
    if isinstance(raw_idx, int) and items:
        if raw_idx < 0:
            pos = len(items) + raw_idx
            return pos if 0 <= pos < len(items) else None
        if 1 <= raw_idx <= len(items):
            return raw_idx - 1
    target_name = str(op.get("target_name") or "").strip()
    if target_name:
        for i, it in enumerate(items):
            if target_name in str(it.get("title") or ""):
                return i
    return None


def tool_draft_patch(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """局部 Patch 改草稿：不重排整张表，保留原标题与未改动动作/重量。"""
    if not ctx.draft_items:
        return {"ok": False, "error": "当前没有可修改的草稿，请改用 catalog_search_exercises + draft_create。"}
    items: list[dict[str, Any]] = []
    for i, raw in enumerate(ctx.draft_items):
        meta = dict((raw.get("meta") if isinstance(raw, dict) else getattr(raw, "meta", None)) or {})
        title_i = str(raw.get("title") if isinstance(raw, dict) else getattr(raw, "title", "") or f"动作{i+1}")
        items.append(
            {
                "id": (raw.get("id") if isinstance(raw, dict) else getattr(raw, "id", None)) or f"c{i+1}",
                "title": title_i,
                "subtitle": "",
                "selected": True,
                "meta": meta,
            }
        )

    ops = args.get("ops") or []
    if not isinstance(ops, list) or not ops:
        return {"ok": False, "error": "ops 不能为空"}

    applied_ops = 0
    errors: list[str] = []
    for op_pos, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            continue
        action = str(op.get("action") or "").strip()
        if action == "remove":
            idx = _resolve_patch_idx(items, op)
            if idx is None:
                errors.append(f"第{op_pos}条 remove 未匹配到动作")
                continue
            items.pop(idx)
            applied_ops += 1
        elif action == "update_sets":
            new_sets = op.get("sets")
            if new_sets is None:
                errors.append(f"第{op_pos}条 update_sets 缺少 sets")
                continue
            has_selector = op.get("target_index") is not None or bool(str(op.get("target_name") or "").strip())
            idx = _resolve_patch_idx(items, op)
            if has_selector and idx is None:
                errors.append(f"第{op_pos}条 update_sets 未匹配到目标动作")
                continue
            try:
                sets_val = max(1, int(new_sets))
            except (TypeError, ValueError):
                errors.append(f"第{op_pos}条 update_sets 的 sets 无效")
                continue
            targets = [items[idx]] if idx is not None else items
            for row in targets:
                row["meta"]["sets"] = sets_val
            applied_ops += 1
        elif action == "replace":
            idx = _resolve_patch_idx(items, op)
            new_title = str(op.get("new_title") or "").strip()
            if idx is None:
                errors.append(f"第{op_pos}条 replace 未匹配到动作")
                continue
            if not new_title:
                errors.append(f"第{op_pos}条 replace 缺少 new_title")
                continue
            old_meta = dict(items[idx].get("meta") or {})
            if op.get("sets") is not None:
                old_meta["sets"] = int(op["sets"])
            if op.get("reps"):
                old_meta["reps"] = str(op["reps"])
            if op.get("weight") is not None:
                old_meta["weight"] = float(op["weight"])
            if op.get("muscle"):
                old_meta["muscle"] = str(op["muscle"])
            items[idx] = {
                "id": items[idx].get("id") or f"c{idx+1}",
                "title": new_title,
                "subtitle": "",
                "selected": True,
                "meta": old_meta,
            }
            applied_ops += 1
        elif action == "add":
            new_title = str(op.get("new_title") or "").strip()
            if not new_title:
                errors.append(f"第{op_pos}条 add 缺少 new_title")
                continue
            meta = {
                "sets": int(op.get("sets") or 3),
                "reps": str(op.get("reps") or "8-12"),
                "muscle": str(op.get("muscle") or (ctx.intent.muscles[0] if ctx.intent.muscles else "全身")),
            }
            if op.get("weight") is not None:
                meta["weight"] = float(op["weight"])
            items.append(
                {
                    "id": f"c{len(items)+1}",
                    "title": new_title,
                    "subtitle": "",
                    "selected": True,
                    "meta": meta,
                }
            )
            applied_ops += 1
        else:
            errors.append(f"第{op_pos}条包含未知 action={action}")

    if not items:
        return {"ok": False, "error": "修改后动作列表为空，请检查 ops 参数或改用 draft_create。"}

    if errors or applied_ops == 0:
        listing = "；".join(f"{i+1}.{it['title']}" for i, it in enumerate(items))
        return {
            "ok": False,
            "error": f"{'；'.join(errors) or '未执行有效修改'}。当前草稿顺序：{listing}。请核对 target_index（1-based）或 target_name 后重试。",
        }

    raw_text = (ctx.intent.raw or "").strip()
    wants_rename = any(k in raw_text for k in ("改名", "改标题", "换标题", "换个标题", "重命名"))
    if ctx.draft_title and not wants_rename:
        title = ctx.draft_title
    else:
        title = str(args.get("title") or ctx.draft_title or "训练").strip() or "训练"
    return {
        "ok": True,
        "plan": {
            "text": str(args.get("text") or "已按你的要求调整好这版动作。"),
            "card": {
                "card_type": "training_draft",
                "title": title,
                "items": items,
            },
        },
    }


def tool_history_get_session_detail(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """按需钻取某一场历史训练的紧凑逐组明细（只读、按 user_id 隔离）。"""
    from app.brain.analysis import format_compact_session_detail

    raw_id = args.get("session_id")
    try:
        sid = int(raw_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "session_id 必须为整数"}

    uid = current_user_id()
    brief, detail_text, _prompts = format_compact_session_detail(ctx.session, sid, uid=uid)
    if not brief:
        return {"ok": False, "error": f"未找到 session_id={sid} 的训练记录"}
    return {"ok": True, "session": brief, "text": detail_text}


_PLAN_ALL_SCENES: frozenset[SceneName] = frozenset({"plan_fresh", "plan_switch", "plan_revise"})
_READ_HIST_SCENES: frozenset[SceneName] = frozenset({"plan_fresh", "plan_switch", "analysis"})

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="catalog_search_exercises",
        domain="catalog",
        risk="read",
        scenes=_PLAN_ALL_SCENES,
        handler=tool_catalog_search_exercises,
        schema={
            "type": "function",
            "function": {
                "name": "catalog_search_exercises",
                "description": (
                    "从动作库检索本堂候选动作（已自动过滤长期伤病与本场不适高危动作）。"
                    "【何时调用】全新排课、换部位整套重排、或局部替换/新增动作前，必须先调用拿到标准中文动作名。"
                    "【何时禁用】仅删除动作或只改组数/次数时禁止调用，直接调 draft_patch；单场分析禁止调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "muscles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "目标肌群部位，如 ['背']；全身课可省略",
                        },
                        "modalities": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "课型过滤：抗阻/有氧/HIIT/灵活性",
                        },
                        "equipment": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "器械限制：杠铃/哑铃/壶铃/史密斯/固定器械/绳索/自重/弹力带与小器械/有氧器械",
                        },
                        "exclude": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "本场要排除的动作名或关键字",
                        },
                        "focus": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "用户点名想练的动作，检索时提高权重",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "返回候选条数，默认 24，最大 40",
                        },
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="history_get_exercise_stats",
        domain="history",
        risk="read",
        scenes=frozenset({"plan_fresh", "plan_switch", "plan_revise", "analysis"}),
        handler=tool_history_get_exercise_stats,
        schema={
            "type": "function",
            "function": {
                "name": "history_get_exercise_stats",
                "description": (
                    "查询学员某部位/课型的历史训练【聚合统计】（最近一次重量/次数、历史最佳重量、估算 1RM、近期体感与趋势）。"
                    "【何时调用】排课定重量前，或分析阶段看宏观进步/瓶颈趋势时调用；必须按本堂或所问 muscles 过滤，禁止拉无关肌群。"
                    "【何时禁用】只需看逐组原始衰减细节时改用 history_get_recent_sets；纯删项或只改组数时不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "muscles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "按目标部位过滤，如 ['胸']；必须与本堂或所问部位一致",
                        },
                        "modalities": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "课型过滤：抗阻/有氧/HIIT/灵活性，默认跟本堂意图",
                        },
                        "limit": {"type": "integer", "description": "最多返回动作统计条数，默认 6，最大 12"},
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="history_get_recent_sets",
        domain="history",
        risk="read",
        scenes=_READ_HIST_SCENES,
        handler=tool_history_get_recent_sets,
        schema={
            "type": "function",
            "function": {
                "name": "history_get_recent_sets",
                "description": (
                    "查询学员最近几次训练的【逐组原始记录】（每组计划与实际重量/次数、是否完成、体感）。"
                    "【何时调用】排课需参考近期单组掉力恢复，或分析阶段核对最近几组具体执行情况时调用，必须按 muscles 过滤。"
                    "【何时禁用】只需各动作上次重量/最佳/估 1RM 等聚合指标时，优先用 history_get_exercise_stats，勿重复拉取；局部微调不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "muscles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "按部位过滤，如 ['背']；与本堂或所问部位一致",
                        },
                        "modalities": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "课型过滤：抗阻/有氧/HIIT/灵活性，默认跟本堂意图",
                        },
                        "limit": {"type": "integer", "description": "返回最近组数条数，默认 5，最大 12"},
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="history_get_session_detail",
        domain="history",
        risk="read",
        scenes=frozenset({"analysis"}),
        handler=tool_history_get_session_detail,
        schema={
            "type": "function",
            "function": {
                "name": "history_get_session_detail",
                "description": (
                    "按 session_id 钻取某一场历史训练的完整逐组明细（重量、次数、热身标记、体感与备注）。"
                    "【何时调用】仅在训练分析模式下，学员明确追问另一场历史训练（如「上一场深蹲」「某天那场」）且上下文索引未展开逐组细节时调用。"
                    "【何时禁用】当前深聊场次的逐组明细已在上下文中提供，严禁重复调用查当前场；宏观周期总结直接看 30 天索引，勿逐场乱调；排课阶段禁止调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "session_id": {
                            "type": "integer",
                            "description": "要钻取的历史训练场次 ID（不可传当前已展开场次）",
                        },
                    },
                    "required": ["session_id"],
                },
            },
        },
    ),
    ToolSpec(
        name="draft_create",
        domain="draft",
        risk="draft",
        scenes=frozenset({"plan_fresh", "plan_switch"}),
        handler=tool_draft_create,
        schema={
            "type": "function",
            "function": {
                "name": "draft_create",
                "description": (
                    "创建并提交一套【全新的完整训练草稿卡片】，并结束本次排课。"
                    "【何时调用】仅限：① 当前屏幕上还没有草稿的全新排课；② 用户明确要求换部位或把整套动作全部推倒重排。"
                    "【何时禁用】只要屏幕上已有草稿且用户只是删一项、改组数、或局部替换/新增动作，严禁调用本工具，必须改用 draft_patch；单场分析禁止调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "给学员的 1~2 句精炼说明"},
                        "title": {"type": "string", "description": "训练卡片标题，如「胸训」「背训」"},
                        "items": {
                            "type": "array",
                            "description": "完整训练动作列表",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string", "description": "序号 id，如 c1、c2"},
                                    "title": {"type": "string", "description": "动作标准中文名（来自 catalog_search_exercises）"},
                                    "subtitle": {"type": "string", "description": "留空，不要写做法或要领。"},
                                    "selected": {"type": "boolean", "description": "默认 true"},
                                    "meta": {
                                        "type": "object",
                                        "properties": {
                                            "sets": {"type": "integer", "description": "组数"},
                                            "reps": {"type": "string", "description": "每组次数或时长，如 8-12"},
                                            "weight": {"type": "number", "description": "建议重量 kg；自重/有氧不填"},
                                            "muscle": {"type": "string", "description": "主练肌群：胸/背/肩/臀/腿/臂/核心/全身"},
                                        },
                                        "required": ["sets", "reps", "muscle"],
                                    },
                                },
                                "required": ["title", "meta"],
                            },
                        },
                    },
                    "required": ["text", "title", "items"],
                },
            },
        },
    ),
    ToolSpec(
        name="draft_patch",
        domain="draft",
        risk="draft",
        scenes=frozenset({"plan_revise"}),
        handler=tool_draft_patch,
        schema={
            "type": "function",
            "function": {
                "name": "draft_patch",
                "description": (
                    "在「当前屏幕已有草稿」上原地做局部微调（删除/替换/新增/改组数）并直接结束排课，"
                    "自动保留原标题、未改动动作顺序与既有重量。"
                    "【何时调用】已有草稿且用户只做删项、改组数、或局部替换/新增动作时，必须调用本工具（用户让删 1 项就只传 1 条 remove，勿误删其余项）。"
                    "【何时禁用】当前没有草稿、或用户明确要求换部位/整套推倒重排时禁止调用，应改用 draft_create；单场分析禁止调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "一句话说明本次局部修改。"},
                        "title": {"type": "string", "description": "可选；改稿默认留空自动沿用原标题。"},
                        "ops": {
                            "type": "array",
                            "description": "原地修改指令列表",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "action": {
                                        "type": "string",
                                        "enum": ["remove", "replace", "add", "update_sets"],
                                        "description": "remove=删除一项；replace=替换一项；add=新增一项；update_sets=改组数",
                                    },
                                    "target_index": {
                                        "type": "integer",
                                        "description": "定位原动作优先用 1-based 序号（如第 3 个传 3，最后一个传 -1）；改全部组数时省略。",
                                    },
                                    "target_name": {"type": "string", "description": "序号未给时，按原动作名关键字匹配。"},
                                    "new_title": {
                                        "type": "string",
                                        "description": "replace/add 时必填，使用 catalog_search_exercises 返回的标准中文名。",
                                    },
                                    "sets": {"type": "integer", "description": "新组数"},
                                    "reps": {"type": "string", "description": "新次数区间"},
                                    "weight": {"type": "number", "description": "新建议重量 kg"},
                                    "muscle": {"type": "string", "description": "肌群标签"},
                                },
                                "required": ["action"],
                            },
                        },
                    },
                    "required": ["text", "ops"],
                },
            },
        },
    ),
)

TOOL_REGISTRY: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}

# 兼容导出：全量排课工具（供单测/参考）与分析只读工具集
TOOL_SCHEMAS: list[dict[str, Any]] = [
    spec.schema for spec in TOOL_SPECS if spec.scenes & _PLAN_ALL_SCENES
]
ANALYSIS_TOOL_SCHEMAS: list[dict[str, Any]] = [
    spec.schema for spec in TOOL_SPECS if "analysis" in spec.scenes
]


def _is_pure_draft_tweak(ctx: ToolContext) -> bool:
    """局部微调里若仅删项或改组数（不换/不加动作），连动作检索与历史统计也一并裁剪。"""
    params = ctx.intent.params or {}
    if params.get("focus_exercises"):
        return False
    raw = (ctx.intent.raw or "").strip()
    if any(hint in raw for hint in _PURE_TWEAK_REPLACE_HINTS):
        return False
    if params.get("exclude_mode") == "drop":
        return True
    return any(cue in raw for cue in ("去掉", "删除", "删掉", "不要", "拿掉", "组数", "都改成", "全改"))


def resolve_plan_scene(ctx: ToolContext) -> SceneName:
    """按当前草稿状态与意图判断排课场景：plan_fresh / plan_switch / plan_revise。"""
    if not ctx.draft_items:
        return "plan_fresh"
    params = ctx.intent.params or {}
    relation = params.get("draft_relation")
    if relation == "fresh" or params.get("session_target") == "switch":
        return "plan_switch"
    if relation == "revise" or params.get("exclude_exercises"):
        return "plan_revise"
    from app.brain.intent_rewrite import is_draft_revision, muscles_from_draft_title

    if is_draft_revision(ctx.intent.raw, params):
        return "plan_revise"
    draft_muscles = set(muscles_from_draft_title(ctx.draft_title))
    want_muscles = {m for m in (ctx.intent.muscles or []) if m and m != "全身"}
    if want_muscles and draft_muscles and not want_muscles.issubset(draft_muscles):
        return "plan_switch"
    return "plan_fresh"


def specs_for_scene(scene: SceneName, *, ctx: ToolContext | None = None) -> list[ToolSpec]:
    """按场景动态装配最小工具包（含纯删/改组微调极致裁剪）。"""
    specs = [spec for spec in TOOL_SPECS if scene in spec.scenes]
    if scene == "plan_revise" and ctx is not None and _is_pure_draft_tweak(ctx):
        specs = [spec for spec in specs if spec.name == "draft_patch"]
    return specs


def schemas_for_scene(scene: SceneName, *, ctx: ToolContext | None = None) -> list[dict[str, Any]]:
    return [spec.schema for spec in specs_for_scene(scene, ctx=ctx)]


def tool_names_for_scene(scene: SceneName, *, ctx: ToolContext | None = None) -> frozenset[str]:
    return frozenset(spec.name for spec in specs_for_scene(scene, ctx=ctx))


def execute_tool(
    name: str,
    args: dict[str, Any] | None,
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str] | None = None,
) -> dict[str, Any]:
    spec = TOOL_REGISTRY.get(name)
    payload = args if isinstance(args, dict) else {}
    if spec is None:
        result: dict[str, Any] = {"ok": False, "error": f"unknown tool: {name}"}
    elif allowed_names is not None and name not in allowed_names:
        result = {
            "ok": False,
            "error": f"当前场景禁止调用 {name}，请仅使用当前开放的工具：{', '.join(sorted(allowed_names))}",
        }
    else:
        result = spec.handler(ctx, payload)
    from app.brain.replay_fixture import note_tool_call

    note_tool_call(name, payload, result)
    ctx.tool_trace.append({"tool": name, "args": payload, "result_keys": list(result.keys())})
    return result


def build_tool_context(
    session: Session,
    intent: Intent,
    profile: Profile | None,
    *,
    draft_title: str | None = None,
    draft_items: list[Any] | None = None,
    session_injuries: list[str] | None = None,
    allow_exercises: list[str] | None = None,
) -> ToolContext:
    long_injuries = list(profile.injuries) if profile and profile.injuries else []
    if session_injuries is None:
        from app.brain.memory_context import extract_session_injuries

        temp_injuries = extract_session_injuries([], getattr(intent, "raw", "") or "")
    else:
        temp_injuries = [str(item) for item in session_injuries if item]
    injuries = list(dict.fromkeys([*long_injuries, *temp_injuries]))
    avoid = list(getattr(profile, "avoid_exercises", None) or []) if profile else []
    norm_draft = [
        it.model_dump(mode="json") if hasattr(it, "model_dump") else dict(it)
        for it in (draft_items or [])
    ]
    return ToolContext(
        session=session,
        profile=profile,
        intent=intent,
        injuries=injuries,
        avoid=avoid,
        allow_exercises=[str(x) for x in (allow_exercises or []) if x],
        draft_title=draft_title,
        draft_items=norm_draft,
    )

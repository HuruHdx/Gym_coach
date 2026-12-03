"""Plan-path tools: model decides what to fetch (retrieve / stats / recent), then submits draft."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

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

# OpenAI-compatible tool schemas
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "retrieve_exercises",
            "description": (
                "从动作库检索本堂候选动作。按部位/课型/器械/排除筛选；"
                "同档会打乱，便于定制与随机。排课前应至少调用一次。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "muscles": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "部位，如 [\"背\"]；全身课可省略",
                    },
                    "modalities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "课型：抗阻/有氧/HIIT/灵活性",
                    },
                    "equipment": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "器械限制：杠铃/哑铃/壶铃/史密斯/固定器械/绳索/自重/弹力带与小器械/有氧器械",
                    },
                    "exclude": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "不要排的动作名或简称",
                    },
                    "focus": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "用户点名的动作，检索时提高权重",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回条数，默认 24，最大 40",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_related_stats",
            "description": (
                "查询与本堂相关的历史重量/趋势。必须按本堂部位或课型过滤，"
                "不要拉全站无关肌群。定负荷前调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "muscles": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "只要这些部位角色的动作统计",
                    },
                    "modalities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "课型过滤，默认跟本堂意图",
                    },
                    "limit": {"type": "integer", "description": "最多几条，默认 6"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_sets",
            "description": "最近几组完成记录，按本堂部位/课型过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "muscles": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "modalities": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "limit": {"type": "integer", "description": "默认 5"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_training_draft",
            "description": "提交最终训练草稿。信息够了就调用这个结束，不要空转。",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "给学员的 1~2 句说明"},
                    "title": {"type": "string", "description": "卡片标题"},
                    "items": {
                        "type": "array",
                        "description": "动作列表",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "title": {"type": "string"},
                                "subtitle": {"type": "string", "description": "留空。不要写做法或要领。"},
                                "selected": {"type": "boolean"},
                                "meta": {
                                    "type": "object",
                                    "properties": {
                                        "sets": {"type": "integer"},
                                        "reps": {"type": "string"},
                                        "weight": {"type": "number"},
                                        "muscle": {"type": "string"},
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
    {
        "type": "function",
        "function": {
            "name": "patch_training_draft",
            "description": (
                "局部修改「当前屏幕上的草稿」后直接结束排课。删一项、改组数、或只替换指定动作时优先用此工具，"
                "自动保留原标题与其他动作顺序及重量；replace/add 仍需填写 retrieve_exercises 里的标准中文动作名。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "一句话说明本次局部修改。"},
                    "title": {"type": "string", "description": "可选；改稿默认留空自动沿用原标题。"},
                    "ops": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "enum": ["remove", "replace", "add", "update_sets"],
                                },
                                "target_index": {"type": "integer", "description": "从 1 开始的序号（如第 3 个传 3，最后一个传 -1）。"},
                                "target_name": {"type": "string", "description": "要修改/删除的原动作名关键字。"},
                                "new_title": {"type": "string", "description": "replace/add 时的标准中文动作名。"},
                                "sets": {"type": "integer"},
                                "reps": {"type": "string"},
                                "weight": {"type": "number"},
                                "muscle": {"type": "string"},
                            },
                            "required": ["action"],
                        },
                    },
                },
                "required": ["text", "ops"],
            },
        },
    },
]


@dataclass
class ToolContext:
    session: Session
    profile: Profile | None
    intent: Intent
    injuries: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    draft_title: str | None = None
    draft_items: list[dict[str, Any]] = field(default_factory=list)
    tool_trace: list[dict[str, Any]] = field(default_factory=list)


def _stats_match_muscles(name: str, want: list[str]) -> bool:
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


def tool_retrieve_exercises(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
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

    boost = []
    for s in ctx.session.exec(select(ExerciseStats).limit(60)).all():
        if muscles and not _stats_match_muscles(s.exercise_name, muscles):
            continue
        if not _stats_match_modalities(s.exercise_name, modalities):
            continue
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


def tool_get_related_stats(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    muscles = _default_muscles(ctx, args)
    modalities = _default_modalities(ctx, args)
    limit = max(1, min(int(args.get("limit") or 6), 12))
    lines: list[str] = []
    hits: list[dict[str, Any]] = []
    uid = current_user_id()
    stmt = select(ExerciseStats)
    if uid is not None:
        stmt = stmt.where(ExerciseStats.user_id == uid)
    for s in ctx.session.exec(stmt.limit(80)).all():
        if not _stats_match_modalities(s.exercise_name, modalities):
            continue
        if muscles and not _stats_match_muscles(s.exercise_name, muscles):
            continue
        lines.append(_format_stat_line(s))
        hits.append(
            {
                "name": s.exercise_name,
                "last_weight": s.last_weight,
                "last_reps": s.last_reps,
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


def tool_get_recent_sets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    muscles = _default_muscles(ctx, args)
    modalities = _default_modalities(ctx, args)
    limit = max(1, min(int(args.get("limit") or 5), 12))
    lines: list[str] = []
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
        if len(lines) >= limit:
            break
    return {"count": len(lines), "lines": lines, "text": "\n".join(lines) if lines else "（本堂相关暂无组记录）"}


def tool_submit_training_draft(_ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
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
                "title": it.get("title") or f"动作{i+1}",
                "subtitle": it.get("subtitle") or "",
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


def tool_patch_training_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """局部 Patch 改草稿：不重排整张表，保留原标题与未改动动作/重量。"""
    if not ctx.draft_items:
        return {"ok": False, "error": "当前没有可修改的草稿，请改用 retrieve_exercises + submit_training_draft。"}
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

    for op in ops:
        if not isinstance(op, dict):
            continue
        action = str(op.get("action") or "").strip()
        if action == "remove":
            idx = _resolve_patch_idx(items, op)
            if idx is not None:
                items.pop(idx)
        elif action == "update_sets":
            new_sets = op.get("sets")
            if new_sets is None:
                continue
            idx = _resolve_patch_idx(items, op)
            targets = [items[idx]] if idx is not None else items
            for row in targets:
                row["meta"]["sets"] = int(new_sets)
        elif action == "replace":
            idx = _resolve_patch_idx(items, op)
            new_title = str(op.get("new_title") or "").strip()
            if idx is None or not new_title:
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
        elif action == "add":
            new_title = str(op.get("new_title") or "").strip()
            if not new_title:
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

    card_title = str(args.get("title") or "").strip() or (ctx.draft_title or "训练")
    return {
        "ok": True,
        "plan": {
            "text": str(args.get("text") or "已按你的要求微调草稿。"),
            "card": {
                "card_type": "training_draft",
                "title": card_title,
                "items": items,
            },
        },
    }


def tool_get_session_detail(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """按需钻取某一场历史训练的紧凑逐组明细（只读、按 user_id 隔离）。"""
    raw_id = args.get("session_id")
    try:
        sid = int(raw_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "session_id 必须是整数"}
    from app.brain.analysis import format_compact_session_detail

    uid = current_user_id()
    brief, detail_text, _prompts = format_compact_session_detail(ctx.session, sid, uid=uid)
    if not brief:
        return {"ok": False, "error": f"未找到 session_id={sid} 的训练记录"}
    return {"ok": True, "session": brief, "text": detail_text}


_HANDLERS = {
    "retrieve_exercises": tool_retrieve_exercises,
    "get_related_stats": tool_get_related_stats,
    "get_recent_sets": tool_get_recent_sets,
    "get_session_detail": tool_get_session_detail,
    "submit_training_draft": tool_submit_training_draft,
    "patch_training_draft": tool_patch_training_draft,
}

# 训练分析分支专用只读工具集：物理屏蔽 submit_training_draft / patch_training_draft
ANALYSIS_TOOL_SCHEMAS: list[dict[str, Any]] = [
    *[s for s in TOOL_SCHEMAS if s["function"]["name"] in ("get_related_stats", "get_recent_sets")],
    {
        "type": "function",
        "function": {
            "name": "get_session_detail",
            "description": (
                "按 session_id 钻取某一场历史训练的完整逐组重量、次数、体感与备注。"
                "只有当用户明确追问某一场具体细节/某一动作表现时才调用；宏观周期总结直接看上下文索引，不要无故逐场调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "integer", "description": "要钻取的训练场次 id"},
                },
                "required": ["session_id"],
            },
        },
    },
]


def execute_tool(name: str, args: dict[str, Any] | None, ctx: ToolContext) -> dict[str, Any]:
    handler = _HANDLERS.get(name)
    payload = args if isinstance(args, dict) else {}
    if handler is None:
        result: dict[str, Any] = {"error": f"unknown tool: {name}"}
    else:
        result = handler(ctx, payload)
    ctx.tool_trace.append({"tool": name, "args": payload, "result_keys": list(result.keys())})
    return result


def build_tool_context(
    session: Session,
    intent: Intent,
    profile: Profile | None,
    *,
    draft_title: str | None = None,
    draft_items: list[Any] | None = None,
) -> ToolContext:
    injuries = list(profile.injuries) if profile and profile.injuries else []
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
        draft_title=draft_title,
        draft_items=norm_draft,
    )

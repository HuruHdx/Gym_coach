"""统一模型工具注册表：按「域 + 动作」命名、标注风险等级、按场景动态裁剪工具包。"""

from __future__ import annotations

import time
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
ToolDomain = Literal["catalog", "history", "draft", "knowledge", "plan_lib", "nutrition"]
SceneName = Literal[
    "plan_fresh",
    "plan_switch",
    "plan_revise",
    "analysis",
    "chat",
    "recommend",
    "nutrition",
    "multi",
]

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
    today_done: dict[str, Any] = field(default_factory=dict)
    nutrition_mode: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    domain: ToolDomain
    risk: RiskLevel
    scenes: frozenset[SceneName]
    schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]


def following_arm_bias(params: dict[str, Any] | None) -> str | None:
    """跟练下一板块的臂槽偏向：拉日→二头，推日→三头。只看板块标题和部位。"""
    data = params or {}
    title = str(data.get("following_next_block") or "")
    muscles = {str(m).strip() for m in (data.get("following_block_muscles") or []) if str(m).strip()}
    if not title and not muscles:
        return None
    if "拉" in title or "背" in muscles or ("背" in title and "推" not in title):
        return "pull"
    if "推" in title or "胸" in muscles or "肩" in muscles or "胸" in title or "肩" in title:
        return "push"
    return None


def arm_sub_conflicts_bias(muscle: str | None, sub_region: str | None, bias: str | None) -> bool:
    """臂槽与板块偏向冲突时返回 True。亚区为空不猜名字。"""
    if bias not in ("pull", "push"):
        return False
    if str(muscle or "").strip() != "臂":
        return False
    sub = str(sub_region or "")
    if not sub:
        return False
    if bias == "pull" and "肱三头肌" in sub:
        return True
    if bias == "push" and "肱二头肌" in sub:
        return True
    return False


def _stats_match_muscles(name: str, muscles: list[str]) -> bool:
    want = [m for m in (muscles or []) if m and m != "全身"]
    if not want:
        return True
    roles = roles_of(name) or []
    return any(m in roles for m in want)


def _stats_query_names(args: dict[str, Any]) -> list[str]:
    """支持 names / exercise_name / name，便于多意图跨部位按动作名查数。"""
    out: list[str] = []
    raw = args.get("names")
    if isinstance(raw, list):
        out.extend(str(x).strip() for x in raw if str(x).strip())
    elif isinstance(raw, str) and raw.strip():
        out.append(raw.strip())
    for key in ("exercise_name", "name"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
    return list(dict.fromkeys(out))


def _stats_name_matches(exercise_name: str, want_names: list[str]) -> bool:
    from app.taxonomy import canonicalize_exercise, normalize_exercise_name

    en = normalize_exercise_name(exercise_name or "")
    ec = canonicalize_exercise(exercise_name or "") or en
    if not en:
        return False
    for raw in want_names:
        wn = normalize_exercise_name(raw)
        if not wn:
            continue
        wc = canonicalize_exercise(raw) or wn
        if wn == en or wc == ec or wn in en or en in wn:
            return True
    return False


def _default_muscles(ctx: ToolContext, args: dict[str, Any]) -> list[str]:
    raw = args.get("muscles")
    if isinstance(raw, list):
        # 模型显式传 [] 或 ["全身"] 时，表示不限主部位全库检索（如燃脂/HIIT）
        if not raw or raw == ["全身"]:
            return []
        return [str(m) for m in raw if m and str(m) != "全身"]
    mods = _default_modalities(ctx, args)
    # 跨能力多意图下纯有氧/HIIT 检索：不限主部位，避免被问答子句部位锁死
    if mods and set(mods) <= {"有氧", "HIIT"}:
        from app.brain.intent_rewrite import is_cross_capability

        if is_cross_capability((ctx.intent.params or {}).get("capabilities")):
            return []
    return [m for m in (ctx.intent.muscles or []) if m != "全身"]


def _default_modalities(ctx: ToolContext, args: dict[str, Any]) -> list[str]:
    # 兼容 modality / modalities 两种参数名（减脂燃脂场景常传 modality=["有氧","HIIT"]）
    raw = args.get("modalities")
    if not isinstance(raw, list) or not raw:
        raw = args.get("modality")
    if isinstance(raw, list) and raw:
        return [str(m) for m in raw if m]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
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
    from app.tenancy import current_user_id

    boost = []
    uid = current_user_id()
    stats_stmt = select(ExerciseStats)
    if uid is not None:
        stats_stmt = stats_stmt.where(ExerciseStats.user_id == uid)
    for s in ctx.session.exec(stats_stmt.limit(60)).all():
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
    bias = following_arm_bias(ctx.intent.params or {})
    if bias:
        candidates = [
            c
            for c in candidates
            if not arm_sub_conflicts_bias(c.get("muscle"), c.get("sub_region"), bias)
        ]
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
        "candidates": [
            {"name": c["name"], "id": str(c.get("id") or "").strip() or None}
            for c in candidates
            if c.get("name")
        ],
    }


def tool_history_get_exercise_stats(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    names = _stats_query_names(args)
    # 按动作名查询时：不受本堂排课部位/课型默认过滤；显式传入的 muscles/modalities 仍生效
    if names:
        raw_muscles = args.get("muscles")
        muscles = (
            [str(m) for m in raw_muscles if m and str(m) != "全身"]
            if isinstance(raw_muscles, list) and raw_muscles
            else []
        )
        raw_mods = args.get("modalities")
        if not isinstance(raw_mods, list) or not raw_mods:
            raw_mods = args.get("modality")
        if isinstance(raw_mods, list) and raw_mods:
            modalities = [str(m) for m in raw_mods if m]
        elif isinstance(raw_mods, str) and raw_mods.strip():
            modalities = [raw_mods.strip()]
        else:
            modalities = []
    else:
        muscles = _default_muscles(ctx, args)
        modalities = _default_modalities(ctx, args)
    limit = max(1, min(int(args.get("limit") or 6), 12))
    from app.brain.replay_fixture import note_exercise_stats_row
    from app.tenancy import current_user_id

    lines: list[str] = []
    hits: list[dict[str, Any]] = []
    uid = current_user_id()
    stmt = select(ExerciseStats)
    if uid is not None:
        stmt = stmt.where(ExerciseStats.user_id == uid)
    # 按名查询时放宽扫描上限，避免被无关部位的近期更新挤掉目标动作
    scan_limit = 120 if names else 60
    for s in ctx.session.exec(stmt.order_by(ExerciseStats.updated_at.desc()).limit(scan_limit)).all():
        if names and not _stats_name_matches(s.exercise_name, names):
            continue
        if muscles and not _stats_match_muscles(s.exercise_name, muscles):
            continue
        if modalities and not _stats_match_modalities(s.exercise_name, modalities):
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
    empty_hint = "（暂无该动作历史重量）" if names else "（本堂相关暂无历史重量）"
    return {
        "count": len(lines),
        "lines": lines,
        "hits": hits,
        "names": names,
        "text": "\n".join(lines) if lines else empty_hint,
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


def _same_catalog_name(left: str, right: str) -> bool:
    from app.taxonomy import normalize_exercise_name

    a = canonicalize_exercise(left) or normalize_exercise_name(left)
    b = canonicalize_exercise(right) or normalize_exercise_name(right)
    return bool(a and b and a == b)


def _draft_has_title(items: list[dict[str, Any]], title: str, *, skip_idx: int | None = None) -> bool:
    for i, item in enumerate(items):
        if skip_idx is not None and i == skip_idx:
            continue
        if _same_catalog_name(str(item.get("title") or ""), title):
            return True
    return False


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
    """局部 Patch 改草稿：不重排整张表；保留原标题与未改动项重量；换动作不静默继承旧重。"""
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
            if _draft_has_title(items, new_title, skip_idx=idx):
                errors.append(f"「{new_title}」已在草稿其他项里，请换一个不同的动作，不要重复。")
                continue
            old_title = str(items[idx].get("title") or "").strip()
            old_meta = dict(items[idx].get("meta") or {})
            title_changed = canonicalize_exercise(new_title) != canonicalize_exercise(old_title)
            if title_changed:
                # 换动作不静默继承旧器械重量；仅当 op 显式传 weight 才写入
                old_meta.pop("weight", None)
                old_meta.pop("bodyweight", None)
                detail = EXERCISE_BY_NAME.get(canonicalize_exercise(new_title))
                if detail and detail.get("category") == "自重":
                    old_meta["bodyweight"] = True
            if op.get("sets") is not None:
                old_meta["sets"] = int(op["sets"])
            if op.get("reps"):
                old_meta["reps"] = str(op["reps"])
            if op.get("weight") is not None:
                old_meta["weight"] = float(op["weight"])
                old_meta.pop("bodyweight", None)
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
            if _draft_has_title(items, new_title):
                errors.append(f"「{new_title}」已在草稿里，请换一个不同的动作，不要重复添加。")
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


def tool_catalog_lookup_knowledge(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """只读查询动作知识（发力/要点/媒体）。多候选仅返回列表，禁止代码层短路反问。"""
    from app.brain.knowledge import ensure_index, ground_question
    from app.services.public_catalog import media_pack_by_ids

    query = str(args.get("query") or args.get("name") or ctx.intent.raw or "").strip()
    if not query:
        return {"ok": False, "error": "缺少 query", "candidates": []}

    ensure_index()
    grounding = ground_question(query)
    hits = list((grounding.hits if hasattr(grounding, "hits") else []) or [])
    near = list((grounding.near_miss if hasattr(grounding, "near_miss") else []) or [])
    # 合并候选；不在此层做 ask 短路
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in hits + near:
        name = str(row.get("name") or "").strip()
        eid = str(row.get("id") or "").strip()
        key = eid or name
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "id": eid or None,
                "name": name,
                "target": row.get("target"),
                "snippet": row.get("snippet"),
                "score": row.get("score"),
            }
        )
        if len(candidates) >= 6:
            break

    passage = str(getattr(grounding, "passage", "") or "")
    if not candidates and passage:
        return {
            "ok": True,
            "matched": False,
            "query": query,
            "candidates": [],
            "passage": passage[:800],
            "hint": "未精确命中单一动作；请结合 passage 用口语回答，真模糊时再自然追问，不要暴露内部检索过程。",
        }

    packs = media_pack_by_ids(
        ctx.session,
        [c["id"] for c in candidates if c.get("id")],
    ) if candidates else {}
    for c in candidates:
        pack = packs.get(str(c.get("id") or "")) or {}
        c["muscle"] = pack.get("muscle") or c.get("target")
        c["thumb_url"] = pack.get("cover_url") or pack.get("thumb_url")
        c["has_demo"] = bool(pack.get("demo_url") or pack.get("highlight_url"))

    return {
        "ok": True,
        "matched": len(candidates) == 1,
        "query": query,
        "candidates": candidates,
        "passage": passage[:800] if passage else None,
        "hint": (
            "命中多个近似候选时，把列表交给模型判断是否需要自然追问；"
            "禁止在回复里说『库里有几种』这类内部口吻。"
            if len(candidates) > 1
            else None
        ),
    }


def tool_plan_recommend_templates(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """只读检索已发布计划模板；减脂门禁无命中时返回 matched=false + 引导 hint。

    返回实质字段（goal_tags/audience/level/days/muscles/gear/split）供模型按计划实质挑选；
    scene_tag 仅透出作展示参考，不做硬过滤。
    """
    from app.brain.plan_recommend import is_fat_loss_recommend_intent, retrieve_plans

    goal = args.get("goal") or (ctx.intent.params or {}).get("goal")
    raw = str(args.get("query") or ctx.intent.raw or "")
    fat_loss = is_fat_loss_recommend_intent(goal=str(goal) if goal else None, raw=raw)
    muscles = args.get("muscles")
    if not isinstance(muscles, list):
        muscles = list(ctx.intent.muscles or []) or None
    # 兼容旧 scene_tag 参数：只映射实质偏好，不做 WHERE 硬过滤
    scene_tag = args.get("scene_tag") or (ctx.intent.params or {}).get("plan_scene")
    prefer_goals = args.get("goal_tags")
    if not isinstance(prefer_goals, list):
        prefer_goals = [str(goal)] if goal and str(goal).strip() and not fat_loss else None
    prefer_audience = args.get("audience")
    if prefer_audience is not None:
        prefer_audience = str(prefer_audience).strip() or None
    gender = getattr(ctx.profile, "gender", None) if ctx.profile else None
    allow_opposite = bool(
        prefer_audience in ("女性优先", "男性优先")
        or any(k in raw for k in ("女性", "女生", "男性", "男生"))
    )
    limit = max(1, min(int(args.get("limit") or 3), 5))
    q_hint = None
    for kw in ("三分化", "四分化", "五分化", "全身", "推拉腿"):
        if kw in raw:
            q_hint = kw
            break

    hits = retrieve_plans(
        ctx.session,
        scene_tag=str(scene_tag) if scene_tag else None,
        muscles=muscles,
        gender=gender,
        allow_opposite_gender=allow_opposite,
        prefer_goal_tags=[str(g) for g in (prefer_goals or []) if str(g).strip()] or None,
        prefer_audience=prefer_audience,
        goal_filter="减脂" if fat_loss else None,
        q=q_hint,
        limit=limit,
    )
    if hits:
        return {
            "ok": True,
            "matched": True,
            "goal_filter": "减脂" if fat_loss else None,
            "count": len(hits),
            "plans": [
                {
                    "id": p.get("id"),
                    "title": p.get("title"),
                    "subtitle": p.get("subtitle"),
                    "goal_tags": p.get("goal_tags") or [],
                    "audience": p.get("audience") or "通用",
                    "level_label": p.get("level_label"),
                    "days_per_week": p.get("days_per_week"),
                    "muscle_tags": p.get("muscle_tags") or [],
                    "gear_tags": p.get("gear_tags") or [],
                    "split_summary": p.get("split_summary"),
                    "minutes_label": p.get("minutes_label"),
                    "scene_tag": p.get("scene_tag"),
                    "cover_url": p.get("cover_url"),
                }
                for p in hits
            ],
        }
    if fat_loss:
        prefs = []
        if ctx.profile is not None:
            prefs = [str(p) for p in (getattr(ctx.profile, "preferences", None) or []) if str(p).strip()]
        equip_hint = (
            f"画像已有器械可参考：{'/'.join(prefs)}；"
            if prefs
            else "画像未填器械则勿脑补；"
        )
        return {
            "ok": True,
            "matched": False,
            "goal_filter": "减脂",
            "count": 0,
            "plans": [],
            "hint": (
                "不要硬推增肌分化，也不要向用户说「模板库暂无」。"
                f"{equip_hint}"
                "请结合本场目标与用户本轮意愿自主调用 catalog_search_exercises 选动作："
                "有抗阻器械且未明说只要纯有氧/HIIT 时，优先大肌群力量保肌 + 可加练后有氧；"
                "仅自重/居家或用户明确只要有氧/HIIT 时，再搜有氧/HIIT。"
                "挑选 3~4 个新手友好动作并自然邀请当场定制。"
            ),
        }
    return {
        "ok": True,
        "matched": False,
        "count": 0,
        "plans": [],
        "hint": "未匹配到合适模板；可自然引导按部位当场定制今日课，不要暴露内部检索细节。",
    }


def _goal_label(raw: Any) -> str | None:
    """Normalize profile/intent goal to a plain Chinese label."""
    if raw is None:
        return None
    if hasattr(raw, "value"):
        raw = raw.value
    text = str(raw).strip()
    return text or None


def tool_nutrition_get_daily_targets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """只读返回干净客观的每日热量/蛋白/碳水/脂肪目标 JSON（同步读取手动覆写目标，无黑话）。"""
    from app.services.nutrition_calc import compute_nutrition_targets

    profile = ctx.profile
    profile_goal = _goal_label(getattr(profile, "goal", None)) if profile is not None else None
    effective_goal = (
        _goal_label(args.get("goal"))
        or _goal_label((ctx.intent.params or {}).get("goal"))
        or profile_goal
    )
    merged = compute_nutrition_targets(profile)
    nut = merged.get("formula_reference")
    missing = list(merged.get("missing_fields") or [])
    if nut is None and not merged.get("targets_ready"):
        return {
            "ok": True,
            "ready": False,
            "is_custom": False,
            "missing_fields": missing,
            "daily_burn_kcal": None,
            "suggested_kcal_range": None,
            "target_kcal": None,
            "protein_g": None,
            "carbs_g": None,
            "fat_g": None,
            "effective_goal": effective_goal,
            "hint": (
                f"暂未填写{'、'.join(missing)}，可先给通用减脂底线："
                "温和缺口约 300～500 大卡、蛋白大约每公斤体重 1.6～1.8 克；"
                "不要说『待补全』或『正在开发中』。"
                if missing
                else "身体资料不完整，给通用底线即可。"
            ),
        }

    is_custom = bool(merged.get("is_custom"))
    burn = int(nut["tdee"]) if isinstance(nut, dict) and nut.get("tdee") else None
    bmr = int(nut["bmr"]) if isinstance(nut, dict) and nut.get("bmr") else None
    cut_low = max(bmr, burn - 500) if (bmr and burn) else None
    cut_high = max(cut_low, burn - 300) if (cut_low and burn) else None

    # 本轮咨询减脂、但档案长期目标不是减脂且未手动覆写目标：按总消耗扣温和缺口
    consult_cut_override = (
        not is_custom and effective_goal == "减脂" and profile_goal != "减脂" and burn is not None and bmr is not None
    )
    if consult_cut_override:
        target_kcal = max(int(bmr), int(burn) - 400)
        hint = (
            "本轮按减脂咨询：以每日大概总消耗为基准扣温和缺口约 300～500 大卡；"
            "不要引用档案里的增肌/力量建议热量；只挑 2 个核心数字。"
        )
    else:
        eff_kcal = merged.get("calorie_target")
        stored_kcal = getattr(profile, "calorie_target", None) if profile else None
        if is_custom and eff_kcal is not None:
            target_kcal = int(eff_kcal)
        elif stored_kcal is not None:
            target_kcal = int(round(float(stored_kcal)))
        elif eff_kcal is not None:
            target_kcal = int(eff_kcal)
        else:
            target_kcal = int(nut["target_kcal"]) if isinstance(nut, dict) else None
        hint = (
            "用大白话回复：每日大概总消耗、建议热量区间、目标蛋白克数；"
            "只挑 2 个核心数字。"
        )
    eff_pro = merged.get("protein_target_g")
    stored_pro = getattr(profile, "protein_target_g", None) if profile else None
    if is_custom and eff_pro is not None:
        protein_g = int(eff_pro)
    elif stored_pro is not None:
        protein_g = int(round(float(stored_pro)))
    elif eff_pro is not None:
        protein_g = int(eff_pro)
    else:
        protein_g = int(nut["protein_g"]) if isinstance(nut, dict) else None
    return {
        "ok": True,
        "ready": True,
        "is_custom": is_custom,
        "missing_fields": [],
        "bmr_kcal": bmr,
        "daily_burn_kcal": burn,
        "suggested_kcal_range": {"low": cut_low, "high": cut_high} if cut_low and cut_high else None,
        "target_kcal": target_kcal,
        "protein_g": protein_g,
        "carbs_g": merged.get("carbs_target_g"),
        "fat_g": merged.get("fat_target_g"),
        "water_target_ml": merged.get("water_target_ml"),
        "effective_goal": effective_goal,
        "hint": hint,
    }


def tool_nutrition_get_day_overview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """聚合读工具：一次拿齐目标、今日已吃、剩余热量/碳蛋脂、昨日记录、饮水、今日训练轻摘要、常吃组合与最近吃过。"""
    from app.brain.nutrition_agent import build_day_overview_payload

    include_7d = args.get("include_recent_7d", True) is not False
    try:
        range_days = int(args.get("range_days") or 7)
    except (TypeError, ValueError):
        range_days = 7
    if range_days not in (7, 30):
        range_days = 7
    return build_day_overview_payload(
        ctx.session,
        ctx.profile,
        include_recent_7d=include_7d,
        range_days=range_days,
    )


def tool_nutrition_lookup_foods(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """只读查询本地食物库每 100g 数值与日常份量换算（DB 为主，内存评测空表回退种子）。"""
    from app.brain.nutrition_agent import lookup_foods_for_agent

    query = str(args.get("query") or args.get("name") or "").strip()
    queries = args.get("queries")
    limit = int(args.get("limit") or 6)
    category = str(args.get("category") or "").strip() or None
    if isinstance(queries, list) and queries:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for q_raw in queries[:8]:
            qs = str(q_raw or "").strip()
            if not qs:
                continue
            grouped[qs] = lookup_foods_for_agent(ctx.session, qs, limit=min(limit, 5), category=category)
        return {"ok": True, "results_by_query": grouped}
    hits = lookup_foods_for_agent(ctx.session, query, limit=limit, category=category)
    return {
        "ok": True,
        "query": query,
        "count": len(hits),
        "items": hits,
        "hint": (
            "未命中本地食物库时可直接用常识约估并标 is_estimated=true，绝不拒记。"
            if not hits
            else "提交卡片时尽量带上命中的 food_id，后端会自动按国标每 100g × 克重校准。"
        ),
    }


def _compose_nutrition_card_text(
    raw_text: str,
    totals: dict[str, Any],
    *,
    is_draft: bool,
) -> str:
    """方案 A：确定性总计归代码，人话说明归 LLM，确保正文与卡片数字 100% 一致（库内外通用）。"""
    kcal_i = round(float(totals.get("total_kcal") or 0.0))
    pro_f = round(float(totals.get("total_protein_g") or 0.0), 1)
    pro_s = f"{pro_f:g}"
    est_mark = "（含约估）" if totals.get("has_estimated") else ""
    truth_line = f"合计约 **{kcal_i} 大卡** · 蛋白 **{pro_s}g**{est_mark}。"
    body = (raw_text or "").strip()
    if not body:
        return f"{truth_line}核对没问题点下方卡片入账。" if is_draft else f"帮你配好了，{truth_line}"
    if str(kcal_i) in body and pro_s in body:
        return body
    return f"{truth_line}{body}"


def tool_nutrition_create_meal_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """提交 `meal_draft` 记餐确认卡（不写库；由前端确认按钮走 HTTP 入账）。"""
    from app.brain.nutrition_agent import (
        MEAL_TYPES,
        build_meal_draft_card,
        ground_nutrition_items,
    )

    raw_items = args.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        return {"ok": False, "error": "items 不能为空"}
    raw_mt = str(args.get("meal_type") or "").strip()
    meal_type = raw_mt if raw_mt in MEAL_TYPES else "lunch"
    raw_offset = args.get("target_date_offset")
    try:
        offset = int(raw_offset) if raw_offset is not None else 0
    except (TypeError, ValueError):
        offset = 0
    if offset not in (0, -1):
        return {"ok": False, "error": "target_date_offset 只能是 0（今日）或 -1（昨日）"}

    # 记餐草稿单卡同餐次，统一对齐条目 meal_type 与卡片餐次一致，防模型单条误填串餐次
    normalized_raw = [
        {**it, "meal_type": meal_type} if isinstance(it, dict) else it
        for it in raw_items
    ]
    grounded, errors = ground_nutrition_items(ctx.session, normalized_raw, default_meal_type=meal_type)
    if errors:
        return {"ok": False, "error": "；".join(errors)}
    photo_url = str(args.get("photo_url") or "").strip() or None
    card = build_meal_draft_card(
        grounded,
        meal_type=meal_type,
        target_date_offset=offset,
        photo_url=photo_url,
        title=str(args.get("title") or "").strip() or None,
    )
    totals = card["meta"]
    return {
        "ok": True,
        "plan": {
            "text": _compose_nutrition_card_text(str(args.get("text") or ""), totals, is_draft=True),
            "card": card,
        },
        "totals": {
            "total_kcal": totals["total_kcal"],
            "total_protein_g": totals["total_protein_g"],
            "total_carb_g": totals["total_carb_g"],
            "total_fat_g": totals["total_fat_g"],
        },
    }


def tool_nutrition_create_meal_plan(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """提交 `meal_plan` 当日搭配建议卡（不写库；仅排当天/剩余餐次）。"""
    from app.brain.nutrition_agent import (
        build_meal_plan_card,
        ground_nutrition_items,
    )

    raw_items = args.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        return {"ok": False, "error": "items 不能为空"}
    grounded, errors = ground_nutrition_items(ctx.session, raw_items)
    if errors:
        return {"ok": False, "error": "；".join(errors)}
    card = build_meal_plan_card(
        grounded,
        title=str(args.get("title") or "").strip() or None,
        summary=str(args.get("summary") or "").strip() or None,
    )
    totals = card["meta"]
    return {
        "ok": True,
        "plan": {
            "text": _compose_nutrition_card_text(str(args.get("text") or ""), totals, is_draft=False),
            "card": card,
        },
        "totals": {
            "total_kcal": totals["total_kcal"],
            "total_protein_g": totals["total_protein_g"],
            "total_carb_g": totals["total_carb_g"],
            "total_fat_g": totals["total_fat_g"],
        },
    }


_PLAN_ALL_SCENES: frozenset[SceneName] = frozenset({"plan_fresh", "plan_switch", "plan_revise"})
_READ_HIST_SCENES: frozenset[SceneName] = frozenset({"plan_fresh", "plan_switch", "analysis"})
_CHAT_READ_SCENES: frozenset[SceneName] = frozenset({"chat", "multi", "recommend", "nutrition"})
_RECOMMEND_SCENES: frozenset[SceneName] = frozenset({"recommend", "multi"})
_NUTRITION_SCENES: frozenset[SceneName] = frozenset({"nutrition", "multi", "chat"})
_KNOWLEDGE_SCENES: frozenset[SceneName] = frozenset({"chat", "multi"})
_MULTI_CATALOG_SCENES: frozenset[SceneName] = frozenset(
    {"plan_fresh", "plan_switch", "plan_revise", "chat", "recommend", "multi"}
)

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="catalog_search_exercises",
        domain="catalog",
        risk="read",
        scenes=_MULTI_CATALOG_SCENES,
        handler=tool_catalog_search_exercises,
        schema={
            "type": "function",
            "function": {
                "name": "catalog_search_exercises",
                "description": (
                    "从动作库检索候选动作（已自动过滤长期伤病与本场不适高危动作）。"
                    "减脂/燃脂场景可传 modality=['有氧','HIIT'] 检索燃脂友好动作。"
                    "【何时调用】全新排课、换部位整套重排、局部替换/新增动作前，或无减脂模板时挑选 3~4 个新手燃脂动作参考。"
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
                            "description": "课型过滤：抗阻/有氧/HIIT/灵活性（与 modality 等价）",
                        },
                        "modality": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "课型过滤别名，如 ['有氧','HIIT']；与 modalities 等价",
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
        name="catalog_lookup_knowledge",
        domain="knowledge",
        risk="read",
        scenes=_KNOWLEDGE_SCENES,
        handler=tool_catalog_lookup_knowledge,
        schema={
            "type": "function",
            "function": {
                "name": "catalog_lookup_knowledge",
                "description": (
                    "查询动作发力肌群、要点与媒体信息。"
                    "【何时调用】学员问动作怎么做/练哪里/要点，或需要核对动作知识时。"
                    "【何时禁用】明确排课定负荷时优先 catalog_search_exercises；单场分析禁用以防跑偏。"
                    "命中多条近似候选时只返回列表，由你决定是否自然追问，禁止暴露内部检索过程。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "动作名或问题关键词，如『杠铃卧推怎么做』",
                        },
                        "name": {
                            "type": "string",
                            "description": "动作名别名参数，与 query 等价",
                        },
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="plan_recommend_templates",
        domain="plan_lib",
        risk="read",
        scenes=_RECOMMEND_SCENES,
        handler=tool_plan_recommend_templates,
        schema={
            "type": "function",
            "function": {
                "name": "plan_recommend_templates",
                "description": (
                    "检索已发布可跟计划模板；按计划实质（goal_tags/audience/level/分化/器械）挑选。"
                    "明确减脂时只返回 goal_tags 含减脂或标题实质命中的模板。"
                    "返回字段含 goal_tags、audience、level_label、days_per_week、muscle_tags、"
                    "gear_tags、split_summary（scene_tag 仅展示参考，不作硬过滤）。"
                    "【何时调用】学员要成品计划/长期安排，或减脂荐模板时。"
                    "【何时禁用】已明确点部位要排今日课时改用 catalog_search_exercises + draft_create。"
                    "无减脂模板时返回 matched=false 与中性 hint（勿向用户说模板库暂无）；"
                    "按 hint 结合本场目标/画像器械/本轮意愿自主搜动作，勿锁死只搜有氧+HIIT。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "goal": {
                            "type": "string",
                            "description": "目标过滤，如『减脂』『增肌』",
                        },
                        "goal_tags": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "实质目标偏好，如增肌/减脂/力量/塑形/体能恢复",
                        },
                        "audience": {
                            "type": "string",
                            "description": "适用人群偏好：通用/女性优先/男性优先",
                        },
                        "query": {"type": "string", "description": "用户原话或检索关键词"},
                        "muscles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "部位过滤",
                        },
                        "scene_tag": {
                            "type": "string",
                            "description": "兼容旧参数；仅映射实质偏好，不做硬过滤",
                        },
                        "limit": {"type": "integer", "description": "最多返回套数，默认 3"},
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="nutrition_get_daily_targets",
        domain="nutrition",
        risk="read",
        scenes=_NUTRITION_SCENES,
        handler=tool_nutrition_get_daily_targets,
        schema={
            "type": "function",
            "function": {
                "name": "nutrition_get_daily_targets",
                "description": (
                    "按学员档案计算每日大概总消耗、建议热量区间与目标蛋白克数（同步读取手动覆写目标）。"
                    "本轮 goal=减脂 且档案长期目标非减脂时，按总消耗扣 300～500 缺口，不用增肌盈余热量。"
                    "【何时调用】学员问热量/蛋白目标、极端节食劝阻需要安全参考数字时。"
                    "【何时禁用】纯训练动作要领/排课问题不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "goal": {
                            "type": "string",
                            "description": "本轮目标参考，如『减脂』；优先于档案长期目标；可不填",
                        },
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="nutrition_get_day_overview",
        domain="nutrition",
        risk="read",
        scenes=frozenset({"nutrition", "multi", "analysis"}),
        handler=tool_nutrition_get_day_overview,
        schema={
            "type": "function",
            "function": {
                "name": "nutrition_get_day_overview",
                "description": (
                    "【聚合读】一次拿齐：生效目标（含手动覆写）、今日已吃明细、后端精确算好的剩余热量/碳蛋脂、"
                    "昨日记录（含 has_records 标记）、饮水、今日训练轻摘要、用户个人常吃/食谱（presets）、"
                    "最近吃过 Top 10、长期忌口（avoid_foods）与近 7 天均值；查近 30 天时额外返回 recent_30d。"
                    "【何时调用】回答「今天还能吃多少/蛋白还差多少/昨天吃了多少」、配今日/剩余餐次前，"
                    "或查近 7 天/30 天饮食热量与蛋白执行情况并结合训练复盘时调用 1 次即可（月度/30 天传 range_days=30）。"
                    "【何时禁用】纯训练问题不要调用；单场运动消耗不叠加回今日可吃热量；未调用前勿断言「没有饮食记录」。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "include_recent_7d": {
                            "type": "boolean",
                            "description": "是否同时返回近 7 天记录天数与均值，默认 true（兼容旧调用）",
                        },
                        "range_days": {
                            "type": "integer",
                            "description": "汇总窗口：7（默认）或 30；传 30 时额外返回 recent_30d（记录天数/日均宏量/达标天数/总计）",
                            "enum": [7, 30],
                        },
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="nutrition_lookup_foods",
        domain="nutrition",
        risk="read",
        scenes=frozenset({"nutrition", "multi"}),
        handler=tool_nutrition_lookup_foods,
        schema={
            "type": "function",
            "function": {
                "name": "nutrition_lookup_foods",
                "description": (
                    "按食材名查询本地食物库每 100g 热量/蛋白/碳水/脂肪/纤维/GI 及日常份量单位（servings）。"
                    "支持传单个 query 或批量 queries 数组一次查多味食材。"
                    "【何时调用】记餐或配餐前查锚点数值；命中库返回 food_id 供交卷精准校准。"
                    "【何时禁用】库外品牌奶茶/外卖未命中时直接用常识约估并标 is_estimated=true，绝不拒记。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "单个食材关键词，如『鸡胸肉』"},
                        "queries": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "批量食材关键词，如 ['鸡胸肉','米饭','卤蛋']",
                        },
                        "limit": {"type": "integer", "description": "每词返回上限，默认 6"},
                    },
                },
            },
        },
    ),
    ToolSpec(
        name="nutrition_create_meal_draft",
        domain="nutrition",
        risk="draft",
        scenes=frozenset({"nutrition"}),
        handler=tool_nutrition_create_meal_draft,
        schema={
            "type": "function",
            "function": {
                "name": "nutrition_create_meal_draft",
                "description": (
                    "提交 `meal_draft` 记餐确认卡（不写库，由用户点卡上按钮入账）。"
                    "【何时调用】仅限用户明确已吃/已喝要记餐、补记昨日、或修正上一轮刚报的那顿饭。"
                    "命中食物库传 food_id 由后端按国标每 100g × 克重校准；库外品牌/外卖直接填常识约估 kcal/碳蛋脂并标 is_estimated=true。"
                    "【何时禁用】纯问热量/能不能吃/问明天吃啥/要求配餐时严禁调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "干脆精炼的确认文案（只说明食物明细/修改点和提示点卡片入账；不要自己口算整顿总热量与蛋白数字，后端会自动附上与卡片一致的校准总计）"},
                        "title": {"type": "string", "description": "可选卡片标题，如『今日午餐记餐』『昨日晚餐补记』"},
                        "target_date_offset": {
                            "type": "integer",
                            "enum": [0, -1],
                            "description": "0=今日（默认），-1=昨日（昨晚/昨天补记必传 -1）",
                        },
                        "meal_type": {
                            "type": "string",
                            "enum": ["breakfast", "lunch", "dinner", "snack"],
                            "description": "餐次枚举",
                        },
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "food_id": {"type": "integer", "description": "若命中本地食物库则填 food_id"},
                                    "food_name": {"type": "string", "description": "食材/菜品中文名"},
                                    "grams": {"type": "number", "description": "克重（精确给了就精确填；一碗米饭/两个鸡蛋等按常识折克；液态饮品底层仍用此数值，展示单位见 display_unit）"},
                                    "display_unit": {
                                        "type": "string",
                                        "enum": ["g", "ml"],
                                        "description": "展示单位；库外约估饮品/奶茶/拿铁/果汁/汤填 ml，固体/蛋白粉填 g 或不传",
                                    },
                                    "kcal": {"type": "number", "description": "该份热量 kcal（库外约估必填）"},
                                    "protein_g": {"type": "number", "description": "该份蛋白质 g"},
                                    "carb_g": {"type": "number", "description": "该份碳水 g"},
                                    "fat_g": {"type": "number", "description": "该份脂肪 g"},
                                    "is_estimated": {"type": "boolean", "description": "库外约估填 true"},
                                },
                                "required": ["food_name", "grams"],
                            },
                        },
                    },
                    "required": ["text", "meal_type", "items"],
                },
            },
        },
    ),
    ToolSpec(
        name="nutrition_create_meal_plan",
        domain="nutrition",
        risk="draft",
        scenes=frozenset({"nutrition"}),
        handler=tool_nutrition_create_meal_plan,
        schema={
            "type": "function",
            "function": {
                "name": "nutrition_create_meal_plan",
                "description": (
                    "提交 `meal_plan` 当日搭配建议卡（不写库，供用户一键记入今日或存进我的食谱）。"
                    "【何时调用】用户明确要求安排今天的餐食或剩余餐次搭配（如『今天练完背晚上吃啥帮我配』『安排今天减脂一日三餐』）。"
                    "必须严守：严禁出现用户长期忌口（avoid_foods）、整日三餐总热量严禁显著低于基础代谢；"
                    "优先只排今日未吃/剩余餐次，但用户明确坚持要方案时仍可给清淡收口或轻量加餐（勿因已吃餐次硬拒）。"
                    "【何时禁用】用户说已吃了要记餐、纯问热量/能不能吃、问明天吃啥、或要求极端节食时严禁调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "简短搭配说明（说明搭配思路、避开的忌口或练后恢复要点，不逐行抄卡片，也不要自己口算总热量/总蛋白数字，后端会自动附上校准总计）"},
                        "title": {"type": "string", "description": "卡片标题，如『练后晚餐搭配』『今日减脂三餐』"},
                        "summary": {"type": "string", "description": "可选一句摘要"},
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "meal_type": {
                                        "type": "string",
                                        "enum": ["breakfast", "lunch", "dinner", "snack"],
                                    },
                                    "food_id": {"type": "integer", "description": "若命中本地食物库则填 food_id"},
                                    "food_name": {"type": "string", "description": "食材/菜品中文名"},
                                    "grams": {"type": "number", "description": "克重（液态饮品底层仍用此数值，展示单位见 display_unit）"},
                                    "display_unit": {
                                        "type": "string",
                                        "enum": ["g", "ml"],
                                        "description": "展示单位；库外约估饮品/奶茶/拿铁/果汁/汤填 ml，固体/蛋白粉填 g 或不传",
                                    },
                                    "kcal": {"type": "number", "description": "该份热量 kcal"},
                                    "protein_g": {"type": "number", "description": "该份蛋白质 g"},
                                    "carb_g": {"type": "number", "description": "该份碳水 g"},
                                    "fat_g": {"type": "number", "description": "该份脂肪 g"},
                                    "is_estimated": {"type": "boolean"},
                                },
                                "required": ["meal_type", "food_name", "grams"],
                            },
                        },
                    },
                    "required": ["text", "items"],
                },
            },
        },
    ),
    ToolSpec(
        name="history_get_exercise_stats",
        domain="history",
        risk="read",
        scenes=frozenset({"plan_fresh", "plan_switch", "plan_revise", "analysis", "chat", "multi"}),
        handler=tool_history_get_exercise_stats,
        schema={
            "type": "function",
            "function": {
                "name": "history_get_exercise_stats",
                "description": (
                    "查询学员历史训练【聚合统计】（最近一次重量/次数、历史最佳重量、估算 1RM、近期体感与趋势）。"
                    "【何时调用】排课定重量前、分析进步瓶颈，或用户点名问某动作上次多重时调用。"
                    "【按动作名】用户问「上次杠铃卧推多重」时，传 names=['杠铃卧推']（或 exercise_name）；"
                    "可与本堂排课部位不同（如本堂练背、仍可查胸推），不要被本堂 muscles 挡住。"
                    "【按部位】未点名动作时再按 muscles 过滤；未传 names 时默认跟本堂部位。"
                    "【何时禁用】只需看逐组原始衰减细节时改用 history_get_recent_sets；纯删项或只改组数时不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "names": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "按动作名精确/模糊查，如 ['杠铃卧推']；与本堂排课部位可不同",
                        },
                        "exercise_name": {
                            "type": "string",
                            "description": "单个动作名（等同 names=[该名]）",
                        },
                        "muscles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "按目标部位过滤，如 ['胸']；有 names 时可选；无 names 时默认跟本堂部位",
                        },
                        "modalities": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "课型过滤：抗阻/有氧/HIIT/灵活性；有 names 时默认不过滤，否则跟本堂意图",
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
        scenes=frozenset({"plan_fresh", "plan_switch", "analysis", "chat", "multi"}),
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
        scenes=frozenset({"plan_fresh", "plan_switch", "multi"}),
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
        scenes=frozenset({"plan_revise", "multi"}),
        handler=tool_draft_patch,
        schema={
            "type": "function",
            "function": {
                "name": "draft_patch",
                "description": (
                    "在「当前屏幕已有草稿」上原地做局部微调（删除/替换/新增/改组数）并直接结束排课，"
                    "自动保留原标题与未改动动作顺序；未改动项保留既有重量。"
                    "replace 换成新动作时不会沿用原动作重量：请结合新动作器械与学员水平显式填写合理 weight"
                    "（用户指定保持原重则显式传原值；无历史且不好估时可省略留空）。"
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
                                    "weight": {
                                        "type": "number",
                                        "description": (
                                            "新建议重量 kg。"
                                            "replace 换动作时未传则清空旧重量，不会静默继承；"
                                            "用户要求保持原重或你已估出合理负荷时请显式传入。"
                                        ),
                                    },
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

# 注册表命名前缀（域 + 动作）；单测与文档对齐用
TOOL_NAME_PREFIXES = ("catalog_", "history_", "draft_", "plan_", "nutrition_")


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
    """按场景动态装配最小工具包（含纯删/改组微调极致裁剪与多意图并集裁剪）。"""
    specs = [spec for spec in TOOL_SPECS if scene in spec.scenes]
    if scene == "plan_revise" and ctx is not None and _is_pure_draft_tweak(ctx):
        specs = [spec for spec in specs if spec.name == "draft_patch"]
        return specs
    if scene == "analysis":
        # 物理红线：分析模式永不开放草稿工具
        specs = [spec for spec in specs if spec.risk == "read" and spec.domain != "draft"]
        # 纯训练分析零营养工具；仅当意图含 nutrition 能力或 domain=nutrition 时放行只读 overview
        allow_nutrition = False
        if ctx is not None:
            params = ctx.intent.params or {}
            caps = set(params.get("capabilities") or [])
            allow_nutrition = "nutrition" in caps or params.get("domain") == "nutrition"
        if not allow_nutrition:
            specs = [spec for spec in specs if spec.domain != "nutrition"]
        else:
            specs = [
                spec
                for spec in specs
                if spec.domain != "nutrition" or spec.name == "nutrition_get_day_overview"
            ]
        return specs
    if scene == "nutrition" and ctx is not None:
        # 意图物理锁：防乱弹卡（纯问热量/查数/问明天/安全劝阻均屏蔽双交卷工具）
        nmode = ctx.nutrition_mode or "qa_or_recall"
        if nmode == "log_meal":
            specs = [
                s
                for s in specs
                if s.name in ("nutrition_lookup_foods", "nutrition_get_day_overview", "nutrition_create_meal_draft")
            ]
        elif nmode == "plan_meal":
            specs = [
                s
                for s in specs
                if s.name
                in (
                    "nutrition_get_day_overview",
                    "nutrition_lookup_foods",
                    "nutrition_get_daily_targets",
                    "nutrition_create_meal_plan",
                )
            ]
        elif nmode == "safety_block":
            specs = [s for s in specs if s.name == "nutrition_get_daily_targets"]
        else:
            # qa_or_recall：双交卷工具物理屏蔽
            specs = [s for s in specs if s.risk == "read" and s.domain == "nutrition"]
        return specs
    if scene == "multi" and ctx is not None:
        caps = set((ctx.intent.params or {}).get("capabilities") or [])
        # 多意图按能力并集再裁一刀，避免无排课诉求时误开放 draft_create
        allow_draft = "plan" in caps or (ctx.intent.params or {}).get("topic") == "plan"
        if not allow_draft:
            specs = [spec for spec in specs if spec.domain != "draft"]
        elif ctx.draft_items and _is_pure_draft_tweak(ctx):
            specs = [spec for spec in specs if spec.name == "draft_patch"]
        # 无荐模板诉求时收掉 plan_recommend_templates
        if "recommend" not in caps and (ctx.intent.params or {}).get("plan_kind") != "recommend_plan":
            specs = [spec for spec in specs if spec.name != "plan_recommend_templates"]
        # 无营养诉求时收掉全部 nutrition 工具；有营养诉求时 multi 也仅开放 read（避免乱弹餐食卡）
        if "nutrition" not in caps and (ctx.intent.params or {}).get("domain") != "nutrition":
            specs = [spec for spec in specs if spec.domain != "nutrition"]
        else:
            specs = [spec for spec in specs if not (spec.domain == "nutrition" and spec.risk != "read")]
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
    started = time.perf_counter()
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
    ok = result.get("ok") is not False
    error_kind = "none"
    if not ok:
        err = str(result.get("error") or "")
        error_kind = "invalid_args" if ("禁止" in err or err.startswith("unknown tool")) else "runtime_error"
    ctx.tool_trace.append(
        {
            "tool": name,
            "tool_name": name,
            "args": payload,
            "result_keys": list(result.keys()),
            "ok": ok,
            "error_kind": error_kind,
            "reject_reason": "",
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
    )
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
    nutrition_mode: str | None = None,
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
    from app.brain.memory_context import build_today_done_snapshot

    return ToolContext(
        session=session,
        profile=profile,
        intent=intent,
        injuries=injuries,
        avoid=avoid,
        allow_exercises=[str(x) for x in (allow_exercises or []) if x],
        draft_title=draft_title,
        draft_items=norm_draft,
        today_done=build_today_done_snapshot(session),
        nutrition_mode=nutrition_mode,
    )

"""Admin catalog queries for A1 read-only browsing."""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import and_, or_
from sqlmodel import Session, col, func, select

from app.models import (
    AiOpsMissState,
    Exercise,
    ExerciseAlias,
    ExerciseMedia,
    FeedbackEvent,
    PlanBlock,
    PlanExercise,
    PlanTemplate,
    StudioTask,
)
from app.taxonomy import CANONICAL_MUSCLES, expand_gear_filter

MUSCLES = CANONICAL_MUSCLES
MEDIA_ROLES = ("start", "end", "demo", "highlight_video", "tip")
MediaState = Literal["none", "frames_only", "has_dynamic", "complete"]


def media_url(path: str | None) -> str | None:
    """Normalize stored media path to a public URL.

    DB / storage usually already stores ``/static/...`` (see ``save_public_asset``).
    Do **not** strip the leading slash before checking ``/static/`` — that used to
    double-prefix into ``/static/exercises/static/exercises/...`` and break H5.
    """
    if not path:
        return None
    p = path.replace("\\", "/").strip()
    if p.startswith(("http://", "https://")):
        return p
    if p.startswith("static/"):
        return f"/{p}"
    if p.startswith("/static/"):
        return p
    return f"/static/exercises/{p.lstrip('/')}"


def _published_media_by_exercise(
    session: Session, exercise_ids: list[str]
) -> dict[str, dict[str, ExerciseMedia]]:
    if not exercise_ids:
        return {}
    rows = session.exec(
        select(ExerciseMedia).where(
            col(ExerciseMedia.exercise_id).in_(exercise_ids),
            ExerciseMedia.status == "published",
        )
    ).all()
    out: dict[str, dict[str, ExerciseMedia]] = {}
    for row in rows:
        out.setdefault(row.exercise_id, {})[row.role] = row
    return out


def _aliases_by_exercise(session: Session, exercise_ids: list[str]) -> dict[str, list[str]]:
    if not exercise_ids:
        return {}
    rows = session.exec(
        select(ExerciseAlias).where(
            col(ExerciseAlias.exercise_id).in_(exercise_ids),
            ExerciseAlias.status == "published",
        )
    ).all()
    out: dict[str, list[str]] = {}
    for row in rows:
        out.setdefault(row.exercise_id, []).append(row.alias)
    return out


def _slot_flags(media_map: dict[str, ExerciseMedia]) -> dict[str, bool]:
    return {role: role in media_map for role in MEDIA_ROLES}


def _media_state(flags: dict[str, bool]) -> str:
    has_frame = flags.get("start") or flags.get("end")
    has_dynamic = flags.get("demo") or flags.get("highlight_video") or flags.get("tip")
    if flags.get("start") and flags.get("end") and flags.get("demo") and flags.get("highlight_video") and flags.get("tip"):
        return "complete"
    if has_dynamic:
        return "has_dynamic"
    if has_frame:
        return "frames_only"
    # also treat image_start path-only as frames via caller
    return "none"


def _top_risk(joint_stress: dict[str, Any] | None) -> dict[str, str] | None:
    if not joint_stress:
        return None
    rank = {"high": 3, "medium": 2, "low": 1}
    best_joint = None
    best_level = None
    best_score = 0
    for joint, level in joint_stress.items():
        score = rank.get(str(level), 0)
        if score > best_score:
            best_score = score
            best_joint = str(joint)
            best_level = str(level)
    if not best_joint:
        return None
    label = {
        "waist": "腰",
        "knee": "膝",
        "shoulder": "肩",
        "wrist": "腕",
        "elbow": "肘",
    }.get(best_joint, best_joint)
    level_zh = {"low": "低", "medium": "中", "high": "高"}.get(best_level or "", best_level or "")
    return {"joint": best_joint, "joint_zh": label, "level": best_level or "", "label": f"{label} {level_zh}"}


def exercise_list_item(
    ex: Exercise,
    *,
    aliases: list[str],
    media_map: dict[str, ExerciseMedia],
) -> dict[str, Any]:
    # Prefer start/end frames, then demo/tip stills for list thumbnails
    thumb = None
    for role in ("start", "end", "demo", "tip", "highlight_video"):
        row = media_map.get(role)
        if row and row.url:
            thumb = media_url(row.url)
            break
    if not thumb:
        thumb = media_url(ex.image_start) or media_url(ex.image_end)
    flags = _slot_flags(media_map)
    if not flags["start"] and ex.image_start:
        flags["start"] = True
    if not flags["end"] and ex.image_end:
        flags["end"] = True
    state = _media_state(flags)
    enriched = bool(ex.coach_core and (ex.cues_zh or (ex.instructions_zh and len(ex.instructions_zh) >= 4)))
    is_female = bool((ex.variant_of or "").strip())
    has_female = bool((ex.female_variant or "").strip()) and not is_female
    secondary = _secondary_muscles_of(ex)
    return {
        "id": ex.id,
        "name_zh": ex.name_zh,
        "name_en": ex.name_en,
        "fdb_id": ex.fdb_id,
        "muscle": ex.muscle,
        "sub_region": ex.sub_region,
        "movement_pattern": ex.movement_pattern,
        "gear": ex.gear,
        "modality": ex.modality,
        "coach_core": ex.coach_core,
        "needs_review": bool(ex.needs_review),
        "is_valid_exercise": bool(ex.is_valid_exercise),
        "secondary_muscles": secondary,
        "slot_roles": list(ex.slot_roles or []),
        "aliases": aliases[:6],
        "thumb_url": thumb,
        "slots": flags,
        "has_demo": bool(flags.get("demo")),
        "has_highlight": bool(flags.get("highlight_video")),
        "media_state": state,
        "risk": _top_risk(ex.joint_stress if isinstance(ex.joint_stress, dict) else None),
        "enriched": enriched,
        "is_female_variant": is_female,
        "has_female_variant": has_female,
        "female_variant": (ex.female_variant or None) if has_female else None,
        "variant_of": (ex.variant_of or None) if is_female else None,
        "updated_at": ex.updated_at.isoformat() if ex.updated_at else None,
    }


def _secondary_muscles_of(ex: Exercise) -> list[str]:
    """Extract secondary muscles excluding primary muscle (prefers roles then secondary_muscles)."""
    primary = (ex.muscle or "").strip()
    out: list[str] = []
    muscle_set = set(CANONICAL_MUSCLES)
    for r in ex.roles or []:
        m = str(r or "").strip()
        if m in muscle_set and m != primary and m not in out:
            out.append(m)
    if out:
        return out
    from app.brain.knowledge import TARGET_ZH

    for item in ex.secondary_muscles or []:
        raw = str(item or "").strip()
        if not raw:
            continue
        mapped = raw if raw in muscle_set else TARGET_ZH.get(raw.lower(), "")
        if mapped and mapped in muscle_set and mapped != primary and mapped not in out:
            out.append(mapped)
    return out


def build_overview(session: Session) -> dict[str, Any]:
    all_rows = session.exec(select(Exercise)).all()
    total = len(all_rows)
    valid_rows = [ex for ex in all_rows if ex.is_valid_exercise]
    core_rows = [ex for ex in valid_rows if ex.coach_core]
    coach_core = len(core_rows)
    needs_review = sum(1 for ex in valid_rows if ex.needs_review)

    all_media_maps = _published_media_by_exercise(session, [ex.id for ex in valid_rows])
    active_rows: list[Exercise] = []
    core_with_demo = 0
    core_with_media = 0
    active_catalog_count = 0
    enriched_core = 0
    with_start = 0
    for ex in valid_rows:
        flags = _slot_flags(all_media_maps.get(ex.id, {}))
        has_start = bool(flags["start"] or ex.image_start)
        if has_start:
            with_start += 1
        has_published_media = bool(all_media_maps.get(ex.id))
        has_any_media = has_start or bool(
            flags["end"] or ex.image_end or flags["demo"] or flags["highlight_video"]
        )
        # 与 C 端 list_public_exercises 默认可见池对齐：精选核心 或 有图/媒体
        if ex.coach_core or has_start or has_published_media:
            active_catalog_count += 1
        if ex.coach_core or has_any_media or (ex.text_source or "") == "admin_create":
            active_rows.append(ex)
        if ex.coach_core:
            if has_start or has_published_media:
                core_with_media += 1
            if flags.get("demo"):
                core_with_demo += 1
            if ex.cues_zh:
                enriched_core += 1

    # 已发布计划动作覆盖情况
    pub_plan_ids = set(
        session.exec(select(PlanTemplate.id).where(PlanTemplate.is_published.is_(True))).all()
    )
    pub_block_ids = (
        set(
            session.exec(
                select(PlanBlock.id).where(col(PlanBlock.template_id).in_(pub_plan_ids))
            ).all()
        )
        if pub_plan_ids
        else set()
    )
    pub_plan_rows = (
        list(
            session.exec(
                select(PlanExercise).where(col(PlanExercise.block_id).in_(pub_block_ids))
            ).all()
        )
        if pub_block_ids
        else []
    )
    plan_ref_counts: dict[str, int] = {}
    plan_rows_missing_demo = 0
    for pe in pub_plan_rows:
        if pe.exercise_id:
            plan_ref_counts[pe.exercise_id] = plan_ref_counts.get(pe.exercise_id, 0) + 1
            mmap = all_media_maps.get(pe.exercise_id, {})
            has_sku_demo = bool(mmap.get("demo") or mmap.get("highlight_video"))
            if not pe.demo_url and not has_sku_demo:
                plan_rows_missing_demo += 1

    # AI Ops & 内容工坊状态
    from app.services.ai_ops_service import list_missed_queries

    try:
        pending_misses = len(list_missed_queries(session, status="pending"))
    except Exception:
        pending_misses = 0
    pending_feedbacks = int(
        session.exec(
            select(func.count())
            .select_from(FeedbackEvent)
            .where(FeedbackEvent.rating == "down", FeedbackEvent.export_status == "pending")
        ).one()
        or 0
    )
    studio_tasks = session.exec(select(StudioTask)).all()
    studio_processing = sum(
        1 for t in studio_tasks if t.status in ("queued", "downloading", "transcribing", "parsing")
    )
    studio_ready = sum(
        1 for t in studio_tasks if t.status == "done" and t.review_state != "published"
    )

    # 8 大部位 × H5 可用度矩阵（看精选正式动作，不拿 4000+ 生肉稀释）
    coverage: list[dict[str, Any]] = []
    for muscle in MUSCLES:
        group = [ex for ex in core_rows if ex.muscle == muscle]
        active_group = [ex for ex in active_rows if ex.muscle == muscle]
        n = len(group) or 1
        demo_hit = 0
        highlight_hit = 0
        start_hit = 0
        for ex in group:
            flags = _slot_flags(all_media_maps.get(ex.id, {}))
            if flags.get("demo"):
                demo_hit += 1
            if flags.get("highlight_video"):
                highlight_hit += 1
            if flags.get("start") or ex.image_start:
                start_hit += 1
        coverage.append(
            {
                "muscle": muscle,
                "count": len(group),
                "active_count": len(active_group),
                "demo_rate": round(100.0 * demo_hit / n, 1) if group else 0.0,
                "highlight_rate": round(100.0 * highlight_hit / n, 1) if group else 0.0,
                "slots": {
                    "demo": round(100.0 * demo_hit / n, 1) if group else 0.0,
                    "highlight_video": round(100.0 * highlight_hit / n, 1) if group else 0.0,
                    "start": round(100.0 * start_hit / n, 1) if group else 0.0,
                },
            }
        )

    # H5 高优待补清单：被已发布计划引用但缺 demo，或主力缺 demo，按引用数+主力排序
    todo_candidates: list[tuple[int, Exercise]] = []
    for ex in valid_rows:
        flags = _slot_flags(all_media_maps.get(ex.id, {}))
        refs = plan_ref_counts.get(ex.id, 0)
        missing_demo = not flags.get("demo")
        missing_cues = not bool(ex.cues_zh)
        if not (refs > 0 and missing_demo) and not (ex.coach_core and (missing_demo or missing_cues)):
            continue
        score = refs * 100 + (40 if ex.coach_core else 0) + (20 if missing_demo else 0) + (10 if missing_cues else 0)
        todo_candidates.append((score, ex))
    todo_candidates.sort(key=lambda pair: (-pair[0], pair[1].name_zh))
    todo_rows = [ex for _, ex in todo_candidates[:10]]
    todo_aliases = _aliases_by_exercise(session, [ex.id for ex in todo_rows])
    priority_todos = []
    for ex in todo_rows:
        item = exercise_list_item(
            ex,
            aliases=todo_aliases.get(ex.id, []),
            media_map=all_media_maps.get(ex.id, {}),
        )
        item["plan_refs"] = plan_ref_counts.get(ex.id, 0)
        priority_todos.append(item)

    recent = session.exec(
        select(Exercise).order_by(col(Exercise.updated_at).desc()).limit(8)
    ).all()
    recent_ids = [ex.id for ex in recent]
    recent_media = _published_media_by_exercise(session, recent_ids)
    recent_aliases = _aliases_by_exercise(session, recent_ids)

    enrich_rate = round(100.0 * enriched_core / coach_core, 1) if coach_core else 0.0
    media_rate = round(100.0 * with_start / len(valid_rows), 1) if valid_rows else 0.0
    demo_core_rate = round(100.0 * core_with_demo / coach_core, 1) if coach_core else 0.0

    return {
        "totals": {
            "exercises": total,
            "active_exercises": len(active_rows),
            "coach_core": coach_core,
            "core_with_media": core_with_media,
            "core_missing_media": max(0, coach_core - core_with_media),
            "active_catalog_count": active_catalog_count,
            "core_with_demo": core_with_demo,
            "core_missing_demo": max(0, coach_core - core_with_demo),
            "demo_core_rate": demo_core_rate,
            "with_media_rate": media_rate,
            "with_image_start": with_start,
            "enrich_rate": enrich_rate,
            "enriched_core": enriched_core,
            "needs_review": needs_review,
            "media_exercise_count": len(all_media_maps),
            "plan_rows_total": len(pub_plan_rows),
            "plan_rows_missing_demo": plan_rows_missing_demo,
            "pending_misses": pending_misses,
            "pending_feedbacks": pending_feedbacks,
            "studio_processing": studio_processing,
            "studio_ready": studio_ready,
        },
        "coverage": coverage,
        "priority_todos": priority_todos,
        "recent": [
            exercise_list_item(
                ex,
                aliases=recent_aliases.get(ex.id, []),
                media_map=recent_media.get(ex.id, {}),
            )
            for ex in recent
        ],
    }


def _exercise_order(sort: str | None):
    key = (sort or "updated_desc").strip().lower()
    if key in ("name", "name_asc"):
        return col(Exercise.name_zh).asc(), col(Exercise.id).asc()
    if key in ("core", "coach_core"):
        return col(Exercise.coach_core).desc(), col(Exercise.name_zh).asc()
    # 默认：最近更新（工坊刚写入示范时最容易找到）
    return col(Exercise.updated_at).desc(), col(Exercise.id).desc()


def list_exercises(
    session: Session,
    *,
    q: str | None = None,
    muscle: str | None = None,
    sub_region: str | None = None,
    gear: str | None = None,
    movement_pattern: str | None = None,
    coach_core: bool | None = None,
    media_state: str | None = None,
    needs_review: bool | None = None,
    scope: str | None = None,
    has_demo: bool | None = None,
    sort: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    order = _exercise_order(sort)

    stmt = select(Exercise)
    filters = []
    if scope == "hidden":
        filters.append(Exercise.is_valid_exercise.is_(False))
    elif scope in ("active", "pool"):
        filters.append(Exercise.is_valid_exercise.is_(True))
    if muscle:
        filters.append(Exercise.muscle == muscle)
    if sub_region:
        # 支持多靶区入库（「肩中束、肩后束」），筛选用包含匹配
        filters.append(col(Exercise.sub_region).contains(sub_region))
    if gear:
        expanded = expand_gear_filter([gear])
        filters.append(col(Exercise.gear).in_(expanded))
    if movement_pattern:
        filters.append(Exercise.movement_pattern == movement_pattern)
    if coach_core is not None:
        filters.append(Exercise.coach_core.is_(coach_core))
    if needs_review is not None:
        filters.append(Exercise.needs_review.is_(needs_review))

    q_norm = (q or "").strip()
    if q_norm:
        like = f"%{q_norm}%"
        alias_ids = select(ExerciseAlias.exercise_id).where(
            or_(
                col(ExerciseAlias.alias).ilike(like),
                col(ExerciseAlias.alias).contains(q_norm),
            )
        )
        filters.append(
            or_(
                col(Exercise.id).ilike(like),
                col(Exercise.name_zh).ilike(like),
                col(Exercise.name_en).ilike(like),
                col(Exercise.fdb_id).ilike(like),
                col(Exercise.id).in_(alias_ids),
            )
        )

    if filters:
        stmt = stmt.where(and_(*filters))

    needs_post_filter = bool(media_state) or (scope in ("active", "pool")) or (has_demo is not None)
    if not needs_post_filter:
        count_stmt = select(func.count()).select_from(Exercise)
        if filters:
            count_stmt = count_stmt.where(and_(*filters))
        total = int(session.exec(count_stmt).one() or 0)
        rows = session.exec(
            stmt.order_by(*order)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    else:
        rows_all = session.exec(stmt.order_by(*order)).all()
        ids = [ex.id for ex in rows_all]
        media_maps = _published_media_by_exercise(session, ids)
        filtered: list[Exercise] = []
        for ex in rows_all:
            flags = _slot_flags(media_maps.get(ex.id, {}))
            if not flags["start"] and ex.image_start:
                flags["start"] = True
            if not flags["end"] and ex.image_end:
                flags["end"] = True
            has_any_media = bool(
                flags["start"] or flags["end"] or flags["demo"] or flags["highlight_video"]
            )
            is_curated = bool(ex.coach_core or has_any_media or (ex.text_source or "") == "admin_create")
            if scope == "active" and not is_curated:
                continue
            if scope == "pool" and is_curated:
                continue
            if has_demo is True and not flags.get("demo"):
                continue
            if has_demo is False and flags.get("demo"):
                continue
            if media_state and _media_state(flags) != media_state:
                continue
            filtered.append(ex)
        total = len(filtered)
        start = (page - 1) * page_size
        rows = filtered[start : start + page_size]
        media_maps = _published_media_by_exercise(session, [ex.id for ex in rows])
        aliases = _aliases_by_exercise(session, [ex.id for ex in rows])
        items = [
            exercise_list_item(ex, aliases=aliases.get(ex.id, []), media_map=media_maps.get(ex.id, {}))
            for ex in rows
        ]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
        }

    ids = [ex.id for ex in rows]
    media_maps = _published_media_by_exercise(session, ids)
    aliases = _aliases_by_exercise(session, ids)
    items = [
        exercise_list_item(ex, aliases=aliases.get(ex.id, []), media_map=media_maps.get(ex.id, {}))
        for ex in rows
    ]
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items,
    }


def get_exercise_detail(session: Session, exercise_id: str) -> dict[str, Any] | None:
    ex = session.get(Exercise, exercise_id)
    if not ex:
        return None
    media_rows = session.exec(
        select(ExerciseMedia)
        .where(ExerciseMedia.exercise_id == exercise_id)
        .order_by(col(ExerciseMedia.created_at).desc())
    ).all()
    aliases = session.exec(
        select(ExerciseAlias).where(
            ExerciseAlias.exercise_id == exercise_id,
            ExerciseAlias.status == "published",
        )
    ).all()
    published = {m.role: m for m in media_rows if m.status == "published"}
    slots = []
    for role in MEDIA_ROLES:
        m = published.get(role)
        url = media_url(m.url if m else None)
        if not url and role == "start":
            url = media_url(ex.image_start)
        if not url and role == "end":
            url = media_url(ex.image_end)
        slots.append(
            {
                "role": role,
                "url": url,
                "status": m.status if m else ("published" if url else "empty"),
                "source": m.source if m else ("seed" if url else None),
                "media_id": m.id if m else None,
            }
        )
    female_id = (ex.female_variant or "").strip() or None
    male_id = (ex.variant_of or "").strip() or None
    female_name = None
    male_name = None
    if female_id:
        linked = session.get(Exercise, female_id)
        female_name = (linked.name_zh if linked else None) or female_id
    if male_id:
        linked = session.get(Exercise, male_id)
        male_name = (linked.name_zh if linked else None) or male_id
    return {
        "id": ex.id,
        "name_zh": ex.name_zh,
        "name_en": ex.name_en,
        "fdb_id": ex.fdb_id,
        "muscle": ex.muscle,
        "sub_region": ex.sub_region,
        "movement_pattern": ex.movement_pattern,
        "gear": ex.gear,
        "modality": ex.modality,
        "roles": ex.roles or [],
        "secondary_muscles": _secondary_muscles_of(ex),
        "slot_roles": list(ex.slot_roles or []),
        "coach_core": ex.coach_core,
        "needs_review": bool(ex.needs_review),
        "is_valid_exercise": bool(ex.is_valid_exercise),
        "joint_stress": ex.joint_stress or {},
        "instructions_zh": ex.instructions_zh or [],
        "cues_zh": ex.cues_zh or [],
        "common_mistakes_zh": ex.common_mistakes_zh or [],
        "description_zh": ex.description_zh,
        "aliases": [a.alias for a in aliases],
        "slots": slots,
        "female_variant": female_id,
        "female_variant_name": female_name,
        "variant_of": male_id,
        "variant_of_name": male_name,
        "updated_at": ex.updated_at.isoformat() if ex.updated_at else None,
    }


def set_review_flag(session: Session, exercise_id: str, needs_review: bool) -> dict[str, Any] | None:
    ex = session.get(Exercise, exercise_id)
    if not ex:
        return None
    ex.needs_review = needs_review
    from app.models import utcnow

    ex.updated_at = utcnow()
    session.add(ex)
    session.commit()
    session.refresh(ex)
    return {"id": ex.id, "needs_review": bool(ex.needs_review)}

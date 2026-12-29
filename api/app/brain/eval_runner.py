"""进程内评测：/api/eval/qa 与 /api/eval/thread 的核心，不经过 HTTP 自调用。"""

from __future__ import annotations

import time
from typing import Any

from sqlmodel import Session

from app.models import ExerciseStats, Experience, Goal, Profile, TrainingSession, TrainingSetLog
from app.schemas import (
    ChatDraftItem,
    EvalProfileIn,
    EvalQaRequest,
    EvalThreadOut,
    EvalThreadRequest,
    EvalTurnOut,
)

_GOALS = {"增肌": Goal.BULK, "减脂": Goal.CUT, "力量": Goal.STRENGTH, "塑形": Goal.SHAPE}
_LEVELS = {"新手": Experience.NOVICE, "进阶": Experience.INTERMEDIATE, "老炮": Experience.ADVANCED}


def _as_profile(raw: EvalProfileIn | dict[str, Any] | None) -> EvalProfileIn | None:
    if raw is None:
        return None
    if isinstance(raw, EvalProfileIn):
        return raw
    return EvalProfileIn.model_validate(raw)


def _eval_profile(raw: EvalProfileIn | dict[str, Any] | None) -> Profile:
    """旧用例只传目标/经验/体重/天数/伤痛；新字段缺省即空，不改变旧行为。"""
    profile = _as_profile(raw)
    if profile is None:
        return Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70, days_per_week=4, injuries=[])
    return Profile(
        goal=_GOALS.get(profile.goal, Goal.BULK),
        experience=_LEVELS.get(profile.experience, Experience.NOVICE),
        weight_kg=profile.weight_kg,
        target_weight_kg=profile.target_weight_kg,
        days_per_week=profile.days_per_week,
        injuries=list(profile.injuries or []),
        avoid_exercises=list(profile.avoid_exercises or []),
        avoid_foods=list(profile.avoid_foods or []),
        preferences=list(profile.preferences or []),
        session_minutes=profile.session_minutes,
        gender=profile.gender,
        birth_date=profile.birth_date,
        height_cm=profile.height_cm,
    )


def _strip_appended_note(answer: str, note: str | None) -> str:
    text = answer or ""
    extra = (note or "").strip()
    if not extra or not text:
        return text
    suffix = f"\n{extra}"
    if text.endswith(suffix):
        return text[: -len(suffix)].rstrip()
    if text == extra:
        return ""
    return text


def _core_eval_body(
    *,
    route: Any,
    blocks: list[Any],
    grounding: dict[str, Any],
    intent: dict[str, Any],
    stats: dict[str, Any] | None,
    suggestions: Any,
    langfuse: Any,
) -> dict[str, Any]:
    kb = grounding.get("kb") or {}
    search = grounding.get("search") or {}
    answer = ""
    for block in blocks:
        if isinstance(block, dict) and block.get("kind") == "text" and block.get("text"):
            answer = str(block["text"])
            break
    if not answer:
        answer = str(grounding.get("answer") or "")
    cards: list[dict[str, Any]] = []
    profile_confirm_card: dict[str, Any] | None = None
    from app.exercises_catalog import _get_by_name, canonicalize_exercise, ensure_loaded, modalities_of
    from app.slot_roles import infer_slot_roles

    ensure_loaded()
    by_name = _get_by_name()
    for block in blocks:
        if not isinstance(block, dict) or block.get("kind") != "card":
            continue
        ctype = str(block.get("card_type") or "training_draft")
        if ctype == "profile_confirm":
            profile_confirm_card = block
            continue
        items = list(block.get("items") or [])
        if ctype == "meal_draft" or ctype == "meal_plan":
            card_meta = dict(block.get("meta") or {})
            meal_items_out: list[dict[str, Any]] = []
            for it in items[:20]:
                if not isinstance(it, dict):
                    continue
                im = dict(it.get("meta") or {})
                meal_items_out.append(
                    {
                        "title": str(it.get("title") or im.get("food_name") or ""),
                        "food_name": str(im.get("food_name") or it.get("title") or ""),
                        "meal_type": im.get("meal_type") or card_meta.get("meal_type"),
                        "grams": im.get("grams"),
                        "kcal": im.get("kcal"),
                        "protein_g": im.get("protein_g"),
                        "carb_g": im.get("carb_g"),
                        "fat_g": im.get("fat_g"),
                        "food_id": im.get("food_id"),
                        "is_estimated": bool(im.get("is_estimated")),
                        "meta": im,
                    }
                )
            cards.append(
                {
                    "card_type": ctype,
                    "title": str(block.get("title") or ""),
                    "status": str(block.get("status") or "draft"),
                    "item_count": len(items),
                    "meal_type": card_meta.get("meal_type"),
                    "target_date_offset": card_meta.get("target_date_offset", 0),
                    "log_date": card_meta.get("log_date"),
                    "total_kcal": card_meta.get("total_kcal"),
                    "total_protein_g": card_meta.get("total_protein_g"),
                    "meta": card_meta,
                    "items": meal_items_out,
                }
            )
            continue
        items_out: list[dict[str, Any]] = []
        for it in items[:12]:
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or "")
            meta = dict(it.get("meta") or {})
            detail = by_name.get(title) or by_name.get(canonicalize_exercise(title))
            raw_slot_roles = meta.get("slot_roles") or (detail.get("slot_roles") if detail else None) or []
            if isinstance(raw_slot_roles, str):
                slot_roles = [raw_slot_roles.strip()] if raw_slot_roles.strip() else []
            else:
                slot_roles = [str(r).strip() for r in raw_slot_roles if str(r).strip()]
            if not slot_roles and detail:
                slot_roles = infer_slot_roles(
                    movement_pattern=detail.get("movement_pattern"),
                    gear=meta.get("gear") or detail.get("category"),
                    modality=detail.get("modality"),
                    muscle=meta.get("muscle") or detail.get("muscle"),
                    coach_core=bool(detail.get("coach_core")),
                )
            raw_modality = meta.get("modality") or modalities_of(title, detail) or []
            if isinstance(raw_modality, str):
                modality = [raw_modality.strip()] if raw_modality.strip() else []
            else:
                modality = [str(m).strip() for m in raw_modality if str(m).strip()]
            items_out.append(
                {
                    "title": title,
                    "exercise_id": meta.get("exercise_id"),
                    "has_video": bool(meta.get("has_video")),
                    "sets": meta.get("sets"),
                    "reps": meta.get("reps"),
                    "weight": meta.get("weight"),
                    "muscle": meta.get("muscle") or (detail.get("muscle") if detail else None),
                    "gear": meta.get("gear") or (detail.get("category") if detail else None),
                    "slot_roles": slot_roles,
                    "modality": modality,
                    "joint_stress": dict((detail.get("joint_stress") if detail else None) or {}),
                    "plan_id": meta.get("plan_id"),
                    "scene_tag": meta.get("scene_tag"),
                    "meta": meta,
                }
            )
        cards.append(
            {
                "card_type": ctype,
                "title": str(block.get("title") or ""),
                "status": str(block.get("status") or "draft"),
                "item_count": len(items),
                "meta": dict(block.get("meta") or {}),
                "items": items_out,
            }
        )
    params = intent.get("params") or {}
    focus = params.get("focus_exercises") or []
    picked_suggestions = grounding.get("suggestions") or suggestions or []
    clarify_reason = grounding.get("clarify_reason") or grounding.get("reason")
    if not clarify_reason:
        if params.get("capacity_clarify"):
            clarify_reason = "capacity"
        elif params.get("safety_precondition") or params.get("safety_clarify"):
            clarify_reason = "safety"
    return {
        "answer": answer,
        "cards": cards,
        "profile_confirm_card": profile_confirm_card,
        "confirmed_pending_ids": list(grounding.get("confirmed_pending_ids") or []),
        "dismissed_pending_ids": list(grounding.get("dismissed_pending_ids") or []),
        "clarify_reason": clarify_reason,
        "route": route,
        "branch": grounding.get("branch") or route,
        "model_called": bool(grounding.get("model_called")),
        "suggestions": list(picked_suggestions),
        "intent": {
            "agent": params.get("agent"),
            "topic": params.get("topic"),
            "domain": params.get("domain"),
            "muscles": intent.get("muscles") or [],
            "focus_exercises": focus or [],
            "qa_kind": params.get("qa_kind"),
            "plan_kind": params.get("plan_kind"),
            "rewrite": params.get("rewrite") or "",
            "safety_risk": params.get("safety_risk") or "none",
        },
        "stats": stats
        or {
            "queried": False,
            "filter": {"muscles": intent.get("muscles") or [], "names": []},
            "tool_calls": [],
            "hits": [],
        },
        "kb": {
            "queried": bool(kb.get("queried")),
            "hit": bool(kb.get("hit")),
            "top_score": float(kb.get("top_score") or 0),
            "margin": float(kb.get("margin") or 0),
            "reason": kb.get("reason") or "not_queried",
            "hits": kb.get("hits") or [],
            "near_miss": kb.get("near_miss") or [],
        },
        "search": {
            "called": bool(search.get("called")),
            "query": search.get("query"),
            "results": search.get("results") or [],
        },
        "analysis": {
            "tool_calls": list(grounding.get("tool_calls") or []),
            "context_session_id": grounding.get("context_session_id"),
        },
        "citations": list(grounding.get("citations") or []),
        "langfuse": langfuse,
    }


def _eval_body(state: dict) -> dict:
    grounding = state.get("grounding") or {}
    if not isinstance(grounding, dict):
        grounding = {}
    intent = state.get("intent") if isinstance(state.get("intent"), dict) else {}
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else None
    return _core_eval_body(
        route=state.get("route"),
        blocks=list(state.get("blocks") or []),
        grounding=grounding,
        intent=intent or {},
        stats=stats,
        suggestions=state.get("suggestions"),
        langfuse=state.get("langfuse"),
    )


def payload_to_eval_body(trace_payload: dict | None) -> dict:
    """从 DebugTrace.payload 还原评测体，并剥掉 pipeline 追加的记忆提示。"""
    payload = trace_payload or {}
    grounding = payload.get("grounding") if isinstance(payload.get("grounding"), dict) else {}
    graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else {}
    intent = payload.get("intent") if isinstance(payload.get("intent"), dict) else {}
    replay = payload.get("replay_fixture") if isinstance(payload.get("replay_fixture"), dict) else {}
    note = replay.get("memory_note_appended")
    if not isinstance(note, str) or not note.strip():
        memory_write = payload.get("memory_write") if isinstance(payload.get("memory_write"), dict) else {}
        raw_note = memory_write.get("note")
        note = raw_note if isinstance(raw_note, str) else None
    langfuse = payload.get("langfuse")
    if langfuse is None:
        langfuse = replay.get("langfuse")
    body = _core_eval_body(
        route=graph.get("route"),
        blocks=list(payload.get("blocks") or []) if isinstance(payload.get("blocks"), list) else [],
        grounding=grounding,
        intent=intent,
        stats=payload.get("stats") if isinstance(payload.get("stats"), dict) else None,
        suggestions=payload.get("suggestions"),
        langfuse=langfuse,
    )
    body["answer"] = _strip_appended_note(str(body.get("answer") or ""), note if isinstance(note, str) else None)
    return body


def _seed_eval_history(session: Session, history_fixture: Any) -> tuple[int | None, list[int]]:
    """写入历史场次。夹具里写了 id 就保留，方便 review_session 绑回同一场。"""
    if not isinstance(history_fixture, list) or not history_fixture:
        return None, []
    from datetime import date, timedelta

    today = date.today()
    latest_id: int | None = None
    seeded_ids: list[int] = []
    for row in history_fixture:
        if not isinstance(row, dict):
            continue
        if row.get("prev_week_weekday") is not None:
            wd = max(1, min(7, int(row["prev_week_weekday"])))
            last_mon = today - timedelta(days=today.weekday() + 7)
            s_date = last_mon + timedelta(days=wd - 1)
        else:
            raw_days_ago = row.get("days_ago")
            days_ago = int(raw_days_ago) if raw_days_ago is not None else 1
            s_date = today - timedelta(days=days_ago)
        if row.get("session_date"):
            try:
                s_date = date.fromisoformat(str(row["session_date"]))
            except ValueError:
                pass
        explicit_id = int(row["id"]) if row.get("id") is not None else None
        sess = TrainingSession(
            id=explicit_id,
            user_id=None,
            session_date=s_date,
            split_label=str(row.get("split_label") or "训练"),
            source="adopted",
            status=str(row.get("status") or "done"),
            duration_minutes=int(row["duration_minutes"]) if row.get("duration_minutes") is not None else 45,
            session_outcome=str(row.get("session_outcome") or "完成"),
            summary=row.get("summary"),
            insight_json=row.get("insight_json") if isinstance(row.get("insight_json"), dict) else None,
        )
        session.add(sess)
        session.flush()
        latest_id = int(sess.id) if sess.id is not None else latest_id
        if sess.id is not None:
            seeded_ids.append(int(sess.id))
        for idx, st in enumerate(row.get("sets") or [], start=1):
            if not isinstance(st, dict):
                continue
            session.add(
                TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name=str(st.get("exercise_name") or "杠铃卧推"),
                    muscle=st.get("muscle"),
                    exercise_order=int(st.get("exercise_order") or 1),
                    set_index=int(st.get("set_index") or idx),
                    target_reps=str(st.get("target_reps") or "8-10"),
                    target_weight=st.get("target_weight"),
                    actual_weight=st.get("actual_weight"),
                    actual_reps=st.get("actual_reps"),
                    completed=bool(st.get("completed", True)),
                    feeling=st.get("feeling"),
                    note=st.get("note"),
                    is_warmup=bool(st.get("is_warmup", False)),
                )
            )
    return latest_id, seeded_ids


def _seed_eval_exercise_stats(session: Session, exercise_stats_fixture: Any) -> None:
    """排课查重量读的是 ExerciseStats 表，回放时把夹具写进内存库。"""
    if not isinstance(exercise_stats_fixture, list) or not exercise_stats_fixture:
        return
    for row in exercise_stats_fixture[:15]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("exercise_name") or row.get("name") or "").strip()
        if not name:
            continue
        last_reps = row.get("last_reps")
        session.add(
            ExerciseStats(
                user_id=None,
                exercise_name=name,
                last_weight=row.get("last_weight"),
                last_reps=int(last_reps) if last_reps is not None and last_reps != "" else None,
                best_weight=row.get("best_weight"),
                estimate_1rm=row.get("estimate_1rm"),
                last_feeling=row.get("last_feeling"),
                trend=str(row.get("trend") or "→"),
            )
        )


def _seed_eval_nutrition_fixture(
    session: Session,
    profile: Profile,
    raw_fixture: Any,
) -> None:
    """评测夹具：把 nutrition_fixture 灌入内存库（targets / today_meals / yesterday_meals / presets / today_training）。"""
    if not isinstance(raw_fixture, dict) or not raw_fixture:
        return
    from datetime import timedelta

    from app.models import MealEntry, MealPreset, TrainingSession, TrainingSetLog
    from app.time_utils import today_cn

    today = today_cn()
    today_s = today.isoformat()
    yesterday_s = (today - timedelta(days=1)).isoformat()

    targets = raw_fixture.get("targets")
    if isinstance(targets, dict):
        if targets.get("calorie_target") is not None:
            profile.custom_calorie_target = int(round(float(targets["calorie_target"])))
            profile.calorie_target = float(profile.custom_calorie_target)
        if targets.get("protein_target_g") is not None:
            profile.custom_protein_target_g = int(round(float(targets["protein_target_g"])))
            profile.protein_target_g = float(profile.custom_protein_target_g)
        if targets.get("carbs_target_g") is not None:
            profile.custom_carbs_target_g = int(round(float(targets["carbs_target_g"])))
        if targets.get("fat_target_g") is not None:
            profile.custom_fat_target_g = int(round(float(targets["fat_target_g"])))
        if targets.get("water_target_ml") is not None:
            profile.custom_water_target_ml = int(round(float(targets["water_target_ml"])))

    def _add_meals(rows: Any, log_date: str) -> None:
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("food_name") or row.get("name") or "").strip()
            if not name:
                continue
            session.add(
                MealEntry(
                    user_id=0,  # 离线评测内存库哨兵值（真实账号自 1 起）
                    log_date=log_date,
                    meal_type=str(row.get("meal_type") or "lunch"),
                    food_id=int(row["food_id"]) if isinstance(row.get("food_id"), int) else None,
                    food_name=name[:120],
                    grams=float(row.get("grams") or 100),
                    kcal=float(row.get("kcal") or 0),
                    protein_g=float(row.get("protein_g") or 0),
                    carb_g=float(row.get("carb_g") if row.get("carb_g") is not None else row.get("carbs_g") or 0),
                    fat_g=float(row.get("fat_g") or 0),
                    source="manual",
                )
            )

    _add_meals(raw_fixture.get("today_meals"), today_s)
    _add_meals(raw_fixture.get("yesterday_meals"), yesterday_s)

    presets = raw_fixture.get("presets")
    if isinstance(presets, list):
        for p in presets:
            if not isinstance(p, dict):
                continue
            pname = str(p.get("name") or "").strip()
            if not pname:
                continue
            session.add(
                MealPreset(
                    user_id=0,  # 离线评测内存库哨兵值
                    name=pname[:80],
                    default_meal_type=str(p.get("default_meal_type") or "lunch"),
                    items_json=list(p.get("items") or []),
                )
            )

    tt = raw_fixture.get("today_training")
    if isinstance(tt, dict) and tt.get("has_session"):
        sess = TrainingSession(
            user_id=None,
            session_date=today,
            split_label=str(tt.get("split_label") or "训练"),
            source="adopted",
            status=str(tt.get("status") or "done"),
            duration_minutes=int(tt.get("duration_minutes") or 50),
        )
        session.add(sess)
        session.flush()
        muscles = [str(m).strip() for m in (tt.get("muscles") or []) if str(m).strip()] or [
            str(tt.get("split_label") or "全身")
        ]
        for idx, m in enumerate(muscles, start=1):
            session.add(
                TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name=f"{m}训练",
                    muscle=m,
                    exercise_order=idx,
                    set_index=1,
                    completed=True,
                )
            )


def _seed_eval_active_plan(session: Session, profile: Profile, active_plan: Any) -> None:
    """评测夹具：把 active_plan 写入内存库，供跟练上下文测试。"""
    if not isinstance(active_plan, dict):
        return
    title = str(active_plan.get("title") or "").strip()
    next_title = str(active_plan.get("next_block_title") or "").strip()
    next_muscles = [str(m).strip() for m in (active_plan.get("next_block_muscles") or []) if str(m).strip()]
    if not title:
        return
    from app.models import PlanBlock, PlanTemplate, utcnow

    tpl_id = "eval-active-plan"
    session.add(
        PlanTemplate(
            id=tpl_id,
            title=title,
            days_per_week=int(active_plan.get("days_per_week") or 3),
            muscle_tags=next_muscles or ["全身"],
            is_published=True,
        )
    )
    session.add(
        PlanBlock(
            template_id=tpl_id,
            order_index=0,
            title=next_title or "下一练",
            muscles=next_muscles,
        )
    )
    profile.active_plan_id = tpl_id
    profile.active_plan_started_at = utcnow()


def _seed_eval_plan_templates(session: Session, raw_templates: Any) -> None:
    """评测夹具：写入已发布计划模板，供荐模板命中与性别过滤评测使用。

    夹具未显式给 goal_tags/audience 时，按旧 scene_tag/title 温和兜底推导（TH-01/TH-02 等）。
    """
    if not isinstance(raw_templates, list) or not raw_templates:
        return
    from app.brain.plan_recommend import derive_substance_from_legacy
    from app.models import PlanBlock, PlanTemplate

    _level_alias = {
        "新手入门": "beginner",
        "新手": "beginner",
        "beginner": "beginner",
        "进阶": "intermediate",
        "intermediate": "intermediate",
        "进阶强化": "advanced",
        "强化": "advanced",
        "advanced": "advanced",
    }

    for row in raw_templates:
        if not isinstance(row, dict):
            continue
        tpl_id = str(row.get("id") or "").strip()
        title = str(row.get("title") or "").strip()
        if not tpl_id or not title:
            continue
        scene = row.get("scene_tag")
        explicit_goals = row.get("goal_tags")
        explicit_audience = row.get("audience")
        goals, audience = derive_substance_from_legacy(
            scene_tag=str(scene) if scene else None,
            title=title,
            goal_tags=list(explicit_goals) if isinstance(explicit_goals, list) else None,
            audience=str(explicit_audience) if explicit_audience else None,
        )
        raw_level = row.get("level") or row.get("level_label")
        level = _level_alias.get(str(raw_level or "").strip(), None)
        if level is None and str(raw_level or "").strip() in ("beginner", "intermediate", "advanced"):
            level = str(raw_level).strip()
        session.add(
            PlanTemplate(
                id=tpl_id,
                title=title,
                subtitle=str(row.get("subtitle") or ""),
                scene_tag=scene,
                level=level,
                days_per_week=int(row.get("days_per_week") or 3),
                minutes_min=45,
                minutes_max=45,
                split_summary=str(row.get("split_summary") or ""),
                muscle_tags=list(row.get("muscle_tags") or ["全身"]),
                gear_tags=list(row.get("gear_tags") or []),
                goal_tags=goals,
                audience=audience,
                is_published=bool(row.get("is_published", True)),
            )
        )
        session.add(
            PlanBlock(
                template_id=tpl_id,
                order_index=0,
                title=str(row.get("block_title") or "Day 1"),
                muscles=list(row.get("muscle_tags") or ["全身"]),
            )
        )


def resolve_eval_context_session_id(
    raw: dict[str, Any],
    seeded_ids: list[int],
    latest_id: int | None,
) -> int | None:
    """review_session 必须绑到夹具里的原 id，不能绑成插入顺序的最后一条。"""
    explicit = raw.get("review_session_id")
    if explicit is None:
        explicit = raw.get("context_session_id")
    if explicit is not None and explicit != "":
        try:
            return int(explicit)
        except (TypeError, ValueError):
            pass
    if str(raw.get("chat_mode") or "coach") != "review_session":
        return None
    for row in raw.get("history_fixture") or []:
        if isinstance(row, dict) and row.get("context") is True and row.get("id") is not None:
            try:
                return int(row["id"])
            except (TypeError, ValueError):
                continue
    if latest_id is not None:
        return int(latest_id)
    if seeded_ids:
        return seeded_ids[-1]
    return None


def _normalize_qa_payload(payload: dict[str, Any]) -> dict[str, Any]:
    data = dict(payload)
    draft = data.get("input_draft")
    if isinstance(draft, dict):
        if data.get("draft_title") is None:
            data["draft_title"] = draft.get("title")
        if not data.get("draft_items"):
            data["draft_items"] = list(draft.get("items") or [])
    if not data.get("question"):
        text = data.get("user_text")
        if isinstance(text, str) and text.strip():
            data["question"] = text
    raw_history = data.get("history")
    if isinstance(raw_history, list):
        norm_hist: list[Any] = []
        for h in raw_history:
            if isinstance(h, dict) and not h.get("text") and h.get("content"):
                item = dict(h)
                item["text"] = str(h.get("content") or "")[:800]
                norm_hist.append(item)
            else:
                norm_hist.append(h)
        data["history"] = norm_hist
    return data


def _open_eval_db() -> tuple[Any, Session]:
    from sqlalchemy.pool import StaticPool
    from sqlmodel import SQLModel, create_engine

    # StaticPool + check_same_thread=False：并行只读工具各自 Session(bind) 仍共享同一内存库
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine, Session(engine)


async def run_eval_qa_inprocess(
    payload: dict[str, Any],
    trace_tags: list[str] | None = None,
) -> dict[str, Any]:
    """单轮评测。不写对话、不改记忆、不写 DebugTrace。"""
    from app.brain.graph import invoke_chat_graph
    from app.brain.llm import track_llm_usage
    from app.tenancy import current_user_id, set_current_user_id

    previous_uid = current_user_id()
    set_current_user_id(None)
    engine = None
    try:
        raw = payload if isinstance(payload, dict) else {}
        eval_kind = str(raw.get("eval_kind") or "qa").strip().lower()
        t0 = time.perf_counter()
        engine, session = _open_eval_db()
        if eval_kind == "insight":
            from app.brain.llm import track_llm_usage
            from app.services.insight_service import generate_session_insight

            with track_llm_usage() as usage:
                with session:
                    profile = _eval_profile(raw.get("profile"))
                    session.add(profile)
                    latest_sid, seeded_ids = _seed_eval_history(session, raw.get("history_fixture"))
                    session.commit()
                    target_sid = resolve_eval_context_session_id(raw, seeded_ids, latest_sid) or latest_sid
                    if target_sid is None:
                        raise ValueError("insight eval requires history_fixture")
                    insight = await generate_session_insight(session, int(target_sid), uid=None)
            headline = str(insight.get("headline") or "").strip()
            comment = str(insight.get("comment") or "").strip()
            answer = f"{headline}\n{comment}".strip()
            return {
                "answer": answer,
                "cards": [],
                "insight": insight,
                "route": "chat",
                "branch": "llm",
                "model_called": insight.get("source") == "llm",
                "suggestions": [],
                "intent": {"agent": "coach_chat", "topic": "qa", "domain": "training", "muscles": [], "focus_exercises": [], "rewrite": ""},
                "stats": {"queried": False, "filter": {}, "tool_calls": [], "hits": []},
                "kb": {"queried": False, "hit": False, "top_score": 0.0, "margin": 0.0, "reason": "not_queried", "hits": [], "near_miss": []},
                "search": {"called": False, "query": None, "results": []},
                "analysis": {"tool_calls": [], "context_session_id": target_sid},
                "citations": [],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "token_usage": dict(usage),
            }
        if eval_kind == "report":
            from app.brain.llm import track_llm_usage
            from app.services.report_service import get_or_build_period_report

            with track_llm_usage() as usage:
                with session:
                    profile = _eval_profile(raw.get("profile"))
                    session.add(profile)
                    _seed_eval_history(session, raw.get("history_fixture"))
                    session.commit()
                    report = await get_or_build_period_report(
                        session,
                        period=str(raw.get("period") or "week"),
                        offset=int(raw.get("offset") or 0),
                        sync_ai=True,
                    )
            ai_sum = report.get("ai_summary") if isinstance(report.get("ai_summary"), dict) else {}
            parts = [
                str(ai_sum.get("headline") or ""),
                str(ai_sum.get("volume_comment") or ""),
                str(ai_sum.get("balance_comment") or ""),
                str(ai_sum.get("progress_comment") or ""),
                str(ai_sum.get("next_period_focus") or ""),
            ]
            answer = "\n".join(p for p in parts if p.strip())
            return {
                "answer": answer or "周期报告已生成",
                "cards": [],
                "report": report,
                "route": "chat",
                "branch": "llm",
                "model_called": ai_sum.get("source") == "llm",
                "suggestions": [],
                "intent": {"agent": "coach_chat", "topic": "qa", "domain": "training", "muscles": [], "focus_exercises": [], "rewrite": ""},
                "stats": {"queried": False, "filter": {}, "tool_calls": [], "hits": []},
                "kb": {"queried": False, "hit": False, "top_score": 0.0, "margin": 0.0, "reason": "not_queried", "hits": [], "near_miss": []},
                "search": {"called": False, "query": None, "results": []},
                "analysis": {"tool_calls": [], "context_session_id": None},
                "citations": [],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "token_usage": dict(usage),
            }

        body = EvalQaRequest.model_validate(_normalize_qa_payload(raw))
        with track_llm_usage() as usage:
            with session:
                profile = _eval_profile(body.profile)
                session.add(profile)
                _seed_eval_active_plan(session, profile, raw.get("active_plan"))
                _seed_eval_plan_templates(session, raw.get("plan_templates_fixture"))
                _seed_eval_exercise_stats(
                    session,
                    raw.get("exercise_stats_fixture") or raw.get("stats_fixture"),
                )
                _seed_eval_nutrition_fixture(
                    session,
                    profile,
                    raw.get("nutrition_fixture") if raw.get("nutrition_fixture") is not None else body.nutrition_fixture,
                )
                latest_sid, seeded_ids = _seed_eval_history(session, raw.get("history_fixture"))
                session.commit()
                effect = None
                if raw.get("apply_memory"):
                    from app.brain.memory_write import apply_user_memory

                    effect = apply_user_memory(session, body.question, conversation_id="eval-qa-1")
                chat_mode = str(raw.get("chat_mode") or "coach")
                ctx_sid = resolve_eval_context_session_id(
                    {**raw, "chat_mode": chat_mode},
                    seeded_ids,
                    latest_sid,
                )
                tags = (
                    list(trace_tags)
                    if trace_tags is not None
                    else ["gym-coach", "eval", "eval-qa", chat_mode or "coach"]
                )
                eval_user_text = body.question
                vf = (getattr(body, "vision_facts", None) or payload.get("vision_facts") or "").strip()
                if vf:
                    eval_user_text = f"{eval_user_text}\n\n{vf}"
                state = await invoke_chat_graph(
                    session,
                    user_text=eval_user_text,
                    draft_title=body.draft_title,
                    draft_items=body.draft_items,
                    history=body.history,
                    chat_mode=chat_mode,
                    context_session_id=ctx_sid,
                    eval_mode=True,
                    intent_only=body.mode == "intent",
                    search_mode=body.search_mode,
                    search_fixture=[item.model_dump() for item in body.search_fixture],
                    stats_fixture=[item.model_dump() for item in body.stats_fixture],
                    trace_tags=tags,
                )
                if effect is not None:
                    state["blocks"] = _blocks_with_memory_effect(list(state.get("blocks") or []), effect)
                    g = dict(state.get("grounding") or {})
                    g["confirmed_pending_ids"] = list(getattr(effect, "confirmed_pending_ids", None) or [])
                    g["dismissed_pending_ids"] = list(getattr(effect, "dismissed_pending_ids", None) or [])
                    state["grounding"] = g
                from app.brain.graph import _intent
                from app.brain.knowledge_reply import collect_training_stats

                _text, stats = collect_training_stats(
                    session,
                    _intent(state.get("intent") or {}),
                    body.question,
                    stats_fixture=[item.model_dump() for item in body.stats_fixture],
                )
                state = {**state, "stats": stats}
        res = _eval_body(state)
        res["latency_ms"] = int((time.perf_counter() - t0) * 1000)
        res["token_usage"] = dict(usage)
        return res
    finally:
        try:
            if engine is not None:
                engine.dispose()
        finally:
            set_current_user_id(previous_uid)


def _turn_cards(state: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]]]:
    """从这一轮的 blocks 里取出训练草稿卡（忽略动作参考卡/荐模板卡，防止覆盖草稿）。"""
    for block in state.get("blocks") or []:
        if block.get("kind") != "card":
            continue
        ctype = str(block.get("card_type") or "training_draft")
        if ctype != "training_draft":
            continue
        return block.get("title"), list(block.get("items") or [])
    return None, []


def _to_draft_items(items: list[dict[str, Any]]) -> list[ChatDraftItem]:
    """卡片 → 下一轮的 draft_items。只带选中项，和前端点「采纳」的语义一致。"""
    out: list[ChatDraftItem] = []
    for item in items:
        if not item.get("selected", True):
            continue
        out.append(
            ChatDraftItem(
                title=str(item.get("title") or ""),
                selected=True,
                meta=dict(item.get("meta") or {}),
            )
        )
    return out


def _blocks_with_memory_effect(blocks: list[Any], effect: Any) -> list[Any]:
    """把档案确认卡和伤病/避练轻告知挂进本轮 blocks，口径与 pipeline 一致。"""
    from app.brain.memory_write import build_profile_confirm_card

    out: list[Any] = []
    for block in blocks:
        out.append(dict(block) if isinstance(block, dict) else block)
    proposals = list(getattr(effect, "proposals", None) or [])
    if proposals:
        out.append(build_profile_confirm_card(proposals))
    note = str(getattr(effect, "note", "") or "").strip()
    if note:
        placed = False
        for i, block in enumerate(out):
            if isinstance(block, dict) and block.get("kind") == "text":
                merged = dict(block)
                prev = str(merged.get("text") or "").strip()
                merged["text"] = f"{prev}\n{note}".strip() if prev else note
                out[i] = merged
                placed = True
                break
        if not placed:
            out.insert(0, {"kind": "text", "text": note})
    return out


def _thread_turn(index: int, text: str, state: dict[str, Any]) -> EvalTurnOut:
    intent = state.get("intent") or {}
    params = intent.get("params") or {}
    title, items = _turn_cards(state)
    dropped: list[str] = []
    card_meta: dict[str, Any] = {}
    profile_confirm_card: dict[str, Any] | None = None
    for block in state.get("blocks") or []:
        if not isinstance(block, dict) or block.get("kind") != "card":
            continue
        ctype = str(block.get("card_type") or "training_draft")
        if ctype == "training_draft":
            card_meta = dict(block.get("meta") or {})
            dropped = list(card_meta.get("dropped") or [])
        elif ctype == "profile_confirm":
            profile_confirm_card = block
    text_block = ""
    for block in state.get("blocks") or []:
        if block.get("kind") == "text" and block.get("text"):
            text_block = str(block["text"])
            break
    from app.exercises_catalog import _get_by_name, canonicalize_exercise, ensure_loaded

    ensure_loaded()
    by_name = _get_by_name()
    card_items_meta = []
    for item in items:
        title_i = str(item.get("title") or "")
        detail_i = by_name.get(title_i) or by_name.get(canonicalize_exercise(title_i))
        card_items_meta.append(
            {
                "title": title_i,
                "selected": bool(item.get("selected", True)),
                "joint_stress": dict((detail_i.get("joint_stress") if detail_i else None) or {}),
                "meta": dict(item.get("meta") or {}),
            }
        )
    grounding = state.get("grounding") or {}
    clarify_reason = grounding.get("clarify_reason") or grounding.get("reason")
    if not clarify_reason:
        if params.get("capacity_clarify"):
            clarify_reason = "capacity"
        elif params.get("safety_precondition") or params.get("safety_clarify"):
            clarify_reason = "safety"
    return EvalTurnOut(
        index=index,
        text=text,
        route=str(state.get("route") or ""),
        topic=params.get("topic"),
        domain=params.get("domain"),
        draft_relation=params.get("draft_relation"),
        session_target=params.get("session_target"),
        card_title=title,
        card_items=[str(i.get("title") or "") for i in items],
        card_items_meta=card_items_meta,
        card_item_count=len(items),
        selected_count=sum(1 for i in items if i.get("selected", True)),
        dropped=dropped,
        card_meta=card_meta,
        text_block=text_block,
        profile_confirm_card=profile_confirm_card,
        confirmed_pending_ids=list(grounding.get("confirmed_pending_ids") or []),
        dismissed_pending_ids=list(grounding.get("dismissed_pending_ids") or []),
        clarify_reason=clarify_reason,
        suggestions=list(state.get("suggestions") or []),
        draft_title=title,
        langfuse=state.get("langfuse"),
    )


async def run_eval_thread_inprocess(payload: dict[str, Any]) -> EvalThreadOut:
    """多轮评测。上一轮草稿自动变成下一轮 draft_items。"""
    from app.brain.graph import invoke_chat_graph
    from app.brain.llm import track_llm_usage
    from app.tenancy import current_user_id, set_current_user_id

    previous_uid = current_user_id()
    set_current_user_id(None)
    engine = None
    try:
        raw = payload if isinstance(payload, dict) else {}
        body = EvalThreadRequest.model_validate(raw)
        t_all = time.perf_counter()
        engine, session = _open_eval_db()
        out = EvalThreadOut(name=body.name)

        with track_llm_usage() as usage:
            with session:
                profile = _eval_profile(body.profile)
                session.add(profile)
                _seed_eval_active_plan(session, profile, raw.get("active_plan"))
                _seed_eval_exercise_stats(
                    session,
                    raw.get("exercise_stats_fixture") or raw.get("stats_fixture"),
                )
                _seed_eval_nutrition_fixture(
                    session,
                    profile,
                    raw.get("nutrition_fixture"),
                )
                latest_sid, seeded_ids = _seed_eval_history(session, raw.get("history_fixture"))
                session.commit()

                chat_mode = str(raw.get("chat_mode") or "coach")
                ctx_sid = resolve_eval_context_session_id(
                    {**raw, "chat_mode": chat_mode},
                    seeded_ids,
                    latest_sid,
                )

                history: list[dict[str, Any]] = []
                draft_items: list[ChatDraftItem] = []
                draft_title: str | None = None

                import re
                from uuid import uuid4

                slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (body.name or "").strip()).strip("-")[:32]
                eval_session_id = f"eval-{slug}-{uuid4().hex[:8]}" if slug else f"eval-thread-{uuid4().hex[:10]}"
                eval_tags = ["gym-coach", "eval", "eval-thread", chat_mode or "coach"]
                from app.brain.memory_write import apply_user_memory

                for index, turn in enumerate(body.turns):
                    t_turn = time.perf_counter()
                    try:
                        effect = apply_user_memory(
                            session,
                            turn.text,
                            conversation_id=eval_session_id,
                        )
                        state = await invoke_chat_graph(
                            session,
                            user_text=turn.text,
                            draft_title=draft_title,
                            draft_items=draft_items,
                            history=history,
                            chat_mode=chat_mode,
                            context_session_id=ctx_sid,
                            conversation_id=eval_session_id,
                            eval_mode=body.short_circuit,
                            shortcut=body.short_circuit,
                            search_mode=body.search_mode,
                            search_fixture=[item.model_dump() for item in body.search_fixture],
                            stats_fixture=[item.model_dump() for item in body.stats_fixture],
                            trace_tags=eval_tags,
                        )
                    except Exception as exc:  # noqa: BLE001
                        out.error = f"第 {index + 1} 轮失败：{exc}"
                        out.latency_ms = int((time.perf_counter() - t_all) * 1000)
                        out.token_usage = dict(usage)
                        return out

                    state["blocks"] = _blocks_with_memory_effect(
                        list(state.get("blocks") or []),
                        effect,
                    )
                    g = dict(state.get("grounding") or {})
                    g["confirmed_pending_ids"] = list(getattr(effect, "confirmed_pending_ids", None) or [])
                    g["dismissed_pending_ids"] = list(getattr(effect, "dismissed_pending_ids", None) or [])
                    state["grounding"] = g
                    turn_out = _thread_turn(index, turn.text, state)
                    turn_out.latency_ms = int((time.perf_counter() - t_turn) * 1000)
                    out.turns.append(turn_out)

                    title, items = _turn_cards(state)
                    answer = ""
                    for block in state.get("blocks") or []:
                        if block.get("kind") == "text" and block.get("text"):
                            answer = str(block["text"])
                            break
                    history.append({"role": "user", "text": turn.text})
                    history.append(
                        {
                            "role": "assistant",
                            "text": answer,
                            "card_title": title,
                            "card_items": [str(i.get("title") or "") for i in items],
                        }
                    )

                    if title and items:
                        draft_title = title
                        draft_items = _to_draft_items(items)

                if body.adopt_after is not None and not draft_items:
                    out.error = "采纳失败：整条对话没有产出可采纳的卡片"
                if body.adopt_after is not None and draft_items:
                    from app.schemas import AdoptRequest, DraftItemIn
                    from app.services import session_service as svc

                    try:
                        append_today = bool(raw.get("adopt_append"))
                        adopted = svc.adopt_draft(
                            session,
                            AdoptRequest(
                                title=draft_title or "今日计划",
                                items=[
                                    DraftItemIn(title=i.title, meta=i.meta, selected=True)
                                    for i in draft_items
                                ],
                                replace_today=not append_today,
                                append_today=append_today,
                            ),
                        )
                        from datetime import date as _date
                        from sqlmodel import select as _select

                        today_rows = list(
                            session.exec(
                                _select(TrainingSession).where(
                                    TrainingSession.user_id == None,  # noqa: E711
                                    TrainingSession.session_date == _date.today(),
                                )
                            ).all()
                        )
                        out.adopted = {
                            "session_id": adopted.id,
                            "status": adopted.status,
                            "set_count": len(adopted.sets),
                            "exercises": sorted({s.exercise_name for s in adopted.sets}),
                            "progress": adopted.progress,
                            "today_done_count": sum(1 for r in today_rows if r.status == "done"),
                            "today_session_count": len(today_rows),
                        }
                    except Exception as exc:  # noqa: BLE001
                        out.error = f"采纳失败：{exc}"
        out.latency_ms = int((time.perf_counter() - t_all) * 1000)
        out.token_usage = dict(usage)
        return out
    finally:
        try:
            if engine is not None:
                engine.dispose()
        finally:
            set_current_user_id(previous_uid)

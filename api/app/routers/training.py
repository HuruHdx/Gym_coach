from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlmodel import Session, select

from app.auth import AuthContext, bind_auth
from app.db import get_session
from app.exercises_catalog import alternatives, alternatives_rich
from app.models import ExerciseStats, MyExercise
from app.tenancy import current_user_id, get_current_profile, set_current_user_id
from app.schemas import (
    AddExerciseRequest,
    AdoptRequest,
    AlternativesOut,
    CompleteRequest,
    ExerciseFeedbackRequest,
    ExerciseHistoryOut,
    ExerciseOption,
    ExerciseStatOut,
    ReorderRequest,
    SessionOut,
    SetOut,
    SetPatch,
    StartTodayRequest,
    TimerRequest,
    TrainingDashboardOut,
)
from app.services.public_catalog import thumbs_by_ids
from app.services import session_service as svc
from app.services.analytics_service import (
    build_dashboard,
    exercise_overview_metrics,
    get_exercise_history,
)
from app.services.insight_service import generate_session_insight, run_session_insight_background
from app.services.report_service import get_or_build_period_report

log = logging.getLogger("gym.session")

router = APIRouter(prefix="/api/training", tags=["training"])


@router.get("/today", response_model=SessionOut | None)
def today_session(
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    return svc.get_today_active(session)


@router.get("/tomorrow", response_model=SessionOut | None)
def tomorrow_session(
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    return svc.get_tomorrow_active(session)


@router.post("/sessions/{session_id}/start-today", response_model=SessionOut)
def start_session_today(
    session_id: int,
    body: StartTodayRequest | None = None,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        return svc.promote_session_to_today(
            session,
            session_id,
            append_today=bool(body.append_today) if body else False,
            force_replace_done=bool(body.force_replace_done) if body else False,
        )
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.delete("/sessions/{session_id}")
def delete_active_session(
    session_id: int,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        svc.abandon_session_by_id(session, session_id)
        return {"ok": True}
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.post("/adopt", response_model=SessionOut)
def adopt(
    body: AdoptRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    return svc.adopt_draft(session, body)


@router.post("/rest-today", response_model=SessionOut)
def rest_today(
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    """记今天休息（source=rest）。统计口径应排除此类场次。"""
    return svc.mark_rest_today(session)


@router.post("/today/add-exercise", response_model=SessionOut)
def add_exercise_today(
    body: AddExerciseRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    if not (body.exercise_id or body.name):
        raise HTTPException(status_code=400, detail="需要 exercise_id 或 name")
    return svc.add_exercise_to_today(
        session,
        exercise_id=body.exercise_id,
        name=body.name,
        sets=body.sets,
        reps=body.reps,
        weight=body.weight,
    )


@router.post("/sessions/{session_id}/reorder", response_model=SessionOut)
def reorder_session(
    session_id: int,
    body: ReorderRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        return svc.reorder_exercises(session, session_id, body.names)
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.patch("/sets/{set_id}", response_model=SetOut)
def patch_set(
    set_id: int,
    body: SetPatch,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        return svc.patch_set(session, set_id, body)
    except KeyError:
        raise HTTPException(404, "set not found") from None


@router.patch("/sessions/{session_id}/exercise-feedback", response_model=SessionOut)
def patch_exercise_feedback(
    session_id: int,
    body: ExerciseFeedbackRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    fields = body.model_fields_set
    try:
        return svc.set_exercise_feedback(
            session,
            session_id,
            body.exercise_name,
            feeling=body.feeling,
            has_feeling="feeling" in fields,
            note=body.note,
            has_note="note" in fields,
        )
    except KeyError:
        raise HTTPException(404, "session or exercise not found") from None


@router.post("/sessions/{session_id}/timer", response_model=SessionOut)
def session_timer(
    session_id: int,
    body: TimerRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        return svc.set_timer(session, session_id, body.action)
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/sessions/{session_id}/duration", response_model=SessionOut)
def record_duration(
    session_id: int,
    body: CompleteRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    if body.duration_minutes is None:
        raise HTTPException(400, "duration_minutes required")
    try:
        return svc.set_recorded_duration(session, session_id, body.duration_minutes)
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/sessions/{session_id}/complete", response_model=SessionOut)
def complete(
    session_id: int,
    background_tasks: BackgroundTasks,
    body: CompleteRequest | None = None,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        out = svc.complete_session(
            session,
            session_id,
            duration_minutes=body.duration_minutes if body else None,
        )
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if out.insight and out.insight.status == "pending":
        background_tasks.add_task(
            run_session_insight_background,
            session.get_bind(),
            session_id,
            current_user_id(),
        )
    return out


@router.post("/sessions/{session_id}/resummarize", response_model=SessionOut)
async def resummarize(
    session_id: int,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    """强制跳过旧文案，走 LLM 重写 insight。不调用 complete_session，避免规则兜底盖掉上一版。"""
    from app.services.insight_service import begin_insight_rewrite

    try:
        svc.get_session_detail(session, session_id)
        begin_insight_rewrite(session, session_id)
        await generate_session_insight(
            session, session_id, uid=current_user_id(), rewrite=True
        )
        return svc.get_session_detail(session, session_id)
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.get("/dashboard", response_model=TrainingDashboardOut)
def training_dashboard(
    period: str = "week",
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    """Pure-code week or month rhythm, plus 30d / same-muscle compare — no LLM."""
    if period not in ("week", "month"):
        period = "week"
    return TrainingDashboardOut.model_validate(build_dashboard(session, period=period))


@router.get("/report")
async def training_period_report(
    background_tasks: BackgroundTasks,
    period: str = "week",
    offset: int = 0,
    retry: bool = False,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """指标立刻返回；已解锁且无缓存时后台写 LLM 诊断。"""
    from app.services.report_service import run_period_report_background

    if auth.user_id is not None:
        set_current_user_id(auth.user_id)
    if period not in ("week", "month"):
        period = "week"
    payload = await get_or_build_period_report(
        session, period=period, offset=offset, retry=retry
    )
    kick = payload.pop("_kick", None) if isinstance(payload, dict) else None
    if kick and background_tasks is not None:
        background_tasks.add_task(
            run_period_report_background,
            session.get_bind(),
            current_user_id(),
            period=str(kick.get("period") or period),
            offset=int(kick.get("offset") or offset),
            job_key=str(kick.get("job_key") or ""),
        )
    return payload


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    limit: int = 20,
    exclude_rest: bool = False,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    return svc.list_sessions(session, limit=max(1, min(limit, 200)), exclude_rest=exclude_rest)


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session_detail(
    session_id: int,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    try:
        return svc.get_session_detail(session, session_id)
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.get("/alternatives", response_model=AlternativesOut)
def get_alternatives(
    muscle: str = "胸",
    exclude: str | None = None,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    profile = get_current_profile(session)
    injuries = profile.injuries if profile else []
    rich = alternatives_rich(muscle, exclude=exclude, injuries=injuries)
    names = [r["name"] for r in rich]
    ids = [str(r.get("id") or "") for r in rich]
    thumbs = thumbs_by_ids(session, ids)
    items = [
        ExerciseOption(
            name=r["name"],
            muscle=r["muscle"],
            category=r["category"],
            tips=r.get("tips"),
            id=str(r.get("id") or "") or None,
            thumb_url=thumbs.get(str(r.get("id") or "")) if r.get("id") else None,
        )
        for r in rich
    ]
    return AlternativesOut(
        muscle=muscle,
        options=names,
        items=items,
        banned_injuries=injuries,
    )


def _to_exercise_stat_out(
    name: str,
    s: ExerciseStats | None,
    m: MyExercise | None,
    ov: dict | None,
) -> ExerciseStatOut:
    ov = ov or {}
    return ExerciseStatOut(
        name=name,
        muscle=(m.muscle if m and m.muscle else ov.get("muscle")),
        last_weight=s.last_weight if s else None,
        last_reps=s.last_reps if s else None,
        last_feeling=s.last_feeling if s else None,
        last_outcome=s.last_outcome if s else None,
        best_weight=s.best_weight if s else None,
        trend=s.trend if s else "→",
        estimate_1rm=s.estimate_1rm if s else None,
        best_estimate_1rm=s.best_estimate_1rm if s else None,
        history=ov.get("history", []),
        last_date=ov.get("last_date"),
        session_count=int(ov.get("session_count") or 0),
        delta_kg=ov.get("delta_kg"),
        is_new_pr=bool(ov.get("is_new_pr")),
        best_reps=ov.get("best_reps"),
    )


@router.get("/exercises", response_model=list[ExerciseStatOut])
def list_exercises(
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    from app.tenancy import current_user_id

    uid = current_user_id()
    # 无登录用户时绝不回全局成绩，避免串号
    if uid is None:
        return []
    mine = {m.name: m for m in session.exec(select(MyExercise)).all()}
    stats_q = select(ExerciseStats).where(ExerciseStats.user_id == uid)
    stats = {s.exercise_name: s for s in session.exec(stats_q).all()}
    overview = exercise_overview_metrics(session)
    # 合并 stats 与已做过但无负重（未入 stats）的动作，按最近训练日期倒序
    names = sorted(set(stats.keys()) | set(overview.keys()))
    out = [
        _to_exercise_stat_out(name, stats.get(name), mine.get(name), overview.get(name))
        for name in names
    ]
    out.sort(key=lambda item: (item.last_date or "", item.session_count), reverse=True)
    return out


@router.get("/exercise-history", response_model=ExerciseHistoryOut)
def exercise_history_detail(
    name: str,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    uid = current_user_id()
    if uid is None:
        return ExerciseHistoryOut(name=name, muscle=None, stat=None, sessions=[])
    payload = get_exercise_history(session, name)
    stat_row = session.exec(
        select(ExerciseStats)
        .where(ExerciseStats.user_id == uid)
        .where(ExerciseStats.exercise_name == name)
    ).first()
    mine_row = session.exec(select(MyExercise).where(MyExercise.name == name)).first()
    overview = exercise_overview_metrics(session, exercise_name=name).get(name)
    stat_out = _to_exercise_stat_out(name, stat_row, mine_row, overview) if (stat_row or overview) else None
    muscle = (stat_out.muscle if stat_out and stat_out.muscle else payload.get("muscle"))
    return ExerciseHistoryOut(
        name=name,
        muscle=muscle,
        stat=stat_out,
        sessions=payload.get("sessions", []),
    )

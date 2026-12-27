from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query
from sqlmodel import Session, col, select

from app.auth import AuthContext, bind_auth, bind_request_tenant
from app.db import get_session
from app.exercises_catalog import alternatives, alternatives_rich
from app.models import ExerciseStats, MyExercise
from app.routers.profile import _as_str_list
from app.tenancy import current_user_id, get_current_profile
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
    overview_from_exercise_history,
)
from app.services.insight_service import (
    InsightInflightError,
    generate_session_insight_short_tx,
    run_session_insight_background,
)
from app.services.report_service import get_or_build_period_report

log = logging.getLogger("gym.session")

router = APIRouter(prefix="/api/training", tags=["training"])

_PG_INT_MAX = 2_147_483_647


def _engine_of(session: Session):
    raw_bind = session.get_bind()
    return getattr(raw_bind, "engine", raw_bind)


@router.get("/today", response_model=SessionOut | None)
def today_session(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return svc.get_today_active(session)


@router.get("/tomorrow", response_model=SessionOut | None)
def tomorrow_session(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return svc.get_tomorrow_active(session)


@router.post("/sessions/{session_id}/start-today", response_model=SessionOut)
def start_session_today(
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    body: StartTodayRequest | None = None,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.promote_session_to_today(
            session,
            session_id,
            append_today=bool(body.append_today) if body else False,
            force_replace_done=bool(body.force_replace_done) if body else False,
        )
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/sessions/{session_id}")
def delete_active_session(
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        svc.abandon_session_by_id(session, session_id)
        return {"ok": True}
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/adopt", response_model=SessionOut)
def adopt(
    body: AdoptRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.adopt_draft(session, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/rest-today", response_model=SessionOut)
def rest_today(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """记今天休息（source=rest）。统计口径应排除此类场次。"""
    bind_request_tenant(auth, require_user_in_prod=True)
    return svc.mark_rest_today(session)


@router.post("/today/add-exercise", response_model=SessionOut)
def add_exercise_today(
    body: AddExerciseRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    if not (body.exercise_id or body.name):
        raise HTTPException(status_code=400, detail="需要 exercise_id 或 name")
    try:
        return svc.add_exercise_to_today(
            session,
            exercise_id=body.exercise_id,
            name=body.name,
            sets=body.sets,
            reps=body.reps,
            weight=body.weight,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/sessions/{session_id}/reorder", response_model=SessionOut)
def reorder_session(
    body: ReorderRequest,
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.reorder_exercises(session, session_id, body.names)
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.patch("/sets/{set_id}", response_model=SetOut)
def patch_set(
    body: SetPatch,
    set_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.patch_set(session, set_id, body)
    except KeyError:
        raise HTTPException(404, "set not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.patch("/sessions/{session_id}/exercise-feedback", response_model=SessionOut)
def patch_exercise_feedback(
    body: ExerciseFeedbackRequest,
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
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
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/sessions/{session_id}/timer", response_model=SessionOut)
def session_timer(
    body: TimerRequest,
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.set_timer(session, session_id, body.action)
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/sessions/{session_id}/duration", response_model=SessionOut)
def record_duration(
    body: CompleteRequest,
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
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
    background_tasks: BackgroundTasks,
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    body: CompleteRequest | None = None,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    try:
        out, first_complete = svc.complete_session_checked(
            session,
            session_id,
            duration_minutes=body.duration_minutes if body else None,
        )
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if first_complete and out.insight and out.insight.status == "pending":
        background_tasks.add_task(
            run_session_insight_background,
            _engine_of(session),
            session_id,
            uid,
        )
    return out


@router.post("/sessions/{session_id}/resummarize", response_model=SessionOut)
async def resummarize(
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """强制跳过旧文案，走短事务 LLM 重写 insight（不长时间占用 DB 事务/连接池）。"""
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    target_engine = _engine_of(session)
    try:
        await generate_session_insight_short_tx(
            target_engine,
            session_id,
            uid=uid,
            rewrite=True,
            check_owner=True,
        )
    except InsightInflightError as exc:
        raise HTTPException(409, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "session not found") from None

    with Session(target_engine) as fresh_db:
        return svc.get_session_detail(fresh_db, session_id)


@router.get("/dashboard", response_model=TrainingDashboardOut)
def training_dashboard(
    period: str = "week",
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """Pure-code week or month rhythm, plus 30d / same-muscle compare — no LLM."""
    bind_request_tenant(auth, require_user_in_prod=True)
    if period not in ("week", "month"):
        period = "week"
    return TrainingDashboardOut.model_validate(build_dashboard(session, period=period))


@router.get("/report")
async def training_period_report(
    background_tasks: BackgroundTasks,
    period: str = "week",
    offset: int = Query(0, ge=-52, le=0),
    retry: bool = False,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """指标立刻返回；已解锁且无缓存时后台写 LLM 诊断。"""
    from app.services.report_service import run_period_report_background

    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if period not in ("week", "month"):
        period = "week"
    payload = await get_or_build_period_report(
        session, period=period, offset=offset, retry=retry
    )
    kick = payload.pop("_kick", None) if isinstance(payload, dict) else None
    if kick and background_tasks is not None:
        kick_offset = kick.get("offset")
        resolved_offset = offset if kick_offset is None else int(kick_offset)
        background_tasks.add_task(
            run_period_report_background,
            _engine_of(session),
            uid,
            period=str(kick.get("period") or period),
            offset=resolved_offset,
            job_key=str(kick.get("job_key") or ""),
        )
    return payload


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    limit: int = Query(20, ge=1, le=200),
    exclude_rest: bool = False,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    return svc.list_sessions(session, limit=max(1, min(limit, 200)), exclude_rest=exclude_rest)


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session_detail(
    session_id: int = Path(..., ge=1, le=_PG_INT_MAX),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth, require_user_in_prod=True)
    try:
        return svc.get_session_detail(session, session_id)
    except KeyError:
        raise HTTPException(404, "session not found") from None


@router.get("/alternatives", response_model=AlternativesOut)
def get_alternatives(
    muscle: str = "胸",
    exclude: str | None = None,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    bind_request_tenant(auth)
    profile = get_current_profile(session)
    injuries = _as_str_list(profile.injuries) if profile else []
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
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    # 无登录用户时绝不回全局成绩，避免串号
    if uid is None:
        return []
    stats_q = select(ExerciseStats).where(ExerciseStats.user_id == uid)
    stats = {s.exercise_name: s for s in session.exec(stats_q).all()}
    overview = exercise_overview_metrics(session)
    # 合并 stats 与已做过但无负重（未入 stats）的动作，按最近训练日期倒序
    names = sorted(set(stats.keys()) | set(overview.keys()))
    mine: dict[str, MyExercise] = {}
    if names:
        mine = {
            m.name: m
            for m in session.exec(select(MyExercise).where(col(MyExercise.name).in_(names))).all()
        }
    out = [
        _to_exercise_stat_out(name, stats.get(name), mine.get(name), overview.get(name))
        for name in names
    ]
    out.sort(key=lambda item: (item.last_date or "", item.session_count), reverse=True)
    return out


@router.get("/exercise-history", response_model=ExerciseHistoryOut)
def exercise_history_detail(
    name: str = Query(..., min_length=1, max_length=80),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    uid = bind_request_tenant(auth, require_user_in_prod=True)
    if uid is None:
        return ExerciseHistoryOut(name=name, muscle=None, stat=None, sessions=[])
    payload = get_exercise_history(session, name)
    stat_row = session.exec(
        select(ExerciseStats)
        .where(ExerciseStats.user_id == uid)
        .where(ExerciseStats.exercise_name == name)
    ).first()
    mine_row = session.exec(select(MyExercise).where(MyExercise.name == name)).first()
    overview = overview_from_exercise_history(payload)
    stat_out = _to_exercise_stat_out(name, stat_row, mine_row, overview) if (stat_row or overview) else None
    muscle = (stat_out.muscle if stat_out and stat_out.muscle else payload.get("muscle"))
    return ExerciseHistoryOut(
        name=name,
        muscle=muscle,
        stat=stat_out,
        sessions=payload.get("sessions", []),
    )

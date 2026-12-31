from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
import threading
import time
from typing import Any, Iterator, Optional

from fastapi import HTTPException
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import object_session
from sqlmodel import Session, col, or_, select

from app import cache
from app.models import Exercise, ExerciseStats, MyExercise, TrainingSession, TrainingSetLog, utcnow
from app.tenancy import current_user_id, get_current_profile
from app.time_utils import today_cn, utc_iso
from app.performance import (
    build_session_summary,
    judge_performance,
    judge_session,
    pick_manual_feeling,
    reference_set,
    session_volume,
)
from app.schemas import AdoptRequest, DraftItemIn, SessionInsightOut, SessionOut, SetOut, SetPatch
from app.services.insight_service import prepare_pending_insight
from app.services.nutrition_calc import estimate_session_kcal_range
from app.taxonomy import canonicalize_exercise

_DAY_LOCKS_GUARD = threading.Lock()
_DAY_LOCKS: dict[str, threading.Lock] = {}


def _get_day_lock(key: str) -> threading.Lock:
    with _DAY_LOCKS_GUARD:
        lock = _DAY_LOCKS.get(key)
        if lock is None:
            if len(_DAY_LOCKS) > 512:
                for k, lk in list(_DAY_LOCKS.items()):
                    if not lk.locked():
                        _DAY_LOCKS.pop(k, None)
            lock = threading.Lock()
            _DAY_LOCKS[key] = lock
        return lock


@contextmanager
def _day_session_lock(uid: int | None, day: date) -> Iterator[None]:
    """同用户同日写操作互斥锁（进程内锁 + Redis 分布式锁），防止并发双建活跃场次。"""
    key = f"{uid if uid is not None else 'anon'}:{day.isoformat()}"
    local_lock = _get_day_lock(key)
    redis_key = f"lock:session_day:{key}"
    local_lock.acquire()
    acquired_dist = False
    try:
        for attempt in range(4):
            if cache.acquire_lock(redis_key, ttl_sec=10):
                acquired_dist = True
                break
            if attempt < 3:
                time.sleep(0.08)
        if not acquired_dist:
            raise HTTPException(status_code=409, detail="正在更新今日训练，请稍后再试")
        yield
    finally:
        if acquired_dist:
            cache.release_lock(redis_key)
        local_lock.release()


def _ensure_my_exercise(session: Session, name: str, muscle: str) -> None:
    """并发安全地写入全局动作字典（使用 SAVEPOINT 捕获唯一冲突，不回滚外层事务）。"""
    existing = session.exec(select(MyExercise).where(MyExercise.name == name)).first()
    if existing:
        return
    try:
        with session.begin_nested():
            session.add(MyExercise(name=name, muscle=muscle or "全身"))
            session.flush()
    except IntegrityError:
        pass


def _sets_for_item(item: DraftItemIn) -> int:
    raw = item.meta.get("sets", 3)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 3
    return max(1, min(n, 12))


def _warmup_sets_for_item(item: DraftItemIn) -> int:
    raw = item.meta.get("warmup_sets", 0)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 0
    return max(0, min(n, 6))


def _weight_for_item(item: DraftItemIn) -> float | None:
    w = item.meta.get("weight")
    if w is None:
        return None
    try:
        return float(w)
    except (TypeError, ValueError):
        return None


def _reps_for_item(item: DraftItemIn) -> str | None:
    r = item.meta.get("reps")
    if r is None:
        return None
    return str(r)


def _muscle_for_item(item: DraftItemIn) -> str | None:
    raw = item.meta.get("muscle")
    return str(raw) if raw else None


def set_to_out(row: TrainingSetLog) -> SetOut:
    return SetOut(
        id=row.id or 0,
        session_id=row.session_id,
        exercise_name=row.exercise_name,
        muscle=row.muscle,
        set_index=row.set_index,
        target_reps=row.target_reps,
        target_weight=row.target_weight,
        actual_weight=row.actual_weight,
        actual_reps=row.actual_reps,
        completed=row.completed,
        feeling=row.feeling,
        note=row.note,
        is_warmup=bool(row.is_warmup),
    )


def ordered_sets(sets: list[TrainingSetLog]) -> list[TrainingSetLog]:
    """动作按用户排的顺序，组内按组号。旧数据没排过序时，按写入先后，不按动作名字母。"""
    if any((row.exercise_order or 0) != 0 for row in sets):
        return sorted(sets, key=lambda row: (row.exercise_order or 0, row.set_index, row.id or 0))
    first_id: dict[str, int] = {}
    for row in sets:
        current = first_id.get(row.exercise_name)
        row_id = row.id or 0
        if current is None or row_id < current:
            first_id[row.exercise_name] = row_id
    return sorted(sets, key=lambda row: (first_id.get(row.exercise_name, 0), row.set_index, row.id or 0))


def minutes_from_seconds(seconds: int) -> int | None:
    """计时秒数收成分钟，给海报和以后的热量用。不足 1 分钟但确实练过，记 1。"""
    if seconds <= 0:
        return None
    return max(1, int(round(seconds / 60)))


def _utc_iso(value: datetime | None) -> str | None:
    return utc_iso(value)


def _freeze_timer(sess: TrainingSession) -> int:
    elapsed = int(sess.duration_seconds or 0)
    if sess.timer_started_at is not None:
        elapsed += max(0, int((utcnow() - sess.timer_started_at).total_seconds()))
        sess.duration_seconds = elapsed
        sess.timer_started_at = None
    return elapsed


def _parse_insight(raw: Any) -> SessionInsightOut | None:
    if not raw:
        return None
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except Exception:
            return None
    if not isinstance(raw, dict):
        return None
    try:
        return SessionInsightOut.model_validate(raw)
    except Exception:
        return None


def session_to_out(sess: TrainingSession, sets: list[TrainingSetLog]) -> SessionOut:
    done = sum(1 for s in sets if s.completed)
    ordered = ordered_sets(sets)
    kcal_min: int | None = None
    kcal_max: int | None = None
    if sess.status == "done" and sess.source != "rest" and sess.duration_minutes:
        db_sess = object_session(sess)
        if db_sess is not None:
            profile = get_current_profile(db_sess)
            weight_kg = profile.weight_kg if profile else None
            if weight_kg:
                names = list({s.exercise_name for s in ordered if s.exercise_name})
                mod_map: dict[str, str] = {}
                if names:
                    ex_rows = db_sess.exec(
                        select(Exercise.name_zh, Exercise.modality).where(col(Exercise.name_zh).in_(names))
                    ).all()
                    mod_map = {str(n): str(m) for n, m in ex_rows if n and m}
                kcal_min, kcal_max = estimate_session_kcal_range(
                    weight_kg,
                    sess.duration_minutes,
                    ordered,
                    modalities_by_name=mod_map,
                    split_label=sess.split_label,
                )
    return SessionOut(
        id=sess.id or 0,
        session_date=sess.session_date.isoformat(),
        split_label=sess.split_label,
        source=sess.source,
        status=sess.status,
        note=sess.note,
        total_volume=sess.total_volume,
        session_outcome=sess.session_outcome,
        summary=sess.summary,
        insight=_parse_insight(getattr(sess, "insight_json", None)),
        estimated_kcal_min=kcal_min,
        estimated_kcal_max=kcal_max,
        duration_seconds=int(sess.duration_seconds or 0),
        timer_started_at=_utc_iso(sess.timer_started_at),
        duration_minutes=sess.duration_minutes,
        plan_template_id=sess.plan_template_id,
        plan_block_id=sess.plan_block_id,
        plan_type=sess.plan_type,
        sets=[set_to_out(s) for s in ordered],
        progress={"done": done, "total": len(sets)},
    )


def _sessions_q():
    """用户 JWT 只看自己的课；APP_TOKEN / 评测不按用户滤。"""
    stmt = select(TrainingSession)
    uid = current_user_id()
    if uid is not None:
        stmt = stmt.where(TrainingSession.user_id == uid)
    return stmt


def get_today_active(session: Session, day: date | None = None) -> Optional[SessionOut]:
    """今日指针：优先最新 active（第 2 练进行中），否则最新 done。"""
    day = day or today_cn()
    sess = session.exec(
        _sessions_q()
        .where(TrainingSession.session_date == day)
        .where(TrainingSession.status == "active")
        .order_by(col(TrainingSession.id).desc())
    ).first()
    if not sess:
        sess = session.exec(
            _sessions_q()
            .where(TrainingSession.session_date == day)
            .where(TrainingSession.status == "done")
            .order_by(col(TrainingSession.id).desc())
        ).first()
    if not sess:
        return None
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all())
    return session_to_out(sess, sets)


def mark_rest_today(session: Session, day: date | None = None) -> SessionOut:
    """记今天休息：source=rest、status=done、0 组。已有正式训练完成则拒绝。"""
    day = day or today_cn()
    uid = current_user_id()
    with _day_session_lock(uid, day):
        existing = session.exec(
            _sessions_q()
            .where(TrainingSession.session_date == day)
            .where(or_(TrainingSession.status == "active", TrainingSession.status == "done"))
            .order_by(col(TrainingSession.id).desc())
        ).first()
        if existing and existing.source == "rest" and existing.status == "done":
            return session_to_out(existing, [])
        if existing and existing.status == "done" and existing.source != "rest":
            raise HTTPException(status_code=409, detail="今日已有训练记录，不能再记成休息日")
        if existing and existing.status == "active":
            abandon_today_active(session, day)
            session.commit()

        sess = TrainingSession(
            user_id=uid,
            session_date=day,
            split_label="休息",
            source="rest",
            status="done",
            total_volume=0,
            session_outcome="休息",
            summary="今天记为休息日。",
            duration_seconds=0,
            duration_minutes=0,
        )
        session.add(sess)
        session.commit()
        session.refresh(sess)
        return session_to_out(sess, [])


def abandon_today_active(session: Session, day: date) -> None:
    rows = session.exec(
        _sessions_q()
        .where(TrainingSession.session_date == day)
        .where(TrainingSession.status == "active")
    ).all()
    for r in rows:
        r.status = "abandoned"
        session.add(r)


def abandon_today_done(session: Session, day: date) -> None:
    rows = session.exec(
        _sessions_q()
        .where(TrainingSession.session_date == day)
        .where(TrainingSession.status == "done")
    ).all()
    for r in rows:
        r.status = "abandoned"
        session.add(r)


def today_has_done(session: Session, day: date | None = None) -> bool:
    day = day or today_cn()
    row = session.exec(
        _sessions_q()
        .where(TrainingSession.session_date == day)
        .where(TrainingSession.status == "done")
        .where(TrainingSession.source != "rest")
        .limit(1)
    ).first()
    return row is not None


def add_exercise_to_today(
    session: Session,
    *,
    exercise_id: str | None = None,
    name: str | None = None,
    sets: int = 3,
    reps: str = "8-12",
    weight: float | None = None,
) -> SessionOut:
    """把单个动作追加到今日 active 场次；没有则新建加练（今日已完成也可再开一场）。"""
    from app.models import Exercise
    from app.services.public_catalog import resolve_by_names

    day = today_cn()

    ex: Exercise | None = None
    if exercise_id:
        ex = session.get(Exercise, exercise_id)
        if ex and not ex.is_valid_exercise:
            ex = None
    if not ex and name:
        hit = resolve_by_names(session, [name]).get(name.strip())
        if hit:
            ex = session.get(Exercise, hit["id"])
    if not ex:
        raise HTTPException(status_code=404, detail="动作不存在")

    exercise_name = canonicalize_exercise(ex.name_zh) or ex.name_zh
    muscle = ex.muscle or "全身"
    n_sets = max(1, min(int(sets or 3), 12))
    target_reps = (reps or "8-12").strip() or "8-12"

    uid = current_user_id()
    with _day_session_lock(uid, day):
        sess = session.exec(
            _sessions_q()
            .where(TrainingSession.session_date == day)
            .where(TrainingSession.status == "active")
            .order_by(col(TrainingSession.id).desc())
        ).first()

        if not sess:
            sess = TrainingSession(
                user_id=uid,
                session_date=day,
                split_label="加练",
                source="adopted",
                status="active",
            )
            session.add(sess)
            session.commit()
            session.refresh(sess)
            next_order = 1
        else:
            existing_sets = list(
                session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all()
            )
            next_order = max((s.exercise_order or 0 for s in existing_sets), default=0) + 1

        _ensure_my_exercise(session, exercise_name, muscle)

        new_rows: list[TrainingSetLog] = []
        for i in range(1, n_sets + 1):
            row = TrainingSetLog(
                session_id=sess.id or 0,
                exercise_name=exercise_name,
                exercise_id=ex.id if ex else None,
                muscle=muscle,
                exercise_order=next_order,
                set_index=i,
                target_reps=target_reps,
                target_weight=weight,
                actual_weight=weight,
            )
            session.add(row)
            new_rows.append(row)
        session.commit()
        for row in new_rows:
            session.refresh(row)
        session.refresh(sess)
        all_sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all())
        return session_to_out(sess, all_sets)


def adopt_draft(session: Session, body: AdoptRequest) -> SessionOut:
    offset = int(getattr(body, "target_date_offset", 0) or 0)
    day = today_cn() + timedelta(days=offset)
    selected = [it for it in body.items if it.selected]
    if not selected:
        selected = list(body.items)

    uid = current_user_id()
    with _day_session_lock(uid, day):
        append_today = bool(body.append_today)
        if offset == 1:
            # 设为明日待练：仅替换明日待练，绝不覆盖今日进行中或已完成记录
            abandon_today_active(session, day)
        elif append_today:
            # 追加第 2 练：保留已完成；覆盖未完成仍走 replace 分支
            # 若仍有 active，先强行清掉再开新场（不并行两条 active）
            abandon_today_active(session, day)
        else:
            if body.replace_today and today_has_done(session, day) and not body.force_replace_done:
                raise HTTPException(
                    status_code=409,
                    detail="今日训练已完成。若要再开一场请用 append_today；若要覆盖重来请确认 force_replace_done。",
                )

            if body.replace_today:
                abandon_today_active(session, day)
                if body.force_replace_done:
                    abandon_today_done(session, day)

        split = body.split_label
        if not split and "·" in body.title:
            split = body.title.split("·", 1)[-1].strip()

        plan_type = body.plan_type
        if not plan_type and body.plan_template_id:
            plan_type = "framework"
        quote = (body.coach_quote or "").strip() or None
        if quote and len(quote) > 200:
            quote = quote[:200]
        sess = TrainingSession(
            user_id=uid,
            session_date=day,
            split_label=split,
            source="adopted",
            status="active",
            note=quote,
            plan_template_id=body.plan_template_id,
            plan_block_id=body.plan_block_id,
            plan_type=plan_type,
        )
        session.add(sess)
        session.commit()
        session.refresh(sess)

        from app.services.public_catalog import resolve_by_names

        set_rows: list[TrainingSetLog] = []
        name_ids = resolve_by_names(session, [canonicalize_exercise(it.title) for it in selected])
        for order, item in enumerate(selected, start=1):
            name = canonicalize_exercise(item.title)
            muscle = _muscle_for_item(item)
            n_sets = _sets_for_item(item)
            warmup_n = _warmup_sets_for_item(item)
            weight = _weight_for_item(item)
            reps = _reps_for_item(item)
            meta = item.meta if isinstance(getattr(item, "meta", None), dict) else {}
            eid = meta.get("exercise_id") if isinstance(meta, dict) else None
            if not isinstance(eid, str) or not eid.strip():
                hit = name_ids.get(name) or name_ids.get(item.title)
                eid = hit.get("id") if isinstance(hit, dict) else None
            else:
                eid = eid.strip()
            _ensure_my_exercise(session, name, muscle or "全身")
            set_index = 1
            for _ in range(warmup_n):
                row = TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name=name,
                    exercise_id=eid,
                    muscle=muscle,
                    exercise_order=order,
                    set_index=set_index,
                    target_reps=reps,
                    target_weight=weight,
                    actual_weight=weight,
                    is_warmup=True,
                )
                session.add(row)
                set_rows.append(row)
                set_index += 1
            for _ in range(n_sets):
                row = TrainingSetLog(
                    session_id=sess.id or 0,
                    exercise_name=name,
                    exercise_id=eid,
                    muscle=muscle,
                    exercise_order=order,
                    set_index=set_index,
                    target_reps=reps,
                    target_weight=weight,
                    actual_weight=weight,
                    is_warmup=False,
                )
                session.add(row)
                set_rows.append(row)
                set_index += 1

        session.commit()
        for r in set_rows:
            session.refresh(r)
        session.refresh(sess)
        return session_to_out(sess, set_rows)


def reorder_exercises(session: Session, session_id: int, names: list[str]) -> SessionOut:
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    rows = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    rank: dict[str, int] = {}
    for index, name in enumerate(names):
        rank[name] = index
        rank[canonicalize_exercise(name)] = index

    def sort_key(row: TrainingSetLog) -> tuple[int, int]:
        if row.exercise_name in rank:
            return (rank[row.exercise_name], row.id or 0)
        return (10_000 + (row.exercise_order or 0), row.id or 0)

    ordered_names: list[str] = []
    for row in sorted(rows, key=sort_key):
        if row.exercise_name not in ordered_names:
            ordered_names.append(row.exercise_name)
    for row in rows:
        row.exercise_order = ordered_names.index(row.exercise_name) + 1
        session.add(row)
    session.commit()
    for row in rows:
        session.refresh(row)
    session.refresh(sess)
    return session_to_out(sess, rows)


def patch_set(session: Session, set_id: int, body: SetPatch) -> SetOut:
    row = session.get(TrainingSetLog, set_id)
    if not row:
        raise KeyError("set not found")
    sess = _assert_session_owner(session.get(TrainingSession, row.session_id))
    if sess.status in ("done", "abandoned"):
        raise ValueError("已结束的训练场次不可修改组记录")
    fields = body.model_fields_set
    if "completed" in fields and body.completed is not None:
        row.completed = body.completed
        row.completed_at = utcnow() if body.completed else None
        if body.completed and row.actual_weight is None and row.target_weight is not None:
            row.actual_weight = row.target_weight
    # 允许显式写成 null（自重）；仅看字段是否出现在请求里
    if "actual_weight" in fields:
        row.actual_weight = body.actual_weight
    if "actual_reps" in fields:
        row.actual_reps = body.actual_reps
    if "feeling" in fields:
        row.feeling = body.feeling
    if "note" in fields:
        row.note = body.note
    if "muscle" in fields:
        row.muscle = body.muscle or None
    if "target_weight" in fields:
        row.target_weight = body.target_weight
        if row.actual_weight is None and body.target_weight is not None:
            row.actual_weight = body.target_weight
    session.add(row)
    session.commit()
    session.refresh(row)
    return set_to_out(row)


def recompute_stats_for_exercise(
    session: Session,
    exercise_name: str,
    session_sets: list[TrainingSetLog] | None = None,
    *,
    uid: int | None = None,
) -> None:
    name = canonicalize_exercise(exercise_name)
    if session_sets is not None:
        outcome = judge_performance(session_sets)
        if outcome is None:
            # 一组都没勾：这次跳过，不改上次重量和表现
            return
        manual = pick_manual_feeling(session_sets)
    else:
        outcome = None
        manual = None

    uid = uid if uid is not None else current_user_id()
    rows_q = (
        select(TrainingSetLog, TrainingSession.session_date)
        .join(TrainingSession, TrainingSetLog.session_id == TrainingSession.id)
        .where(TrainingSetLog.exercise_name == name)
        .where(TrainingSetLog.completed == True)  # noqa: E712
        .where(TrainingSetLog.is_warmup == False)  # noqa: E712
        .where(TrainingSession.status != "abandoned")
        .where(TrainingSession.source != "rest")
    )
    if uid is not None:
        rows_q = rows_q.where(TrainingSession.user_id == uid)
    joined_rows = session.exec(
        rows_q.order_by(
            col(TrainingSession.session_date).desc(),
            col(TrainingSession.id).desc(),
            col(TrainingSetLog.id).desc(),
        ).limit(200)
    ).all()
    if not joined_rows:
        return
    rows = [r for r, _d in joined_rows]
    latest = rows[0]

    # 按场次聚合每场的最高负重和最高 1RM，避免同场多组互比、以及轻重量冲掉历史 PR
    sess_top_weights: list[float] = []
    sess_top_1rms: list[float] = []
    by_sess: dict[int, list[TrainingSetLog]] = {}
    for r in rows:
        by_sess.setdefault(r.session_id, []).append(r)
    for _sid, s_rows in by_sess.items():
        ws = [float(x.actual_weight) for x in s_rows if x.actual_weight is not None and x.actual_weight > 0]
        if ws:
            sess_top_weights.append(max(ws))
        orms = [
            round(float(x.actual_weight) * (1 + int(x.actual_reps) / 30), 1)
            for x in s_rows
            if x.actual_weight is not None
            and x.actual_weight > 0
            and x.actual_reps is not None
            and x.actual_reps > 0
        ]
        if orms:
            sess_top_1rms.append(max(orms))

    best = max(sess_top_weights) if sess_top_weights else None
    trend = "→"
    if len(sess_top_weights) >= 2:
        if sess_top_weights[0] > sess_top_weights[1]:
            trend = "↑"
        elif sess_top_weights[0] < sess_top_weights[1]:
            trend = "↓"

    stats_q = select(ExerciseStats).where(ExerciseStats.exercise_name == name)
    if uid is not None:
        stats_q = stats_q.where(ExerciseStats.user_id == uid)
    else:
        stats_q = stats_q.where(ExerciseStats.user_id == None)  # noqa: E711
    stats = session.exec(stats_q).first()
    if not stats:
        stats = ExerciseStats(user_id=uid, exercise_name=name)
    ref = reference_set(session_sets) if session_sets is not None else None
    if ref is not None and ref.actual_weight is not None:
        stats.last_weight = ref.actual_weight
        stats.last_reps = ref.actual_reps
    else:
        stats.last_weight = latest.actual_weight
        stats.last_reps = latest.actual_reps
    if session_sets is not None:
        stats.last_feeling = manual
        stats.last_outcome = outcome
    else:
        stats.last_feeling = latest.feeling
    if best is not None:
        stats.best_weight = max(best, stats.best_weight) if stats.best_weight is not None else best
    stats.trend = trend

    # ── 1RM 估算（按最近 5 个有负重的场次顶组 1RM 取平均） ──
    import json

    recent_1rm = list(reversed(sess_top_1rms[:5]))
    if recent_1rm:
        stats.recent_1rm_samples = json.dumps(recent_1rm)
        stats.estimate_1rm = round(sum(recent_1rm) / len(recent_1rm), 1)
        if stats.best_estimate_1rm is None or stats.estimate_1rm > stats.best_estimate_1rm:
            stats.best_estimate_1rm = stats.estimate_1rm

    stats.updated_at = utcnow()
    session.add(stats)


def set_timer(session: Session, session_id: int, action: str) -> SessionOut:
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    if sess.status == "done":
        raise ValueError("session already done")
    now = utcnow()
    if action == "start":
        if sess.timer_started_at is None:
            sess.timer_started_at = now
    elif action == "pause":
        _freeze_timer(sess)
    else:
        raise ValueError("unknown timer action")
    session.add(sess)
    session.commit()
    session.refresh(sess)
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    return session_to_out(sess, sets)


def set_recorded_duration(session: Session, session_id: int, duration_minutes: int) -> SessionOut:
    """改这场实际练了多久。完成之后也能改，重新生成总结不会覆盖它。"""
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    sess.duration_minutes = int(duration_minutes)
    sess.duration_seconds = int(duration_minutes) * 60
    sess.duration_source = "manual"
    sess.timer_started_at = None
    session.add(sess)
    session.commit()
    session.refresh(sess)
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    return session_to_out(sess, sets)


def set_exercise_feedback(
    session: Session,
    session_id: int,
    exercise_name: str,
    *,
    feeling: str | None = None,
    has_feeling: bool = False,
    note: str | None = None,
    has_note: bool = False,
) -> SessionOut:
    """Update exercise-level feeling and/or note cleanly across working sets."""
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    target_rows = [s for s in ordered_sets(sets) if s.exercise_name == exercise_name]
    if not target_rows:
        raise KeyError("exercise not found")
    working = [s for s in target_rows if not s.is_warmup] or target_rows
    if has_feeling:
        for row in working:
            row.feeling = feeling
            session.add(row)
    if has_note:
        cleaned = note.strip() if isinstance(note, str) and note.strip() else None
        for idx, row in enumerate(working):
            row.note = cleaned if idx == 0 else None
            session.add(row)
    session.commit()
    session.refresh(sess)
    refreshed = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    return session_to_out(sess, refreshed)


def complete_session_checked(
    session: Session,
    session_id: int,
    duration_minutes: int | None = None,
) -> tuple[SessionOut, bool]:
    """原子 CAS 结算，返回 (SessionOut, is_first_complete)。仅赢家推进状态与统计。"""
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    if sess.status == "abandoned" or sess.source == "rest":
        raise ValueError("cannot complete abandoned or rest session")
    owner_uid = sess.user_id if sess.user_id is not None else current_user_id()

    # 原子 CAS 判定首次结算：仅允许 draft/active 推进到 done（排除 abandoned 与已 done 竞态），
    # 彻底防止并发覆盖 duration_minutes 或重复触发 ExerciseStats/Insight 写入。
    cas_stmt = (
        sa_update(TrainingSession)
        .where(TrainingSession.id == session_id)
        .where(col(TrainingSession.status).in_(["draft", "active"]))
    )
    if owner_uid is not None:
        cas_stmt = cas_stmt.where(TrainingSession.user_id == owner_uid)
    cas_res = session.execute(cas_stmt.values(status="done"))
    first_complete = int(cas_res.rowcount or 0) == 1
    if not first_complete:
        session.commit()
        session.refresh(sess)
        if sess.status == "abandoned":
            raise ValueError("cannot complete abandoned or rest session")
        sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
        return session_to_out(sess, sets), False

    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    by_name: dict[str, list[TrainingSetLog]] = {}
    for s in sets:
        by_name.setdefault(s.exercise_name, []).append(s)
    outcomes: list[tuple[str, str]] = []
    for name, group in by_name.items():
        outcome = judge_performance(group)
        if outcome is None:
            continue
        outcomes.append((name, outcome))
        recompute_stats_for_exercise(session, name, session_sets=group, uid=owner_uid)
    volume = session_volume(sets)
    session_outcome = judge_session([o for _, o in outcomes])
    seconds = _freeze_timer(sess)
    if duration_minutes is not None:
        sess.duration_seconds = int(duration_minutes) * 60
        sess.duration_minutes = int(duration_minutes)
        sess.duration_source = "manual"
    else:
        sess.duration_minutes = minutes_from_seconds(seconds)
        sess.duration_source = "timer" if sess.duration_minutes else None
    recorded_minutes = sess.duration_minutes
    groups = [(name, outcome, by_name[name]) for name, outcome in outcomes]
    sess.total_volume = volume
    sess.session_outcome = session_outcome
    sess.status = "done"
    session.add(sess)
    session.flush()

    insight = prepare_pending_insight(session, session_id, uid=owner_uid)
    sess.insight_json = insight
    headline = str(insight.get("headline") or "").strip() if isinstance(insight, dict) else ""
    sess.summary = headline or build_session_summary(sess.split_label, groups, recorded_minutes)
    session.add(sess)
    session.commit()
    session.refresh(sess)
    try:
        from app.cache_keys import invalidate_nutrition_day_cache

        invalidate_nutrition_day_cache(owner_uid)
    except Exception:  # noqa: BLE001
        pass
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    return session_to_out(sess, sets), True


def complete_session(
    session: Session,
    session_id: int,
    duration_minutes: int | None = None,
) -> SessionOut:
    out, _ = complete_session_checked(session, session_id, duration_minutes=duration_minutes)
    return out


def get_tomorrow_active(session: Session) -> Optional[SessionOut]:
    """明日待练：返回明天的最新 active 场次（不干扰今日）。"""
    day = today_cn() + timedelta(days=1)
    sess = session.exec(
        _sessions_q()
        .where(TrainingSession.session_date == day)
        .where(TrainingSession.status == "active")
        .order_by(col(TrainingSession.id).desc())
    ).first()
    if not sess:
        return None
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all())
    return session_to_out(sess, sets)


def promote_session_to_today(
    session: Session,
    session_id: int,
    *,
    append_today: bool = False,
    force_replace_done: bool = False,
) -> SessionOut:
    """将明日待练提前挪到今天开练（沿用今日冲突保护）。"""
    today = today_cn()
    uid = current_user_id()
    with _day_session_lock(uid, today):
        sess = _assert_session_owner(session.get(TrainingSession, session_id))
        if sess.status != "active":
            raise HTTPException(status_code=400, detail="只能将待练场次提前到今天")
        if sess.session_date != today:
            if append_today:
                abandon_today_active(session, today)
            else:
                if today_has_done(session, today) and not force_replace_done:
                    raise HTTPException(
                        status_code=409,
                        detail="今日训练已完成。若要再开一场请用 append_today；若要覆盖重来请确认 force_replace_done。",
                    )
                abandon_today_active(session, today)
                if force_replace_done:
                    abandon_today_done(session, today)
            sess.session_date = today
            session.add(sess)
            session.commit()
            session.refresh(sess)
        sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all())
        return session_to_out(sess, sets)


def abandon_session_by_id(session: Session, session_id: int) -> None:
    """取消未完成的待练计划（如明日待练预约），不动已完成历史。"""
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    if sess.status != "active":
        raise HTTPException(status_code=400, detail="只能取消进行中或待练计划")
    sess.status = "abandoned"
    session.add(sess)
    session.commit()


def list_sessions(
    session: Session,
    limit: int = 20,
    *,
    exclude_rest: bool = False,
) -> list[SessionOut]:
    stmt = (
        _sessions_q()
        .where(TrainingSession.session_date <= today_cn())
        .where(or_(TrainingSession.status == "active", TrainingSession.status == "done"))
    )
    if exclude_rest:
        stmt = stmt.where(TrainingSession.source != "rest")
    rows = session.exec(
        stmt.order_by(col(TrainingSession.session_date).desc(), col(TrainingSession.id).desc()).limit(limit)
    ).all()
    out: list[SessionOut] = []
    for sess in rows:
        sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == sess.id)).all())
        out.append(session_to_out(sess, sets))
    return out


def _assert_session_owner(sess: TrainingSession | None) -> TrainingSession:
    if not sess:
        raise KeyError("session not found")
    uid = current_user_id()
    if uid is not None and sess.user_id != uid:
        raise KeyError("session not found")
    return sess


def get_session_detail(session: Session, session_id: int) -> SessionOut:
    sess = _assert_session_owner(session.get(TrainingSession, session_id))
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())
    return session_to_out(sess, sets)


def build_coach_session_context(session: Session, session_id: int) -> str:
    """构建供大模型复盘的深度上下文：包含学员画像、纵向历史对比、今日现场各动作表现、体感与备注。"""
    from app.models import Profile

    sess = session.get(TrainingSession, session_id)
    if not sess:
        return ""
    profile = get_current_profile(session)
    sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == session_id)).all())

    p_info = []
    if profile:
        goal_val = profile.goal.value if hasattr(profile.goal, "value") else str(profile.goal)
        exp_val = profile.experience.value if hasattr(profile.experience, "value") else str(profile.experience)
        p_info.append(f"目标：{goal_val}")
        p_info.append(f"经验：{exp_val}")
        if profile.height_cm:
            p_info.append(f"身高：{profile.height_cm:g}cm")
        if profile.weight_kg:
            p_info.append(f"体重：{profile.weight_kg}kg")
        minutes = getattr(profile, "session_minutes", None) or 45
        p_info.append(f"单次约{minutes}分钟")
        if profile.preferences:
            p_info.append(f"器械：{'/'.join(profile.preferences)}")
        if profile.injuries:
            p_info.append(f"伤痛：{'、'.join(profile.injuries)}")
    profile_line = " | ".join(p_info) if p_info else "无画像信息"

    split = sess.split_label or "训练"
    if sess.duration_source == "timer" and sess.duration_minutes:
        duration = f"{sess.duration_minutes}分钟（计时器记录，可以用来看节奏和组间）"
    elif sess.duration_source == "manual" and sess.duration_minutes:
        duration = (
            f"学员事后补记约{sess.duration_minutes}分钟"
            "（没开计时，不能用来判断练得仓促或组间休息）"
        )
    elif sess.duration_minutes:
        duration = (
            f"记录了{sess.duration_minutes}分钟，但分不清是不是计时器"
            "（不要用它判断节奏或组间）"
        )
    else:
        duration = "未开计时，时长没有参考意义，复盘不要提时长、节奏或组间休息"
    outcome = sess.session_outcome or "完成"

    by_name: dict[str, list[TrainingSetLog]] = {}
    for s in sets:
        by_name.setdefault(s.exercise_name, []).append(s)

    exercise_lines = []
    for name, group in by_name.items():
        done_sets = [s for s in group if s.completed]
        if not done_sets:
            exercise_lines.append(f"- 【{name}】：计划{len(group)}组，全部跳过/未执行。")
            continue

        prev_q = (
            select(TrainingSetLog)
            .join(TrainingSession, TrainingSetLog.session_id == TrainingSession.id)
            .where(TrainingSetLog.exercise_name == name)
            .where(TrainingSetLog.session_id != session_id)
            .where(TrainingSetLog.completed == True)  # noqa: E712
            .where(TrainingSetLog.is_warmup == False)  # noqa: E712
            .where(TrainingSession.status == "done")
            .where(TrainingSession.source != "rest")
        )
        owner_uid = sess.user_id if sess.user_id is not None else current_user_id()
        if owner_uid is not None:
            prev_q = prev_q.where(TrainingSession.user_id == owner_uid)
        prev_logs = list(
            session.exec(prev_q.order_by(col(TrainingSetLog.id).desc()).limit(20)).all()
        )

        weights = [s.actual_weight for s in done_sets if s.actual_weight is not None]
        today_max_w = max(weights) if weights else None
        target_w = done_sets[0].target_weight
        target_r = done_sets[0].target_reps

        prev_weights = [s.actual_weight for s in prev_logs if s.actual_weight is not None]
        prev_best_w = max(prev_weights) if prev_weights else None
        prev_last_w = prev_logs[0].actual_weight if prev_logs else None

        perf = judge_performance(group) or "完成"

        desc_parts = [f"完成{len(done_sets)}/{len(group)}组"]
        if target_w is not None:
            desc_parts.append(f"计划{target_w}kg×{target_r or '目标次数'}")
        if today_max_w is not None:
            desc_parts.append(f"今日实际最高{today_max_w}kg")
        elif target_w is None:
            desc_parts.append("自重/轻量")

        if prev_best_w is not None and today_max_w is not None:
            if today_max_w > prev_best_w:
                desc_parts.append(f"【突破历史最好PR】此前最好{prev_best_w}kg，本次+{(today_max_w - prev_best_w):.1f}kg")
            elif today_max_w == prev_best_w:
                desc_parts.append(f"追平历史最好{prev_best_w}kg")
            elif prev_last_w is not None and today_max_w > prev_last_w:
                desc_parts.append(f"比上次({prev_last_w}kg)有所提升")
            elif prev_last_w is not None and today_max_w < prev_last_w:
                desc_parts.append(f"比上次({prev_last_w}kg)降重，负荷未给满")
        elif not prev_logs:
            desc_parts.append("【首次记录该动作】")

        feelings = [s.feeling for s in done_sets if s.feeling]
        if feelings:
            desc_parts.append(f"学员打标体感：{'/'.join(feelings)}")

        notes = [s.note.strip() for s in done_sets if s.note and s.note.strip()]
        if notes:
            desc_parts.append(f"学员备注：{'；'.join(notes)}")

        desc_parts.append(f"单项判定：{perf}")
        exercise_lines.append(f"- 【{name}】：{'，'.join(desc_parts)}")

    return (
        f"【学员画像】{profile_line}\n"
        f"【本场训练】部位：{split} | 记录时长：{duration} | 系统综合状态：{outcome}\n"
        f"【各动作纵向历史对比与现场表现】\n"
        + "\n".join(exercise_lines)
    )

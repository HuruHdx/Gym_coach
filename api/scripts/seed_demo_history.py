r"""Seed 28 days of realistic training history for a dedicated demo account.

Usage (run from api/):
    .\.venv\Scripts\python.exe scripts\seed_demo_history.py
    .\.venv\Scripts\python.exe scripts\seed_demo_history.py --phone 13900000001 --reset
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from sqlmodel import Session, select

from app.auth import hash_password
from app.db import engine, init_db
from app.models import (
    ExerciseStats,
    Experience,
    Goal,
    MyExercise,
    Profile,
    ProfileHistory,
    TrainingSession,
    TrainingSetLog,
    User,
)
from app.performance import judge_performance, judge_session, session_volume
from app.services.insight_service import build_session_insight_facts, rule_fallback_insight
from app.services.nutrition_calc import sync_profile_nutrition_targets
from app.services.session_service import recompute_stats_for_exercise
from app.tenancy import set_current_user_id

DEFAULT_PHONE = "13900000001"
DEFAULT_PASS = "demo1234"
DEFAULT_NICK = "演示铁子"


def _build_sessions_plan(today: date) -> list[dict[str, Any]]:
    """12 realistic sessions across 28 days (4 push/pull/leg cycles with progression & 1 fatigue dip)."""
    # Day offsets from today (oldest -> newest)
    offsets = [27, 25, 23, 20, 18, 16, 13, 11, 9, 6, 4, 1]
    specs: list[dict[str, Any]] = []

    for idx, off in enumerate(offsets):
        cycle = idx // 3  # 0..3
        kind = idx % 3    # 0=Push, 1=Pull, 2=Legs
        day = today - timedelta(days=off)

        if kind == 0:
            bench_w = [60.0, 62.5, 65.0, 67.5][cycle]
            inc_w = [20.0, 22.5, 22.5, 25.0][cycle]
            fly_w = [15.0, 15.0, 17.5, 17.5][cycle]
            pushdown_w = [22.5, 25.0, 25.0, 27.5][cycle]
            bench_note = "推得稳，底端停顿更扎实" if cycle == 3 else None
            inc_feeling = "力竭" if cycle == 2 else "合适"
            inc_note = "最后一组右肩前侧略紧" if cycle == 2 else None
            specs.append({
                "date": day,
                "split": "推日（胸/肩/三头）",
                "minutes": 50 + cycle * 2,
                "exercises": [
                    ("杠铃卧推", "胸", bench_w, "6-8", [8, 8, 7, 6], 1, 40.0, "合适", bench_note),
                    ("上斜哑铃卧推", "胸", inc_w, "8-10", [10, 10, 8], 0, None, inc_feeling, inc_note),
                    ("绳索夹胸", "胸", fly_w, "12-15", [14, 13, 12], 0, None, "合适", None),
                    ("绳索下压", "臂", pushdown_w, "10-12", [12, 11, 10], 0, None, "力竭" if cycle >= 2 else "合适", None),
                ],
            })
        elif kind == 1:
            pulldown_w = [45.0, 47.5, 50.0, 52.5][cycle]
            row_w = [40.0, 42.5, 45.0, 45.0][cycle]
            curl_w = [12.5, 12.5, 15.0, 15.0][cycle]
            specs.append({
                "date": day,
                "split": "拉日（背/二头）",
                "minutes": 48 + cycle * 2,
                "exercises": [
                    ("高位下拉", "背", pulldown_w, "8-10", [10, 10, 9, 8], 1, 30.0, "合适", None),
                    ("杠铃划船", "背", row_w, "8-10", [10, 9, 8], 0, None, "合适", None),
                    ("坐姿器械划船", "背", row_w + 5, "10-12", [12, 11, 10], 0, None, "合适", None),
                    ("哑铃弯举", "臂", curl_w, "10-12", [12, 11, 10], 0, None, "力竭" if cycle == 3 else "合适", None),
                ],
            })
        else:
            # Cycle 2 intentionally simulates lower-back tightness deload for realistic analysis testing
            is_deload = cycle == 2
            squat_w = 75.0 if is_deload else [80.0, 85.0, 75.0, 87.5][cycle]
            squat_reps = [8, 8, 8] if is_deload else [8, 8, 7, 6]
            squat_note = "腰紧主动降重稳住" if is_deload else ("深蹲稳住新重量" if cycle == 3 else None)
            leg_press_w = 110.0 if is_deload else [120.0, 130.0, 110.0, 135.0][cycle]
            curl_w = [35.0, 37.5, 35.0, 40.0][cycle]
            specs.append({
                "date": day,
                "split": "腿臀核心",
                "minutes": 46 if is_deload else 55,
                "exercises": [
                    ("杠铃深蹲", "腿", squat_w, "6-8", squat_reps, 1, 50.0, "力竭" if cycle == 1 else "合适", squat_note),
                    ("滑车45度腿举", "腿", leg_press_w, "10-12", [12, 12, 10], 0, None, "合适", None),
                    ("俯卧腿弯举", "腿", curl_w, "10-12", [12, 11, 10], 0, None, "合适", None),
                    ("平板支撑", "核心", None, "45s", [45, 45, 40], 0, None, "轻松", None),
                ],
            })
    return specs


def _wipe_user_training(db: Session, user_id: int) -> None:
    sess_ids = [
        s.id for s in db.exec(select(TrainingSession).where(TrainingSession.user_id == user_id)).all() if s.id
    ]
    if sess_ids:
        for row in db.exec(select(TrainingSetLog).where(TrainingSetLog.session_id.in_(sess_ids))).all():  # type: ignore[attr-defined]
            db.delete(row)
        for row in db.exec(select(TrainingSession).where(TrainingSession.user_id == user_id)).all():
            db.delete(row)
    for row in db.exec(select(ExerciseStats).where(ExerciseStats.user_id == user_id)).all():
        db.delete(row)
    for row in db.exec(select(ProfileHistory).where(ProfileHistory.user_id == user_id)).all():
        db.delete(row)
    db.commit()


def seed_demo(phone: str, password: str, *, reset: bool = False) -> None:
    init_db()
    today = date.today()
    with Session(engine) as db:
        user = db.exec(select(User).where(User.phone == phone)).first()
        if not user:
            user = User(
                phone=phone,
                password_hash=hash_password(password),
                display_name=DEFAULT_NICK,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        uid = user.id or 0

        existing_sessions = db.exec(
            select(TrainingSession).where(TrainingSession.user_id == uid)
        ).all()
        if existing_sessions and not reset:
            print(f"skip: user {phone} (id={uid}) already has {len(existing_sessions)} sessions. Use --reset to rebuild.")
            return
        if reset:
            _wipe_user_training(db, uid)

        profile = db.exec(select(Profile).where(Profile.user_id == uid)).first()
        if not profile:
            profile = Profile(user_id=uid)
        profile.goal = Goal.BULK
        profile.experience = Experience.INTERMEDIATE
        profile.gender = "男"
        profile.birth_date = "1996-06-15"
        profile.height_cm = 178.0
        profile.weight_kg = 73.4
        profile.days_per_week = 4
        profile.session_minutes = 55
        profile.activity_level = "moderate"
        profile.preferences = ["器械", "自由重量", "绳索", "自重"]
        profile.injuries = []
        sync_profile_nutrition_targets(profile)
        db.add(profile)
        db.commit()

        # 8 weight history points over past 28 days
        weight_points = [
            (28, 75.2),
            (24, 74.9),
            (20, 74.6),
            (16, 74.3),
            (12, 74.0),
            (8, 73.8),
            (4, 73.6),
            (1, 73.4),
        ]
        prev_w = ""
        for off, w in weight_points:
            ts = datetime.combine(today - timedelta(days=off), datetime.min.time()) + timedelta(hours=8)
            db.add(
                ProfileHistory(
                    user_id=uid,
                    field="weight_kg",
                    old_value=prev_w,
                    new_value=str(w),
                    created_at=ts,
                )
            )
            prev_w = str(w)
        db.commit()

        set_current_user_id(uid)
        try:
            plan = _build_sessions_plan(today)
            for item in plan:
                sess = TrainingSession(
                    user_id=uid,
                    session_date=item["date"],
                    split_label=item["split"],
                    source="adopted",
                    status="done",
                    duration_minutes=item["minutes"],
                    duration_seconds=item["minutes"] * 60,
                    duration_source="timer",
                    created_at=datetime.combine(item["date"], datetime.min.time()) + timedelta(hours=19),
                )
                db.add(sess)
                db.commit()
                db.refresh(sess)

                all_rows: list[TrainingSetLog] = []
                outcomes: list[str] = []
                for order, ex in enumerate(item["exercises"], start=1):
                    name, muscle, weight, target_reps, reps_list, warmups, warm_w, feeling, note = ex
                    if not db.exec(select(MyExercise).where(MyExercise.name == name)).first():
                        db.add(MyExercise(name=name, muscle=muscle))
                    set_idx = 1
                    ex_rows: list[TrainingSetLog] = []
                    for _ in range(warmups):
                        r = TrainingSetLog(
                            session_id=sess.id or 0,
                            exercise_name=name,
                            muscle=muscle,
                            exercise_order=order,
                            set_index=set_idx,
                            target_reps="10",
                            target_weight=warm_w,
                            actual_weight=warm_w,
                            actual_reps=10,
                            completed=True,
                            is_warmup=True,
                        )
                        db.add(r)
                        ex_rows.append(r)
                        set_idx += 1
                    for r_idx, rep in enumerate(reps_list):
                        r = TrainingSetLog(
                            session_id=sess.id or 0,
                            exercise_name=name,
                            muscle=muscle,
                            exercise_order=order,
                            set_index=set_idx,
                            target_reps=target_reps,
                            target_weight=weight,
                            actual_weight=weight,
                            actual_reps=rep,
                            completed=True,
                            feeling=feeling,
                            note=note if r_idx == 0 else None,
                            is_warmup=False,
                        )
                        db.add(r)
                        ex_rows.append(r)
                        set_idx += 1
                    db.flush()
                    out_label = judge_performance(ex_rows)
                    if out_label:
                        outcomes.append(out_label)
                    recompute_stats_for_exercise(db, name, session_sets=ex_rows)
                    all_rows.extend(ex_rows)

                sess.total_volume = session_volume(all_rows)
                sess.session_outcome = judge_session(outcomes)
                db.add(sess)
                db.commit()
                db.refresh(sess)

                metrics, _facts = build_session_insight_facts(db, sess.id or 0, uid=uid)
                insight = rule_fallback_insight(metrics, sess)
                sess.insight_json = insight
                sess.summary = insight["headline"]
                db.add(sess)
                db.commit()
        finally:
            set_current_user_id(None)

        print(f"ok: seeded 12 sessions (28 days) + 8 weight points for demo user {phone} / {password} (id={uid})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed 28-day demo training history.")
    parser.add_argument("--phone", default=DEFAULT_PHONE, help="Demo account phone (default: 13900000001)")
    parser.add_argument("--password", default=DEFAULT_PASS, help="Demo account password (default: demo1234)")
    parser.add_argument("--reset", action="store_true", help="Wipe and re-seed this demo user's sessions")
    args = parser.parse_args()
    seed_demo(args.phone, args.password, reset=args.reset)


if __name__ == "__main__":
    main()

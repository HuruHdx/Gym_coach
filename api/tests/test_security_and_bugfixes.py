"""Regression tests for Batch 1 (P0) & Batch 2 (P1) bug fixes."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.auth import AuthContext, bind_auth, issue_access_token
from app.db import _align_cross_machine_exercise_names, _migrate_classic_coach_core_labels
from app.main import app
from app.models import ExerciseStats, Profile, TrainingSession, TrainingSetLog
from app.services import session_service
from app.tenancy import set_current_user_id
from app.time_utils import today_cn, utc_iso


def _mem_engine():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def test_idor_blocks_cross_user_training_mutations():
    engine = _mem_engine()
    with Session(engine) as db:
        sess_b = TrainingSession(
            user_id=2,
            session_date=today_cn(),
            split_label="胸训",
            source="coach",
            status="active",
        )
        db.add(sess_b)
        db.flush()
        set_b = TrainingSetLog(
            session_id=sess_b.id or 0,
            exercise_name="平板杠铃卧推",
            muscle="胸",
            set_index=1,
            target_reps="8-12",
            target_weight=60.0,
        )
        db.add(set_b)
        db.commit()
        db.refresh(sess_b)
        db.refresh(set_b)

        # User 1 tries to mutate User 2's session / set
        set_current_user_id(1)
        try:
            with pytest.raises(KeyError):
                session_service.patch_set(db, set_b.id or 0, session_service.SetPatch(completed=True))
            with pytest.raises(KeyError):
                session_service.reorder_exercises(db, sess_b.id or 0, ["平板杠铃卧推"])
            with pytest.raises(KeyError):
                session_service.set_timer(db, sess_b.id or 0, "start")
            with pytest.raises(KeyError):
                session_service.set_recorded_duration(db, sess_b.id or 0, 30)
            with pytest.raises(KeyError):
                session_service.complete_session(db, sess_b.id or 0)
        finally:
            set_current_user_id(None)


def test_debug_traces_and_eval_require_admin():
    user_token = issue_access_token(101)
    client = TestClient(app)
    r1 = client.get("/api/debug/traces", headers={"Authorization": f"Bearer {user_token}"})
    assert r1.status_code == 401
    r2 = client.get("/api/feedback", headers={"Authorization": f"Bearer {user_token}"})
    assert r2.status_code == 401
    r3 = client.post(
        "/api/eval/qa",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "深蹲怎么做"},
    )
    assert r3.status_code == 401


def test_empty_db_migration_does_not_crash(monkeypatch):
    engine = _mem_engine()
    import app.db as db_mod

    monkeypatch.setattr(db_mod, "engine", engine)
    # Empty exercises table should safely skip without raising RuntimeError
    _migrate_classic_coach_core_labels()
    _align_cross_machine_exercise_names()


def test_utc_iso_appends_z_and_today_cn():
    naive = datetime(2026, 12, 20, 12, 0, 0)
    assert utc_iso(naive) == "2026-12-20T12:00:00Z"
    aware = datetime(2026, 12, 20, 20, 0, 0, tzinfo=timezone(offset=__import__("datetime").timedelta(hours=8)))
    assert utc_iso(aware) == "2026-12-20T12:00:00Z"
    assert isinstance(today_cn(), date)


def test_memory_write_does_not_mistake_lift_weight_for_bodyweight():
    from app.brain.memory_write import _collect_proposals
    from app.models import Experience, Goal

    p = Profile(user_id=1, goal="增肌", experience="进阶", weight_kg=70.0)
    assert _collect_proposals("卧推 80kg 感觉很稳", p) == []
    assert _collect_proposals("硬拉 100kg 轻松", p) == []
    props = _collect_proposals("我现在体重 75kg 了", p)
    assert props == [("weight_kg", "70", "75")]

"""attach-demo：fill_library_if_missing 三分流与 wrote_to_library。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.models import Exercise, ExerciseMedia, StudioTask, utcnow
from app.services import studio_service


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _seed_task(session: Session, video: Path, *, exercise_id: str | None) -> StudioTask:
    task = StudioTask(
        stored_path=str(video),
        status="done",
        mode="plan_single",
        draft_json={
            "mode": "plan_single",
            "blocks": [
                {
                    "title": "胸",
                    "exercises": [
                        {
                            "id": "row-1",
                            "spoken_name": "卧推",
                            "exercise_name": "杠铃卧推",
                            "exercise_id": exercise_id,
                            "snippet": {"start": 10, "end": 16, "spoken_at": 10},
                        }
                    ],
                }
            ],
        },
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def _seed_exercise(session: Session, eid: str = "bench-1") -> Exercise:
    ex = Exercise(
        id=eid,
        name_en="Bench Press",
        name_zh="杠铃卧推",
        muscle="胸",
        gear="杠铃",
        updated_at=utcnow(),
    )
    session.add(ex)
    session.commit()
    return ex


def _patch_clippers(monkeypatch):
    monkeypatch.setattr(studio_service, "ffmpeg_available", lambda: True)

    def fake_library(session, task, exercise_id, start, end, cover_sec=None):
        return {
            "demo_url": f"/static/exercises/custom/{exercise_id}/demo.mp4",
            "cover_url": f"/static/exercises/custom/{exercise_id}/start.jpg",
        }

    def fake_plan(task, start, end, *, stem, cover_sec=None):
        return {
            "demo_url": f"/static/studio/plan_{stem}.mp4",
            "cover_url": f"/static/studio/plan_{stem}.jpg",
        }

    monkeypatch.setattr(studio_service, "_attach_demo_media", fake_library)
    monkeypatch.setattr(studio_service, "_render_plan_demo_clip", fake_plan)
    monkeypatch.setattr("app.exercises_catalog.reload_all", lambda: None)


def test_fill_library_unbound_plan_only(monkeypatch, tmp_path: Path):
    _patch_clippers(monkeypatch)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    with _session() as session:
        task = _seed_task(session, video, exercise_id=None)
        res = studio_service.attach_demo_now(
            session,
            task_id=int(task.id or 0),
            exercise_id=None,
            start=10,
            end=16,
            row_id="row-1",
            write_to_library=False,
            fill_library_if_missing=True,
        )
        assert res["wrote_to_library"] is False
        assert res["write_to_library"] is False
        assert res["demo"]["demo_url"].startswith("/static/studio/")


def test_fill_library_missing_demo_writes(monkeypatch, tmp_path: Path):
    _patch_clippers(monkeypatch)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    with _session() as session:
        _seed_exercise(session, "bench-1")
        task = _seed_task(session, video, exercise_id="bench-1")
        res = studio_service.attach_demo_now(
            session,
            task_id=int(task.id or 0),
            exercise_id="bench-1",
            start=10,
            end=16,
            row_id="row-1",
            write_to_library=False,
            fill_library_if_missing=True,
        )
        assert res["wrote_to_library"] is True
        assert res["write_to_library"] is True
        assert "/exercises/custom/bench-1/" in res["demo"]["demo_url"]
        session.refresh(task)
        draft = task.draft_json if isinstance(task.draft_json, dict) else {}
        row = draft["blocks"][0]["exercises"][0]
        assert row.get("write_library") is True
        assert row.get("demo_url")


def test_fill_library_existing_demo_plan_only(monkeypatch, tmp_path: Path):
    _patch_clippers(monkeypatch)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    with _session() as session:
        _seed_exercise(session, "bench-1")
        session.add(
            ExerciseMedia(
                exercise_id="bench-1",
                role="demo",
                url="/static/exercises/custom/bench-1/old_demo.mp4",
                status="published",
                source="upload",
            )
        )
        session.commit()
        task = _seed_task(session, video, exercise_id="bench-1")
        res = studio_service.attach_demo_now(
            session,
            task_id=int(task.id or 0),
            exercise_id="bench-1",
            start=10,
            end=16,
            row_id="row-1",
            write_to_library=False,
            fill_library_if_missing=True,
        )
        assert res["wrote_to_library"] is False
        assert res["write_to_library"] is False
        assert res["demo"]["demo_url"].startswith("/static/studio/")
        # 总库旧 demo 未被归档
        old = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == "bench-1",
                ExerciseMedia.role == "demo",
                ExerciseMedia.status == "published",
            )
        ).all()
        assert len(old) == 1
        assert "old_demo" in old[0].url


def test_explicit_write_still_works(monkeypatch, tmp_path: Path):
    _patch_clippers(monkeypatch)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    with _session() as session:
        _seed_exercise(session, "bench-1")
        session.add(
            ExerciseMedia(
                exercise_id="bench-1",
                role="demo",
                url="/static/old.mp4",
                status="published",
                source="upload",
            )
        )
        session.commit()
        task = _seed_task(session, video, exercise_id="bench-1")
        res = studio_service.attach_demo_now(
            session,
            task_id=int(task.id or 0),
            exercise_id="bench-1",
            start=10,
            end=16,
            row_id="row-1",
            write_to_library=True,
            fill_library_if_missing=False,
        )
        assert res["wrote_to_library"] is True

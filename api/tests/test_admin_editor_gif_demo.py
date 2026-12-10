"""demo 槽上传 GIF：转 MP4、补空 image_start、不覆盖已有、失败降级。"""

from __future__ import annotations

from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine, select

from app.models import Exercise, ExerciseMedia, utcnow
from app.services import admin_editor


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _seed_ex(session: Session, *, image_start: str | None = None) -> Exercise:
    ex = Exercise(
        id="gif-demo-1",
        name_en="Test Pushup",
        name_zh="测试俯卧撑",
        muscle="胸",
        gear="自重",
        image_start=image_start,
        updated_at=utcnow(),
    )
    session.add(ex)
    session.commit()
    session.refresh(ex)
    return ex


def test_gif_demo_converts_and_fills_empty_image_start(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "app.services.storage._STATIC_ROOT",
        tmp_path / "static",
    )
    monkeypatch.setattr(admin_editor, "reload_all", lambda: None)

    def fake_convert(*, exercise_id, filename, raw, token):
        return (
            b"fake-mp4",
            ".mp4",
            "video/mp4",
            b"fake-jpg",
            f"exercises/custom/{exercise_id}/start_{token}_gif_cover.jpg",
        )

    monkeypatch.setattr(admin_editor, "_try_gif_demo_transcode", fake_convert)

    with _session() as session:
        _seed_ex(session, image_start=None)
        detail = admin_editor.save_media_bytes(
            session,
            "gif-demo-1",
            role="demo",
            filename="pushup.gif",
            raw=b"GIF89a-raw",
            publish=True,
            source="upload",
        )
        session.refresh(session.get(Exercise, "gif-demo-1"))
        ex = session.get(Exercise, "gif-demo-1")
        assert ex is not None
        assert ex.image_start
        assert ex.image_start.startswith("/static/")
        assert "/static/static/" not in ex.image_start

        demos = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == "gif-demo-1",
                ExerciseMedia.role == "demo",
                ExerciseMedia.status == "published",
            )
        ).all()
        assert len(demos) == 1
        assert demos[0].url.endswith(".mp4")
        assert (demos[0].meta or {}).get("converted_from") == "gif"

        starts = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == "gif-demo-1",
                ExerciseMedia.role == "start",
                ExerciseMedia.status == "published",
            )
        ).all()
        assert len(starts) == 1
        assert starts[0].url == ex.image_start
        assert detail["id"] == "gif-demo-1"


def test_gif_demo_does_not_overwrite_existing_image_start(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.services.storage._STATIC_ROOT", tmp_path / "static")
    monkeypatch.setattr(admin_editor, "reload_all", lambda: None)
    existing = "/static/exercises/custom/gif-demo-1/keep.jpg"

    def fake_convert(*, exercise_id, filename, raw, token):
        return (
            b"fake-mp4",
            ".mp4",
            "video/mp4",
            b"fake-jpg",
            f"exercises/custom/{exercise_id}/start_{token}_gif_cover.jpg",
        )

    monkeypatch.setattr(admin_editor, "_try_gif_demo_transcode", fake_convert)

    with _session() as session:
        _seed_ex(session, image_start=existing)
        admin_editor.save_media_bytes(
            session,
            "gif-demo-1",
            role="demo",
            filename="pushup.gif",
            raw=b"GIF89a-raw",
            publish=True,
        )
        ex = session.get(Exercise, "gif-demo-1")
        assert ex is not None
        assert ex.image_start == existing
        starts = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == "gif-demo-1",
                ExerciseMedia.role == "start",
            )
        ).all()
        assert starts == []


def test_gif_demo_falls_back_when_transcode_fails(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.services.storage._STATIC_ROOT", tmp_path / "static")
    monkeypatch.setattr(admin_editor, "reload_all", lambda: None)
    monkeypatch.setattr(admin_editor, "_try_gif_demo_transcode", lambda **kwargs: None)

    with _session() as session:
        _seed_ex(session, image_start=None)
        admin_editor.save_media_bytes(
            session,
            "gif-demo-1",
            role="demo",
            filename="pushup.gif",
            raw=b"GIF89a-raw",
            publish=True,
        )
        ex = session.get(Exercise, "gif-demo-1")
        assert ex is not None
        assert not ex.image_start
        demos = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == "gif-demo-1",
                ExerciseMedia.role == "demo",
                ExerciseMedia.status == "published",
            )
        ).all()
        assert len(demos) == 1
        assert demos[0].url.endswith(".gif")
        assert (demos[0].meta or {}).get("converted_from") is None

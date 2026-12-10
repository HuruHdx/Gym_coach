"""studio_deps VLM 判定与 confirm_plan(exercise_only) purge_source 漏执行修复。"""

from __future__ import annotations

from sqlmodel import Session, SQLModel, create_engine

from app.config import settings
from app.models import StudioTask
from app.services import studio_service, studio_vlm


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_studio_deps_vlm_matches_vlm_available(monkeypatch):
    monkeypatch.setattr(settings, "vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_api_key", "k")
    monkeypatch.setattr(settings, "vlm_base_url", "https://example.com")
    monkeypatch.setattr(settings, "vlm_model", "m")
    assert studio_vlm.vlm_available() is True
    assert studio_service.studio_deps()["vlm"] is True

    monkeypatch.setattr(settings, "vlm_model", "")
    assert studio_vlm.vlm_available() is False
    assert studio_service.studio_deps()["vlm"] is False

    monkeypatch.setattr(settings, "vlm_model", "m")
    monkeypatch.setattr(settings, "vlm_base_url", "  ")
    assert studio_vlm.vlm_available() is False
    assert studio_service.studio_deps()["vlm"] is False


def test_confirm_plan_exercise_only_runs_purge_source(monkeypatch, tmp_path):
    monkeypatch.setattr(studio_service, "_STUDIO_ROOT", tmp_path / "studio")

    with _session() as session:
        task = StudioTask(
            status="done",
            source_type="upload",
            mode="exercise_only",
            draft_json={
                "mode": "exercise_only",
                "blocks": [
                    {
                        "title": "素材",
                        "exercises": [
                            {
                                "exercise_id": None,
                                "exercise_name": "仅示意",
                                "spoken_name": "仅示意",
                            }
                        ],
                    }
                ],
            },
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        tid = int(task.id)
        task.stored_path = f"/static/studio/{tid}/source.mp4"
        session.add(task)
        session.commit()

        folder = studio_service._task_dir(tid)
        source = folder / "source.mp4"
        source.write_bytes(b"s" * (2 * 1024 * 1024))  # ~2MB，确保 purged_source_mb > 0

        # 避开真正切片；本用例只关心 purge
        monkeypatch.setattr(
            studio_service,
            "_validate_studio_blocks_for_publish",
            lambda *a, **k: None,
        )

        out = studio_service.confirm_plan(
            session,
            task_id=tid,
            publish=True,
            purge_source=True,
        )
        assert out["ok"] is True
        assert out["plan_id"] is None
        assert out["purged_task_ids"] == [tid]
        assert out["purged_source_mb"] >= 1.0
        assert not source.exists()

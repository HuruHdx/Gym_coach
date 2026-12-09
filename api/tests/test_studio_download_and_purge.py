"""工坊下载回退、B 站画质封顶，以及源视频用完即焚。"""

from __future__ import annotations

import io

import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine

from app.models import StudioTask
from app.services import studio_service


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_download_cookie_first_and_stall_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(studio_service, "_STUDIO_ROOT", tmp_path / "studio")
    monkeypatch.setattr(studio_service.shutil, "which", lambda name: "yt-dlp")
    monkeypatch.setattr(
        studio_service,
        "_cookie_args_for_url",
        lambda url, task_id: ["--cookies", "jar.txt"],
    )
    calls: list[list[str]] = []

    def fake_once(**kwargs):
        calls.append(list(kwargs["cookie_arg"]))
        folder = studio_service._task_dir(7)
        if len(calls) == 1:
            (folder / "source.mp4.part").write_bytes(b"partial")
            (folder / "source.mp4.ytdl").write_bytes(b"meta")
            return False, "stalled", True
        assert not (folder / "source.mp4.part").exists()
        assert not (folder / "source.mp4.ytdl").exists()
        (folder / "source.mp4").write_bytes(b"video")
        return True, "ok", False

    monkeypatch.setattr(studio_service, "_run_ytdlp_once", fake_once)
    task = StudioTask(
        id=7,
        source_url="https://www.bilibili.com/video/BV1xx",
        status="downloading",
    )
    ok, err = studio_service._download_url(task)
    assert ok is True
    assert err is None
    assert calls == [["--cookies", "jar.txt"], []]
    assert task.stored_path == "/static/studio/7/source.mp4"


def test_download_without_cookie_does_not_retry_after_stall(monkeypatch, tmp_path):
    monkeypatch.setattr(studio_service, "_STUDIO_ROOT", tmp_path / "studio")
    monkeypatch.setattr(studio_service.shutil, "which", lambda name: "yt-dlp")
    monkeypatch.setattr(studio_service, "_cookie_args_for_url", lambda url, task_id: [])
    calls: list[list[str]] = []

    def fake_once(**kwargs):
        calls.append(list(kwargs["cookie_arg"]))
        return False, "stalled", True

    monkeypatch.setattr(studio_service, "_run_ytdlp_once", fake_once)
    task = StudioTask(id=8, source_url="https://example.com/v", status="downloading")
    ok, err = studio_service._download_url(task)
    assert ok is False
    assert calls == [[]]
    assert err and "30" in err


def test_bilibili_format_and_ffmpeg_location(monkeypatch):
    assert studio_service._is_bilibili_url("https://www.bilibili.com/video/BV1")
    assert studio_service._is_bilibili_url("HTTPS://B23.TV/abc")
    assert not studio_service._is_bilibili_url("https://www.youtube.com/watch?v=1")

    cmds: list[list[str]] = []

    class _Proc:
        def __init__(self):
            self.returncode = 0
            self.stdout = io.StringIO("")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.returncode = -9

    def popen(cmd, **kwargs):
        cmds.append(list(cmd))
        return _Proc()

    monkeypatch.setattr(studio_service.subprocess, "Popen", popen)
    monkeypatch.setattr(
        "app.services.media_clip.resolve_ffmpeg",
        lambda: "C:/ffmpeg/ffmpeg.exe",
    )
    studio_service._run_ytdlp_once(
        base_cmd=["yt-dlp"],
        out_tmpl="out.%(ext)s",
        url="https://www.bilibili.com/video/BV1abc",
        cookie_arg=["--cookies", "jar.txt"],
    )
    cmd = cmds[0]
    fmt = cmd[cmd.index("-f") + 1]
    assert fmt == (
        "bv*[height<=720][vcodec^=avc]+ba[ext=m4a]"
        "/bv*[height<=720]+ba/b[height<=720]/b"
    )
    assert cmd[cmd.index("--retries") + 1] == "3"
    assert cmd[cmd.index("--fragment-retries") + 1] == "3"
    assert cmd[cmd.index("--ffmpeg-location") + 1] == "C:/ffmpeg/ffmpeg.exe"

    studio_service._run_ytdlp_once(
        base_cmd=["yt-dlp"],
        out_tmpl="out.%(ext)s",
        url="https://www.youtube.com/watch?v=abc",
        cookie_arg=[],
    )
    other = cmds[1]
    assert other[other.index("-f") + 1] == "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b"
    assert "--retries" not in other
    assert other[other.index("--ffmpeg-location") + 1] == "C:/ffmpeg/ffmpeg.exe"


def test_friendly_download_error_windows_cookie_encryption():
    samples = [
        "ERROR: failed to decrypt with DPAPI",
        "browser cookie app-bound encryption",
        "Could not decrypt cookies",
        "ERROR: Could not copy Chrome cookie database",
    ]
    for raw in samples:
        msg = studio_service._friendly_download_error(raw, url="https://www.bilibili.com/video/BV1")
        assert msg.startswith("Windows 下 Chrome/Edge 新版 Cookie 加密限制了自动读取。")
        assert "cookies.txt" in msg
        assert "Cookie 设置" in msg


def test_purge_task_source_keeps_clips_and_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setattr(studio_service, "_STUDIO_ROOT", tmp_path / "studio")
    with _session() as session:
        task = StudioTask(status="done", source_type="upload", mode="plan_single", result_ref={})
        session.add(task)
        session.commit()
        session.refresh(task)
        tid = int(task.id)
        task.stored_path = f"/static/studio/{tid}/source.mp4"
        task.draft_json = {
            "cover_url": f"/static/studio/{tid}/cover.jpg",
            "blocks": [
                {
                    "cover_url": f"/static/studio/{tid}/block-cover.jpg",
                    "exercises": [
                        {
                            "demo_url": f"/static/studio/{tid}/source.keep.mp4",
                            "demo_cover_url": f"/static/studio/{tid}/demo_cover.jpg",
                            "highlight_url": "/static/exercises/x/hl.mp4",
                            "highlight_cover_url": "/static/plans/p/c.jpg",
                        }
                    ],
                }
            ],
        }
        session.add(task)
        session.commit()

        folder = studio_service._task_dir(tid)
        source = folder / "source.mp4"
        part = folder / "source.mp4.part"
        preview = folder / "preview_loop.mp4"
        keep_demo = folder / "source.keep.mp4"
        cover = folder / "cover.jpg"
        block_cover = folder / "block-cover.jpg"
        demo_cover = folder / "demo_cover.jpg"
        extra = folder / "clip_extra.mp4"
        source.write_bytes(b"s" * 3000)
        part.write_bytes(b"p" * 100)
        preview.write_bytes(b"v" * 500)
        keep_demo.write_bytes(b"demo-keep")
        cover.write_bytes(b"cover")
        block_cover.write_bytes(b"block")
        demo_cover.write_bytes(b"dcover")
        extra.write_bytes(b"extra")

        exercises = tmp_path / "exercises" / "x"
        exercises.mkdir(parents=True)
        highlight = exercises / "hl.mp4"
        highlight.write_bytes(b"highlight")
        decoy = tmp_path / "exercises" / "decoy.mp4"
        decoy.write_bytes(b"decoy")
        plans = tmp_path / "plans" / "p"
        plans.mkdir(parents=True)
        plan_cover = plans / "c.jpg"
        plan_cover.write_bytes(b"plan")

        info = studio_service.purge_task_source(session, tid)
        assert info["ok"] is True
        assert info["freed_bytes"] == 3600
        assert info["freed_mb"] == round(3600 / (1024 * 1024), 2)
        assert set(info["deleted_files"]) == {"source.mp4", "source.mp4.part", "preview_loop.mp4"}
        assert not source.exists()
        assert not part.exists()
        assert not preview.exists()
        for kept in (keep_demo, cover, block_cover, demo_cover, extra, highlight, decoy, plan_cover):
            assert kept.exists()
        session.refresh(task)
        assert task.stored_path is None
        assert task.result_ref.get("source_purged_at")
        assert task.result_ref.get("source_purged_mb") == info["freed_mb"]

        again = studio_service.purge_task_source(session, tid)
        assert again["freed_bytes"] == 0
        assert again["freed_mb"] == 0.0
        assert again["deleted_files"] == []
        assert keep_demo.exists()

        running = StudioTask(
            status="parsing",
            source_type="upload",
            stored_path="/static/studio/running/source.mp4",
        )
        session.add(running)
        session.commit()
        session.refresh(running)
        run_dir = studio_service._task_dir(int(running.id))
        run_source = run_dir / "source.mp4"
        run_source.write_bytes(b"still-here")
        with pytest.raises(HTTPException) as exc:
            studio_service.purge_task_source(session, int(running.id))
        assert exc.value.status_code == 400
        assert "任务处理中" in str(exc.value.detail)
        assert run_source.exists()

        with pytest.raises(HTTPException) as missing:
            studio_service.purge_task_source(session, 999999)
        assert missing.value.status_code == 404

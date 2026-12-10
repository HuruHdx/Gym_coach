"""ffmpeg_bin 解析优先序 + GIF→demo MP4 命令/转码封装。"""

from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.services import media_clip


def test_resolve_ffmpeg_prefers_settings_bin(monkeypatch, tmp_path: Path):
    media_clip.resolve_ffmpeg.cache_clear()
    media_clip.resolve_ffprobe.cache_clear()
    fake = tmp_path / "ffmpeg.exe"
    fake.write_bytes(b"ff")
    monkeypatch.setattr(settings, "ffmpeg_bin", str(fake))
    monkeypatch.setattr(media_clip.shutil, "which", lambda name: None)
    monkeypatch.setattr(media_clip, "_LOCAL_FFMPEG", tmp_path / "missing.exe")
    assert media_clip.resolve_ffmpeg() == str(fake)
    media_clip.resolve_ffmpeg.cache_clear()
    media_clip.resolve_ffprobe.cache_clear()


def test_resolve_ffprobe_sibling_of_ffmpeg(monkeypatch, tmp_path: Path):
    media_clip.resolve_ffmpeg.cache_clear()
    media_clip.resolve_ffprobe.cache_clear()
    ff = tmp_path / ("ffmpeg.exe" if media_clip.os.name == "nt" else "ffmpeg")
    probe = tmp_path / ("ffprobe.exe" if media_clip.os.name == "nt" else "ffprobe")
    ff.write_bytes(b"ff")
    probe.write_bytes(b"probe")
    monkeypatch.setattr(settings, "ffmpeg_bin", str(ff))
    monkeypatch.setattr(media_clip.shutil, "which", lambda name: None)
    assert media_clip.resolve_ffprobe() == str(probe)
    media_clip.resolve_ffmpeg.cache_clear()
    media_clip.resolve_ffprobe.cache_clear()


def test_gif_to_demo_mp4_cmd_flags():
    cmd = media_clip.ffmpeg_gif_to_demo_mp4_cmd("in.gif", "out.mp4")
    assert "-an" in cmd
    assert "libx264" in cmd
    assert "yuv420p" in cmd
    assert "+faststart" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "trunc(min(480,ih)/2)*2" in vf
    assert "-2" in vf


def test_gif_to_demo_mp4_and_poster(monkeypatch, tmp_path: Path):
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"gif")
    out_dir = tmp_path / "out"

    def fake_run(cmd):
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        if str(out).endswith(".mp4"):
            out.write_bytes(b"mp4")
        else:
            out.write_bytes(b"jpg")

    def fake_poster(input_path, output_path, *, at_time):
        assert abs(at_time - 0.9) < 1e-6
        out = Path(output_path)
        out.write_bytes(b"jpg")
        return out

    monkeypatch.setattr(media_clip, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media_clip, "_run", fake_run)
    monkeypatch.setattr(media_clip, "probe_media_duration", lambda path: 2.0)
    monkeypatch.setattr(media_clip, "make_poster_frame", fake_poster)
    mp4, jpg = media_clip.gif_to_demo_mp4_and_poster(gif, out_dir=out_dir, stem="demo")
    assert mp4.exists() and mp4.suffix == ".mp4"
    assert jpg.exists() and jpg.suffix == ".jpg"

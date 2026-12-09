"""动作示范 / 教学视频切片：静音循环 demo + 带声 highlight + 抽帧封面 JPG。"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

_API_ROOT = Path(__file__).resolve().parents[2]
_LOCAL_FFMPEG = _API_ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"


@lru_cache(maxsize=1)
def resolve_ffmpeg() -> str | None:
    """优先环境变量 / 项目 tools / imageio-ffmpeg 自带二进制，再退回 PATH。"""
    env = (os.environ.get("FFMPEG_BIN") or "").strip()
    if env and Path(env).exists():
        return env
    if _LOCAL_FFMPEG.exists():
        return str(_LOCAL_FFMPEG)
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).exists():
            return bundled
    except Exception:
        pass
    return shutil.which("ffmpeg")


def ffmpeg_available() -> bool:
    return bool(resolve_ffmpeg())


def ffmpeg_loop_clip_cmd(
    input_path: str | Path,
    output_path: str | Path,
    *,
    start: float,
    duration: float,
) -> list[str]:
    """精确裁切：``-ss`` 放在 ``-i`` 之后，避免关键帧快切导致往前/往后多出一截。"""
    bin_path = resolve_ffmpeg() or "ffmpeg"
    return [
        bin_path,
        "-y",
        "-i",
        str(input_path),
        "-ss",
        f"{float(start):.3f}",
        "-t",
        f"{float(duration):.3f}",
        "-an",
        "-vf",
        "scale='min(540,iw)':-2,fps=24",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def ffmpeg_highlight_clip_cmd(
    input_path: str | Path,
    output_path: str | Path,
    *,
    start: float,
    duration: float,
) -> list[str]:
    """带声教学精讲：保留人声，控体积；``-ss`` 仍放在 ``-i`` 后精确裁切。"""
    bin_path = resolve_ffmpeg() or "ffmpeg"
    return [
        bin_path,
        "-y",
        "-i",
        str(input_path),
        "-ss",
        f"{float(start):.3f}",
        "-t",
        f"{float(duration):.3f}",
        "-vf",
        "scale='min(540,iw)':-2",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def ffmpeg_poster_cmd(
    input_path: str | Path,
    output_path: str | Path,
    *,
    at_time: float,
) -> list[str]:
    bin_path = resolve_ffmpeg() or "ffmpeg"
    return [
        bin_path,
        "-y",
        "-i",
        str(input_path),
        "-ss",
        f"{float(at_time):.3f}",
        "-frames:v",
        "1",
        "-vf",
        "scale='min(540,iw)':-2",
        "-q:v",
        "3",
        str(output_path),
    ]


def _run(cmd: list[str]) -> None:
    if not ffmpeg_available():
        raise RuntimeError(
            "未找到 ffmpeg。请安装系统 ffmpeg，或解压到 api/tools/ffmpeg/bin/ffmpeg.exe"
        )
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "ffmpeg 失败")[-2000:])


def make_loop_clip(
    input_path: str | Path,
    output_path: str | Path,
    *,
    start: float,
    duration: float,
) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run(ffmpeg_loop_clip_cmd(input_path, out, start=start, duration=duration))
    return out


def make_highlight_clip(
    input_path: str | Path,
    output_path: str | Path,
    *,
    start: float,
    duration: float,
) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run(ffmpeg_highlight_clip_cmd(input_path, out, start=start, duration=duration))
    return out


def make_poster_frame(
    input_path: str | Path,
    output_path: str | Path,
    *,
    at_time: float,
) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run(ffmpeg_poster_cmd(input_path, out, at_time=at_time))
    return out


def poster_offset(start: float, end: float, cover_sec: float | None = None) -> float:
    """封面相对切片起点的秒数。有落在选区内的 cover_sec 就用它，否则取 45% 处。"""
    duration = max(0.5, float(end) - float(start))
    if cover_sec is not None:
        try:
            cover = float(cover_sec)
        except (TypeError, ValueError):
            cover = None
        else:
            if float(start) <= cover <= float(end):
                return min(max(0.0, cover - float(start)), max(0.0, duration - 0.1))
    return round(duration * 0.45, 3)


def make_demo_pair(
    input_path: str | Path,
    *,
    start: float,
    end: float,
    out_dir: str | Path,
    stem: str = "demo",
    cover_sec: float | None = None,
) -> tuple[Path, Path]:
    """一次产出静音小 MP4 + 封面 JPG。封面取 cover_sec，否则取切片 45% 处。"""
    duration = max(0.5, float(end) - float(start))
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    mp4 = make_loop_clip(input_path, root / f"{stem}_loop.mp4", start=start, duration=duration)
    jpg = make_poster_frame(
        mp4,
        root / f"{stem}_cover.jpg",
        at_time=poster_offset(start, end, cover_sec),
    )
    return mp4, jpg


def make_highlight_pair(
    input_path: str | Path,
    *,
    start: float,
    end: float,
    out_dir: str | Path,
    stem: str = "highlight",
    cover_sec: float | None = None,
) -> tuple[Path, Path]:
    """一次产出带声教学 MP4 + 封面 JPG。封面取 cover_sec，否则取切片 45% 处。"""
    duration = max(0.5, float(end) - float(start))
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    mp4 = make_highlight_clip(
        input_path, root / f"{stem}_highlight.mp4", start=start, duration=duration
    )
    jpg = make_poster_frame(
        mp4,
        root / f"{stem}_cover.jpg",
        at_time=poster_offset(start, end, cover_sec),
    )
    return mp4, jpg

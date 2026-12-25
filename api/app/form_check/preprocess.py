"""Server-side FormCheck ingress proxy: downscale / fps-cap before pose & render.

Keeps H5 and future App fast without relying on client compression. Reuses
``resolve_ffmpeg``; bakes display rotation into pixels so orientation stays correct.
Proxy files are written under the system temp dir and must be deleted by the caller
(``pipeline`` ``finally``), including on failure paths.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("gym.form_check")

PROXY_SHORT_SIDE = 720
PROXY_MAX_FPS = 30
PROXY_TRIGGER_SHORT_SIDE = 720
PROXY_TRIGGER_FPS = 32


def needs_proxy(probe: dict[str, Any]) -> bool:
    width = int(probe.get("width") or 0)
    height = int(probe.get("height") or 0)
    fps = float(probe.get("fps") or 0)
    if width <= 0 or height <= 0:
        return False
    short = min(width, height)
    return short > PROXY_TRIGGER_SHORT_SIDE or fps > PROXY_TRIGGER_FPS


def maybe_proxy_video(
    src: Path,
    probe: dict[str, Any],
) -> tuple[Path, dict[str, Any], float]:
    """Return ``(path, probe, preprocess_ms)``.

    If short side > 720 or fps > 32, write a lightweight H.264 proxy
    (short side 720, ≤30fps, ultrafast/crf23) into a temp file and return
    its path + re-probe. On ffmpeg failure, fall back to the original file
    and delete any partial proxy.
    """
    from app.form_check.precheck import probe_video
    from app.form_check.storage_ext import form_check_temp_dir
    from app.services.media_clip import resolve_ffmpeg

    started = time.perf_counter()
    if not needs_proxy(probe):
        return src, probe, (time.perf_counter() - started) * 1000.0

    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        log.warning("form_check preprocess skipped: ffmpeg unavailable")
        return src, probe, (time.perf_counter() - started) * 1000.0

    fd, dest_name = tempfile.mkstemp(
        prefix="fc_proxy720_",
        suffix=".mp4",
        dir=str(form_check_temp_dir()),
    )
    dest = Path(dest_name)
    try:
        import os

        os.close(fd)
    except OSError:
        pass
    # scale short side to 720, even dimensions; cap fps; bake autorotation.
    vf = (
        f"scale='if(gt(iw,ih),-2,{PROXY_SHORT_SIDE})':"
        f"'if(gt(iw,ih),{PROXY_SHORT_SIDE},-2)',"
        f"fps={PROXY_MAX_FPS}"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=90)
        if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size < 1024:
            log.warning(
                "form_check preprocess ffmpeg failed rc=%s stderr=%s",
                proc.returncode,
                (proc.stderr or b"")[:400],
            )
            dest.unlink(missing_ok=True)
            return src, probe, (time.perf_counter() - started) * 1000.0
        proxied = probe_video(dest)
        if not proxied.get("ok"):
            dest.unlink(missing_ok=True)
            return src, probe, (time.perf_counter() - started) * 1000.0
        ms = (time.perf_counter() - started) * 1000.0
        log.info(
            "form_check preprocess ok: %sx%s@%.1ffps → %sx%s@%.1ffps in %.0fms",
            probe.get("width"),
            probe.get("height"),
            float(probe.get("fps") or 0),
            proxied.get("width"),
            proxied.get("height"),
            float(proxied.get("fps") or 0),
            ms,
        )
        return dest, proxied, ms
    except Exception:  # noqa: BLE001
        log.exception("form_check preprocess exception")
        dest.unlink(missing_ok=True)
        return src, probe, (time.perf_counter() - started) * 1000.0

"""Theme neon trajectory overlay, HUD badges, keyframes, H.264 faststart encode.

Render path keeps Pillow off the hot loop: fonts/watermark/HUD patches are cached
and alpha-blitted with NumPy; glow blur runs on a half-res trail ROI only.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.form_check import joint_angles as ja
from app.form_check.overlay_policy import (
    OverlayPolicy,
    resolve_joint_names,
    resolve_overlay_policy,
)
from app.form_check.storage_ext import (
    form_check_temp_dir,
    local_path_for,
    public_url_for,
    save_public_asset,
    save_public_file,
    storage_backend,
)
from app.services.media_clip import resolve_ffmpeg

THEMES: dict[str, dict[str, str]] = {
    "emerald": {
        "hi": "#10B981",
        "hi2": "#34D399",
        "ecc": "#64748B",
        "warn": "#F59E0B",
    },
    "crimson": {
        "hi": "#F43F5E",
        "hi2": "#FB7185",
        "ecc": "#71717A",
        "warn": "#F59E0B",
    },
    "shadow": {
        "hi": "#E4E4E7",
        "hi2": "#FBBF24",
        "ecc": "#52525B",
        "warn": "#FBBF24",
    },
    "light-violet": {
        "hi": "#8B5CF6",
        "hi2": "#A78BFA",
        "ecc": "#94A3B8",
        "warn": "#F59E0B",
    },
}

PHASE_ZH = {
    "idle": "出杠准备",
    "eccentric": "离心下放",
    "pause": "底部停顿",
    "concentric": "向心发力",
    "done": "完成",
}
PHASE_EN = {
    "idle": "Ready",
    "eccentric": "Eccentric",
    "pause": "Pause",
    "concentric": "Concentric",
    "done": "Done",
}
PHASE_CLOCK_ZH = {
    "idle": "准备",
    "eccentric": "离心",
    "pause": "停顿",
    "concentric": "向心",
    "done": "完成",
}
PHASE_CLOCK_EN = {
    "idle": "Ready",
    "eccentric": "Ecc",
    "pause": "Pause",
    "concentric": "Con",
    "done": "Done",
}
MODE_EN = {
    "bench": "Bench",
    "squat": "Squat",
    "deadlift": "Deadlift",
    "lat_pulldown": "Pulldown",
    "卧推": "Bench",
    "卧推类": "Bench",
    "深蹲": "Squat",
    "深蹲类": "Squat",
    "硬拉": "Deadlift",
    "硬拉类": "Deadlift",
    "高位下拉": "Pulldown",
    "高位下拉类": "Pulldown",
}

_CJK_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
    Path("NotoSansSC-VF.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)

OUTPUT_SHORT_SIDE = 720


def normalize_theme(theme: str | None) -> str:
    value = (theme or "shadow").strip()
    return value if value in THEMES else "shadow"


def export_form_check_keyframes(
    *,
    raw_frames: list[Any] | None = None,
    video_path: str | None = None,
    frames: list[dict[str, Any]],
    metrics: dict[str, Any],
    fps: float,
    theme: str,
    exercise_name: str,
    weight_kg: float | None,
    object_prefix: str,
) -> list[dict[str, Any]]:
    """Burn overlay on keyframe indices only (fast path: skips drawing non-keyframes)."""
    out = render_form_check_video(
        raw_frames=raw_frames,
        video_path=video_path,
        frames=frames,
        metrics=metrics,
        fps=fps,
        theme=theme,
        exercise_name=exercise_name,
        weight_kg=weight_kg,
        object_prefix=object_prefix,
        keyframes_only=True,
    )
    return list(out.get("keyframes") or [])


def _advance_joint_smoother(
    frame: dict[str, Any],
    policy: OverlayPolicy,
    *,
    src_w: int,
    src_h: int,
    scale_x: float,
    scale_y: float,
    smoother: _JointHoldSmoother,
) -> None:
    """Keep joint EMA / occlusion hold state warm on non-rendered frames."""
    if not policy.joint_overlays or not frame:
        return
    side = ja.near_side(frame)
    seen: set[str] = set()
    for ov in policy.joint_overlays:
        for name in resolve_joint_names(ov, side):
            if name in seen:
                continue
            seen.add(name)
            smoother.resolve_px(
                frame,
                name,
                src_w=src_w,
                src_h=src_h,
                scale_x=scale_x,
                scale_y=scale_y,
            )


def render_form_check_video(
    *,
    raw_frames: list[Any] | None = None,
    video_path: str | None = None,
    frames: list[dict[str, Any]],
    metrics: dict[str, Any],
    fps: float,
    theme: str,
    exercise_name: str,
    weight_kg: float | None,
    object_prefix: str,
    on_progress: Any = None,
    keyframes_only: bool = False,
) -> dict[str, Any]:
    import cv2

    theme = normalize_theme(theme)
    palette = THEMES[theme]
    hi = _bgr(palette["hi"])
    hi2 = _bgr(palette["hi2"])
    ecc = _bgr(palette["ecc"])
    fps = max(1.0, float(fps))
    use_stream = not raw_frames
    cap = None
    if use_stream:
        if not video_path:
            raise RuntimeError("没有可渲染画面")
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            cap.release()
            raise RuntimeError("没有可渲染画面")
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        cap_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        frame_total = len(frames) if frames else cap_count
        if src_w <= 0 or src_h <= 0 or frame_total <= 0:
            ok0, probe_frame = cap.read()
            if not ok0 or probe_frame is None:
                cap.release()
                raise RuntimeError("没有可渲染画面")
            src_h, src_w = probe_frame.shape[:2]
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0.0)
            frame_total = max(1, len(frames) or cap_count or 1)
    else:
        assert raw_frames is not None
        src_h, src_w = raw_frames[0].shape[:2]
        frame_total = len(raw_frames)

    out_w, out_h = _short_side_size(src_w, src_h, OUTPUT_SHORT_SIDE)
    scale_x = out_w / float(src_w)
    scale_y = out_h / float(src_h)
    need_resize = (out_w, out_h) != (src_w, src_h)

    reps = metrics.get("reps") or []
    trail: list[tuple[int, int, str]] = []
    font_path = _resolve_cjk_font()
    use_zh = font_path is not None
    calibrated = bool(metrics.get("physics_calibrated"))
    frame_v = metrics.get("frame_v_mps") or []
    rep_total = max(1, int(metrics.get("rep_count") or len(reps) or 1))
    # Only draw path inside the formal working set (no walk-in white streak).
    ww = metrics.get("work_window") if isinstance(metrics.get("work_window"), list) else None
    trail_lo = int(ww[0]) if ww and len(ww) >= 2 else 0
    trail_hi = int(ww[1]) if ww and len(ww) >= 2 else (frame_total - 1)

    mode = _mode_from_metrics(metrics)
    concentric = "down" if mode == "lat_pulldown" else "up"
    concentric_first = (
        bool(metrics["concentric_first"])
        if "concentric_first" in metrics
        else mode in {"deadlift", "lat_pulldown"}
    )
    policy = resolve_overlay_policy(
        mode,
        str(metrics.get("camera_view") or "side"),
        skipped_metrics=list(metrics.get("skipped_metrics") or []),
        track=str(metrics.get("track") or ""),
    )
    mode_m = metrics.get("mode_metrics") if isinstance(metrics.get("mode_metrics"), dict) else {}
    warn = _bgr(palette["warn"])
    # Amber for concentric hold <65% (BGR).
    hud_warn = (48, 140, 255)

    # Preload font faces once (never ImageFont.truetype inside the frame loop).
    scale = max(0.45, min(out_w, out_h) / 900)
    font_sizes = {
        "hud1": int(17 * scale + 9),
        "hud2": int(15 * scale + 8),
        "hud3": int(14 * scale + 7),
        "wm": int(max(14, min(out_w, out_h) / 36)),
    }
    fonts = {k: _get_font(font_path, sz) for k, sz in font_sizes.items()} if use_zh else {}

    margin = int(max(10, min(out_w, out_h) * 0.025))
    box_w = int(max(148, min(out_w * 0.34, 268)))
    # Compact 3-line HUD — no bottom speed bar; less occlusion on landscape.
    box_h = int(max(58, min(out_h * 0.145, 86)))
    hud_xy = (margin, margin)
    wm_patch = _build_watermark_rgba(
        exercise_name=exercise_name,
        weight_kg=weight_kg,
        font=fonts.get("wm"),
        use_zh=use_zh,
        canvas_w=out_w,
        canvas_h=out_h,
        margin=margin,
    )
    wm_xy = (margin, out_h - margin - wm_patch.shape[0])

    hud_cache_key: tuple[Any, ...] | None = None
    hud_rgba: np.ndarray | None = None

    kf_wanted = _keyframe_indices(reps, frame_total)
    kf_set = set(kf_wanted)
    keyframe_bufs: dict[int, Any] = {}
    last_kf = max(kf_wanted) if kf_wanted else (frame_total - 1)

    writer = None
    tmp_raw: Path | None = None
    tmp_s3_out: Path | None = None
    if not keyframes_only:
        fd, raw_name = tempfile.mkstemp(
            prefix="fc_raw_",
            suffix=".mp4",
            dir=str(form_check_temp_dir()),
        )
        try:
            os.close(fd)
        except OSError:
            pass
        tmp_raw = Path(raw_name)
        writer = cv2.VideoWriter(
            str(tmp_raw),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (out_w, out_h),
        )
        if not writer.isOpened():
            if cap is not None:
                cap.release()
            tmp_raw.unlink(missing_ok=True)
            raise RuntimeError("无法创建视频写入器")

    total = max(1, frame_total)
    last_bucket = -1
    # ~0.35–0.5s hold at typical render fps; EMA keeps bilateral chains from blinking.
    joint_hold = _JointHoldSmoother(hold_frames=max(4, int(round(fps * 0.4))), alpha=0.42)
    hud_safe_bottom = margin + box_h + int(12 * scale)
    loop_start = min(trail_lo, min(kf_wanted)) if (keyframes_only and kf_wanted) else 0
    loop_end = min(frame_total - 1, int(last_kf)) if keyframes_only else (frame_total - 1)
    loop_ok = False
    try:
        for i in range(loop_start, loop_end + 1):
            fr = frames[i] if i < len(frames) else {}
            x = fr.get("x")
            y = fr.get("y")
            phase = _phase_at(i, reps, concentric_first=concentric_first, fps=fps)
            if policy.show_path and x is not None and y is not None and trail_lo <= i <= trail_hi:
                px = int(float(x) * src_w * scale_x)
                py = int(float(y) * src_h * scale_y)
                trail.append((px, py, phase))

            if keyframes_only and i not in kf_set:
                _advance_joint_smoother(
                    fr,
                    policy,
                    src_w=src_w,
                    src_h=src_h,
                    scale_x=scale_x,
                    scale_y=scale_y,
                    smoother=joint_hold,
                )
                continue

            if use_stream:
                assert cap is not None
                if keyframes_only:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, float(i))
                ok, src = cap.read()
                if not ok or src is None:
                    if keyframes_only:
                        continue
                    break
            else:
                assert raw_frames is not None
                src = raw_frames[i]

            # Single working buffer per frame (resize OR copy — never both + full-frame blend).
            if need_resize or src.shape[1] != out_w or src.shape[0] != out_h:
                canvas = cv2.resize(src, (out_w, out_h), interpolation=cv2.INTER_AREA)
            else:
                canvas = src.copy()

            if policy.show_path and policy.path_style != "none" and trail:
                path_hi, path_hi2 = (hi, hi2) if policy.path_style == "primary" else (ecc, ecc)
                _draw_trail(canvas, trail, path_hi, path_hi2, ecc)

            _draw_joint_overlays(
                canvas,
                fr,
                policy,
                mode_m,
                hi=hi,
                hi2=hi2,
                warn=warn,
                src_w=src_w,
                src_h=src_h,
                scale_x=scale_x,
                scale_y=scale_y,
                smoother=joint_hold,
            )

            rep_n = _rep_at(i, reps)
            live_v = float(frame_v[i]) if i < len(frame_v) else None
            show_mps = calibrated and phase == "concentric" and live_v is not None
            phase_sec = _phase_elapsed_sec(
                i, reps, phase, fps, concentric_first=concentric_first
            )
            live_mps = _signed_speed_for_hud(live_v, phase, concentric) if show_mps else None
            rel_pct = _relative_speed_pct(reps, rep_n, metrics.get("concentric_speeds") or [])

            clock_name = (PHASE_CLOCK_ZH if use_zh else PHASE_CLOCK_EN).get(phase, PHASE_CLOCK_EN["idle"])
            line1 = f"REP {max(0, rep_n)}/{rep_total}"
            line2 = f"{clock_name} {phase_sec:.1f}s"
            line3, line3_warn = _hud_speed_line(
                phase=phase,
                calibrated=calibrated,
                live_mps=live_mps,
                rel_pct=rel_pct,
                use_zh=use_zh,
                mode=mode,
            )
            key = (line1, line2, line3, bool(line3_warn))
            if key != hud_cache_key or hud_rgba is None:
                hud_rgba = _render_hud_rgba(
                    box_w=box_w,
                    box_h=box_h,
                    line1=line1,
                    line2=line2,
                    line3=line3,
                    line3_warn=bool(line3_warn),
                    hi=hi2,
                    warn=hud_warn,
                    fonts=fonts,
                    use_zh=use_zh,
                )
                hud_cache_key = key
            _alpha_blit(canvas, hud_rgba, hud_xy)
            _alpha_blit(canvas, wm_patch, wm_xy)

            if i in kf_set:
                _annotate_keyframe_angles(
                    canvas,
                    mode_m,
                    hi=hi2,
                    warn=warn,
                    hud_safe_bottom=hud_safe_bottom,
                    margin=margin,
                )
                keyframe_bufs[i] = canvas.copy()
            if writer is not None:
                writer.write(canvas)

            if on_progress and not keyframes_only:
                ratio = (i + 1) / total
                bucket = int(ratio * 10)
                if bucket != last_bucket:
                    last_bucket = bucket
                    pct = 68 + int(ratio * 28)
                    on_progress(pct, f"正在烧录轨迹回放 · {pct}%")
        loop_ok = True
    finally:
        if cap is not None:
            cap.release()
        if writer is not None:
            writer.release()
        if not loop_ok and tmp_raw is not None:
            tmp_raw.unlink(missing_ok=True)

    keyframes = _save_keyframes_from_bufs(keyframe_bufs, kf_wanted, object_prefix, mode=mode)
    if keyframes_only:
        return {
            "rendered_video_url": None,
            "keyframes": keyframes,
            "object_key": None,
            "width": out_w,
            "height": out_h,
        }

    assert tmp_raw is not None
    out_key = f"{object_prefix}/replay.mp4"
    try:
        if storage_backend() == "s3":
            fd_out, out_name = tempfile.mkstemp(
                prefix="fc_h264_",
                suffix=".mp4",
                dir=str(form_check_temp_dir()),
            )
            try:
                os.close(fd_out)
            except OSError:
                pass
            tmp_s3_out = Path(out_name)
            _encode_h264(tmp_raw, tmp_s3_out)
            url = save_public_file(tmp_s3_out, out_key, "video/mp4")
        else:
            out_path = local_path_for(out_key)
            _encode_h264(tmp_raw, out_path)
            url = public_url_for(out_key)
            if url.startswith("/static/"):
                url = f"/static/{out_key}"
    finally:
        tmp_raw.unlink(missing_ok=True)
        if tmp_s3_out is not None:
            tmp_s3_out.unlink(missing_ok=True)
    return {
        "rendered_video_url": url,
        "keyframes": keyframes,
        "object_key": out_key,
        "width": out_w,
        "height": out_h,
    }


def _short_side_size(width: int, height: int, short_side: int = OUTPUT_SHORT_SIDE) -> tuple[int, int]:
    short = min(width, height)
    if short <= short_side:
        return max(2, width - (width % 2)), max(2, height - (height % 2))
    scale = short_side / float(short)
    out_w = max(2, int(round(width * scale)) // 2 * 2)
    out_h = max(2, int(round(height * scale)) // 2 * 2)
    return out_w, out_h


def _phase_at(
    idx: int,
    reps: list[dict[str, Any]],
    *,
    concentric_first: bool = False,
    fps: float = 30.0,
) -> str:
    if not reps:
        return "idle"
    if idx > int(reps[-1]["end_idx"]):
        return "done"
    if idx < int(reps[0]["start_idx"]):
        return "idle"
    fps = max(1.0, float(fps))
    for rep in reps:
        if int(rep["start_idx"]) <= idx <= int(rep["end_idx"]):
            bottom = int(rep["bottom_idx"])
            pause_sec = float(rep.get("pause_sec") or 0)
            band = max(1, int(round(pause_sec * fps / 2.0)) if pause_sec > 0 else 1)
            if abs(idx - bottom) <= band:
                return "pause"
            if concentric_first:
                if idx < bottom:
                    return "concentric"
                ecc_start = int(
                    rep["ecc_start_idx"] if rep.get("ecc_start_idx") is not None else bottom
                )
                if idx >= ecc_start:
                    return "eccentric"
                return "pause"
            con_start = int(
                rep["con_start_idx"] if rep.get("con_start_idx") is not None else bottom
            )
            if idx < bottom:
                return "eccentric"
            if idx >= con_start:
                return "concentric"
            return "pause"
    return "idle"


def _rep_at(idx: int, reps: list[dict[str, Any]]) -> int:
    n = 0
    for rep in reps:
        if idx >= int(rep["start_idx"]):
            n = int(rep["index"])
    return n


def _phase_elapsed_sec(
    idx: int,
    reps: list[dict[str, Any]],
    phase: str,
    fps: float,
    *,
    concentric_first: bool = False,
) -> float:
    fps = max(1.0, float(fps))
    if phase in {"idle", "done"} or not reps:
        return 0.0
    for rep in reps:
        if int(rep["start_idx"]) <= idx <= int(rep["end_idx"]):
            start = int(rep["start_idx"])
            bottom = int(rep["bottom_idx"])
            if phase == "pause":
                return max(0.0, abs(idx - bottom) / fps)
            if concentric_first:
                ecc_start = int(
                    rep["ecc_start_idx"] if rep.get("ecc_start_idx") is not None else bottom
                )
                if phase == "concentric":
                    return max(0.0, (idx - start) / fps)
                if phase == "eccentric":
                    return max(0.0, (idx - ecc_start) / fps)
            else:
                con_start = int(
                    rep["con_start_idx"] if rep.get("con_start_idx") is not None else bottom
                )
                if phase == "eccentric":
                    return max(0.0, (idx - start) / fps)
                if phase == "concentric":
                    return max(0.0, (idx - con_start) / fps)
    return 0.0


def _signed_speed_for_hud(v: float | None, phase: str, concentric: str) -> float | None:
    if v is None:
        return None
    if phase == "concentric":
        return abs(-v if concentric == "up" else v)
    if phase == "eccentric":
        return abs(v if concentric == "up" else -v)
    return abs(v)


def _relative_speed_pct(reps: list[dict[str, Any]], rep_n: int, speeds: list[float]) -> float | None:
    del reps
    if not speeds or rep_n <= 0 or rep_n > len(speeds):
        return None
    peak = max((float(s) for s in speeds if s is not None), default=0.0) or 1e-9
    return max(0.0, min(100.0, float(speeds[rep_n - 1]) / peak * 100.0))


def _hud_speed_line(
    *,
    phase: str,
    calibrated: bool,
    live_mps: float | None,
    rel_pct: float | None,
    use_zh: bool,
    mode: str = "",
) -> tuple[str, bool]:
    """Humanized speed HUD line + warn flag when concentric hold < 65%."""
    if phase == "eccentric":
        if mode == "lat_pulldown":
            return ("控制回放" if use_zh else "Control return", False)
        return ("控制下放" if use_zh else "Control down", False)
    if phase == "pause":
        if mode == "deadlift":
            return ("顶峰锁定" if use_zh else "Lockout", False)
        if mode == "lat_pulldown":
            return ("底部挤压" if use_zh else "Peak squeeze", False)
        return ("底部停顿" if use_zh else "Bottom pause", False)
    if phase != "concentric":
        tip = "准备" if mode in {"deadlift", "lat_pulldown"} else "出杠准备"
        if not use_zh:
            tip = "Ready"
        if phase == "done":
            tip = "完成" if use_zh else "Done"
        return tip, False

    pct = float(rel_pct) if rel_pct is not None else 100.0
    warn = pct < 65.0
    if calibrated and live_mps is not None:
        if use_zh:
            return f"{live_mps:.2f} m/s · 维持 {pct:.0f}%", warn
        return f"{live_mps:.2f} m/s · hold {pct:.0f}%", warn
    if use_zh:
        return f"速度维持 {pct:.0f}%", warn
    return f"Speed hold {pct:.0f}%", warn


def _mode_from_metrics(metrics: dict[str, Any]) -> str:
    explicit = str(metrics.get("mode") or "").strip()
    if explicit in {"squat", "deadlift", "bench", "lat_pulldown"}:
        return explicit
    label = str(metrics.get("label") or "")
    if label.startswith("高位"):
        return "lat_pulldown"
    if label.startswith("深蹲"):
        return "squat"
    if label.startswith("硬拉"):
        return "deadlift"
    if label.startswith("卧推"):
        return "bench"
    track = str(metrics.get("track") or "")
    if track == "shoulder":
        return "squat"
    return "bench"


def _px(
    frame: dict[str, Any],
    name: str,
    *,
    src_w: int,
    src_h: int,
    scale_x: float,
    scale_y: float,
) -> tuple[int, int] | None:
    p = ja.point(frame, name)
    if not p:
        return None
    return (
        int(p[0] * src_w * scale_x),
        int(p[1] * src_h * scale_y),
    )


class _JointHoldSmoother:
    """EMA + short occlusion hold so bilateral arm bones do not flicker on/off."""

    def __init__(self, *, hold_frames: int = 8, alpha: float = 0.42, min_conf: float = 0.28):
        self.hold_frames = max(1, int(hold_frames))
        self.alpha = float(alpha)
        self.min_conf = float(min_conf)
        self._state: dict[str, tuple[float, float, int]] = {}

    def resolve_px(
        self,
        frame: dict[str, Any],
        name: str,
        *,
        src_w: int,
        src_h: int,
        scale_x: float,
        scale_y: float,
    ) -> tuple[int, int] | None:
        raw = frame.get(name)
        conf = float((raw or {}).get("c") or 0) if raw else 0.0
        if raw and conf >= self.min_conf:
            x = float(raw["x"]) * src_w * scale_x
            y = float(raw["y"]) * src_h * scale_y
            prev = self._state.get(name)
            if prev is not None:
                x = self.alpha * x + (1.0 - self.alpha) * prev[0]
                y = self.alpha * y + (1.0 - self.alpha) * prev[1]
            self._state[name] = (x, y, 0)
            return int(round(x)), int(round(y))
        prev = self._state.get(name)
        if prev is not None and prev[2] < self.hold_frames:
            self._state[name] = (prev[0], prev[1], prev[2] + 1)
            return int(round(prev[0])), int(round(prev[1]))
        return None


def _draw_joint_overlays(
    canvas,
    frame: dict[str, Any],
    policy: OverlayPolicy,
    mode_m: dict[str, Any],
    *,
    hi,
    hi2,
    warn,
    src_w: int,
    src_h: int,
    scale_x: float,
    scale_y: float,
    smoother: _JointHoldSmoother | None = None,
) -> None:
    import cv2

    if not policy.joint_overlays or not frame:
        return
    side = ja.near_side(frame)

    def _pt(name: str) -> tuple[int, int] | None:
        if smoother is not None:
            return smoother.resolve_px(
                frame, name, src_w=src_w, src_h=src_h, scale_x=scale_x, scale_y=scale_y
            )
        return _px(frame, name, src_w=src_w, src_h=src_h, scale_x=scale_x, scale_y=scale_y)

    for ov in policy.joint_overlays:
        names = resolve_joint_names(ov, side)
        color = hi2
        if ov.warn_metric and ov.warn_threshold is not None:
            try:
                if abs(float(mode_m.get(ov.warn_metric) or 0)) >= float(ov.warn_threshold):
                    color = warn
            except (TypeError, ValueError):
                pass
        if ov.kind == "chain":
            pts = [_pt(n) for n in names]
            if any(p is None for p in pts) or len(pts) < 2:
                continue
            for a, b in zip(pts, pts[1:]):
                cv2.line(canvas, a, b, color, 2, cv2.LINE_AA)
            for p in pts:
                cv2.circle(canvas, p, 4, color, -1, cv2.LINE_AA)
                cv2.circle(canvas, p, 4, (255, 255, 255), 1, cv2.LINE_AA)
        elif ov.kind == "angle" and len(names) >= 3:
            a = _pt(names[0])
            b = _pt(names[1])
            c = _pt(names[2])
            if not a or not b or not c:
                continue
            _draw_angle_arc(canvas, a, b, c, color)
            deg = ja.angle_abc(
                (a[0], a[1]),
                (b[0], b[1]),
                (c[0], c[1]),
            )
            _put_deg(canvas, b, deg, color)
        elif ov.kind == "hline_pair" and len(names) >= 2:
            p1 = _pt(names[0])
            p2 = _pt(names[1])
            if not p1 or not p2:
                continue
            y = (p1[1] + p2[1]) // 2
            x0, x1 = min(p1[0], p2[0]) - 18, max(p1[0], p2[0]) + 18
            _dashed_hline(canvas, x0, x1, y, color)
        elif ov.kind == "vref" and len(names) >= 2:
            p1 = _pt(names[0])
            p2 = _pt(names[1])
            if not p1 or not p2:
                continue
            # Light forearm segment + faint vertical guide through wrist.
            cv2.line(canvas, p1, p2, color, 2, cv2.LINE_AA)
            top = (p2[0], max(0, p2[1] - 36))
            bot = (p2[0], min(canvas.shape[0] - 1, p2[1] + 36))
            _dashed_vline(canvas, p2[0], top[1], bot[1], ecc_color=color)


def _draw_angle_arc(canvas, a, b, c, color) -> None:
    import cv2
    import math

    ang1 = math.degrees(math.atan2(a[1] - b[1], a[0] - b[0]))
    ang2 = math.degrees(math.atan2(c[1] - b[1], c[0] - b[0]))
    start = ang1
    end = ang2
    # OpenCV ellipse angles: degrees, clockwise from positive x.
    # Normalize sweep to the interior angle ≤ 180.
    sweep = (end - start) % 360.0
    if sweep > 180:
        start, sweep = end, (start - end) % 360.0
    radius = 18
    cv2.ellipse(canvas, b, (radius, radius), 0, start, start + sweep, color, 2, cv2.LINE_AA)


def _put_deg(canvas, origin, deg: float, color) -> None:
    import cv2

    text = f"{deg:.0f}deg"
    h, w = canvas.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.45
    (tw, th), _ = cv2.getTextSize(text, font, scale, 1)
    margin = max(10, int(min(w, h) * 0.02))
    # Prefer inward offset: left half → right of joint; right half → left of joint.
    # Extra pull-in when the joint itself sits near the frame edge.
    if origin[0] < w // 2:
        x = origin[0] + 12
        if origin[0] < margin + tw:
            x = origin[0] + 8
    else:
        x = origin[0] - tw - 12
        if origin[0] > w - margin - tw:
            x = origin[0] - tw - 16
    y = origin[1] - 10
    x = int(max(margin, min(w - tw - margin, x)))
    y = int(max(th + margin, min(h - margin, y)))
    cv2.putText(canvas, text, (x, y), font, scale, (20, 20, 24), 3, cv2.LINE_AA)
    cv2.putText(canvas, text, (x, y), font, scale, color, 1, cv2.LINE_AA)


def _dashed_hline(canvas, x0: int, x1: int, y: int, color, dash: int = 8) -> None:
    import cv2

    if x1 < x0:
        x0, x1 = x1, x0
    x = x0
    while x < x1:
        cv2.line(canvas, (x, y), (min(x + dash, x1), y), color, 1, cv2.LINE_AA)
        x += dash * 2


def _dashed_vline(canvas, x: int, y0: int, y1: int, *, ecc_color, dash: int = 6) -> None:
    import cv2

    if y1 < y0:
        y0, y1 = y1, y0
    y = y0
    while y < y1:
        cv2.line(canvas, (x, y), (x, min(y + dash, y1)), ecc_color, 1, cv2.LINE_AA)
        y += dash * 2


def _annotate_keyframe_angles(
    canvas,
    mode_m: dict[str, Any],
    *,
    hi,
    warn,
    hud_safe_bottom: int = 120,
    margin: int = 12,
) -> None:
    """ASCII callouts on keyframes only — smoked tag below HUD / top-right, never over REP HUD."""
    import cv2

    lines: list[str] = []
    if "elbow_angle_l_bottom" in mode_m and "elbow_angle_r_bottom" in mode_m:
        lines.append(
            f"L{float(mode_m['elbow_angle_l_bottom']):.0f} R{float(mode_m['elbow_angle_r_bottom']):.0f}deg"
        )
        if mode_m.get("elbow_angle_lr_delta") is not None:
            lines.append(f"dLR {float(mode_m['elbow_angle_lr_delta']):+.0f}deg")
    if mode_m.get("elbow_angle_near_bottom") is not None:
        lines.append(f"elbow {float(mode_m['elbow_angle_near_bottom']):.0f}deg")
    if mode_m.get("knee_angle_near_bottom") is not None:
        lines.append(f"knee {float(mode_m['knee_angle_near_bottom']):.0f}deg")
    if mode_m.get("torso_lean_delta") is not None:
        lines.append(f"torso d {float(mode_m['torso_lean_delta']):+.0f}deg")
    if mode_m.get("hip_angle_near") is not None:
        lines.append(f"hip {float(mode_m['hip_angle_near']):.0f}deg")
    if not lines:
        return
    color = warn if any(
        abs(float(mode_m.get(k) or 0)) >= 8
        for k in ("elbow_angle_lr_delta", "torso_lean_delta")
        if mode_m.get(k) is not None
    ) else hi
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.5
    thickness = 1
    lines = lines[:3]
    sizes = [cv2.getTextSize(t, font, scale, thickness)[0] for t in lines]
    tw = max(s[0] for s in sizes) + 16
    line_h = max(s[1] for s in sizes) + 8
    th = line_h * len(lines) + 10
    h, w = canvas.shape[:2]
    # Prefer top-right smoked tag; fall back below HUD on the left if too narrow.
    x1 = w - margin
    x0 = x1 - tw
    y0 = margin
    if x0 < w * 0.42:
        x0 = margin
        x1 = x0 + tw
        y0 = max(margin, int(hud_safe_bottom))
    y1 = min(h - margin, y0 + th)
    overlay = canvas[y0:y1, x0:x1]
    if overlay.size:
        dim = overlay.astype(np.float32) * 0.45
        canvas[y0:y1, x0:x1] = dim.astype(np.uint8)
    for i, text in enumerate(lines):
        tx = x0 + 8
        ty = y0 + 6 + (i + 1) * line_h - 4
        tx = int(max(margin, min(w - sizes[i][0] - margin, tx)))
        ty = int(max(sizes[i][1] + margin, min(h - margin, ty)))
        cv2.putText(canvas, text, (tx, ty), font, scale, (20, 20, 24), 3, cv2.LINE_AA)
        cv2.putText(canvas, text, (tx, ty), font, scale, color, thickness, cv2.LINE_AA)


def _draw_trail(canvas, trail, hi, hi2, ecc) -> None:
    import cv2

    if len(trail) < 2:
        return
    # Older history: thin direct strokes (no full-frame copy / blend).
    hist_end = max(1, len(trail) - 90)
    for i in range(1, hist_end):
        color = hi2 if trail[i][2] == "concentric" else ecc
        cv2.line(canvas, trail[i - 1][:2], trail[i][:2], color, 1, cv2.LINE_AA)

    recent = trail[max(0, len(trail) - 90) :]
    if len(recent) >= 2:
        xs = [p[0] for p in recent]
        ys = [p[1] for p in recent]
        pad = 28
        x0 = max(0, min(xs) - pad)
        x1 = min(canvas.shape[1], max(xs) + pad)
        y0 = max(0, min(ys) - pad)
        y1 = min(canvas.shape[0], max(ys) + pad)
        if x1 > x0 + 2 and y1 > y0 + 2:
            roi_w, roi_h = x1 - x0, y1 - y0
            sw, sh = max(1, roi_w // 2), max(1, roi_h // 2)
            small = np.zeros((sh, sw, 3), dtype=np.uint8)
            sx = sw / float(roi_w)
            sy = sh / float(roi_h)
            for i in range(1, len(recent)):
                color = hi2 if recent[i][2] == "concentric" else ecc
                p1 = (int((recent[i - 1][0] - x0) * sx), int((recent[i - 1][1] - y0) * sy))
                p2 = (int((recent[i][0] - x0) * sx), int((recent[i][1] - y0) * sy))
                cv2.line(small, p1, p2, color, 6, cv2.LINE_AA)
            small = cv2.GaussianBlur(small, (0, 0), 3)
            glow = cv2.resize(small, (roi_w, roi_h), interpolation=cv2.INTER_LINEAR)
            roi = canvas[y0:y1, x0:x1]
            # Pure additive glow: background outside the trail stays unchanged
            # (addWeighted was darkening the ROI and leaving a faint rectangle).
            glow_scaled = cv2.convertScaleAbs(glow, alpha=0.45)
            cv2.add(roi, glow_scaled, dst=roi)

        for i in range(1, len(recent)):
            color = hi if recent[i][2] == "concentric" else ecc
            cv2.line(canvas, recent[i - 1][:2], recent[i][:2], color, 3, cv2.LINE_AA)
            cv2.line(canvas, recent[i - 1][:2], recent[i][:2], (245, 245, 245), 1, cv2.LINE_AA)

    last = trail[-1]
    cv2.circle(canvas, last[:2], 8, hi2, -1, cv2.LINE_AA)
    cv2.circle(canvas, last[:2], 8, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.circle(canvas, last[:2], 3, (255, 255, 255), -1, cv2.LINE_AA)


def _render_hud_rgba(
    *,
    box_w: int,
    box_h: int,
    line1: str,
    line2: str,
    line3: str,
    line3_warn: bool,
    hi: tuple[int, int, int],
    warn: tuple[int, int, int],
    fonts: dict[str, Any],
    use_zh: bool,
) -> np.ndarray:
    """Build a compact 3-line BGRA HUD patch (no bottom speed bar)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (box_w, box_h), (12, 12, 14, 148))
    draw = ImageDraw.Draw(img)
    hi_rgb = (int(hi[2]), int(hi[1]), int(hi[0]), 255)
    warn_rgb = (int(warn[2]), int(warn[1]), int(warn[0]), 255)
    line3_fill = warn_rgb if line3_warn else (220, 220, 220, 255)
    y1, y2, y3 = 5, int(box_h * 0.34), int(box_h * 0.62)
    if use_zh and fonts:
        draw.text((10, y1), line1, font=fonts["hud1"], fill=hi_rgb)
        draw.text((10, y2), line2, font=fonts["hud2"], fill=(235, 235, 235, 255))
        draw.text((10, y3), line3, font=fonts["hud3"], fill=line3_fill)
    else:
        draw.text((10, y1 + 2), line1, fill=hi_rgb)
        draw.text((10, y2), line2, fill=(235, 235, 235, 255))
        draw.text((10, y3), line3, fill=line3_fill)

    rgba = np.asarray(img)  # RGB A
    # Convert to BGRA for OpenCV canvas.
    bgra = np.empty_like(rgba)
    bgra[..., 0] = rgba[..., 2]
    bgra[..., 1] = rgba[..., 1]
    bgra[..., 2] = rgba[..., 0]
    bgra[..., 3] = rgba[..., 3]
    return bgra


def _build_watermark_rgba(
    *,
    exercise_name: str,
    weight_kg: float | None,
    font,
    use_zh: bool,
    canvas_w: int,
    canvas_h: int,
    margin: int,
) -> np.ndarray:
    from PIL import Image, ImageDraw, ImageFont

    weight = f" · {weight_kg:g}kg" if weight_kg else ""
    name = exercise_name or ("动作分析" if use_zh else "Form Check")
    if not use_zh:
        name = MODE_EN.get(name, MODE_EN.get(exercise_name or "", "Form Check"))
    text = f"GymCoach · {name}{weight}"
    if font is None:
        font = ImageFont.load_default()
    # Measure text box then render tightly.
    probe = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(probe)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = max(1, bbox[2] - bbox[0] + 4)
    th = max(1, bbox[3] - bbox[1] + 4)
    tw = min(tw, max(8, canvas_w - 2 * margin))
    th = min(th, max(8, canvas_h // 8))
    img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.text((2, 2), text, font=font, fill=(220, 220, 220, 230))
    rgba = np.asarray(img)
    bgra = np.empty_like(rgba)
    bgra[..., 0] = rgba[..., 2]
    bgra[..., 1] = rgba[..., 1]
    bgra[..., 2] = rgba[..., 0]
    bgra[..., 3] = rgba[..., 3]
    return bgra


def _alpha_blit(canvas: np.ndarray, bgra: np.ndarray, xy: tuple[int, int]) -> None:
    """In-place NumPy alpha composite of a BGRA patch onto a BGR canvas."""
    if bgra is None or bgra.size == 0:
        return
    x, y = int(xy[0]), int(xy[1])
    ch, cw = canvas.shape[:2]
    ph, pw = bgra.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(cw, x + pw), min(ch, y + ph)
    if x1 <= x0 or y1 <= y0:
        return
    sx0, sy0 = x0 - x, y0 - y
    patch = bgra[sy0 : sy0 + (y1 - y0), sx0 : sx0 + (x1 - x0)]
    alpha = patch[..., 3:4].astype(np.float32) * (1.0 / 255.0)
    if float(alpha.max()) <= 1e-6:
        return
    dst = canvas[y0:y1, x0:x1]
    inv = 1.0 - alpha
    blended = patch[..., :3].astype(np.float32) * alpha + dst.astype(np.float32) * inv
    dst[:] = blended.astype(np.uint8)


@lru_cache(maxsize=1)
def _resolve_cjk_font() -> str | None:
    try:
        from PIL import ImageFont  # noqa: F401
    except Exception:  # noqa: BLE001
        return None
    for path in _CJK_FONT_CANDIDATES:
        try:
            if path.is_file():
                return str(path)
        except Exception:  # noqa: BLE001
            continue
    return None


@lru_cache(maxsize=48)
def _get_font(font_path: str | None, size: int):
    from PIL import ImageFont

    size = max(12, int(size))
    if not font_path:
        return ImageFont.load_default()
    try:
        return ImageFont.truetype(font_path, size=size)
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


def _keyframe_indices(reps: list[dict[str, Any]], frame_count: int) -> list[int]:
    picks: list[int] = []
    if reps:
        picks.extend(
            [
                int(reps[0]["bottom_idx"]),
                int(reps[0]["end_idx"]),
                int(reps[-1]["bottom_idx"]),
            ]
        )
    else:
        picks.append(frame_count // 2)
    out: list[int] = []
    seen: set[int] = set()
    for idx in picks:
        idx = max(0, min(frame_count - 1, idx))
        if idx in seen:
            continue
        seen.add(idx)
        out.append(idx)
    return out


def _save_keyframes_from_bufs(
    bufs: dict[int, Any],
    order: list[int],
    prefix: str,
    *,
    mode: str = "",
) -> list[dict[str, Any]]:
    import cv2

    labels = ("top", "bottom", "last", "mid") if mode == "deadlift" else ("bottom", "lockout", "last", "mid")
    out = []
    for i, idx in enumerate(order):
        frame = bufs.get(idx)
        if frame is None:
            continue
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok:
            continue
        label = labels[i] if i < len(labels) else f"kf{i}"
        key = f"{prefix}/kf_{label}.jpg"
        url = save_public_asset(buf.tobytes(), key, "image/jpeg")
        out.append({"label": label, "url": url, "frame_idx": idx})
    return out


def _encode_h264(src: Path, dest: Path) -> None:
    ffmpeg = resolve_ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not ffmpeg:
        raise RuntimeError("ffmpeg 不可用，无法生成 H.264 回放视频")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "21",
        "-preset",
        "veryfast",
        "-movflags",
        "+faststart",
        "-an",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=90)
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size < 1024:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"H.264 编码失败 rc={proc.returncode}")


def _bgr(hex_color: str) -> tuple[int, int, int]:
    value = hex_color.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b, g, r)

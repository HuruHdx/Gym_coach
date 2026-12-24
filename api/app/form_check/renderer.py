"""Theme neon trajectory overlay, HUD badges, keyframes, H.264 faststart encode.

Render path keeps Pillow off the hot loop: fonts/watermark/HUD patches are cached
and alpha-blitted with NumPy; glow blur runs on a half-res trail ROI only.
"""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.form_check.storage_ext import local_path_for, public_url_for, save_public_asset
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


def render_form_check_video(
    *,
    raw_frames: list[Any],
    frames: list[dict[str, Any]],
    metrics: dict[str, Any],
    fps: float,
    theme: str,
    exercise_name: str,
    weight_kg: float | None,
    object_prefix: str,
    on_progress: Any = None,
) -> dict[str, Any]:
    import cv2

    theme = normalize_theme(theme)
    palette = THEMES[theme]
    hi = _bgr(palette["hi"])
    hi2 = _bgr(palette["hi2"])
    ecc = _bgr(palette["ecc"])
    fps = max(1.0, float(fps))
    if not raw_frames:
        raise RuntimeError("没有可渲染画面")

    src_h, src_w = raw_frames[0].shape[:2]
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
    concentric = "up"
    if (metrics.get("label") or "").startswith("高位"):
        concentric = "down"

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
    box_w = int(max(150, min(out_w * 0.36, 280)))
    box_h = int(max(78, min(out_h * 0.20, 112)))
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

    kf_wanted = _keyframe_indices(reps, len(raw_frames))
    keyframe_bufs: dict[int, Any] = {}

    tmp_raw = Path(local_path_for(f"{object_prefix}/_raw.mp4"))
    tmp_raw.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(tmp_raw),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (out_w, out_h),
    )
    if not writer.isOpened():
        raise RuntimeError("无法创建视频写入器")

    total = max(1, len(raw_frames))
    last_bucket = -1
    try:
        for i, src in enumerate(raw_frames):
            if need_resize:
                canvas = cv2.resize(src, (out_w, out_h), interpolation=cv2.INTER_AREA)
            else:
                canvas = src.copy()

            fr = frames[i] if i < len(frames) else {}
            x = fr.get("x")
            y = fr.get("y")
            phase = _phase_at(i, reps)
            if x is not None and y is not None:
                px = int(float(x) * src_w * scale_x)
                py = int(float(y) * src_h * scale_y)
                trail.append((px, py, phase))
            _draw_trail(canvas, trail, hi, hi2, ecc)

            rep_n = _rep_at(i, reps)
            live_v = float(frame_v[i]) if i < len(frame_v) else None
            show_mps = calibrated and phase == "concentric" and live_v is not None
            phase_sec = _phase_elapsed_sec(i, reps, phase, fps)
            live_mps = _signed_speed_for_hud(live_v, phase, concentric) if show_mps else None
            rel_pct = _relative_speed_pct(reps, rep_n, metrics.get("concentric_speeds") or [])

            clock_name = (PHASE_CLOCK_ZH if use_zh else PHASE_CLOCK_EN).get(phase, PHASE_CLOCK_EN["idle"])
            line1 = f"REP {max(0, rep_n)}/{rep_total}"
            line2 = f"{clock_name} {phase_sec:.1f}s"
            line3, bar_ratio = _hud_speed_line(
                phase=phase,
                calibrated=calibrated,
                live_mps=live_mps,
                rel_pct=rel_pct,
                use_zh=use_zh,
            )
            # Quantize bar so tiny float noise does not thrash the HUD cache.
            key = (line1, line2, line3, int(round(bar_ratio * 40)))
            if key != hud_cache_key or hud_rgba is None:
                hud_rgba = _render_hud_rgba(
                    box_w=box_w,
                    box_h=box_h,
                    line1=line1,
                    line2=line2,
                    line3=line3,
                    bar_ratio=bar_ratio,
                    hi=hi2,
                    fonts=fonts,
                    use_zh=use_zh,
                )
                hud_cache_key = key
            _alpha_blit(canvas, hud_rgba, hud_xy)
            _alpha_blit(canvas, wm_patch, wm_xy)

            writer.write(canvas)
            if i in kf_wanted:
                keyframe_bufs[i] = canvas.copy()

            if on_progress:
                ratio = (i + 1) / total
                bucket = int(ratio * 10)
                if bucket != last_bucket:
                    last_bucket = bucket
                    pct = 65 + int(ratio * 23)
                    on_progress(pct, f"正在烧录轨迹回放 · {pct}%")
    finally:
        writer.release()

    keyframes = _save_keyframes_from_bufs(keyframe_bufs, kf_wanted, object_prefix)
    out_key = f"{object_prefix}/replay.mp4"
    out_path = local_path_for(out_key)
    _encode_h264(tmp_raw, out_path)
    tmp_raw.unlink(missing_ok=True)
    url = public_url_for(out_key)
    if public_url_for(out_key).startswith("/static/"):
        url = f"/static/{out_key}"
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


def _phase_at(idx: int, reps: list[dict[str, Any]]) -> str:
    if not reps:
        return "idle"
    if idx > int(reps[-1]["end_idx"]):
        return "done"
    if idx < int(reps[0]["start_idx"]):
        return "idle"
    for rep in reps:
        if int(rep["start_idx"]) <= idx <= int(rep["end_idx"]):
            bottom = int(rep["bottom_idx"])
            pause_sec = float(rep.get("pause_sec") or 0)
            band = max(1, int(round(pause_sec * 15 / 2)) if pause_sec > 0 else 1)
            if abs(idx - bottom) <= band:
                return "pause"
            con_start = int(rep.get("con_start_idx") or bottom)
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


def _phase_elapsed_sec(idx: int, reps: list[dict[str, Any]], phase: str, fps: float) -> float:
    fps = max(1.0, float(fps))
    if phase in {"idle", "done"} or not reps:
        return 0.0
    for rep in reps:
        if int(rep["start_idx"]) <= idx <= int(rep["end_idx"]):
            start = int(rep["start_idx"])
            bottom = int(rep["bottom_idx"])
            con_start = int(rep.get("con_start_idx") or bottom)
            if phase == "eccentric":
                return max(0.0, (idx - start) / fps)
            if phase == "pause":
                return max(0.0, abs(idx - bottom) / fps)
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
    if not speeds or rep_n <= 0 or rep_n > len(speeds):
        return None
    first = float(speeds[0]) or 1e-9
    return max(0.0, min(100.0, float(speeds[rep_n - 1]) / first * 100.0))


def _hud_speed_line(
    *,
    phase: str,
    calibrated: bool,
    live_mps: float | None,
    rel_pct: float | None,
    use_zh: bool,
) -> tuple[str, float]:
    """Humanized speed HUD: keep relative %, avoid 0% / 「相对」 on ecc/pause."""
    if phase == "eccentric":
        return ("控制下放" if use_zh else "Control down", 0.35)
    if phase == "pause":
        return ("底部停顿" if use_zh else "Bottom pause", 0.25)
    if phase != "concentric":
        tip = "出杠准备" if use_zh else "Ready"
        if phase == "done":
            tip = "完成" if use_zh else "Done"
        return tip, 0.0

    pct = rel_pct if rel_pct is not None else 100.0
    bar_ratio = min(1.0, pct / 100.0)
    if calibrated and live_mps is not None:
        if use_zh:
            return f"{live_mps:.2f} m/s · 维持 {pct:.0f}%", min(1.0, live_mps / 0.8)
        return f"{live_mps:.2f} m/s · hold {pct:.0f}%", min(1.0, live_mps / 0.8)
    if use_zh:
        return f"速度维持 {pct:.0f}%", bar_ratio
    return f"Speed hold {pct:.0f}%", bar_ratio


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
    bar_ratio: float,
    hi: tuple[int, int, int],
    fonts: dict[str, Any],
    use_zh: bool,
) -> np.ndarray:
    """Build a small BGRA HUD patch (Pillow once per text change)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (box_w, box_h), (12, 12, 14, 148))
    draw = ImageDraw.Draw(img)
    hi_rgb = (int(hi[2]), int(hi[1]), int(hi[0]), 255)
    if use_zh and fonts:
        draw.text((12, 6), line1, font=fonts["hud1"], fill=hi_rgb)
        draw.text((12, int(box_h * 0.32)), line2, font=fonts["hud2"], fill=(235, 235, 235, 255))
        draw.text((12, int(box_h * 0.56)), line3, font=fonts["hud3"], fill=(220, 220, 220, 255))
    else:
        # Fallback: rasterize with default bitmap font (still cached as patch).
        draw.text((12, 8), line1, fill=hi_rgb)
        draw.text((12, int(box_h * 0.36)), line2, fill=(235, 235, 235, 255))
        draw.text((12, int(box_h * 0.62)), line3, fill=(220, 220, 220, 255))

    bar_w = max(80, int(box_w * 0.78))
    bar_y = box_h - max(10, int(box_h * 0.12))
    fill = int(bar_w * min(1.0, max(0.0, bar_ratio)))
    draw.rectangle((12, bar_y, 12 + bar_w, bar_y + 7), fill=(60, 60, 66, 220))
    draw.rectangle((12, bar_y, 12 + fill, bar_y + 7), fill=hi_rgb)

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
) -> list[dict[str, Any]]:
    import cv2

    labels = ("bottom", "lockout", "last", "mid")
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
        dest.write_bytes(src.read_bytes())
        return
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
    if proc.returncode != 0 or not dest.is_file():
        dest.write_bytes(src.read_bytes())


def _bgr(hex_color: str) -> tuple[int, int, int]:
    value = hex_color.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b, g, r)

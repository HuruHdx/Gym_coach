"""Multi-scale moving barbell-plate circle tracker (OpenCV + numpy).

Validated on side-shot gym bench clips: prioritize the plate center over YOLO
wrist keypoints when a large moving disc is visible.
"""

from __future__ import annotations

from typing import Any

import numpy as np

BARBELL_MODES = {"bench", "squat", "deadlift"}
MIN_AMP_RATIO = 0.12
MIN_MEDIAN_SCORE = 8.0
TRACK_WIDTH = 480
# Absolute pixel floors were tuned at 640px work width; scale with TRACK_WIDTH.
_TRACK_SCALE = TRACK_WIDTH / 640.0
_MIN_RADIUS_FLOOR = max(8, int(round(14 * _TRACK_SCALE)))
_MIN_DIST_FLOOR = max(12, int(round(24 * _TRACK_SCALE)))
_SEARCH_R_FLOOR = max(12, int(round(22 * _TRACK_SCALE)))
_ROI_MIN_SIDE = max(12, int(round(20 * _TRACK_SCALE)))
# Standard Olympic bumper / competition plate outer diameter.
PLATE_DIAMETER_M = 0.45


def track_barbell_plate(
    video_path: str,
    *,
    source_frames: list[Any] | None = None,
) -> dict[str, Any] | None:
    """Return normalized plate centers or None if the clip has no valid disc.

    Prefer ``source_frames`` (already decoded BGR) to skip a second disk decode.
    """
    import cv2

    frames_bgr: list[Any] = []
    if source_frames:
        for frame in source_frames:
            h0, w0 = frame.shape[:2]
            scale = TRACK_WIDTH / float(w0)
            nh = max(2, int(round(h0 * scale)))
            frames_bgr.append(cv2.resize(frame, (TRACK_WIDTH, nh), interpolation=cv2.INTER_AREA))
    else:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return None
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            h0, w0 = frame.shape[:2]
            scale = TRACK_WIDTH / float(w0)
            nh = max(2, int(round(h0 * scale)))
            frames_bgr.append(cv2.resize(frame, (TRACK_WIDTH, nh), interpolation=cv2.INTER_AREA))
        cap.release()
    if len(frames_bgr) < 30:
        return None

    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames_bgr]
    h, w = grays[0].shape
    n = len(grays)
    motion_map = _motion_map(grays)
    anchor = _select_anchor(grays, motion_map)
    if anchor is None:
        return None
    anc_fi, anc_cx, anc_cy, anc_r, rg_sign = anchor
    xs_px, ys_px, rs, scores = _bidirectional_track(grays, anc_fi, anc_cx, anc_cy, anc_r, rg_sign)
    if not scores:
        return None
    ys_arr = np.asarray(ys_px, dtype=float)
    amp = float(np.nanmax(ys_arr) - np.nanmin(ys_arr)) if ys_arr.size else 0.0
    med = float(np.nanmedian(np.asarray(scores, dtype=float)))
    if amp < MIN_AMP_RATIO * h or med < MIN_MEDIAN_SCORE:
        return None

    xs = [float(x) / w for x in xs_px]
    ys = [float(y) / h for y in ys_px]
    radii_px = [float(r) for r in rs]
    return {
        "ok": True,
        "track": "barbell_plate",
        "xs": xs,
        "ys": ys,
        "radii": [float(r) / h for r in radii_px],
        "radii_px": radii_px,
        "scores": [float(s) for s in scores],
        "width": w,
        "height": h,
        "frame_count": n,
        "anchor_frame": int(anc_fi),
        "amp_px": amp,
        "median_score": med,
        "median_radius_px": float(np.nanmedian(np.asarray(radii_px, dtype=float))),
        "plate_diameter_m": PLATE_DIAMETER_M,
    }


def calibrate_px_per_m(
    radii_px: list[float] | None,
    *,
    height_px: float,
    plate_diameter_m: float = PLATE_DIAMETER_M,
) -> dict[str, float] | None:
    """Map plate pixel radius → meters. Reject extreme / unstable radii."""
    if not radii_px or height_px <= 1 or plate_diameter_m <= 0:
        return None
    arr = np.asarray(radii_px, dtype=float)
    arr = arr[np.isfinite(arr) & (arr > 0)]
    if arr.size < 5:
        return None
    lo = 0.06 * float(height_px)
    hi = 0.30 * float(height_px)
    good = arr[(arr >= lo) & (arr <= hi)]
    if good.size < max(5, int(arr.size * 0.2)):
        return None
    r_med = float(np.median(good))
    px_per_m = (2.0 * r_med) / float(plate_diameter_m)
    # Sanity: ~50–5000 px/m covers phone gym footage at 360–1080p tracking scale.
    if not (50.0 <= px_per_m <= 5000.0):
        return None
    return {
        "px_per_m": round(px_per_m, 2),
        "median_radius_px": round(r_med, 2),
        "plate_diameter_m": float(plate_diameter_m),
    }


def _motion_map(grays: list[Any]) -> Any:
    n = len(grays)
    step = max(1, n // 40)
    stack = np.stack([g.astype(np.float32) for g in grays[::step]], axis=0)
    return np.std(stack, axis=0)


def _select_anchor(grays: list[Any], motion_map: Any) -> tuple[int, float, float, float, int] | None:
    import cv2

    h, w = grays[0].shape
    n = len(grays)
    step = max(1, n // 30)
    min_r = max(_MIN_RADIUS_FLOOR, int(h * 0.08))
    max_r = int(h * 0.28)
    cands: list[tuple[float, int, float, float, float, float]] = []
    for fi in range(0, n, step):
        blur = cv2.GaussianBlur(grays[fi], (9, 9), 1.5)
        circles = cv2.HoughCircles(
            blur,
            cv2.HOUGH_GRADIENT,
            dp=1.2,
            minDist=max(_MIN_DIST_FLOOR, int(h * 0.12)),
            param1=90,
            param2=36,
            minRadius=min_r,
            maxRadius=max_r,
        )
        if circles is None:
            continue
        for cx, cy, r in circles[0]:
            cx_i, cy_i, r_i = int(round(cx)), int(round(cy)), int(round(r))
            if cy_i - r_i < 0 or cy_i + r_i >= h or cx_i - r_i < 0 or cx_i + r_i >= w:
                continue
            # Prefer the moving near-side plate: mid-lower, larger radius, high local motion.
            mot = float(
                motion_map[
                    max(0, cy_i - r_i) : min(h, cy_i + r_i + 1),
                    max(0, cx_i - r_i) : min(w, cx_i + r_i + 1),
                ].mean()
            )
            rg_val = _ring_gradient(grays[fi], cx, cy, r)
            y_bias = 1.0 + 0.35 * max(0.0, (cy / h) - 0.25)
            score = mot * 1.4 + abs(rg_val) * 0.08 + r * 0.55 * y_bias
            cands.append((score, fi, float(cx), float(cy), float(r), float(rg_val)))
    if not cands:
        return None
    cands.sort(key=lambda row: row[0], reverse=True)
    # Probe top candidates with a short forward track and pick the one with the
    # largest vertical travel — this rejects static rack circles.
    best = None
    best_key = -1.0
    for score, fi, cx, cy, r, rg_val in cands[:8]:
        rg_sign = 1 if rg_val >= 0 else -1
        amp = _probe_vertical_amp(grays, fi, cx, cy, r, rg_sign)
        key = amp * 2.2 + score * 0.02 + r * 0.15
        if key > best_key:
            best_key = key
            best = (fi, cx, cy, r, rg_sign)
    return best


def _probe_vertical_amp(
    grays: list[Any],
    fi: int,
    cx: float,
    cy: float,
    r: float,
    rg_sign: int,
    span: int = 36,
) -> float:
    n = len(grays)
    ys = [cy]
    x_cur, y_cur, r_cur = cx, cy, r
    vx = vy = 0.0
    for step in range(1, span + 1):
        tgt = fi + step
        if tgt >= n:
            break
        pred_x, pred_y = x_cur + 0.5 * vx, y_cur + 0.5 * vy
        hit = _match_frame(grays[tgt], pred_x, pred_y, r_cur, r, rg_sign, step % 2 == 0)
        if hit is None:
            continue
        nx, ny, nr, _ = hit
        vx, vy = nx - x_cur, ny - y_cur
        x_cur, y_cur = 0.7 * nx + 0.3 * x_cur, 0.7 * ny + 0.3 * y_cur
        r_cur = 0.6 * nr + 0.4 * r_cur
        ys.append(y_cur)
    x_cur, y_cur, r_cur = cx, cy, r
    vx = vy = 0.0
    for step in range(1, span + 1):
        tgt = fi - step
        if tgt < 0:
            break
        pred_x, pred_y = x_cur + 0.5 * vx, y_cur + 0.5 * vy
        hit = _match_frame(grays[tgt], pred_x, pred_y, r_cur, r, rg_sign, step % 2 == 0)
        if hit is None:
            continue
        nx, ny, nr, _ = hit
        vx, vy = nx - x_cur, ny - y_cur
        x_cur, y_cur = 0.7 * nx + 0.3 * x_cur, 0.7 * ny + 0.3 * y_cur
        r_cur = 0.6 * nr + 0.4 * r_cur
        ys.append(y_cur)
    if len(ys) < 6:
        return 0.0
    arr = np.asarray(ys, dtype=float)
    return float(np.percentile(arr, 90) - np.percentile(arr, 10))


def _ring_gradient(gray: Any, cx: float, cy: float, r: float) -> float:
    import cv2

    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    kx, ky, _ = _ring_kernels(r)
    half = kx.shape[0] // 2
    x0, y0 = int(round(cx)) - half, int(round(cy)) - half
    x1, y1 = x0 + kx.shape[1], y0 + kx.shape[0]
    if x0 < 0 or y0 < 0 or x1 > gray.shape[1] or y1 > gray.shape[0]:
        return 0.0
    patch_x = gx[y0:y1, x0:x1]
    patch_y = gy[y0:y1, x0:x1]
    return float((patch_x * kx).sum() + (patch_y * ky).sum())


def _ring_kernels(r: float) -> tuple[Any, Any, int]:
    r = max(6.0, float(r))
    rad = int(np.ceil(r + 4))
    yy, xx = np.mgrid[-rad : rad + 1, -rad : rad + 1]
    rr = np.sqrt(xx.astype(np.float32) ** 2 + yy.astype(np.float32) ** 2)
    outer_w = np.exp(-0.5 * ((rr - r) / 1.8) ** 2).astype(np.float32)
    outer_w /= max(1e-6, float(outer_w.sum()))
    denom = np.maximum(rr, 1e-3)
    ux = (xx / denom).astype(np.float32)
    uy = (yy / denom).astype(np.float32)
    ux[rr <= 1e-3] = 0.0
    uy[rr <= 1e-3] = 0.0
    return ux * outer_w, uy * outer_w, rad


def _bidirectional_track(
    grays: list[Any],
    anc_fi: int,
    anc_cx: float,
    anc_cy: float,
    anc_r: float,
    rg_sign: int,
) -> tuple[list[float], list[float], list[float], list[float]]:
    n = len(grays)
    xs = [float("nan")] * n
    ys = [float("nan")] * n
    rs = [float("nan")] * n
    scores = [float("nan")] * n
    xs[anc_fi], ys[anc_fi], rs[anc_fi], scores[anc_fi] = anc_cx, anc_cy, anc_r, 20.0

    # forward
    cx, cy, r_cur = anc_cx, anc_cy, anc_r
    vx, vy = 0.0, 0.0
    for fi in range(anc_fi + 1, n):
        pred_x, pred_y = cx + 0.5 * vx, cy + 0.5 * vy
        hit = _match_frame(grays[fi], pred_x, pred_y, r_cur, anc_r, rg_sign, fi % 2 == 0)
        if hit is None:
            xs[fi], ys[fi], rs[fi], scores[fi] = cx, cy, r_cur, 0.0
            continue
        nx, ny, nr, sc = hit
        vx, vy = nx - cx, ny - cy
        cx = 0.65 * nx + 0.35 * cx
        cy = 0.65 * ny + 0.35 * cy
        r_cur = 0.55 * nr + 0.45 * r_cur
        xs[fi], ys[fi], rs[fi], scores[fi] = cx, cy, r_cur, sc

    # backward
    cx, cy, r_cur = anc_cx, anc_cy, anc_r
    vx, vy = 0.0, 0.0
    for fi in range(anc_fi - 1, -1, -1):
        pred_x, pred_y = cx + 0.5 * vx, cy + 0.5 * vy
        hit = _match_frame(grays[fi], pred_x, pred_y, r_cur, anc_r, rg_sign, fi % 2 == 0)
        if hit is None:
            xs[fi], ys[fi], rs[fi], scores[fi] = cx, cy, r_cur, 0.0
            continue
        nx, ny, nr, sc = hit
        vx, vy = nx - cx, ny - cy
        cx = 0.65 * nx + 0.35 * cx
        cy = 0.65 * ny + 0.35 * cy
        r_cur = 0.55 * nr + 0.45 * r_cur
        xs[fi], ys[fi], rs[fi], scores[fi] = cx, cy, r_cur, sc

    return xs, ys, rs, scores


def _match_frame(
    gray: Any,
    pred_x: float,
    pred_y: float,
    r_cur: float,
    anc_r: float,
    rg_sign: int,
    multi_scale: bool,
) -> tuple[float, float, float, float] | None:
    import cv2

    h, w = gray.shape
    search_r = max(_SEARCH_R_FLOOR, int(r_cur * 0.45))
    pad = int(np.ceil(max(r_cur, anc_r) + 6 * _TRACK_SCALE))
    x0 = max(0, int(round(pred_x)) - search_r - pad)
    y0 = max(0, int(round(pred_y)) - search_r - pad)
    x1 = min(w, int(round(pred_x)) + search_r + pad + 1)
    y1 = min(h, int(round(pred_y)) + search_r + pad + 1)
    if x1 - x0 < _ROI_MIN_SIDE or y1 - y0 < _ROI_MIN_SIDE:
        return None

    blur = cv2.GaussianBlur(gray[y0:y1, x0:x1], (5, 5), 1.2)
    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    clip = mag > 45.0
    scale = np.ones_like(mag)
    scale[clip] = 45.0 / np.maximum(mag[clip], 1e-3)
    gx = gx * scale
    gy = gy * scale

    r_int = int(round(r_cur))
    candidates = [r_int]
    if multi_scale:
        step_r = max(1, int(round(3 * _TRACK_SCALE)))
        candidates = [r_int - step_r, r_int - 1, r_int, r_int + 1, r_int + step_r]
    r_lo, r_hi = 0.58 * anc_r, 1.35 * anc_r
    best = None
    best_score = -1e9
    for r_try in candidates:
        if r_try < r_lo or r_try > r_hi or r_try < 6:
            continue
        kx, ky, rad = _ring_kernels(float(r_try))
        if gx.shape[0] <= kx.shape[0] or gx.shape[1] <= kx.shape[1]:
            continue
        kx = (kx * float(rg_sign)).astype(np.float32)
        ky = (ky * float(rg_sign)).astype(np.float32)
        resp = cv2.matchTemplate(gx, kx, cv2.TM_CCORR) + cv2.matchTemplate(gy, ky, cv2.TM_CCORR)
        # spatial prior centered on prediction
        ry, rx = np.indices(resp.shape)
        cx_map = x0 + rx + rad
        cy_map = y0 + ry + rad
        dist = np.sqrt((cx_map - pred_x) ** 2 + (cy_map - pred_y) ** 2)
        prior = np.clip(1.0 - dist / max(1.0, float(search_r)), 0.35, 1.0)
        scale_pen = 1.0 - 0.08 * abs(r_try - r_cur) / max(1.0, r_cur)
        scored = resp * prior * scale_pen
        _, max_val, _, max_loc = cv2.minMaxLoc(scored)
        score = float(max_val)
        if score > best_score:
            best_score = score
            best = (float(x0 + max_loc[0] + rad), float(y0 + max_loc[1] + rad), float(r_try), score)
    return best

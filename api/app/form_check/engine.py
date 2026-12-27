"""Shared pose tracking, rep segmentation, tempo and velocity-loss engine."""

from __future__ import annotations

from typing import Any

import numpy as np

from app.form_check.analyzers import get_spec

KP_NAMES = (
    "nose",
    "left_eye",
    "right_eye",
    "left_ear",
    "right_ear",
    "left_shoulder",
    "right_shoulder",
    "left_elbow",
    "right_elbow",
    "left_wrist",
    "right_wrist",
    "left_hip",
    "right_hip",
    "left_knee",
    "right_knee",
    "left_ankle",
    "right_ankle",
)

INFER_FPS = 10.0


def is_concentric_first(concentric: str, rep_signal: str) -> bool:
    """True when start→peak is the concentric phase (deadlift: up/min_y; pulldown: down/max_y)."""
    return (concentric == "up" and rep_signal == "min_y") or (
        concentric == "down" and rep_signal == "max_y"
    )


def fatigue_band(vl_pct: float) -> str:
    if vl_pct < 15:
        return "reserve"
    if vl_pct < 20:
        return "moderate"
    if vl_pct <= 30:
        return "stimulus"
    if vl_pct < 35:
        return "high"
    return "near_failure"


def velocity_loss_pct(speeds: list[float]) -> float:
    # VBT：基准取整组峰值；≥4 次且末次相对前次 >1.15× 回弹时末速取末两均值
    if len(speeds) < 2:
        return 0.0
    v_best = float(max(speeds))
    if v_best <= 1e-9:
        return 0.0
    v_end = float(speeds[-1])
    if len(speeds) >= 4 and speeds[-1] > speeds[-2] * 1.15:
        v_end = (float(speeds[-1]) + float(speeds[-2])) / 2.0
    return round(max(0.0, (v_best - v_end) / v_best) * 100.0, 1)


def smooth_series(values: list[float], fps: float) -> list[float]:
    arr = np.asarray(values, dtype=float)
    if arr.size < 7:
        return [float(x) for x in arr]
    try:
        from scipy.signal import savgol_filter

        window = min(arr.size if arr.size % 2 == 1 else arr.size - 1, max(7, int(fps) | 1))
        if window % 2 == 0:
            window -= 1
        if window < 5:
            return [float(x) for x in arr]
        return [float(x) for x in savgol_filter(arr, window_length=window, polyorder=2)]
    except Exception:  # noqa: BLE001
        kernel = np.ones(5) / 5
        padded = np.pad(arr, (2, 2), mode="edge")
        return [float(x) for x in np.convolve(padded, kernel, mode="valid")]


def analyze_track(
    ys: list[float],
    xs: list[float] | None,
    *,
    fps: float,
    mode: str,
    frames: list[dict[str, Any]] | None = None,
    track_name: str | None = None,
    camera_view: str | None = None,
    trim_unrack: bool = False,
    plate_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = get_spec(mode)
    fps = max(1.0, float(fps))
    # Display / physics track (plate or shoulder) — keep as-is for overlay.
    ys_s = smooth_series(ys, fps)
    xs_s = smooth_series(xs or [0.0] * len(ys_s), fps)

    # Squat: rep segmentation uses hip (±shoulder) vertical signal — person hips
    # don't drift onto mirrors / spare plates / the back of the head.
    # Deadlift: always segment on wrists so a chest/trap false plate lock can't invent reps.
    use_hip = mode == "squat" and bool(frames) and len(frames) == len(ys_s)
    use_wrist = mode == "deadlift" and bool(frames) and len(frames) == len(ys_s)
    if use_hip:
        hip_xs, hip_ys = hip_fused_series(frames)
        hip_xs_s = smooth_series(hip_xs, fps)
        hip_ys_s = smooth_series(hip_ys, fps)
        signal = np.asarray(hip_ys_s, dtype=float)
        win_xs, win_ys = hip_xs_s, hip_ys_s
    elif use_wrist:
        wr_xs, wr_ys = wrist_series(frames)
        wr_xs_s = smooth_series(wr_xs, fps)
        wr_ys_s = smooth_series(wr_ys, fps)
        signal = np.asarray(wr_ys_s, dtype=float)
        win_xs, win_ys = wr_xs_s, wr_ys_s
    else:
        signal = np.asarray(ys_s, dtype=float)
        win_xs, win_ys = xs_s, ys_s

    work_lo, work_hi = (0, len(signal) - 1)
    if mode == "deadlift" and frames and len(signal) >= 12:
        work_lo, work_hi = deadlift_working_window(frames, win_xs, win_ys, fps)
    elif (trim_unrack or mode == "squat") and len(signal) >= 12:
        if mode == "squat":
            work_lo, work_hi = squat_working_window(win_xs, win_ys, fps)
        else:
            work_lo, work_hi = _working_window(win_xs, win_ys, fps)
    if spec["rep_signal"] == "min_y":
        peaks = _find_peaks(-signal, fps, lo=work_lo, hi=work_hi)
    else:
        peaks = _find_peaks(signal, fps, lo=work_lo, hi=work_hi)

    reps: list[dict[str, Any]] = []
    speeds: list[float] = []
    for i, peak in enumerate(peaks):
        prev_peak = peaks[i - 1] if i else work_lo
        next_peak = peaks[i + 1] if i + 1 < len(peaks) else work_hi
        start = _bound_before(signal, peak, prev_peak, spec["rep_signal"])
        end = _bound_after(signal, peak, next_peak, spec["rep_signal"])
        start = max(work_lo, start)
        end = min(work_hi, end)
        # Squat: don't let #1 eccentric / last concentric stretch through walk-in/rerack.
        if mode == "squat":
            start = max(start, int(peak) - int(round(fps * 3.5)))
            end = min(end, int(peak) + int(round(fps * 3.5)))
        if end <= start:
            continue
        bottom = int(peak)
        # Squat: scipy peak can sit a few frames off true depth — snap to local
        # max hip Y, then prefer the deepest knee angle on that bottom plateau.
        if mode == "squat":
            bottom = _refine_local_extremum(signal, bottom, fps, kind="max")
            if frames:
                bottom = _refine_squat_bottom_by_knee(signal, frames, bottom, fps)
            bottom = int(max(start, min(end, bottom)))
            start = max(start, bottom - int(round(fps * 3.5)))
            end = min(end, bottom + int(round(fps * 3.5)))
            if end <= start:
                continue
        raw_pause = _pause_sec(signal, bottom, fps)
        pause = min(float(raw_pause), 1.0) if mode == "squat" else raw_pause
        pause_frames = max(0, int(round(pause * fps)))
        concentric_dir = str(spec["concentric"])
        concentric_first = is_concentric_first(concentric_dir, str(spec["rep_signal"]))
        if not concentric_first:
            # Eccentric first (squat / bench): start→bottom eccentric, bottom→end concentric.
            ecc_lo, ecc_hi = start, bottom
            con_start = min(len(signal) - 1, bottom + pause_frames)
            # Keep a usable concentric window even if pause ate the ascent.
            if end - con_start < max(3, int(round(fps * 0.25))):
                con_start = min(end - 1, bottom + max(1, int(round(fps * 0.1))))
            conc_end = _rom_arrival_idx(signal, con_start, end, direction=concentric_dir)
            con_lo, con_hi = con_start, conc_end
            eccentric_sec = max(0.0, (ecc_hi - ecc_lo) / fps)
            concentric_sec = max(0.0, (con_hi - con_lo) / fps)
            conc_slice = signal[con_lo : con_hi + 1]
        else:
            # Concentric first (deadlift: floor→lockout up; pulldown: top→chest down).
            con_lo = start
            con_hi = _rom_arrival_idx(signal, start, bottom, direction=concentric_dir)
            if bottom > start and con_hi <= con_lo:
                con_hi = bottom
            ecc_start = min(len(signal) - 1, bottom + pause_frames)
            if end - ecc_start < max(2, int(round(fps * 0.15))):
                ecc_start = min(end, bottom)
            ecc_lo, ecc_hi = ecc_start, end
            concentric_sec = max(0.0, (con_hi - con_lo) / fps)
            eccentric_sec = max(0.0, (ecc_hi - ecc_lo) / fps)
            conc_slice = signal[con_lo : con_hi + 1]
        speed = _mean_speed(conc_slice, fps)
        speeds.append(speed)
        reps.append(
            {
                "index": len(reps) + 1,
                "start_idx": int(start),
                "bottom_idx": bottom,
                "end_idx": int(end),
                "con_start_idx": int(con_lo),
                "con_end_idx": int(con_hi),
                "ecc_start_idx": int(ecc_lo),
                "eccentric_sec": round(eccentric_sec, 3),
                "pause_sec": round(pause, 3),
                "_raw_pause_sec": round(float(raw_pause), 3),
                "concentric_sec": round(concentric_sec, 3),
                "concentric_speed": round(speed, 4),
                "concentric_mps": None,
                "eccentric_mps": None,
                "peak_accel_mps2": None,
            }
        )

    if mode == "squat" and reps:
        reps, speeds = filter_squat_fake_reps(reps, speeds, signal, win_xs, fps=fps)
        if reps:
            work_lo = min(int(r["start_idx"]) for r in reps)
            work_hi = max(int(r["end_idx"]) for r in reps)
    elif mode == "deadlift" and reps and frames:
        reps, speeds = filter_deadlift_fake_reps(reps, speeds, signal, frames, fps=fps)
        if reps:
            work_lo = min(int(r["start_idx"]) for r in reps)
            work_hi = max(int(r["end_idx"]) for r in reps)

    for r in reps:
        r.pop("_raw_pause_sec", None)

    concentric_first = is_concentric_first(str(spec["concentric"]), str(spec["rep_signal"]))
    track = track_name or spec["track"]
    kinematics = _attach_physical_kinematics(
        reps,
        ys_s=ys_s,
        fps=fps,
        concentric=str(spec["concentric"]),
        concentric_first=concentric_first,
        track_name=track,
        plate_meta=plate_meta,
    )

    # <3 次样本不足：不给速度衰减 / 力竭分档，避免对 2 次硬下「余量充足」结论
    rep_n = len(reps)
    if rep_n >= 3:
        vl: float | None = velocity_loss_pct(speeds)
        band: str | None = fatigue_band(vl)
    else:
        vl = None
        band = None
    extra = {"metrics": {}, "skipped": []}
    if frames:
        mod = __import__(f"app.form_check.analyzers.{mode}", fromlist=["extra_metrics"])
        try:
            extra = mod.extra_metrics(frames, reps, camera_view=camera_view)
        except TypeError:
            extra = mod.extra_metrics(frames, reps)

    metrics = {
        "mode": mode,
        "concentric_first": concentric_first,
        "rep_count": rep_n,
        "reps": reps,
        "mean_eccentric_sec": _mean([r["eccentric_sec"] for r in reps]),
        "mean_pause_sec": _mean([r["pause_sec"] for r in reps]),
        "mean_concentric_sec": _mean([r["concentric_sec"] for r in reps]),
        "concentric_speeds": [round(s, 4) for s in speeds],
        "velocity_loss_pct": vl,
        "fatigue_band": band,
        "skipped_metrics": extra.get("skipped") or [],
        "mode_metrics": extra.get("metrics") or {},
        "track": track,
        "label": spec["label"],
        "camera_view": camera_view,
        "work_window": [int(work_lo), int(work_hi)],
        "mean_concentric_mps": kinematics.get("mean_concentric_mps"),
        "mean_eccentric_mps": kinematics.get("mean_eccentric_mps"),
        "peak_accel_mps2": kinematics.get("peak_accel_mps2"),
        "px_per_m": kinematics.get("px_per_m"),
        "physics_calibrated": bool(kinematics.get("calibrated")),
        "frame_v_mps": kinematics.get("frame_v_mps"),
        "frame_a_mps2": kinematics.get("frame_a_mps2"),
    }
    pose_summary = {
        "fps": fps,
        "xs": [round(float(x), 4) for x in xs_s],
        "ys": [round(float(y), 4) for y in ys_s],
        "rep_peaks": [int(r["bottom_idx"]) for r in reps],
    }
    return {"metrics": metrics, "pose_summary": pose_summary}


def resolve_track_series(
    video_path: str,
    frames: list[dict[str, Any]],
    mode: str,
    *,
    raw_frames: list[Any] | None = None,
    fps: float = 30.0,
) -> tuple[list[float], list[float], str, bool, dict[str, Any] | None]:
    """Prefer barbell-plate center for bar lifts; squat/deadlift validate or fall back."""
    from app.form_check.barbell_tracker import BARBELL_MODES, track_barbell_plate

    if mode in BARBELL_MODES:
        plate = track_barbell_plate(
            video_path,
            source_frames=raw_frames,
            mode=mode,
            pose_frames=frames,
        )
        if plate and plate.get("ok"):
            xs = list(plate["xs"])
            ys = list(plate["ys"])
            n = len(frames)
            if len(xs) < n:
                xs.extend([xs[-1]] * (n - len(xs)))
                ys.extend([ys[-1]] * (n - len(ys)))
            xs, ys = xs[:n], ys[:n]
            if mode == "squat" and not squat_plate_consistent(ys, frames, fps=fps):
                return _near_shoulder_track(frames)
            if mode == "deadlift" and not deadlift_plate_consistent(ys, xs, frames, fps=fps):
                return _near_wrist_track(frames)
            radii_px = list(plate.get("radii_px") or [])
            if len(radii_px) < n and radii_px:
                radii_px.extend([radii_px[-1]] * (n - len(radii_px)))
            radii_px = radii_px[:n] if radii_px else []
            for i, fr in enumerate(frames):
                fr["x"] = xs[i]
                fr["y"] = ys[i]
                if i < len(radii_px):
                    fr["plate_r_px"] = radii_px[i]
            meta = {
                "radii_px": radii_px,
                "height_px": float(plate.get("height") or 0),
                "width_px": float(plate.get("width") or 0),
                "median_radius_px": plate.get("median_radius_px"),
                "plate_diameter_m": plate.get("plate_diameter_m"),
            }
            return xs, ys, "barbell_plate", True, meta
        if mode == "squat":
            return _near_shoulder_track(frames)
        if mode == "deadlift":
            return _near_wrist_track(frames)
    xs, ys = track_xy(frames, mode)
    return xs, ys, get_spec(mode)["track"], False, None


def hip_fused_series(frames: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    """Hip vertical (+ light shoulder blend) — robust squat cycle signal."""
    xs: list[float] = []
    ys: list[float] = []
    last_x, last_y = 0.5, 0.55
    for fr in frames:
        hip = _mid(fr, "left_hip", "right_hip")
        sh = _mid(fr, "left_shoulder", "right_shoulder")
        if hip and sh:
            # 70% hip + 30% shoulder: person-centric, resists plate/mirror ghosts.
            x = 0.7 * hip[0] + 0.3 * sh[0]
            y = 0.7 * hip[1] + 0.3 * sh[1]
            last_x, last_y = x, y
        elif hip:
            last_x, last_y = hip
        elif sh:
            last_x, last_y = sh
        xs.append(last_x)
        ys.append(last_y)
    return xs, ys


def shoulder_series(frames: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    last_x, last_y = 0.5, 0.35
    for fr in frames:
        pt = _mid(fr, "left_shoulder", "right_shoulder")
        if pt:
            last_x, last_y = pt
        xs.append(last_x)
        ys.append(last_y)
    return xs, ys


def wrist_series(frames: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    last_x, last_y = 0.5, 0.65
    for fr in frames:
        pt = _mid(fr, "left_wrist", "right_wrist")
        if pt:
            last_x, last_y = pt
        xs.append(last_x)
        ys.append(last_y)
    return xs, ys


def _near_shoulder_track(
    frames: list[dict[str, Any]],
) -> tuple[list[float], list[float], str, bool, dict[str, Any] | None]:
    """Safe squat fallback: near-side shoulder (bar on traps), no absolute m/s."""
    from app.form_check.joint_angles import near_side

    xs: list[float] = []
    ys: list[float] = []
    last_x, last_y = 0.5, 0.35
    for fr in frames:
        side = near_side(fr)
        p = fr.get(f"{side}_shoulder")
        if p and float(p.get("c") or 0) >= 0.25:
            last_x, last_y = float(p["x"]), float(p["y"])
        else:
            mid = _mid(fr, "left_shoulder", "right_shoulder")
            if mid:
                last_x, last_y = mid
        xs.append(last_x)
        ys.append(last_y)
        fr["x"] = last_x
        fr["y"] = last_y
    return xs, ys, "shoulder", False, None


def _near_wrist_track(
    frames: list[dict[str, Any]],
) -> tuple[list[float], list[float], str, bool, dict[str, Any] | None]:
    """Safe deadlift fallback when plate lock fails spatial/correlation gates."""
    xs, ys = wrist_series(frames)
    for fr, x, y in zip(frames, xs, ys):
        fr["x"] = x
        fr["y"] = y
    return xs, ys, "wrist", False, None


def deadlift_plate_consistent(
    plate_ys: list[float],
    plate_xs: list[float],
    frames: list[dict[str, Any]],
    *,
    fps: float = 30.0,
    min_r: float = 0.75,
) -> bool:
    """Plate must stay below hips / near wrists and co-move with wrist Y in the work window."""
    del plate_xs  # reserved for future lateral checks; Y + hip gate is the hard rule
    if not frames or len(plate_ys) != len(frames):
        return False
    wr_x, wr_y = wrist_series(frames)
    hip_x, hip_y = hip_fused_series(frames)
    lo, hi = deadlift_working_window(frames, wr_x, wr_y, fps)
    a = np.asarray(plate_ys[lo : hi + 1], dtype=float)
    b = np.asarray(wr_y[lo : hi + 1], dtype=float)
    h = np.asarray(hip_y[lo : hi + 1], dtype=float)
    mask = np.isfinite(a) & np.isfinite(b) & np.isfinite(h)
    if int(mask.sum()) < 15:
        return False
    a, b, h = a[mask], b[mask], h[mask]
    if float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
        return False
    # Must sit below the hip crease (image Y grows downward).
    if float(np.median(a - h)) < 0.02:
        return False
    if float(np.percentile(a - h, 20)) < -0.01:
        return False
    r = float(np.corrcoef(a, b)[0, 1])
    if not np.isfinite(r) or r < min_r:
        return False
    if float(np.median(np.abs(a - b))) > 0.12:
        return False
    return True


def squat_plate_consistent(
    plate_ys: list[float],
    frames: list[dict[str, Any]],
    *,
    fps: float = 30.0,
    min_r: float = 0.85,
) -> bool:
    """Plate Y must track shoulders in the work window; reject head/neck/distant locks."""
    if not frames or len(plate_ys) != len(frames):
        return False
    _sh_x, sh_y = shoulder_series(frames)
    hip_x, hip_y = hip_fused_series(frames)
    lo, hi = squat_working_window(hip_x, hip_y, fps)
    a = np.asarray(plate_ys[lo : hi + 1], dtype=float)
    b = np.asarray(sh_y[lo : hi + 1], dtype=float)
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 15:
        return False
    a, b = a[mask], b[mask]
    if float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
        return False
    r = float(np.corrcoef(a, b)[0, 1])
    if not np.isfinite(r) or r < min_r:
        return False
    med_gap = float(np.median(np.abs(a - b)))
    if med_gap > 0.08:
        return False
    signed = a - b
    # Negative = plate above shoulders in image → head / neck / distal lock.
    if float(np.median(signed)) < -0.04:
        return False
    if float(np.percentile(signed, 5)) < -0.05:
        return False
    # Plate must not climb above the highest shoulder excursion in-window.
    if float(np.min(a) - np.min(b)) < -0.06:
        return False
    return True


def squat_working_window(xs: list[float], ys: list[float], fps: float) -> tuple[int, int]:
    """Trim walk-in / unrack step-back / rerack using hip horizontal travel."""
    n = len(ys)
    if n < 12:
        return 0, n - 1
    xs_a = np.asarray(xs, dtype=float)
    ys_a = np.asarray(ys, dtype=float)
    win = max(5, int(round(fps * 0.6)))
    dx = np.abs(np.diff(xs_a, prepend=xs_a[0]))
    dy = np.abs(np.diff(ys_a, prepend=ys_a[0]))
    vert_win = max(win, int(round(fps * 2.0)))

    def _roll(arr: np.ndarray, i: int) -> float:
        a = max(0, i - win // 2)
        b = min(len(arr), i + win // 2 + 1)
        return float(arr[a:b].mean())

    start = 0
    for i in range(0, max(1, n - vert_win)):
        rdx, rdy = _roll(dx, i), _roll(dy, i)
        fut = ys_a[i : i + vert_win]
        fut_amp = float(fut.max() - fut.min()) if fut.size else 0.0
        walking = rdx > 0.012 and rdx > rdy * 1.15
        if walking:
            start = i
            continue
        if fut_amp >= 0.045 and rdx < 0.010:
            start = i
            break
        start = i

    end = n - 1
    for i in range(n - 1, vert_win, -1):
        rdx, rdy = _roll(dx, i), _roll(dy, i)
        past = ys_a[max(0, i - vert_win) : i + 1]
        past_amp = float(past.max() - past.min()) if past.size else 0.0
        walking = rdx > 0.012 and rdx > rdy * 1.15
        if walking:
            end = i
            continue
        if past_amp >= 0.045 and rdx < 0.010:
            end = i
            break
        end = i

    if end <= start + max(8, int(fps)):
        return 0, n - 1
    return int(max(0, start)), int(min(n - 1, end))


def filter_squat_fake_reps(
    reps: list[dict[str, Any]],
    speeds: list[float],
    signal: np.ndarray,
    xs: list[float],
    *,
    fps: float,
) -> tuple[list[dict[str, Any]], list[float]]:
    """Drop unracking / walk-in ghosts: long pause, shallow amp, or large hip X travel."""
    del fps
    if not reps:
        return [], []
    amps: list[float] = []
    for r in reps:
        s, b, e = int(r["start_idx"]), int(r["bottom_idx"]), int(r["end_idx"])
        top = min(float(signal[s]), float(signal[e]))
        amps.append(max(0.0, float(signal[b]) - top))
    med_amp = float(np.median(np.asarray(amps, dtype=float))) if amps else 0.0
    kept_reps: list[dict[str, Any]] = []
    kept_speeds: list[float] = []
    for r, spd, amp in zip(reps, speeds, amps):
        raw_p = r.get("_raw_pause_sec")
        pause_val = float(raw_p if raw_p is not None else (r.get("pause_sec") or 0))
        if pause_val > 3.0:
            continue
        if med_amp > 1e-6 and amp < 0.60 * med_amp:
            continue
        s, e = int(r["start_idx"]), int(r["end_idx"])
        slice_x = xs[s : e + 1]
        # Walk-in / unrack step-back only — allow mild in-set sway (~0.13) on real reps.
        if slice_x and (max(slice_x) - min(slice_x)) > 0.16:
            continue
        kept_reps.append(r)
        kept_speeds.append(spd)
    for i, r in enumerate(kept_reps):
        r["index"] = i + 1
    return kept_reps, kept_speeds


def _median_shoulder_width(frames: list[dict[str, Any]]) -> float | None:
    """Typical shoulder horizontal span across the set (small on side, wider on oblique)."""
    widths: list[float] = []
    for fr in frames:
        ls, rs = fr.get("left_shoulder"), fr.get("right_shoulder")
        if ls and rs and float(ls.get("c") or 0) >= 0.35 and float(rs.get("c") or 0) >= 0.35:
            widths.append(abs(float(ls["x"]) - float(rs["x"])))
    if len(widths) < 5:
        return None
    return float(np.median(np.asarray(widths, dtype=float)))


def _deadlift_teardown_frame(
    fr: dict[str, Any],
    *,
    baseline_sh_w: float | None = None,
) -> bool:
    """True for strap-removal / turn-to-camera — not a normal standing lockout.

    At a real lockout the bar (wrists) sits near the hip crease. Teardown raises
    the hands to belly/chest or turns the torso to face the camera.
    """
    wr = _mid(fr, "left_wrist", "right_wrist")
    hip = _mid(fr, "left_hip", "right_hip")
    knee = _mid(fr, "left_knee", "right_knee")
    sh = _mid(fr, "left_shoulder", "right_shoulder")
    ls, rs = fr.get("left_shoulder"), fr.get("right_shoulder")
    # Hands clearly above the hip crease (belly / chest / straps).
    if wr and hip and float(wr[1]) < float(hip[1]) - 0.06:
        return True
    # Hands climbing into the shoulder band while still above the hips.
    if (
        wr
        and sh
        and hip
        and float(wr[1]) <= float(sh[1]) + 0.12
        and float(wr[1]) < float(hip[1]) - 0.04
    ):
        return True
    # Turned to camera: shoulders widened sharply vs set baseline (avoids firing on
    # oblique 45° deadlifts where shoulder span is naturally >=0.18 throughout),
    # and hands are not down in a pull position.
    if (
        ls
        and rs
        and float(ls.get("c") or 0) >= 0.35
        and float(rs.get("c") or 0) >= 0.35
        and abs(float(ls["y"]) - float(rs["y"])) <= 0.08
    ):
        sh_w = abs(float(ls["x"]) - float(rs["x"]))
        hands_low = bool(
            wr and hip and knee and float(wr[1]) >= 0.5 * (float(hip[1]) + float(knee[1]))
        )
        widened = baseline_sh_w is None or sh_w >= max(0.18, baseline_sh_w * 1.6)
        if sh_w >= 0.18 and widened and not hands_low:
            return True
    return False


def deadlift_working_window(
    frames: list[dict[str, Any]],
    xs: list[float],
    ys: list[float],
    fps: float,
) -> tuple[int, int]:
    """Trim walk-in plus end-of-set strap removal / turn-to-camera tails."""
    n = min(len(ys), len(frames))
    if n < 12:
        return 0, max(0, n - 1)
    lo, hi = _working_window(xs[:n], ys[:n], fps)
    baseline_sh_w = _median_shoulder_width(frames[lo : hi + 1])
    hold = max(3, int(round(fps * 0.35)))
    # Shrink the end while a sustained teardown signature is present.
    while hi - lo > max(8, int(fps)):
        chunk = frames[max(lo, hi - hold + 1) : hi + 1]
        if not chunk:
            break
        teardown_frac = (
            sum(1 for fr in chunk if _deadlift_teardown_frame(fr, baseline_sh_w=baseline_sh_w))
            / float(len(chunk))
        )
        if teardown_frac < 0.55:
            break
        hi -= hold
    hi = max(lo + max(8, int(fps)), min(n - 1, hi))
    return int(lo), int(hi)


def filter_deadlift_fake_reps(
    reps: list[dict[str, Any]],
    speeds: list[float],
    signal: np.ndarray,
    frames: list[dict[str, Any]],
    *,
    fps: float,
) -> tuple[list[dict[str, Any]], list[float]]:
    """Drop strap-removal / turn-around ghosts: shallow amp or floor wrists too high."""
    del fps
    if not reps:
        return [], []
    baseline_sh_w = _median_shoulder_width(frames)
    amps: list[float] = []
    for r in reps:
        s, b, e = int(r["start_idx"]), int(r["bottom_idx"]), int(r["end_idx"])
        # min_y peaks = lockouts; amp is floor (high Y) → lockout (low Y).
        floor = max(float(signal[s]), float(signal[e]))
        amps.append(max(0.0, floor - float(signal[b])))
    med_amp = float(np.median(np.asarray(amps, dtype=float))) if amps else 0.0
    kept_reps: list[dict[str, Any]] = []
    kept_speeds: list[float] = []
    for r, spd, amp in zip(reps, speeds, amps):
        # Shallow ghosts OR strap-raise spikes (hands climb to chest → huge amp).
        if med_amp > 1e-6 and (amp < 0.60 * med_amp or amp > 1.40 * med_amp):
            continue
        s = int(r["start_idx"])
        s = max(0, min(len(frames) - 1, s))
        fr = frames[s]
        wr = _mid(fr, "left_wrist", "right_wrist")
        hip = _mid(fr, "left_hip", "right_hip")
        knee = _mid(fr, "left_knee", "right_knee")
        # Real pull starts with wrists at / below mid-thigh (not already at chest).
        if wr and hip and knee:
            mid_thigh = 0.5 * (float(hip[1]) + float(knee[1]))
            if float(wr[1]) < mid_thigh - 0.02:
                continue
        elif wr and hip and float(wr[1]) < float(hip[1]) - 0.02:
            continue
        # Lockout must keep the bar near the hips — raised hands = teardown ghost.
        b = max(0, min(len(frames) - 1, int(r["bottom_idx"])))
        bfr = frames[b]
        b_wr = _mid(bfr, "left_wrist", "right_wrist")
        b_hip = _mid(bfr, "left_hip", "right_hip")
        if b_wr and b_hip and float(b_wr[1]) < float(b_hip[1]) - 0.08:
            continue
        if _deadlift_teardown_frame(bfr, baseline_sh_w=baseline_sh_w):
            continue
        kept_reps.append(r)
        kept_speeds.append(spd)
    for i, r in enumerate(kept_reps):
        r["index"] = i + 1
    return kept_reps, kept_speeds


def _attach_physical_kinematics(
    reps: list[dict[str, Any]],
    *,
    ys_s: list[float],
    fps: float,
    concentric: str,
    concentric_first: bool = False,
    track_name: str,
    plate_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    """Fill per-rep concentric m/s when barbell plate scale is valid; else leave null.

    Eccentric m/s and acceleration are intentionally not exported.
    """
    empty = {
        "calibrated": False,
        "px_per_m": None,
        "mean_concentric_mps": None,
        "mean_eccentric_mps": None,
        "peak_accel_mps2": None,
        "frame_v_mps": None,
        "frame_a_mps2": None,
    }
    if track_name != "barbell_plate" or not plate_meta:
        return empty
    from app.form_check.barbell_tracker import calibrate_px_per_m

    height_px = float(plate_meta.get("height_px") or 0)
    calib = calibrate_px_per_m(
        plate_meta.get("radii_px"),
        height_px=height_px,
        plate_diameter_m=float(plate_meta.get("plate_diameter_m") or 0.45),
    )
    if not calib:
        return empty

    px_per_m = float(calib["px_per_m"])
    y_m = (np.asarray(ys_s, dtype=float) * height_px) / px_per_m
    # Image y grows downward → positive v = descending.
    v = np.gradient(y_m) * fps

    conc_vals: list[float] = []
    for rep in reps:
        con_lo = int(
            rep["con_start_idx"]
            if rep.get("con_start_idx") is not None
            else (rep["start_idx"] if concentric_first else rep["bottom_idx"])
        )
        con_hi = int(
            rep["con_end_idx"]
            if rep.get("con_end_idx") is not None
            else (rep["bottom_idx"] if concentric_first else rep["end_idx"])
        )
        if concentric == "up":
            # Concentric = ascending = negative v.
            con_speeds = [-float(x) for x in v[con_lo : con_hi + 1] if x < 0]
        else:
            con_speeds = [float(x) for x in v[con_lo : con_hi + 1] if x > 0]
        c_mps = round(float(np.mean(con_speeds)), 2) if con_speeds else 0.0
        rep["concentric_mps"] = c_mps
        rep["eccentric_mps"] = None
        rep["peak_accel_mps2"] = None
        conc_vals.append(c_mps)

    return {
        "calibrated": True,
        "px_per_m": px_per_m,
        "mean_concentric_mps": round(float(np.mean(conc_vals)), 2) if conc_vals else None,
        "mean_eccentric_mps": None,
        "peak_accel_mps2": None,
        "frame_v_mps": [round(float(x), 3) for x in v],
        "frame_a_mps2": None,
    }


def sample_pose_uniform(
    video_path: str,
    *,
    n_frames: int = 14,
    exercise_mode: str = "squat",
) -> dict[str, Any]:
    """Lightweight whole-clip uniform pose sample for early visual / mismatch precheck."""
    import cv2

    from app.form_check.precheck import PRECHECK_SAMPLE_MAX, PRECHECK_SAMPLE_MIN

    n_frames = max(PRECHECK_SAMPLE_MIN, min(PRECHECK_SAMPLE_MAX, int(n_frames)))
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        cap.release()
        raise RuntimeError("无法解码视频")
    frames: list[dict[str, Any]] = []
    raw_frames: list[Any] = []
    width = 0
    height = 0
    prev_box: list[float] | None = None
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0) or 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        model = _load_pose_model()
        if total <= 0:
            # Fallback: sequential read, keep every Nth until we have n_frames-ish.
            buf: list[Any] = []
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                buf.append(_downscale_frame(frame, short_side=360))
            if not buf:
                raise RuntimeError("视频没有可用画面")
            total = len(buf)
            idxs = _uniform_indices(total, n_frames)
            for i in idxs:
                frame = buf[i]
                height, width = frame.shape[:2]
                pose, prev_box = _infer_frame(
                    model, frame, width, height, exercise_mode=exercise_mode, prev_box=prev_box
                )
                pose["frame_idx"] = int(i)
                frames.append(pose)
                raw_frames.append(frame)
        else:
            idxs = _uniform_indices(total, n_frames)
            for i in idxs:
                cap.set(cv2.CAP_PROP_POS_FRAMES, float(i))
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                frame = _downscale_frame(frame, short_side=360)
                height, width = frame.shape[:2]
                pose, prev_box = _infer_frame(
                    model, frame, width, height, exercise_mode=exercise_mode, prev_box=prev_box
                )
                pose["frame_idx"] = int(i)
                frames.append(pose)
                raw_frames.append(frame)
    finally:
        cap.release()
    if not frames:
        raise RuntimeError("视频没有可用画面")
    return {
        "fps": src_fps,
        "width": width,
        "height": height,
        "frame_count": total if total > 0 else len(frames),
        "frames": frames,
        "raw_frames": raw_frames,
    }


def _uniform_indices(total: int, n: int) -> list[int]:
    if total <= 0:
        return []
    n = max(1, min(n, total))
    if n == 1:
        return [total // 2]
    step = (total - 1) / float(n - 1)
    return sorted({min(total - 1, int(round(i * step))) for i in range(n)})


def extract_pose_series(
    video_path: str,
    *,
    infer_fps: float = INFER_FPS,
    exercise_mode: str = "squat",
    on_progress: Any = None,
    keep_raw_frames: bool = True,
) -> dict[str, Any]:
    import cv2

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        cap.release()
        raise RuntimeError("无法解码视频")
    frames: list[dict[str, Any]] = []
    raw_frames: list[Any] = []
    shake_frames: list[Any] = []
    idx = 0
    sampled: list[tuple[int, dict[str, Any]]] = []
    width = 0
    height = 0
    prev_box: list[float] | None = None
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0) or 30.0
        total_hint = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        step = max(1, int(round(src_fps / max(1.0, infer_fps))))
        shake_step = max(1, total_hint // 14) if total_hint > 0 else max(step * 4, 12)
        model = _load_pose_model()
        sampled_total = max(1, (total_hint + step - 1) // step) if total_hint > 0 else 1
        sampled_done = 0
        last_bucket = -1
        while True:
            if not keep_raw_frames and idx % step != 0 and idx % shake_step != 0:
                if not cap.grab():
                    break
                idx += 1
                continue
            ok, frame = cap.read()
            if not ok:
                break
            if keep_raw_frames:
                frame = _downscale_frame(frame, short_side=720)
                height, width = frame.shape[:2]
                raw_frames.append(frame)
            else:
                if width == 0 or height == 0:
                    h0, w0 = frame.shape[:2]
                    short = min(h0, w0)
                    if short > 720:
                        sc = 720.0 / float(short)
                        width = max(2, int(round(w0 * sc)) // 2 * 2)
                        height = max(2, int(round(h0 * sc)) // 2 * 2)
                    else:
                        width = w0 - (w0 % 2)
                        height = h0 - (h0 % 2)
                if idx % shake_step == 0 and len(shake_frames) < 16:
                    shake_frames.append(_downscale_frame(frame, short_side=240))
            if idx % step == 0:
                # YOLO 用长边 ≤640 的代理帧提速；归一化坐标与短边 720 成片一致。
                h_f, w_f = frame.shape[:2]
                infer = _downscale_frame(frame, short_side=360) if min(h_f, w_f) > 360 else frame
                pose, prev_box = _infer_frame(
                    model,
                    infer,
                    infer.shape[1],
                    infer.shape[0],
                    exercise_mode=exercise_mode,
                    prev_box=prev_box,
                )
                sampled.append((idx, pose))
                sampled_done += 1
                if on_progress:
                    ratio = min(1.0, sampled_done / max(sampled_total, sampled_done))
                    bucket = int(ratio * 10)
                    if bucket != last_bucket or sampled_done == 1:
                        last_bucket = bucket
                        pct = 20 + int(ratio * 44)
                        on_progress(pct, f"正在识别动作轨迹 · {pct}%")
            idx += 1
    finally:
        cap.release()
    frame_count = len(raw_frames) if keep_raw_frames else idx
    if frame_count <= 0:
        raise RuntimeError("视频没有可用画面")

    sampled_idx = [s[0] for s in sampled]
    sampled_pose = [s[1] for s in sampled]
    for i in range(frame_count):
        pose = _interp_pose(i, sampled_idx, sampled_pose)
        pose["frame_idx"] = i
        frames.append(pose)
    return {
        "fps": src_fps,
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "frames": frames,
        "raw_frames": raw_frames if keep_raw_frames else None,
        "shake_frames": raw_frames if keep_raw_frames else shake_frames,
    }


def track_xy(frames: list[dict[str, Any]], mode: str) -> tuple[list[float], list[float]]:
    spec = get_spec(mode)
    xs: list[float] = []
    ys: list[float] = []
    last_x, last_y = 0.5, 0.5
    for fr in frames:
        pt = _track_point(fr, spec["track"])
        if pt:
            last_x, last_y = pt
        xs.append(last_x)
        ys.append(last_y)
        fr["x"] = last_x
        fr["y"] = last_y
    return xs, ys


def _track_point(frame: dict[str, Any], track: str) -> tuple[float, float] | None:
    if track == "shoulder":
        return _mid(frame, "left_shoulder", "right_shoulder")
    return _mid(frame, "left_wrist", "right_wrist") or _mid(frame, "left_shoulder", "right_shoulder")


def _mid(frame: dict[str, Any], a: str, b: str) -> tuple[float, float] | None:
    pa, pb = frame.get(a), frame.get(b)
    pts = [p for p in (pa, pb) if p and float(p.get("c") or 0) >= 0.25]
    if not pts:
        return None
    x = sum(float(p["x"]) for p in pts) / len(pts)
    y = sum(float(p["y"]) for p in pts) / len(pts)
    return x, y


_POSE_MODEL = None


def _downscale_frame(frame, *, short_side: int = 720):
    """Cap short side at ``short_side`` (even dims). 1080p → 1280×720; portrait → 720×1280."""
    import cv2

    height, width = frame.shape[:2]
    short = min(height, width)
    if short <= short_side:
        even_w = width - (width % 2)
        even_h = height - (height % 2)
        if even_w == width and even_h == height:
            return frame
        return frame[:even_h, :even_w].copy()
    scale = short_side / float(short)
    new_w = max(2, int(round(width * scale)) // 2 * 2)
    new_h = max(2, int(round(height * scale)) // 2 * 2)
    return cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _load_pose_model():
    global _POSE_MODEL
    if _POSE_MODEL is not None:
        return _POSE_MODEL
    import os
    from pathlib import Path
    from ultralytics import YOLO

    yolo_dir = (os.environ.get("YOLO_CONFIG_DIR") or "").strip()
    if yolo_dir:
        base = Path(yolo_dir)
        base.mkdir(parents=True, exist_ok=True)
        weights_ref = str(base / "yolo11n-pose.pt")
    else:
        weights_ref = "yolo11n-pose.pt"
    _POSE_MODEL = YOLO(weights_ref)
    return _POSE_MODEL


def _infer_frame(
    model,
    frame,
    width: int,
    height: int,
    *,
    exercise_mode: str = "squat",
    prev_box: list[float] | None = None,
) -> tuple[dict[str, Any], list[float] | None]:
    result = model.predict(frame, verbose=False, imgsz=640)[0]
    empty: dict[str, Any] = {
        "person_count": 0,
        "nearby_count": 0,
        "mean_conf": 0.0,
        "main_locked": False,
    }
    candidates = _collect_candidates(result, width, height)
    nearby = [c for c in candidates if not is_background_box(c["box"])]
    chosen = select_main_person(nearby, exercise_mode=exercise_mode, prev_box=prev_box)
    if chosen is None:
        empty["person_count"] = len(candidates)
        empty["nearby_count"] = len(nearby)
        return empty, prev_box
    pose = dict(chosen["pose"])
    pose["person_count"] = len(candidates)
    pose["nearby_count"] = len(nearby)
    pose["main_locked"] = True
    pose["box"] = list(chosen["box"])
    return pose, list(chosen["box"])


def is_background_box(box: list[float] | tuple[float, float, float, float]) -> bool:
    x1, y1, x2, y2 = [float(v) for v in box]
    bw = max(0.0, x2 - x1)
    bh = max(0.0, y2 - y1)
    area = bw * bh
    horizontal = bw > bh * 0.85
    if area < 0.03:
        return True
    if (not horizontal) and bh < 0.22:
        return True
    return False


def box_iou(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b:
        return 0.0
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def select_main_person(
    candidates: list[dict[str, Any]],
    *,
    exercise_mode: str,
    prev_box: list[float] | None = None,
) -> dict[str, Any] | None:
    scored: list[tuple[float, dict[str, Any]]] = []
    for cand in candidates:
        box = cand.get("box") or [0, 0, 0, 0]
        if is_background_box(box):
            continue
        scored.append((_score_candidate(cand, exercise_mode, prev_box), cand))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def _score_candidate(cand: dict[str, Any], exercise_mode: str, prev_box: list[float] | None) -> float:
    box = [float(v) for v in cand["box"]]
    x1, y1, x2, y2 = box
    bw, bh = max(1e-6, x2 - x1), max(1e-6, y2 - y1)
    area = bw * bh
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    pose = cand.get("pose") or {}
    score = min(1.0, area / 0.22) * 1.1
    center = 1.0 - min(1.0, ((cx - 0.50) ** 2 + (cy - 0.58) ** 2) ** 0.5 / 0.72)
    score += center * 0.9
    score += box_iou(box, prev_box) * 1.6
    horizontal_box = bw > bh * 0.85
    torso_horizontal = _torso_horizontal(pose)
    standing = (not horizontal_box) and (not torso_horizontal) and bh > bw * 1.05
    if exercise_mode == "bench":
        if horizontal_box or torso_horizontal:
            score += 2.4
        if cy >= 0.42:
            score += 0.7
        if standing:
            score -= 2.2
        if standing and (cx < 0.18 or cx > 0.82):
            score -= 1.1
    else:
        score += min(1.0, float(pose.get("mean_conf") or 0)) * 0.15
    return score


def _torso_horizontal(pose: dict[str, Any]) -> bool:
    ls, rs = pose.get("left_shoulder"), pose.get("right_shoulder")
    lh, rh = pose.get("left_hip"), pose.get("right_hip")
    shoulders = [p for p in (ls, rs) if p]
    hips = [p for p in (lh, rh) if p]
    if not shoulders or not hips:
        return False
    sx = sum(float(p["x"]) for p in shoulders) / len(shoulders)
    sy = sum(float(p["y"]) for p in shoulders) / len(shoulders)
    hx = sum(float(p["x"]) for p in hips) / len(hips)
    hy = sum(float(p["y"]) for p in hips) / len(hips)
    return abs(sx - hx) >= 0.75 * abs(sy - hy)


def _collect_candidates(result, width: int, height: int) -> list[dict[str, Any]]:
    kps = getattr(result, "keypoints", None)
    if kps is None or kps.xy is None or len(kps.xy) == 0:
        return []
    w = max(1, width)
    h = max(1, height)
    boxes = getattr(result, "boxes", None)
    xyxy = boxes.xyxy.cpu().numpy() if boxes is not None and boxes.xyxy is not None else None
    out: list[dict[str, Any]] = []
    for pi in range(len(kps.xy)):
        xy = kps.xy[pi].cpu().numpy()
        conf = kps.conf[pi].cpu().numpy() if kps.conf is not None else np.ones(len(xy))
        pose: dict[str, Any] = {}
        confs = []
        xs, ys = [], []
        for i, name in enumerate(KP_NAMES):
            if i >= len(xy):
                break
            c = float(conf[i]) if i < len(conf) else 0.0
            nx, ny = float(xy[i][0]) / w, float(xy[i][1]) / h
            pose[name] = {"x": nx, "y": ny, "c": c}
            confs.append(c)
            if c >= 0.15:
                xs.append(nx)
                ys.append(ny)
        pose["mean_conf"] = float(sum(confs) / len(confs)) if confs else 0.0
        if xyxy is not None and pi < len(xyxy):
            box = [
                float(xyxy[pi][0]) / w,
                float(xyxy[pi][1]) / h,
                float(xyxy[pi][2]) / w,
                float(xyxy[pi][3]) / h,
            ]
        elif xs and ys:
            box = [min(xs), min(ys), max(xs), max(ys)]
        else:
            continue
        out.append({"box": box, "pose": pose})
    return out


def _interp_pose(
    idx: int, sampled_idx: list[int], sampled_pose: list[dict[str, Any]]
) -> dict[str, Any]:
    if not sampled_idx:
        return {"person_count": 0, "mean_conf": 0.0}
    if idx <= sampled_idx[0]:
        return dict(sampled_pose[0])
    if idx >= sampled_idx[-1]:
        return dict(sampled_pose[-1])
    right = 1
    while right < len(sampled_idx) and sampled_idx[right] < idx:
        right += 1
    left = right - 1
    span = max(1, sampled_idx[right] - sampled_idx[left])
    t = (idx - sampled_idx[left]) / span
    a, b = sampled_pose[left], sampled_pose[right]
    out: dict[str, Any] = {
        "person_count": a.get("person_count") or b.get("person_count") or 0,
        "nearby_count": a.get("nearby_count") or b.get("nearby_count") or 0,
        "main_locked": bool(a.get("main_locked") or b.get("main_locked")),
        "mean_conf": (float(a.get("mean_conf") or 0) + float(b.get("mean_conf") or 0)) / 2,
        "box": a.get("box") or b.get("box"),
    }
    for name in KP_NAMES:
        pa, pb = a.get(name), b.get(name)
        if pa and pb:
            out[name] = {
                "x": float(pa["x"]) + (float(pb["x"]) - float(pa["x"])) * t,
                "y": float(pa["y"]) + (float(pb["y"]) - float(pa["y"])) * t,
                "c": min(float(pa.get("c") or 0), float(pb.get("c") or 0)),
            }
        elif pa:
            out[name] = dict(pa)
        elif pb:
            out[name] = dict(pb)
    return out


def _working_window(xs: list[float], ys: list[float], fps: float) -> tuple[int, int]:
    """Drop horizontal unrack / rerack tails; keep the vertical working region."""
    n = len(ys)
    if n < 12:
        return 0, n - 1
    dx = np.abs(np.diff(np.asarray(xs, dtype=float)))
    dy = np.abs(np.diff(np.asarray(ys, dtype=float)))
    win = max(3, int(fps * 0.4))
    start = 0
    for i in range(0, max(1, n - win - 1)):
        if float(dy[i : i + win].sum()) > float(dx[i : i + win].sum()) * 1.15 and float(
            dy[i : i + win].sum()
        ) > 0.015:
            start = i
            break
    end = n - 1
    for i in range(n - 2, win, -1):
        if float(dy[i - win : i].sum()) > float(dx[i - win : i].sum()) * 1.15 and float(
            dy[i - win : i].sum()
        ) > 0.015:
            end = i
            break
    if end <= start + max(8, int(fps)):
        return 0, n - 1
    return int(start), int(end)


def _refine_local_extremum(
    signal: np.ndarray,
    idx: int,
    fps: float,
    *,
    kind: str = "max",
    window_sec: float = 0.35,
) -> int:
    """Snap a peak index to the true local max/min within ±window_sec."""
    if signal.size == 0:
        return int(idx)
    rad = max(2, int(round(fps * window_sec)))
    lo = max(0, int(idx) - rad)
    hi = min(len(signal) - 1, int(idx) + rad)
    sl = signal[lo : hi + 1]
    if sl.size == 0:
        return int(idx)
    off = int(np.argmax(sl) if kind == "max" else np.argmin(sl))
    return lo + off


def _refine_squat_bottom_by_knee(
    signal: np.ndarray,
    frames: list[dict[str, Any]],
    idx: int,
    fps: float,
    *,
    window_sec: float = 0.40,
) -> int:
    """Among near-bottom frames (high hip Y), pick the deepest valid knee angle."""
    from app.form_check import joint_angles as ja

    if not frames or signal.size == 0:
        return int(idx)
    rad = max(2, int(round(fps * window_sec)))
    lo = max(0, int(idx) - rad)
    hi = min(len(signal) - 1, min(len(frames) - 1, int(idx) + rad))
    local = signal[lo : hi + 1]
    if local.size == 0:
        return int(idx)
    hip_floor = float(local.max()) - 0.035
    best_i = int(idx)
    best_kn = 999.0
    for j in range(lo, hi + 1):
        if float(signal[j]) < hip_floor:
            continue
        fr = frames[j]
        # Near-side only — far-knee occlusion on side shots can invent sub-70° flexion.
        kn = ja.knee_angle_deg(fr, ja.near_side(fr))
        if kn is not None and kn < best_kn:
            best_kn = float(kn)
            best_i = j
    return best_i if best_kn < 900.0 else int(idx)


def _find_peaks(
    signal: np.ndarray,
    fps: float,
    *,
    lo: int = 0,
    hi: int | None = None,
) -> list[int]:
    if signal.size < 5:
        return []
    hi = len(signal) - 1 if hi is None else int(hi)
    lo = max(0, int(lo))
    hi = min(len(signal) - 1, hi)
    if hi <= lo + 2:
        return []
    distance = max(3, int(fps * 0.45))
    region = signal[lo : hi + 1]
    prominence = max(0.015, float(np.std(region) * 0.35))
    try:
        from scipy.signal import find_peaks

        peaks, _ = find_peaks(region, distance=distance, prominence=prominence)
        return [int(p + lo) for p in peaks]
    except Exception:  # noqa: BLE001
        peaks = []
        for i in range(lo + 1, hi):
            if signal[i] >= signal[i - 1] and signal[i] > signal[i + 1]:
                if not peaks or i - peaks[-1] >= distance:
                    peaks.append(i)
        return peaks


def _bound_before(signal: np.ndarray, peak: int, prev: int, kind: str) -> int:
    sl = signal[prev : peak + 1]
    if sl.size == 0:
        return prev
    if kind == "min_y":
        return prev + int(np.argmax(sl))
    return prev + int(np.argmin(sl))


def _bound_after(signal: np.ndarray, peak: int, nxt: int, kind: str) -> int:
    sl = signal[peak : nxt + 1]
    if sl.size == 0:
        return nxt
    if kind == "min_y":
        return peak + int(np.argmax(sl))
    return peak + int(np.argmin(sl))


def _pause_sec(signal: np.ndarray, bottom: int, fps: float) -> float:
    """Bottom pause using local amplitude — global amp made pauses eat the ascent."""
    if signal.size == 0:
        return 0.0
    w = max(5, int(round(fps * 1.5)))
    a = max(0, int(bottom) - w)
    b = min(len(signal), int(bottom) + w + 1)
    local = signal[a:b]
    amp = float(np.max(local) - np.min(local)) if local.size else 0.0
    amp = amp if amp > 1e-6 else float(np.max(signal) - np.min(signal)) or 1.0
    thresh = max(0.006, amp * 0.05)
    lo = int(bottom)
    hi = int(bottom)
    while lo > 0 and abs(float(signal[lo - 1] - signal[bottom])) <= thresh:
        lo -= 1
    while hi < len(signal) - 1 and abs(float(signal[hi + 1] - signal[bottom])) <= thresh:
        hi += 1
    return max(0.0, (hi - lo) / fps)


def _rom_arrival_idx(signal: np.ndarray, lo: int, hi: int, *, direction: str) -> int:
    """First index that reaches ~92% of travel toward the concentric top/end."""
    lo = max(0, int(lo))
    hi = min(len(signal) - 1, int(hi))
    if hi <= lo:
        return hi
    sl = signal[lo : hi + 1]
    y0 = float(sl[0])
    if direction == "up":
        y_end = float(np.min(sl))
        rom = y0 - y_end
        if rom < 1e-6:
            return hi
        target = y0 - 0.92 * rom
        hits = np.where(sl <= target)[0]
    else:
        y_end = float(np.max(sl))
        rom = y_end - y0
        if rom < 1e-6:
            return hi
        target = y0 + 0.92 * rom
        hits = np.where(sl >= target)[0]
    if hits.size == 0:
        return hi
    return lo + int(hits[0])


def _mean_speed(slice_: np.ndarray, fps: float) -> float:
    if slice_.size < 2:
        return 0.0
    dist = float(np.abs(np.diff(slice_)).sum())
    dur = (slice_.size - 1) / fps
    return dist / dur if dur > 0 else 0.0


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 3)

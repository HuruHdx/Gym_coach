"""Bench-family plugin: J-path stability, pause vs bounce, sticking point."""

from __future__ import annotations

from typing import Any

import numpy as np

from app.form_check import joint_angles as ja

SPEC = {
    "mode": "bench",
    "label": "卧推类",
    "track": "wrist",
    "concentric": "up",
    "rep_signal": "max_y",
}


def extra_metrics(
    frames: list[dict[str, Any]],
    reps: list[dict[str, Any]],
    *,
    camera_view: str | None = None,
) -> dict[str, Any]:
    skipped: list[str] = []
    out: dict[str, Any] = {}
    if not reps:
        return {"metrics": out, "skipped": ["path_stability", "pause_sec", "sticking", "forearm_vref"]}

    drifts = []
    pauses = []
    sticks = 0
    forearm_ok = 0
    forearm_tried = 0
    for rep in reps:
        xs = [
            p["x"]
            for p in frames[int(rep["start_idx"]) : int(rep["end_idx"]) + 1]
            if p.get("x") is not None
        ]
        if xs:
            drifts.append(max(xs) - min(xs))
        pauses.append(float(rep.get("pause_sec") or 0))
        if _mid_concentric_has_valley(frames, rep):
            sticks += 1
        # Forearm vertical ref only when near-side elbow/wrist stay visible (plate often occludes).
        if (camera_view or "side") in {"side", "oblique"}:
            bottom = ja.sample_rep_frames(frames, rep, at="bottom")
            if bottom is not None:
                forearm_tried += 1
                side = ja.near_side(bottom, joints=("elbow", "wrist", "shoulder"))
                if ja.point(bottom, f"{side}_elbow") and ja.point(bottom, f"{side}_wrist"):
                    forearm_ok += 1

    if drifts:
        out["path_stability"] = round(sum(drifts) / len(drifts), 4)
    else:
        skipped.append("path_stability")
    if pauses:
        out["mean_pause_sec"] = round(sum(pauses) / len(pauses), 3)
        out["bounced"] = out["mean_pause_sec"] < 0.12
    else:
        skipped.append("pause_sec")
    out["sticking_reps"] = sticks
    if forearm_tried == 0 or forearm_ok < max(1, forearm_tried // 2):
        skipped.append("forearm_vref")
    else:
        out["forearm_vref"] = True
    return {"metrics": out, "skipped": skipped}


def _mid_concentric_has_valley(frames: list[dict[str, Any]], rep: dict[str, Any]) -> bool:
    """True only when mid-concentric (exclude first/last 15%) shows a real speed valley then re-accel.

    Gradual fatigue slowdown without a secondary dip→rise is not counted as sticking.
    """
    con_lo = int(rep.get("con_start_idx") or rep["bottom_idx"])
    con_hi = int(rep["end_idx"])
    n = con_hi - con_lo + 1
    if n < 8 or not frames:
        return False
    mid_lo = con_lo + max(1, int(n * 0.15))
    mid_hi = con_hi - max(1, int(n * 0.15))
    if mid_hi <= mid_lo + 3:
        return False
    mid_hi = min(mid_hi, len(frames) - 1)
    mid_lo = max(0, mid_lo)
    if mid_hi <= mid_lo + 3:
        return False
    ys = [float(frames[i].get("y") or 0.0) for i in range(mid_lo, mid_hi + 1)]
    if len(ys) < 5:
        return False
    speeds = np.abs(np.diff(np.asarray(ys, dtype=float)))
    if speeds.size < 5:
        return False
    kernel = np.ones(3) / 3.0
    sm = np.convolve(speeds, kernel, mode="same")
    imin = int(np.argmin(sm))
    if imin <= 1 or imin >= len(sm) - 2:
        return False
    left_peak = float(np.max(sm[:imin]))
    right_peak = float(np.max(sm[imin + 1 :]))
    valley = float(sm[imin])
    if left_peak <= 1e-9 or right_peak <= 1e-9:
        return False
    ref = min(left_peak, right_peak)
    # Clear local collapse then re-acceleration — not a monotone fade.
    if valley > ref * 0.55:
        return False
    if left_peak < valley * 1.35 or right_peak < valley * 1.35:
        return False
    return True

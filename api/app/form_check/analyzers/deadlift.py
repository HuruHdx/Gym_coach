"""Deadlift-family plugin: bar-to-shin distance, hip-shoulder sync, drop control."""

from __future__ import annotations

from typing import Any

SPEC = {
    "mode": "deadlift",
    "label": "硬拉类",
    "track": "wrist",
    "concentric": "up",
    "rep_signal": "min_y",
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
        return {"metrics": out, "skipped": ["bar_shin_gap", "hip_shoulder_sync", "drop_control"]}

    skip_side = camera_view in {"front", "back"}
    gaps = []
    syncs = []
    drops = []
    for rep in reps:
        start = frames[int(rep["start_idx"])]
        wrist = _mid_xy(start, "left_wrist", "right_wrist")
        ankle = _mid_xy(start, "left_ankle", "right_ankle")
        if not skip_side and wrist and ankle:
            gaps.append(round(abs(wrist[0] - ankle[0]), 4))
        hip = start.get("left_hip") or start.get("right_hip")
        sh = start.get("left_shoulder") or start.get("right_shoulder")
        if not skip_side and hip and sh and hip.get("c", 0) >= 0.3 and sh.get("c", 0) >= 0.3:
            syncs.append(round(float(hip["y"]) - float(sh["y"]), 4))
        end = frames[int(rep["end_idx"])]
        if wrist and _mid_xy(end, "left_wrist", "right_wrist"):
            drops.append(abs(float(rep.get("eccentric_sec") or 0)))

    if skip_side:
        skipped.extend(["bar_shin_gap", "hip_shoulder_sync"])
    else:
        if gaps:
            out["bar_shin_gap"] = round(sum(gaps) / len(gaps), 4)
        else:
            skipped.append("bar_shin_gap")
        if syncs:
            out["hip_shoulder_sync"] = round(sum(syncs) / len(syncs), 4)
        else:
            skipped.append("hip_shoulder_sync")
    if drops:
        out["mean_eccentric_sec"] = round(sum(drops) / len(drops), 3)
        out["drop_controlled"] = out["mean_eccentric_sec"] >= 0.8
    else:
        skipped.append("drop_control")
    return {"metrics": out, "skipped": skipped}


def _mid_xy(frame: dict[str, Any], a: str, b: str) -> tuple[float, float] | None:
    pa, pb = frame.get(a), frame.get(b)
    if not pa or not pb:
        return None
    if pa.get("c", 0) < 0.3 or pb.get("c", 0) < 0.3:
        return None
    return ((float(pa["x"]) + float(pb["x"])) / 2, (float(pa["y"]) + float(pb["y"])) / 2)

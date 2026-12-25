"""Deadlift-family plugin: bar-to-shin, hip-shoulder sync, drop control, hip angles."""

from __future__ import annotations

from typing import Any

from app.form_check import joint_angles as ja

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
        return {"metrics": out, "skipped": ["bar_shin_gap", "hip_shoulder_sync", "drop_control", "hip_angles"]}

    skip_side = (camera_view or "") in {"front", "back"}
    gaps: list[float] = []
    syncs: list[float] = []
    drops: list[float] = []
    hip_near: list[float] = []
    torso_leans: list[float] = []

    for rep in reps:
        start = frames[int(rep["start_idx"])]
        wrist = ja.mid_point(start, "left_wrist", "right_wrist")
        ankle = ja.mid_point(start, "left_ankle", "right_ankle")
        if not skip_side and wrist and ankle:
            gaps.append(round(abs(wrist[0] - ankle[0]), 4))
        hip = start.get("left_hip") or start.get("right_hip")
        sh = start.get("left_shoulder") or start.get("right_shoulder")
        if not skip_side and hip and sh and hip.get("c", 0) >= 0.3 and sh.get("c", 0) >= 0.3:
            syncs.append(round(float(hip["y"]) - float(sh["y"]), 4))
        end = frames[int(rep["end_idx"])]
        if wrist and ja.mid_point(end, "left_wrist", "right_wrist"):
            drops.append(abs(float(rep.get("eccentric_sec") or 0)))

        if not skip_side:
            # Mid-pull sample for torso / hip opening.
            mid_idx = (int(rep["start_idx"]) + int(rep.get("bottom_idx") or rep["end_idx"])) // 2
            mid_idx = max(0, min(len(frames) - 1, mid_idx))
            mid = frames[mid_idx]
            side = ja.near_side(mid)
            ha = ja.hip_angle_deg(mid, side)
            if ha is not None:
                hip_near.append(ha)
            lean = ja.torso_lean_deg(mid)
            if lean is not None:
                torso_leans.append(lean)

    if skip_side:
        skipped.extend(["bar_shin_gap", "hip_shoulder_sync", "hip_angles", "torso_lean_delta"])
    else:
        if gaps:
            out["bar_shin_gap"] = round(sum(gaps) / len(gaps), 4)
        else:
            skipped.append("bar_shin_gap")
        if syncs:
            out["hip_shoulder_sync"] = round(sum(syncs) / len(syncs), 4)
        else:
            skipped.append("hip_shoulder_sync")
        if hip_near:
            out["hip_angle_near"] = round(sum(hip_near) / len(hip_near), 1)
        else:
            skipped.append("hip_angles")
        if len(torso_leans) >= 2:
            out["torso_lean_first"] = round(torso_leans[0], 1)
            out["torso_lean_last"] = round(torso_leans[-1], 1)
            out["torso_lean_delta"] = round(torso_leans[-1] - torso_leans[0], 1)
        elif torso_leans:
            out["torso_lean_first"] = round(torso_leans[0], 1)
            skipped.append("torso_lean_delta")
        else:
            skipped.append("torso_lean_delta")

    if drops:
        out["mean_eccentric_sec"] = round(sum(drops) / len(drops), 3)
        out["drop_controlled"] = out["mean_eccentric_sec"] >= 0.8
    else:
        skipped.append("drop_control")
    return {"metrics": out, "skipped": sorted(set(skipped))}

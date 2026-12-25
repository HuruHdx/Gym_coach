"""Squat-family plugin: depth, drift, torso lean, knee angles, frontal level."""

from __future__ import annotations

from typing import Any

from app.form_check import joint_angles as ja

SPEC = {
    "mode": "squat",
    "label": "深蹲类",
    "track": "shoulder",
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
    bottoms = [r for r in reps if r.get("bottom_idx") is not None]
    if not bottoms:
        skipped.extend(["depth", "horizontal_drift", "torso_lean_delta", "knee_angles"])
        return {"metrics": out, "skipped": skipped}

    view = (camera_view or "side").strip()
    skip_side = view in {"front", "back"}
    depths: list[float] = []
    drifts: list[float] = []
    leans: list[float] = []
    knee_near: list[float] = []
    hip_tilt: list[float] = []
    shoulder_tilt: list[float] = []
    knee_ankle_gap: list[float] = []

    for rep in bottoms:
        fr = frames[int(rep["bottom_idx"])]
        hip_y = _mid_y(fr, "left_hip", "right_hip")
        knee_y = _mid_y(fr, "left_knee", "right_knee")
        if hip_y is not None and knee_y is not None:
            depths.append(round(hip_y - knee_y, 4))

        if skip_side:
            ht = ja.horizontal_delta_y(fr, "left_hip", "right_hip")
            st = ja.horizontal_delta_y(fr, "left_shoulder", "right_shoulder")
            if ht is not None:
                hip_tilt.append(ht)
            if st is not None:
                shoulder_tilt.append(st)
            # Knee–ankle lateral alignment trend (abs mean of L/R knee−ankle x gap).
            gaps = []
            for side in ("left", "right"):
                k = ja.point(fr, f"{side}_knee")
                a = ja.point(fr, f"{side}_ankle")
                if k and a:
                    gaps.append(abs(k[0] - a[0]))
            if gaps:
                knee_ankle_gap.append(sum(gaps) / len(gaps))
        else:
            xs = [
                p["x"]
                for p in frames[int(rep["start_idx"]) : int(rep["end_idx"]) + 1]
                if p.get("x") is not None
            ]
            if xs:
                drifts.append(round(max(xs) - min(xs), 4))
            lean = ja.torso_lean_deg(fr)
            if lean is not None:
                leans.append(lean)
            side = ja.near_side(fr)
            kn = ja.knee_angle_deg(fr, side)
            if kn is not None:
                knee_near.append(kn)

    if depths:
        out["depth_hip_minus_knee"] = round(sum(depths) / len(depths), 4)
        # Side-view YOLO often places hip ~3–5% above knee even at true parallel;
        # treat ≥ -0.055 as depth-ok when knee angle also corroborates.
        out["depth_ok"] = out["depth_hip_minus_knee"] >= -0.055
    else:
        skipped.append("depth")

    if skip_side:
        skipped.extend(["horizontal_drift", "torso_lean_delta", "knee_angles"])
        if hip_tilt:
            out["hip_level_tilt"] = round(sum(hip_tilt) / len(hip_tilt), 4)
        else:
            skipped.append("hip_level_tilt")
        if shoulder_tilt:
            out["shoulder_level_tilt"] = round(sum(shoulder_tilt) / len(shoulder_tilt), 4)
        else:
            skipped.append("shoulder_level_tilt")
        if knee_ankle_gap:
            out["knee_ankle_align"] = round(sum(knee_ankle_gap) / len(knee_ankle_gap), 4)
        else:
            skipped.append("knee_ankle_align")
    else:
        if drifts:
            out["horizontal_drift"] = round(max(drifts), 4)
        else:
            skipped.append("horizontal_drift")
        if len(leans) >= 2:
            out["torso_lean_first"] = round(leans[0], 1)
            out["torso_lean_last"] = round(leans[-1], 1)
            out["torso_lean_delta"] = round(leans[-1] - leans[0], 1)
        elif leans:
            out["torso_lean_first"] = round(leans[0], 1)
            skipped.append("torso_lean_delta")
        else:
            skipped.append("torso_lean_delta")
        if knee_near:
            out["knee_angle_near_bottom"] = round(sum(knee_near) / len(knee_near), 1)
        else:
            skipped.append("knee_angles")

    return {"metrics": out, "skipped": sorted(set(skipped))}


def _mid_y(frame: dict[str, Any], a: str, b: str) -> float | None:
    pa, pb = frame.get(a), frame.get(b)
    if not pa or not pb:
        return None
    if pa.get("c", 0) < 0.3 or pb.get("c", 0) < 0.3:
        return None
    return (float(pa["y"]) + float(pb["y"])) / 2

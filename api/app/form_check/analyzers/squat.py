"""Squat-family plugin: depth, horizontal drift, torso lean change."""

from __future__ import annotations

from typing import Any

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
        skipped.extend(["depth", "horizontal_drift", "torso_lean_delta"])
        return {"metrics": out, "skipped": skipped}

    skip_side = camera_view in {"front", "back"}
    depths = []
    drifts = []
    leans = []
    for rep in bottoms:
        fr = frames[int(rep["bottom_idx"])]
        hip_y = _mid_y(fr, "left_hip", "right_hip")
        knee_y = _mid_y(fr, "left_knee", "right_knee")
        if hip_y is None or knee_y is None:
            skipped.append("depth")
        else:
            depths.append(round(hip_y - knee_y, 4))
        if not skip_side:
            xs = [
                p["x"]
                for p in frames[int(rep["start_idx"]) : int(rep["end_idx"]) + 1]
                if p.get("x") is not None
            ]
            if xs:
                drifts.append(round(max(xs) - min(xs), 4))
            lean = _torso_lean(fr)
            if lean is not None:
                leans.append(lean)

    if depths:
        out["depth_hip_minus_knee"] = round(sum(depths) / len(depths), 4)
        out["depth_ok"] = out["depth_hip_minus_knee"] >= -0.02
    if skip_side:
        skipped.extend(["horizontal_drift", "torso_lean_delta"])
    else:
        if drifts:
            out["horizontal_drift"] = round(max(drifts), 4)
        else:
            skipped.append("horizontal_drift")
        if len(leans) >= 2:
            out["torso_lean_first"] = round(leans[0], 2)
            out["torso_lean_last"] = round(leans[-1], 2)
            out["torso_lean_delta"] = round(leans[-1] - leans[0], 2)
        else:
            skipped.append("torso_lean_delta")
    return {"metrics": out, "skipped": sorted(set(skipped))}


def _mid_y(frame: dict[str, Any], a: str, b: str) -> float | None:
    pa, pb = frame.get(a), frame.get(b)
    if not pa or not pb:
        return None
    if pa.get("c", 0) < 0.3 or pb.get("c", 0) < 0.3:
        return None
    return (float(pa["y"]) + float(pb["y"])) / 2


def _torso_lean(frame: dict[str, Any]) -> float | None:
    sh = _mid_xy(frame, "left_shoulder", "right_shoulder")
    hip = _mid_xy(frame, "left_hip", "right_hip")
    if not sh or not hip:
        return None
    dx = sh[0] - hip[0]
    dy = hip[1] - sh[1]
    if abs(dy) < 1e-6:
        return 90.0
    import math

    return abs(math.degrees(math.atan2(dx, dy)))


def _mid_xy(frame: dict[str, Any], a: str, b: str) -> tuple[float, float] | None:
    pa, pb = frame.get(a), frame.get(b)
    if not pa or not pb:
        return None
    return ((float(pa["x"]) + float(pb["x"])) / 2, (float(pa["y"]) + float(pb["y"])) / 2)

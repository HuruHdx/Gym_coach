"""Shared 2D joint-angle helpers with confidence gating.

Absolute degrees on oblique shots have perspective error; callers should prefer
extremes, L/R deltas, and first-vs-last drift over single-frame absolute claims.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

MIN_CONF = 0.30


def point(frame: dict[str, Any], name: str, *, min_conf: float = MIN_CONF) -> tuple[float, float] | None:
    p = frame.get(name)
    if not p:
        return None
    if float(p.get("c") or 0) < min_conf:
        return None
    return float(p["x"]), float(p["y"])


def mid_point(
    frame: dict[str, Any],
    a: str,
    b: str,
    *,
    min_conf: float = MIN_CONF,
) -> tuple[float, float] | None:
    pa, pb = point(frame, a, min_conf=min_conf), point(frame, b, min_conf=min_conf)
    if not pa or not pb:
        return None
    return ((pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0)


def angle_abc(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
) -> float:
    """Interior angle at vertex b formed by points a-b-c, in degrees [0, 180]."""
    bax, bay = a[0] - b[0], a[1] - b[1]
    bcx, bcy = c[0] - b[0], c[1] - b[1]
    na = math.hypot(bax, bay)
    nc = math.hypot(bcx, bcy)
    if na < 1e-9 or nc < 1e-9:
        return 0.0
    cos_v = max(-1.0, min(1.0, (bax * bcx + bay * bcy) / (na * nc)))
    return math.degrees(math.acos(cos_v))


def joint_angle(
    frame: dict[str, Any],
    proximal: str,
    joint: str,
    distal: str,
    *,
    min_conf: float = MIN_CONF,
) -> float | None:
    a = point(frame, proximal, min_conf=min_conf)
    b = point(frame, joint, min_conf=min_conf)
    c = point(frame, distal, min_conf=min_conf)
    if not a or not b or not c:
        return None
    return angle_abc(a, b, c)


def line_vs_vertical_deg(
    top: tuple[float, float],
    bottom: tuple[float, float],
) -> float:
    """Absolute lean of top→bottom segment vs image vertical, degrees [0, 90]."""
    dx = top[0] - bottom[0]
    dy = bottom[1] - top[1]
    if abs(dy) < 1e-9 and abs(dx) < 1e-9:
        return 0.0
    return abs(math.degrees(math.atan2(dx, dy if abs(dy) > 1e-9 else 1e-9)))


def torso_lean_deg(frame: dict[str, Any], *, min_conf: float = MIN_CONF) -> float | None:
    sh = mid_point(frame, "left_shoulder", "right_shoulder", min_conf=min_conf)
    hip = mid_point(frame, "left_hip", "right_hip", min_conf=min_conf)
    if not sh or not hip:
        return None
    return line_vs_vertical_deg(sh, hip)


def hip_angle_deg(frame: dict[str, Any], side: str, *, min_conf: float = MIN_CONF) -> float | None:
    """Shoulder-hip-knee angle on one side (image-plane hip opening)."""
    return joint_angle(
        frame,
        f"{side}_shoulder",
        f"{side}_hip",
        f"{side}_knee",
        min_conf=min_conf,
    )


def knee_angle_deg(frame: dict[str, Any], side: str, *, min_conf: float = MIN_CONF) -> float | None:
    return joint_angle(
        frame,
        f"{side}_hip",
        f"{side}_knee",
        f"{side}_ankle",
        min_conf=min_conf,
    )


def elbow_angle_deg(frame: dict[str, Any], side: str, *, min_conf: float = MIN_CONF) -> float | None:
    return joint_angle(
        frame,
        f"{side}_shoulder",
        f"{side}_elbow",
        f"{side}_wrist",
        min_conf=min_conf,
    )


def horizontal_delta_y(
    frame: dict[str, Any],
    left_name: str,
    right_name: str,
    *,
    min_conf: float = MIN_CONF,
) -> float | None:
    """Signed left−right Y gap (positive → left lower in image)."""
    lp = point(frame, left_name, min_conf=min_conf)
    rp = point(frame, right_name, min_conf=min_conf)
    if not lp or not rp:
        return None
    return lp[1] - rp[1]


def ema_smooth(values: list[float | None], *, alpha: float = 0.35) -> list[float | None]:
    """Light EMA; None gaps do not advance the filter state."""
    out: list[float | None] = []
    prev: float | None = None
    for v in values:
        if v is None:
            out.append(None)
            continue
        if prev is None:
            prev = float(v)
        else:
            prev = alpha * float(v) + (1.0 - alpha) * prev
        out.append(prev)
    return out


def mean_finite(values: Iterable[float | None]) -> float | None:
    nums = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not nums:
        return None
    return sum(nums) / len(nums)


def near_side(frame: dict[str, Any], joints: tuple[str, ...] = ("shoulder", "elbow", "wrist", "hip", "knee", "ankle")) -> str:
    """Pick the side with higher mean keypoint confidence (nearer / less occluded)."""
    scores = {"left": 0.0, "right": 0.0}
    counts = {"left": 0, "right": 0}
    for side in ("left", "right"):
        for j in joints:
            p = frame.get(f"{side}_{j}")
            if not p:
                continue
            scores[side] += float(p.get("c") or 0)
            counts[side] += 1
    left = scores["left"] / max(1, counts["left"])
    right = scores["right"] / max(1, counts["right"])
    return "left" if left >= right else "right"


def sample_rep_frames(
    frames: list[dict[str, Any]],
    rep: dict[str, Any],
    *,
    at: str = "bottom",
) -> dict[str, Any] | None:
    if at == "bottom" and rep.get("bottom_idx") is not None:
        idx = int(rep["bottom_idx"])
    elif at == "start":
        idx = int(rep.get("start_idx") or 0)
    else:
        idx = int(rep.get("end_idx") or 0)
    if idx < 0 or idx >= len(frames):
        return None
    return frames[idx]


def symmetry_grade(delta_deg: float | None, *, soft: float = 8.0, hard: float = 12.0) -> str | None:
    """≤soft° balanced; soft～hard mild; >hard clear asymmetry (pulldown L/R elbow)."""
    if delta_deg is None:
        return None
    d = abs(float(delta_deg))
    if d <= soft:
        return "balanced"
    if d <= hard:
        return "mild_asym"
    return "clear_asym"

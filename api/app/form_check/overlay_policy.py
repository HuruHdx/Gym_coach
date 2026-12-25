"""Declarative visual overlay policy: (exercise_mode, camera_view) → sparse neon layers.

Principle: only draw the 1–2 local chains / refs that surface real issues at this
camera; never full-body stick figures.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

PathStyle = Literal["primary", "subtle", "none"]
OverlayKind = Literal["chain", "angle", "hline_pair", "vref"]


@dataclass(frozen=True)
class JointOverlay:
    kind: OverlayKind
    joints: tuple[str, ...]
    """Keypoint names (COCO). For hline_pair: two points; for vref: proximal, distal."""
    label: str | None = None
    """Stable metric / live-angle key for text (ASCII only when drawn)."""
    warn_metric: str | None = None
    """mode_metrics key; warn color when abs(value) exceeds warn_threshold."""
    warn_threshold: float | None = None
    near_side: bool = False
    """If True, resolve left_/right_ prefix from the nearer limb."""


@dataclass(frozen=True)
class OverlayPolicy:
    show_path: bool
    path_style: PathStyle
    joint_overlays: tuple[JointOverlay, ...]


_DEFAULT = OverlayPolicy(show_path=True, path_style="primary", joint_overlays=())

# 4 modes × camera views — sparse by design.
_POLICY: dict[tuple[str, str], OverlayPolicy] = {
    # —— 高位下拉 ——
    ("lat_pulldown", "back"): OverlayPolicy(
        # No bar midline trail, no shoulder–hip torso line — only arm bones + elbow level.
        show_path=False,
        path_style="none",
        joint_overlays=(
            JointOverlay("chain", ("left_shoulder", "left_elbow", "left_wrist")),
            JointOverlay("chain", ("right_shoulder", "right_elbow", "right_wrist")),
            JointOverlay("angle", ("left_shoulder", "left_elbow", "left_wrist"), label="elbow_l"),
            JointOverlay("angle", ("right_shoulder", "right_elbow", "right_wrist"), label="elbow_r"),
            JointOverlay(
                "hline_pair",
                ("left_elbow", "right_elbow"),
                label="elbow_level",
                warn_metric="elbow_height_delta",
                warn_threshold=0.04,
            ),
        ),
    ),
    ("lat_pulldown", "front"): OverlayPolicy(
        show_path=False,
        path_style="none",
        joint_overlays=(
            JointOverlay("chain", ("left_shoulder", "left_elbow", "left_wrist")),
            JointOverlay("chain", ("right_shoulder", "right_elbow", "right_wrist")),
            JointOverlay(
                "hline_pair",
                ("left_elbow", "right_elbow"),
                warn_metric="elbow_height_delta",
                warn_threshold=0.04,
            ),
        ),
    ),
    ("lat_pulldown", "side"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "elbow", "wrist"), near_side=True),
            JointOverlay("angle", ("shoulder", "elbow", "wrist"), label="elbow_near", near_side=True),
            JointOverlay("chain", ("left_shoulder", "left_hip"), label="torso"),
        ),
    ),
    ("lat_pulldown", "oblique"): OverlayPolicy(
        # Light wrist trail + near elbow angle + torso lean segment.
        show_path=True,
        path_style="subtle",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "elbow", "wrist"), near_side=True),
            JointOverlay("angle", ("shoulder", "elbow", "wrist"), label="elbow_near", near_side=True),
            JointOverlay("chain", ("left_shoulder", "left_hip"), label="torso"),
        ),
    ),
    # —— 深蹲 ——
    ("squat", "side"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "hip", "knee", "ankle"), near_side=True),
            JointOverlay("angle", ("hip", "knee", "ankle"), label="knee_near", near_side=True),
            JointOverlay("hline_pair", ("left_hip", "right_hip"), label="hip_depth"),
            JointOverlay("hline_pair", ("left_knee", "right_knee"), label="knee_depth"),
        ),
    ),
    ("squat", "oblique"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "hip", "knee", "ankle"), near_side=True),
            JointOverlay("angle", ("hip", "knee", "ankle"), label="knee_near", near_side=True),
            JointOverlay("hline_pair", ("left_hip", "right_hip"), label="hip_depth"),
            JointOverlay("hline_pair", ("left_knee", "right_knee"), label="knee_depth"),
        ),
    ),
    ("squat", "front"): OverlayPolicy(
        show_path=False,
        path_style="none",
        joint_overlays=(
            JointOverlay("hline_pair", ("left_shoulder", "right_shoulder"), warn_metric="shoulder_level_tilt", warn_threshold=0.03),
            JointOverlay("hline_pair", ("left_hip", "right_hip"), warn_metric="hip_level_tilt", warn_threshold=0.03),
            JointOverlay("chain", ("left_knee", "left_ankle")),
            JointOverlay("chain", ("right_knee", "right_ankle")),
        ),
    ),
    ("squat", "back"): OverlayPolicy(
        show_path=False,
        path_style="none",
        joint_overlays=(
            JointOverlay("hline_pair", ("left_shoulder", "right_shoulder"), warn_metric="shoulder_level_tilt", warn_threshold=0.03),
            JointOverlay("hline_pair", ("left_hip", "right_hip"), warn_metric="hip_level_tilt", warn_threshold=0.03),
            JointOverlay("chain", ("left_knee", "left_ankle")),
            JointOverlay("chain", ("right_knee", "right_ankle")),
        ),
    ),
    # —— 硬拉 ——
    ("deadlift", "side"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "hip", "knee"), near_side=True),
            JointOverlay("angle", ("shoulder", "hip", "knee"), label="hip_near", near_side=True),
        ),
    ),
    ("deadlift", "oblique"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("chain", ("shoulder", "hip", "knee"), near_side=True),
            JointOverlay("angle", ("shoulder", "hip", "knee"), label="hip_near", near_side=True),
        ),
    ),
    ("deadlift", "front"): OverlayPolicy(show_path=False, path_style="none", joint_overlays=()),
    ("deadlift", "back"): OverlayPolicy(show_path=False, path_style="none", joint_overlays=()),
    # —— 卧推 ——
    ("bench", "side"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("vref", ("elbow", "wrist"), label="forearm", near_side=True),
        ),
    ),
    ("bench", "oblique"): OverlayPolicy(
        show_path=True,
        path_style="primary",
        joint_overlays=(
            JointOverlay("vref", ("elbow", "wrist"), label="forearm", near_side=True),
        ),
    ),
    ("bench", "front"): OverlayPolicy(show_path=True, path_style="subtle", joint_overlays=()),
    ("bench", "back"): OverlayPolicy(show_path=True, path_style="subtle", joint_overlays=()),
}


def resolve_overlay_policy(
    exercise_mode: str | None,
    camera_view: str | None,
    *,
    skipped_metrics: list[str] | None = None,
    track: str | None = None,
) -> OverlayPolicy:
    mode = (exercise_mode or "").strip() or "squat"
    view = (camera_view or "side").strip() or "side"
    base = _POLICY.get((mode, view), _DEFAULT)
    skipped = set(skipped_metrics or [])
    if skipped:
        # Drop overlays whose label / warn_metric was gated out of metrics.
        kept: list[JointOverlay] = []
        for ov in base.joint_overlays:
            keys = {k for k in (ov.label, ov.warn_metric) if k}
            # Map live labels to skipped metric namespaces when present.
            metric_aliases = {
                "elbow_l": "elbow_angles",
                "elbow_r": "elbow_angles",
                "elbow_near": "elbow_angles",
                "knee_near": "knee_angles",
                "hip_near": "hip_angles",
                "elbow_level": "elbow_height_delta",
                "shoulder_level": "shoulder_level_tilt",
                "hip_depth": "depth",
                "knee_depth": "depth",
                "forearm": "forearm_vref",
                "torso": "torso_lean_delta",
            }
            blocked = False
            for k in keys:
                alias = metric_aliases.get(k, k)
                if alias in skipped or k in skipped:
                    blocked = True
                    break
            if not blocked:
                kept.append(ov)
        base = OverlayPolicy(
            show_path=base.show_path,
            path_style=base.path_style if base.show_path else "none",
            joint_overlays=tuple(kept),
        )
    # Squat / deadlift: only draw neon trail when the barbell plate center is locked.
    # Shoulder/wrist fallback still keeps near-side skeleton + joint angles.
    if mode in {"squat", "deadlift"} and (track or "").strip() != "barbell_plate":
        return OverlayPolicy(
            show_path=False,
            path_style="none",
            joint_overlays=base.joint_overlays,
        )
    return base


def resolve_joint_names(overlay: JointOverlay, side: str) -> tuple[str, ...]:
    if not overlay.near_side:
        return overlay.joints
    return tuple(f"{side}_{j}" if "_" not in j else j for j in overlay.joints)


def policy_summary(policy: OverlayPolicy) -> dict[str, Any]:
    """Compact dict for unit tests (not fed to LLM)."""
    return {
        "show_path": policy.show_path,
        "path_style": policy.path_style,
        "overlay_kinds": [o.kind for o in policy.joint_overlays],
        "overlay_labels": [o.label for o in policy.joint_overlays if o.label],
    }

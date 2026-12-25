"""Hard video limits plus elastic red / yellow / green visual precheck."""

from __future__ import annotations

from pathlib import Path
from typing import Any

MIN_DURATION_SEC = 4.0
MAX_DURATION_SEC = 65.0
CLIENT_MIN_DURATION_SEC = 5.0
CLIENT_MAX_DURATION_SEC = 60.0
ALLOWED_SUFFIXES = {".mp4", ".mov", ".webm"}
UPRIGHT_MODES = {"squat", "deadlift", "lat_pulldown"}
MODE_MISMATCH_RATIO = 0.75
# Soft yellow copy kept for tests / mild cases; strong conflicts escalate to needs_confirm.
MODE_MISMATCH_UPRIGHT = "检测到画面为平躺卧推姿态，如选错动作模式可返回重选「卧推」再测"
MODE_MISMATCH_BENCH = "检测到画面为站立/直立姿态，如选错动作模式可返回重选深蹲、硬拉或高位下拉再测"
PRECHECK_SAMPLE_MIN = 12
PRECHECK_SAMPLE_MAX = 16
# Conservative: only fire needs_confirm on near-certain physical conflicts.
# Squat→deadlift: back-squat bar sits near shoulders; conventional DL keeps hands
# well below mid-torso for nearly the whole set (do NOT require straight knees —
# conventional DL starts with deep knee bend).
DEADLIFT_LIKE_HAND_BELOW_MID = 0.70
DEADLIFT_LIKE_HAND_NEAR_SHOULDER_MAX = 0.15
SQUAT_LIKE_HAND_AT_SHOULDER = 0.70
SQUAT_LIKE_KNEE_BENT = 110.0
LAT_PULL_STAND_SQUAT = 0.70
MODE_LABEL_ZH = {
    "squat": "深蹲",
    "deadlift": "硬拉",
    "bench": "卧推",
    "lat_pulldown": "高位下拉",
}
IDEAL_VIEWS = {
    "bench": {"side", "oblique"},
    # 正面深蹲可看膝踝对齐；背面高位下拉可看左右肘对称（与机位示例抽屉一致）
    "squat": {"side", "oblique", "front"},
    "deadlift": {"side", "oblique"},
    "lat_pulldown": {"side", "oblique", "back"},
}
VIEW_SKIP_METRICS: dict[tuple[str, str], list[str]] = {
    ("squat", "front"): ["horizontal_drift", "torso_lean_delta"],
    ("squat", "back"): ["horizontal_drift", "torso_lean_delta"],
    ("deadlift", "front"): ["bar_shin_gap", "hip_shoulder_sync"],
    ("deadlift", "back"): ["bar_shin_gap", "hip_shoulder_sync"],
    ("lat_pulldown", "front"): ["torso_swing"],
    ("lat_pulldown", "back"): ["torso_swing"],
}
VIEW_NOTES = {
    ("squat", "front"): "当前偏正面拍摄，前后偏移与躯干前倾已跳过；下次侧身拍更准",
    ("squat", "back"): "当前偏背面拍摄，前后偏移与躯干前倾已跳过；下次侧身拍更准",
    ("deadlift", "front"): "当前偏正面拍摄，贴腿距离等侧向指标已跳过；下次侧身拍更准",
    ("deadlift", "back"): "当前偏背面拍摄，贴腿距离等侧向指标已跳过；下次侧身拍更准",
    ("lat_pulldown", "front"): "当前偏正面拍摄，躯干后仰改为双侧对称性评估",
    ("lat_pulldown", "back"): "当前偏背面拍摄，躯干后仰改为双侧对称性评估",
}


def hard_limit_error(
    *,
    duration_sec: float | None,
    size_bytes: int | None,
    filename: str | None,
    max_bytes: int,
) -> tuple[str, str] | None:
    suffix = Path(filename or "").suffix.lower()
    if suffix and suffix not in ALLOWED_SUFFIXES:
        return ("unsupported_format", "请上传 mp4、mov 或 webm 视频")
    if size_bytes is not None and size_bytes > max_bytes:
        return ("file_too_large", "视频超过 310MB，请先压缩或裁短后再传")
    if duration_sec is not None:
        if duration_sec < MIN_DURATION_SEC:
            return ("too_short", "视频太短，请拍完整的一组动作（大约 5 秒以上）")
        if duration_sec > MAX_DURATION_SEC:
            return ("too_long", "视频超过 1 分钟，请只保留这一组动作再上传")
    return None


def probe_video(path: str | Path) -> dict[str, Any]:
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        return {"ok": False, "duration_sec": 0.0, "fps": 0.0, "frames": 0, "width": 0, "height": 0}
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 0.0
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration = frames / fps if fps > 0 and frames > 0 else 0.0
    finally:
        cap.release()
    if duration <= 0:
        duration = _probe_duration_ffmpeg(path)
    return {
        "ok": duration > 0 and width > 0 and height > 0,
        "duration_sec": round(float(duration), 3),
        "fps": fps,
        "frames": frames,
        "width": width,
        "height": height,
    }


VALID_CAMERA_VIEWS = frozenset({"side", "oblique", "front", "back"})
# Seated upper-body patterns: whole-body box aspect must not fire lying-bench mismatch.
SEATED_UPPER_MODES = frozenset({"lat_pulldown"})
# Upper-body patterns (seated pulldown & supine bench): standing ankle/knee/depth warnings do not apply.
UPPER_BODY_MODES = frozenset({"lat_pulldown", "bench"})


def uniform_sample_frames(frames: list[dict[str, Any]], *, n_min: int = PRECHECK_SAMPLE_MIN, n_max: int = PRECHECK_SAMPLE_MAX) -> list[dict[str, Any]]:
    """Pick 12～16 frames evenly across the whole clip (not just the opening seconds)."""
    if not frames:
        return []
    target = min(n_max, max(n_min, len(frames)))
    if len(frames) <= target:
        return list(frames)
    if target == 1:
        return [frames[len(frames) // 2]]
    step = (len(frames) - 1) / float(target - 1)
    idxs = sorted({min(len(frames) - 1, int(round(i * step))) for i in range(target)})
    return [frames[i] for i in idxs]


def visual_precheck(
    frames: list[dict[str, Any]],
    *,
    fps: float,
    raw_frames: list[Any] | None = None,
    exercise_mode: str | None = None,
    camera_view: str | None = None,
    skip_mismatch_check: bool = False,
) -> dict[str, Any]:
    del fps  # retained for call-site compatibility; sampling is length-based now
    notes: list[str] = []
    skipped: list[str] = []
    if not frames:
        return _red(["画面里没有可用动作，请侧身全身入镜再拍一次"])

    sample = uniform_sample_frames(frames)
    locked = sum(1 for f in sample if f.get("main_locked") or float(f.get("mean_conf") or 0) >= 0.25)
    mean_conf = _mean([float(f.get("mean_conf") or 0) for f in sample]) or 0.0
    nearby_multi = sum(1 for f in frames if int(f.get("nearby_count") or 0) >= 2)

    if locked / max(1, len(sample)) < 0.4 or mean_conf < 0.25:
        return _red(["画面里主体不清楚，请保证光线并把全身放进镜头"])

    hips = _visible_ratio(sample, "left_hip", "right_hip")
    shoulders = _visible_ratio(sample, "left_shoulder", "right_shoulder")
    if shoulders < 0.4 or hips < 0.4:
        return _red(["肩和髋没有拍清楚，请退后半步侧身拍摄"])

    mode = (exercise_mode or "").strip()
    skip_lower_body_checks = mode in UPPER_BODY_MODES
    side_score = _side_view_score(sample)
    declared = (camera_view or "").strip()
    if declared in VALID_CAMERA_VIEWS:
        view = declared
    else:
        view = detect_camera_view(frames, exercise_mode)

    shake = _camera_shake(raw_frames) if raw_frames else 0.0
    if shake > 18:
        return _red(["镜头晃动太大，请把手机放稳后再拍"])

    if not skip_mismatch_check:
        conflict = detect_strong_mode_conflict(sample, exercise_mode)
        if conflict:
            return {
                "level": "needs_confirm",
                "notes": [conflict["suggested_reason"]],
                "skipped": [],
                "mean_conf": round(mean_conf, 3),
                "side_score": round(side_score, 3),
                "shake": round(shake, 2),
                "camera_view": view,
                "suggested_mode": conflict["suggested_mode"],
                "suggested_reason": conflict["suggested_reason"],
            }

    level = "green"
    # Ankle / knee / squat-depth warnings only for standing lower-body patterns.
    if not skip_lower_body_checks:
        ankles = _visible_ratio(sample, "left_ankle", "right_ankle")
        knees = _visible_ratio(sample, "left_knee", "right_knee")
        if ankles < 0.45:
            level = "yellow"
            notes.append("未拍全脚踝，已跳过重心偏移项")
            skipped.append("horizontal_drift")
        if knees < 0.45:
            level = "yellow"
            notes.append("膝盖不够清楚，深度相关判断会保守一些")
            skipped.append("depth")
    if 0.18 <= side_score < 0.32 or view == "oblique":
        level = "yellow"
        notes.append("拍摄角度略正，部分侧向指标仅供参考")
    if 8 < shake <= 18:
        level = "yellow"
        notes.append("镜头有轻微晃动，轨迹会略抖，但不影响次数判断")
    if mean_conf < 0.4:
        level = "yellow"
        notes.append("部分关节点不够稳，已按可见关节给出结果")
    if nearby_multi / len(frames) > 0.35:
        level = "yellow"
        notes.append("检测到画面中有保护者或路人，已自动锁定主训练者")

    ideal = IDEAL_VIEWS.get(mode, {"side", "oblique"})
    # Always skip side-plane metrics that this camera cannot see (even if the view is an accepted alt).
    skipped.extend(VIEW_SKIP_METRICS.get((mode, view), []))
    if view not in ideal:
        level = "yellow"
        view_note = VIEW_NOTES.get((mode, view))
        if view_note:
            notes.append(view_note)
        else:
            notes.append("当前机位不是该动作最佳侧面，已按可见维度给出结果")

    return {
        "level": level,
        "notes": notes,
        "skipped": sorted(set(skipped)),
        "mean_conf": round(mean_conf, 3),
        "side_score": round(side_score, 3),
        "shake": round(shake, 2),
        "camera_view": view,
        "suggested_mode": None,
        "suggested_reason": None,
    }


def detect_strong_mode_conflict(
    frames: list[dict[str, Any]],
    exercise_mode: str | None,
) -> dict[str, str] | None:
    """Conservative strong physical conflicts only — never spam needs_confirm."""
    mode = (exercise_mode or "").strip()
    if not mode:
        return None
    locked = [f for f in frames if f.get("main_locked") or float(f.get("mean_conf") or 0) >= 0.25]
    if len(locked) < 6:
        return None
    n = len(locked)
    horiz = sum(1 for f in locked if _frame_horizontal(f))
    upright = sum(1 for f in locked if _frame_upright(f))

    # Lying ↔ upright (same 75% threshold as before, but escalate to confirm).
    # Seated lat pulldown: whole-body box can be wide while torso is upright — never
    # fire the「平躺卧推」false confirm from box aspect alone.
    if mode in UPRIGHT_MODES and mode not in SEATED_UPPER_MODES and horiz / n >= MODE_MISMATCH_RATIO:
        return {
            "suggested_mode": "bench",
            "suggested_reason": "画面里你多半是平躺姿态，更像卧推；当前选的是直立类动作，确认一下要不要改成卧推再分析。",
        }
    if mode == "bench" and upright / n >= MODE_MISMATCH_RATIO:
        return {
            "suggested_mode": "squat",
            "suggested_reason": "画面里你多半是站立姿态，不太像卧推；确认一下要不要改成深蹲/硬拉/高位下拉再分析。",
        }

    if mode == "squat":
        below_mid = sum(1 for f in locked if _hands_below_mid_torso(f)) / n
        near_sh = sum(1 for f in locked if _hands_near_shoulder(f)) / n
        if below_mid >= DEADLIFT_LIKE_HAND_BELOW_MID and near_sh <= DEADLIFT_LIKE_HAND_NEAR_SHOULDER_MAX:
            return {
                "suggested_mode": "deadlift",
                "suggested_reason": "双手/杠位持续低于躯干中段、几乎不到肩高，更像硬拉而不是深蹲；确认一下要不要改成硬拉再分析。",
            }

    if mode == "deadlift":
        hand_high = sum(1 for f in locked if _hands_near_shoulder(f)) / n
        knee_min = _min_knee_angle(locked)
        if hand_high >= SQUAT_LIKE_HAND_AT_SHOULDER and knee_min is not None and knee_min < SQUAT_LIKE_KNEE_BENT:
            return {
                "suggested_mode": "squat",
                "suggested_reason": "双手/杠位在肩部高度且有明显屈膝下蹲，更像深蹲而不是硬拉；确认一下要不要改成深蹲再分析。",
            }

    if mode == "lat_pulldown":
        stand_squat = sum(1 for f in locked if _frame_upright(f) and _deep_knee_bend(f)) / n
        hands_high = sum(1 for f in locked if _hands_above_shoulder(f)) / n
        if stand_squat >= LAT_PULL_STAND_SQUAT and hands_high < 0.15:
            return {
                "suggested_mode": "squat",
                "suggested_reason": "画面是站立大幅下蹲，双手也没有过肩/过头，不太像高位下拉；确认一下要不要改成深蹲再分析。",
            }
    return None


def detect_camera_view(frames: list[dict[str, Any]], exercise_mode: str | None = None) -> str:
    """Classify side / oblique / front / back from 2D pose geometry (no fragile magic branches).

    Front vs back uses face confidence **and** left/right shoulder X order:
    back-to-camera usually has anatomical left_shoulder.x < right_shoulder.x;
    face-on is the opposite. This prevents pure back shots from falling into
    the mid-ratio ``oblique`` bucket when face landmarks are weak/noisy.
    """
    locked = [f for f in frames if f.get("main_locked") or float(f.get("mean_conf") or 0) >= 0.25]
    sample = locked[:: max(1, len(locked) // 40)] if locked else frames[:: max(1, len(frames) // 40)]
    if not sample:
        return "side"
    horiz_ratio = sum(1 for f in sample if _frame_horizontal(f)) / len(sample)
    mode = (exercise_mode or "").strip()
    lying = mode == "bench" or horiz_ratio >= 0.45
    ratios: list[float] = []
    face_confs: list[float] = []
    facing_signs: list[float] = []
    shoulder_clear: list[float] = []
    for fr in sample:
        ratio = _body_aspect_ratio(fr)
        if ratio is not None:
            ratios.append(ratio)
        face = _face_conf(fr)
        if face is not None:
            face_confs.append(face)
        sign = _facing_sign(fr)
        if sign is not None:
            facing_signs.append(sign)
        sc = _shoulder_clear_conf(fr)
        if sc is not None:
            shoulder_clear.append(sc)
    mean_ratio = sum(ratios) / len(ratios) if ratios else 0.3
    face = sum(face_confs) / len(face_confs) if face_confs else 0.0
    shoulders_ok = (sum(shoulder_clear) / len(shoulder_clear)) >= 0.35 if shoulder_clear else False
    facing = sum(facing_signs) / len(facing_signs) if facing_signs else 0.0
    # Lying bench: only side vs oblique (front/back of a supine lifter is ill-posed in 2D).
    if lying:
        return "side" if mean_ratio < 0.28 else "oblique"
    if mean_ratio < 0.25:
        return "side"
    # Mid-to-wide torso: prefer clear back/front signals over locking ``oblique``.
    # Back: weak face + left shoulder appears left of right (facing < 0).
    if mean_ratio >= 0.32 and shoulders_ok and face < 0.18 and facing < -0.015:
        return "back"
    if mean_ratio >= 0.32 and face >= 0.28 and facing > 0.015:
        return "front"
    if mean_ratio < 0.48:
        return "oblique"
    # Wide torso + weak face + clear shoulders → back; strong face → front.
    if face < 0.16 and shoulders_ok:
        return "back"
    if face >= 0.28:
        return "front"
    if facing < 0:
        return "back"
    return "front" if face >= 0.18 else "back"


def _body_aspect_ratio(frame: dict[str, Any]) -> float | None:
    """Shoulder (and hip) horizontal span / torso length — side small, front/back large."""
    ls, rs = frame.get("left_shoulder"), frame.get("right_shoulder")
    if not ls or not rs:
        return None
    shoulder_w = abs(float(ls["x"]) - float(rs["x"]))
    lh, rh = frame.get("left_hip"), frame.get("right_hip")
    hip_w = abs(float(lh["x"]) - float(rh["x"])) if lh and rh else None
    width = shoulder_w
    if hip_w is not None:
        width = 0.65 * shoulder_w + 0.35 * hip_w
    sx, sy, hx, hy = _torso_centers(frame)
    if sx is None or hy is None or sy is None:
        return width / 0.28
    height = abs(float(hy) - float(sy))
    if height < 1e-4:
        return width / 0.28
    return width / height


def _shoulder_torso_ratio(frame: dict[str, Any]) -> float | None:
    """Backward-compatible alias used by side_view_score callers."""
    return _body_aspect_ratio(frame)


def _face_conf(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("nose"), frame.get("left_eye"), frame.get("right_eye")]
    confs = [float(p["c"]) for p in pts if p]
    if not confs:
        return None
    return sum(confs) / len(confs)


def _shoulder_clear_conf(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("left_shoulder"), frame.get("right_shoulder")]
    confs = [float(p["c"]) for p in pts if p]
    if len(confs) < 2:
        return None
    return sum(confs) / len(confs)


def _facing_sign(frame: dict[str, Any]) -> float | None:
    ls, rs = frame.get("left_shoulder"), frame.get("right_shoulder")
    if not ls or not rs:
        return None
    # Image convention: facing camera → person's left (anatomical) appears on viewer's right → ls.x > rs.x.
    return float(ls["x"]) - float(rs["x"])


def _mode_mismatch_note(frames: list[dict[str, Any]], exercise_mode: str | None) -> str | None:
    """Legacy soft yellow helper (tests / callers). Strong conflicts use detect_strong_mode_conflict."""
    conflict = detect_strong_mode_conflict(frames, exercise_mode)
    if not conflict:
        return None
    mode = (exercise_mode or "").strip()
    if conflict["suggested_mode"] == "bench" and mode in UPRIGHT_MODES:
        return MODE_MISMATCH_UPRIGHT
    if mode == "bench" and conflict["suggested_mode"] in UPRIGHT_MODES | {"squat"}:
        return MODE_MISMATCH_BENCH
    return conflict["suggested_reason"]


def _hand_y(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("left_wrist"), frame.get("right_wrist")]
    ys = [float(p["y"]) for p in pts if p and float(p.get("c") or 0) >= 0.3]
    if not ys:
        return None
    return sum(ys) / len(ys)


def _hip_y(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("left_hip"), frame.get("right_hip")]
    ys = [float(p["y"]) for p in pts if p and float(p.get("c") or 0) >= 0.3]
    if not ys:
        return None
    return sum(ys) / len(ys)


def _shoulder_y(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("left_shoulder"), frame.get("right_shoulder")]
    ys = [float(p["y"]) for p in pts if p and float(p.get("c") or 0) >= 0.3]
    if not ys:
        return None
    return sum(ys) / len(ys)


def _hands_below_hip(frame: dict[str, Any]) -> bool:
    hy, hand = _hip_y(frame), _hand_y(frame)
    if hy is None or hand is None:
        return False
    # Image y grows downward; hands below hip → larger y, with margin past mid-thigh.
    return hand >= hy + 0.06


def _hands_below_mid_torso(frame: dict[str, Any]) -> bool:
    """Hands at/below midpoint between shoulders and hips (DL / RDL bar path)."""
    sy, hy, hand = _shoulder_y(frame), _hip_y(frame), _hand_y(frame)
    if sy is None or hy is None or hand is None:
        return False
    mid = (sy + hy) / 2.0
    return hand >= mid - 0.02


def _hands_near_shoulder(frame: dict[str, Any]) -> bool:
    sy, hand = _shoulder_y(frame), _hand_y(frame)
    if sy is None or hand is None:
        return False
    return abs(hand - sy) <= 0.08


def _hands_above_shoulder(frame: dict[str, Any]) -> bool:
    sy, hand = _shoulder_y(frame), _hand_y(frame)
    if sy is None or hand is None:
        return False
    return hand <= sy - 0.04


def _min_knee_angle(frames: list[dict[str, Any]]) -> float | None:
    from app.form_check.joint_angles import knee_angle_deg

    vals: list[float] = []
    for fr in frames:
        for side in ("left", "right"):
            ang = knee_angle_deg(fr, side)
            if ang is not None:
                vals.append(float(ang))
    if not vals:
        return None
    return min(vals)


def _deep_knee_bend(frame: dict[str, Any]) -> bool:
    from app.form_check.joint_angles import knee_angle_deg

    angles = [knee_angle_deg(frame, side) for side in ("left", "right")]
    clean = [float(a) for a in angles if a is not None]
    if not clean:
        return False
    return min(clean) < SQUAT_LIKE_KNEE_BENT


def _frame_horizontal(frame: dict[str, Any]) -> bool:
    box = frame.get("box")
    if box and len(box) >= 4:
        bw = max(0.0, float(box[2]) - float(box[0]))
        bh = max(0.0, float(box[3]) - float(box[1]))
        if bw > bh * 0.85:
            return True
    return _torso_horizontal(frame)


def _frame_upright(frame: dict[str, Any]) -> bool:
    if _frame_horizontal(frame):
        return False
    box = frame.get("box")
    if box and len(box) >= 4:
        bw = max(1e-6, float(box[2]) - float(box[0]))
        bh = max(1e-6, float(box[3]) - float(box[1]))
        if bh > bw * 1.05:
            return True
    return not _torso_horizontal(frame) and _torso_vertical(frame)


def _torso_horizontal(pose: dict[str, Any]) -> bool:
    sx, sy, hx, hy = _torso_centers(pose)
    if sx is None:
        return False
    return abs(sx - hx) >= 0.75 * abs(sy - hy)


def _torso_vertical(pose: dict[str, Any]) -> bool:
    sx, sy, hx, hy = _torso_centers(pose)
    if sx is None:
        return False
    return abs(sy - hy) > abs(sx - hx) * 1.15


def _torso_centers(pose: dict[str, Any]) -> tuple[float | None, float | None, float | None, float | None]:
    shoulders = [p for p in (pose.get("left_shoulder"), pose.get("right_shoulder")) if p]
    hips = [p for p in (pose.get("left_hip"), pose.get("right_hip")) if p]
    if not shoulders or not hips:
        return None, None, None, None
    sx = sum(float(p["x"]) for p in shoulders) / len(shoulders)
    sy = sum(float(p["y"]) for p in shoulders) / len(shoulders)
    hx = sum(float(p["x"]) for p in hips) / len(hips)
    hy = sum(float(p["y"]) for p in hips) / len(hips)
    return sx, sy, hx, hy


def refine_precheck_for_plate_track(
    visual: dict[str, Any],
    *,
    used_plate: bool,
    plate_meta: dict[str, Any] | None,
    exercise_mode: str | None = None,
    declared_camera_view: str | None = None,
) -> dict[str, Any]:
    """When barbell_plate locks a reasonable side disc, treat as golden side view.

    Drops false yellow「拍摄角度略正」that often fires on lying bench side shots.
    Never overrides a client-declared ``camera_view``.
    """
    out = dict(visual or {})
    notes = list(out.get("notes") or [])
    skipped = list(out.get("skipped") or [])
    declared = (declared_camera_view or "").strip()
    if declared in VALID_CAMERA_VIEWS:
        out["camera_view"] = declared
        out["notes"] = notes
        out["skipped"] = skipped
        return out
    if not used_plate or not _plate_radius_reasonable(plate_meta):
        out["notes"] = notes
        out["skipped"] = skipped
        return out
    mode = (exercise_mode or "").strip()
    if mode and mode not in {"bench", "squat", "deadlift"}:
        return out
    out["camera_view"] = "side"
    drop_keys = ("拍摄角度略正", "当前机位不是该动作最佳侧面", "下次侧身拍更准")
    notes = [n for n in notes if not any(k in str(n) for k in drop_keys)]
    # Side golden view: drop view-based skips that only apply to front/back.
    view_skips = {"horizontal_drift", "torso_lean_delta", "bar_shin_gap", "hip_shoulder_sync", "torso_swing"}
    skipped = [s for s in skipped if s not in view_skips]
    out["notes"] = notes
    out["skipped"] = sorted(set(skipped))
    if not notes and out.get("level") == "yellow":
        out["level"] = "green"
    return out


def _plate_radius_reasonable(plate_meta: dict[str, Any] | None) -> bool:
    if not plate_meta:
        return False
    r = plate_meta.get("median_radius_px")
    if r is None:
        radii = plate_meta.get("radii_px") or []
        if radii:
            try:
                import numpy as np

                r = float(np.nanmedian(np.asarray(radii, dtype=float)))
            except Exception:  # noqa: BLE001
                r = None
    try:
        radius = float(r or 0)
    except (TypeError, ValueError):
        return False
    # Pixel radius on the tracking canvas (~640 wide) for a visible Olympic plate.
    return 18.0 <= radius <= 220.0


def reject_if_too_few_reps(rep_count: int) -> dict[str, Any] | None:
    if rep_count >= 2:
        return None
    return _red(["未检测到完整动作周期，请拍完整的一组再分析"])


def _red(notes: list[str]) -> dict[str, Any]:
    return {"level": "red", "notes": notes, "skipped": [], "mean_conf": 0.0}


def _visible_ratio(frames: list[dict[str, Any]], a: str, b: str) -> float:
    hit = 0
    for fr in frames:
        pa, pb = fr.get(a), fr.get(b)
        if (pa and float(pa.get("c") or 0) >= 0.3) or (pb and float(pb.get("c") or 0) >= 0.3):
            hit += 1
    return hit / max(1, len(frames))


def _side_view_score(frames: list[dict[str, Any]]) -> float:
    scores = []
    for fr in frames:
        ls, rs = fr.get("left_shoulder"), fr.get("right_shoulder")
        if not ls or not rs:
            continue
        scores.append(abs(float(ls["x"]) - float(rs["x"])))
    if not scores:
        return 0.0
    # Front view: shoulders far apart. Side view: shoulders overlap in x.
    width = sum(scores) / len(scores)
    return max(0.0, 1.0 - min(1.0, width / 0.28))


def _camera_shake(raw_frames: list[Any] | None) -> float:
    if not raw_frames or len(raw_frames) < 4:
        return 0.0
    try:
        import cv2
        import numpy as np

        def _small_gray(frame):
            h, w = frame.shape[:2]
            scale = 320.0 / float(max(h, w))
            if scale < 1.0:
                frame = cv2.resize(
                    frame,
                    (max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2)),
                    interpolation=cv2.INTER_AREA,
                )
            return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        prev = _small_gray(raw_frames[0])
        mags = []
        step = max(1, len(raw_frames) // 12)
        for frame in raw_frames[step : min(len(raw_frames), step * 12) : step]:
            gray = _small_gray(frame)
            flow = cv2.calcOpticalFlowFarneback(prev, gray, None, 0.5, 2, 15, 2, 5, 1.1, 0)
            mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
            mags.append(float(np.median(mag)))
            prev = gray
        return float(sum(mags) / len(mags)) if mags else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _probe_duration_ffmpeg(path: str | Path) -> float:
    from app.services.media_clip import resolve_ffmpeg
    import subprocess

    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return 0.0
    try:
        proc = subprocess.run(
            [ffmpeg, "-i", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        blob = (proc.stderr or "") + (proc.stdout or "")
        for line in blob.splitlines():
            if "Duration:" in line:
                stamp = line.split("Duration:", 1)[1].split(",", 1)[0].strip()
                hh, mm, ss = stamp.split(":")
                return int(hh) * 3600 + int(mm) * 60 + float(ss)
    except Exception:  # noqa: BLE001
        return 0.0
    return 0.0


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)

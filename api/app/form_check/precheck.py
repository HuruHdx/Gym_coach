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
MODE_MISMATCH_UPRIGHT = "检测到画面为平躺卧推姿态，如选错动作模式可返回重选「卧推」再测"
MODE_MISMATCH_BENCH = "检测到画面为站立/直立姿态，如选错动作模式可返回重选深蹲、硬拉或高位下拉再测"
IDEAL_VIEWS = {
    "bench": {"side", "oblique"},
    "squat": {"side", "oblique"},
    "deadlift": {"side", "oblique"},
    "lat_pulldown": {"side", "oblique"},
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
        return ("file_too_large", "视频超过 150MB，请先压缩或裁短后再传")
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
        return {"ok": False, "duration_sec": 0.0, "fps": 0.0, "frames": 0, "width": 0, "height": 0}
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 0.0
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    duration = frames / fps if fps > 0 and frames > 0 else 0.0
    if duration <= 0:
        duration = _probe_duration_ffmpeg(path)
    cap.release()
    return {
        "ok": duration > 0 and width > 0 and height > 0,
        "duration_sec": round(float(duration), 3),
        "fps": fps,
        "frames": frames,
        "width": width,
        "height": height,
    }


def visual_precheck(
    frames: list[dict[str, Any]],
    *,
    fps: float,
    raw_frames: list[Any] | None = None,
    exercise_mode: str | None = None,
) -> dict[str, Any]:
    notes: list[str] = []
    skipped: list[str] = []
    if not frames:
        return _red(["画面里没有可用动作，请侧身全身入镜再拍一次"])

    sample_n = max(1, int(min(len(frames), max(1.0, fps) * 2)))
    sample = frames[:sample_n]
    locked = sum(1 for f in sample if f.get("main_locked") or float(f.get("mean_conf") or 0) >= 0.25)
    mean_conf = _mean([float(f.get("mean_conf") or 0) for f in sample]) or 0.0
    nearby_multi = sum(1 for f in frames if int(f.get("nearby_count") or 0) >= 2)

    if locked / len(sample) < 0.4 or mean_conf < 0.25:
        return _red(["画面里主体不清楚，请保证光线并把全身放进镜头"])

    ankles = _visible_ratio(sample, "left_ankle", "right_ankle")
    hips = _visible_ratio(sample, "left_hip", "right_hip")
    knees = _visible_ratio(sample, "left_knee", "right_knee")
    shoulders = _visible_ratio(sample, "left_shoulder", "right_shoulder")
    if shoulders < 0.4 or hips < 0.4:
        return _red(["肩和髋没有拍清楚，请退后半步侧身拍摄"])

    side_score = _side_view_score(sample)
    camera_view = detect_camera_view(frames, exercise_mode)

    shake = _camera_shake(raw_frames) if raw_frames else 0.0
    if shake > 18:
        return _red(["镜头晃动太大，请把手机放稳后再拍"])

    level = "green"
    if ankles < 0.45:
        level = "yellow"
        notes.append("未拍全脚踝，已跳过重心偏移项；下次退后半步效果更全")
        skipped.append("horizontal_drift")
    if knees < 0.45:
        level = "yellow"
        notes.append("膝盖不够清楚，深度相关判断会保守一些")
        skipped.append("depth")
    if 0.18 <= side_score < 0.32 or camera_view == "oblique":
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
    mismatch = _mode_mismatch_note(frames, exercise_mode)
    if mismatch:
        level = "yellow"
        notes.append(mismatch)

    mode = (exercise_mode or "").strip()
    ideal = IDEAL_VIEWS.get(mode, {"side", "oblique"})
    if camera_view not in ideal:
        level = "yellow"
        view_note = VIEW_NOTES.get((mode, camera_view))
        if view_note:
            notes.append(view_note)
        else:
            notes.append("当前机位不是该动作最佳侧面，已按可见维度给出结果")
        skipped.extend(VIEW_SKIP_METRICS.get((mode, camera_view), []))

    return {
        "level": level,
        "notes": notes,
        "skipped": sorted(set(skipped)),
        "mean_conf": round(mean_conf, 3),
        "side_score": round(side_score, 3),
        "shake": round(shake, 2),
        "camera_view": camera_view,
    }


def detect_camera_view(frames: list[dict[str, Any]], exercise_mode: str | None = None) -> str:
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
    for fr in sample:
        ratio = _shoulder_torso_ratio(fr)
        if ratio is not None:
            ratios.append(ratio)
        face = _face_conf(fr)
        if face is not None:
            face_confs.append(face)
        sign = _facing_sign(fr)
        if sign is not None:
            facing_signs.append(sign)
    mean_ratio = sum(ratios) / len(ratios) if ratios else 0.3
    if lying:
        if mean_ratio < 0.25:
            return "side"
        if mean_ratio < 0.45:
            return "oblique"
        return "oblique"
    if mean_ratio < 0.25:
        return "side"
    if mean_ratio < 0.45:
        return "oblique"
    face = sum(face_confs) / len(face_confs) if face_confs else 0.0
    if face >= 0.28:
        return "front"
    if facing_signs and sum(facing_signs) / len(facing_signs) < 0:
        return "back"
    return "back" if face < 0.18 else "front"


def _shoulder_torso_ratio(frame: dict[str, Any]) -> float | None:
    ls, rs = frame.get("left_shoulder"), frame.get("right_shoulder")
    if not ls or not rs:
        return None
    width = abs(float(ls["x"]) - float(rs["x"]))
    sx, sy, hx, hy = _torso_centers(frame)
    if sx is None or hy is None or sy is None:
        return width / 0.28
    height = abs(float(hy) - float(sy))
    if height < 1e-4:
        return width / 0.28
    return width / height


def _face_conf(frame: dict[str, Any]) -> float | None:
    pts = [frame.get("nose"), frame.get("left_eye"), frame.get("right_eye")]
    confs = [float(p["c"]) for p in pts if p]
    if not confs:
        return None
    return sum(confs) / len(confs)


def _facing_sign(frame: dict[str, Any]) -> float | None:
    ls, rs = frame.get("left_shoulder"), frame.get("right_shoulder")
    if not ls or not rs:
        return None
    # Facing camera: left shoulder is on the viewer's right → ls.x > rs.x is atypical;
    # conventional image: person's left appears on right side of frame when facing us → ls.x > rs.x
    return float(ls["x"]) - float(rs["x"])


def _mode_mismatch_note(frames: list[dict[str, Any]], exercise_mode: str | None) -> str | None:
    mode = (exercise_mode or "").strip()
    if not mode:
        return None
    locked = [f for f in frames if f.get("main_locked") or float(f.get("mean_conf") or 0) >= 0.25]
    if len(locked) < 4:
        return None
    horiz = sum(1 for f in locked if _frame_horizontal(f))
    upright = sum(1 for f in locked if _frame_upright(f))
    n = len(locked)
    if mode in UPRIGHT_MODES and horiz / n >= MODE_MISMATCH_RATIO:
        return MODE_MISMATCH_UPRIGHT
    if mode == "bench" and upright / n >= MODE_MISMATCH_RATIO:
        return MODE_MISMATCH_BENCH
    return None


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
) -> dict[str, Any]:
    """When barbell_plate locks a reasonable side disc, treat as golden side view.

    Drops false yellow「拍摄角度略正」that often fires on lying bench side shots.
    """
    out = dict(visual or {})
    notes = list(out.get("notes") or [])
    skipped = list(out.get("skipped") or [])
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
    return _red(["完整动作不到 2 次，请拍完整的一组再分析"])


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

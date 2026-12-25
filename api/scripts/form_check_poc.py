"""Offline FormCheck PoC: pose → reps/VL% → themed neon replay.

Usage (from api/):
  .\\.venv\\Scripts\\python.exe scripts/form_check_poc.py --video path/to/clip.mp4 --mode squat
  .\\.venv\\Scripts\\python.exe scripts/form_check_poc.py --demo --mode squat
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_demo_video(path: Path, *, seconds: float = 8.0, fps: int = 24) -> None:
    import cv2
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 640, 360
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    n = int(seconds * fps)
    for i in range(n):
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        frame[:] = (28, 28, 32)
        t = i / fps
        y = int(180 + 70 * np.sin(2 * np.pi * t / 2.0))
        cv2.circle(frame, (320, y), 16, (40, 220, 160), -1)
        writer.write(frame)
    writer.release()


def main() -> int:
    parser = argparse.ArgumentParser(description="FormCheck offline PoC")
    parser.add_argument("--video", type=str, default="")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--mode", default="squat", choices=["squat", "deadlift", "bench", "lat_pulldown"])
    parser.add_argument("--theme", default="emerald")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    from app.form_check.engine import analyze_track, extract_pose_series, resolve_track_series
    from app.form_check.precheck import probe_video, visual_precheck
    from app.form_check.renderer import render_form_check_video

    video = Path(args.video) if args.video else ROOT / "data" / "tmp_fc" / "demo.mp4"
    if args.demo or not video.is_file():
        if not args.demo and args.video:
            print(f"video not found: {video}")
            return 2
        _make_demo_video(video)
        print(f"wrote demo clip: {video}")

    started = time.time()
    probe = probe_video(video)
    print("probe:", json.dumps(probe, ensure_ascii=False))
    pose = extract_pose_series(str(video), exercise_mode=args.mode)
    frames = pose["frames"]
    locked = sum(1 for fr in frames if fr.get("main_locked"))
    nearby_multi = sum(1 for fr in frames if int(fr.get("nearby_count") or 0) >= 2)
    boxes = [fr.get("box") for fr in frames if fr.get("box")]
    horiz = 0
    for box in boxes:
        bw = float(box[2]) - float(box[0])
        bh = float(box[3]) - float(box[1])
        if bw > bh * 0.85:
            horiz += 1
    print(
        "lock:",
        json.dumps(
            {
                "locked_frames": locked,
                "frame_count": len(frames),
                "nearby_multi_frames": nearby_multi,
                "horizontal_box_frames": horiz,
                "sample_box": boxes[len(boxes) // 2] if boxes else None,
            },
            ensure_ascii=False,
        ),
    )
    visual = visual_precheck(
        frames,
        fps=float(pose["fps"]),
        raw_frames=pose.get("raw_frames"),
        exercise_mode=args.mode,
    )
    print(
        "precheck:",
        json.dumps(
            {k: visual[k] for k in ("level", "notes", "camera_view", "skipped") if k in visual},
            ensure_ascii=False,
        ),
    )
    xs, ys, track_name, used_plate, plate_meta = resolve_track_series(
        str(video),
        pose["frames"],
        args.mode,
        raw_frames=pose.get("raw_frames"),
        fps=float(pose["fps"]),
    )
    analyzed = analyze_track(
        ys,
        xs,
        fps=float(pose["fps"]),
        mode=args.mode,
        frames=pose["frames"],
        track_name=track_name,
        camera_view=str(visual.get("camera_view") or "side"),
        trim_unrack=used_plate or args.mode in {"squat", "deadlift", "bench"},
        plate_meta=plate_meta,
    )
    metrics = analyzed["metrics"]
    metrics["track"] = track_name
    metrics["camera_view"] = visual.get("camera_view")
    print("metrics:", json.dumps(metrics, ensure_ascii=False, indent=2))

    out_dir = Path(args.out) if args.out else ROOT / "data" / "tmp_fc" / "poc_out"
    prefix = f"form-check/poc/{int(time.time())}"
    mode_label = {"bench": "卧推", "squat": "深蹲", "deadlift": "硬拉", "lat_pulldown": "高位下拉"}.get(
        args.mode, args.mode
    )
    rendered = render_form_check_video(
        raw_frames=pose["raw_frames"],
        frames=pose["frames"],
        metrics=metrics,
        fps=float(pose["fps"]),
        theme=args.theme,
        exercise_name=mode_label,
        weight_kg=None,
        object_prefix=prefix,
    )
    elapsed = time.time() - started
    print("rendered:", rendered["rendered_video_url"])
    print(f"elapsed_sec: {elapsed:.1f}")
    print(f"local_dir: {ROOT / 'static' / prefix}")
    del out_dir
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""End-to-end FormCheck job: probe, precheck, analyze, then parallel render+diagnose."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from pathlib import Path

from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.form_check.diagnosis import diagnose_form_check
from app.form_check.engine import analyze_track, extract_pose_series, resolve_track_series
from app.form_check.limits import clear_progress, refund_quota, release_user_lock, set_progress
from app.form_check.models import FormCheckTask
from app.form_check.precheck import (
    hard_limit_error,
    probe_video,
    refine_precheck_for_plate_track,
    reject_if_too_few_reps,
    visual_precheck,
)
from app.form_check.renderer import render_form_check_video
from app.form_check.storage_ext import download_to_temp, object_size
from app.form_check.vlm_observer import observe_posture_keyframes
from app.models import Profile, utcnow

log = logging.getLogger("gym.form_check")
JOB_TIMEOUT_SEC = 120


class TaskCancelled(Exception):
    """任务在 Worker 跑到一半时被 DELETE 掉。"""


def run_form_check_job(task_id: str) -> None:
    started = time.time()
    user_id = 0
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            return
        user_id = task.user_id
        task.status = "running"
        session.add(task)
        session.commit()
    _report_progress(task_id, 8, "正在读取视频")

    tmp: Path | None = None
    try:
        with Session(engine) as session:
            task = session.get(FormCheckTask, task_id)
            if not task:
                return
            key = task.source_object_key
        tmp = download_to_temp(key, suffix=Path(key).suffix or ".mp4")
        size = object_size(key)
        probe = probe_video(tmp)
        err = hard_limit_error(
            duration_sec=probe.get("duration_sec"),
            size_bytes=size,
            filename=key,
            max_bytes=int(settings.form_check_max_bytes),
        )
        duration_sec = float(probe.get("duration_sec") or 0)
        if duration_sec > 0:
            _save_duration(task_id, duration_sec)
        if err or not probe.get("ok"):
            code, msg = err or ("decode_failed", "视频无法解码，请换一段 mp4 再试")
            _fail(task_id, user_id, code, msg, refund=True, started=started)
            return

        _check_timeout(started)
        _ensure_task_alive(task_id)
        _report_progress(task_id, 20, "正在识别动作轨迹 · 20%")
        mode = task_mode(task_id)
        pose = extract_pose_series(
            str(tmp),
            exercise_mode=mode,
            on_progress=lambda pct, label: _report_progress(task_id, pct, label),
        )
        frames = pose["frames"]
        visual = visual_precheck(
            frames,
            fps=float(pose["fps"]),
            raw_frames=pose.get("raw_frames"),
            exercise_mode=mode,
        )
        if visual["level"] == "red":
            _reject(task_id, user_id, visual, started=started)
            return

        camera_view = str(visual.get("camera_view") or "side")
        xs, ys, track_name, used_plate, plate_meta = resolve_track_series(
            str(tmp),
            frames,
            mode,
            raw_frames=pose.get("raw_frames"),
        )
        visual = refine_precheck_for_plate_track(
            visual,
            used_plate=used_plate,
            plate_meta=plate_meta,
            exercise_mode=mode,
        )
        camera_view = str(visual.get("camera_view") or camera_view)
        _report_progress(task_id, 65, "正在计算次数与速度")
        analyzed = analyze_track(
            ys,
            xs,
            fps=float(pose["fps"]),
            mode=mode,
            frames=frames,
            track_name=track_name,
            camera_view=camera_view,
            trim_unrack=used_plate,
            plate_meta=plate_meta,
        )
        metrics = analyzed["metrics"]
        few = reject_if_too_few_reps(int(metrics.get("rep_count") or 0))
        if few:
            _reject(task_id, user_id, few, started=started)
            return

        skipped = list(visual.get("skipped") or []) + list(metrics.get("skipped_metrics") or [])
        metrics["skipped_metrics"] = sorted(set(skipped))
        metrics["camera_view"] = camera_view
        metrics["track"] = track_name
        _check_timeout(started)
        _report_progress(task_id, 65, "正在烧录轨迹回放 · 65%")

        with Session(engine) as session:
            task = session.get(FormCheckTask, task_id)
            if not task:
                raise TaskCancelled(task_id)
            prefix = f"form-check/{task.user_id}/{task.id}"
            exercise_name = task.exercise_name or metrics.get("label") or "动作分析"
            theme = task.theme
            weight_kg = task.weight_kg
            exercise_mode = task.exercise_mode
            exercise_name_diag = task.exercise_name or ""
            precheck_notes = list(visual.get("notes") or [])
            profile = session.exec(select(Profile).where(Profile.user_id == task.user_id)).first()
            injuries = list(profile.injuries or []) if profile else []
            goal = None
            body_weight_kg = None
            if profile:
                goal = getattr(profile.goal, "value", None) or str(profile.goal or "") or None
                body_weight_kg = profile.weight_kg

        # Fold LLM (and optional VLM) wait into 720p render wall-clock.
        def _do_render() -> dict:
            return render_form_check_video(
                raw_frames=pose["raw_frames"],
                frames=frames,
                metrics=metrics,
                fps=float(pose["fps"]),
                theme=theme,
                exercise_name=exercise_name,
                weight_kg=weight_kg,
                object_prefix=prefix,
                on_progress=lambda pct, label: _report_progress(task_id, pct, label),
            )

        def _do_diagnose() -> dict:
            vlm_observations = observe_posture_keyframes(
                pose["raw_frames"],
                metrics.get("reps") or [],
                exercise_name=exercise_name,
            )
            return _run_coro(
                diagnose_form_check(
                    metrics=metrics,
                    weight_kg=weight_kg,
                    exercise_name=exercise_name_diag,
                    exercise_mode=exercise_mode,
                    precheck_notes=precheck_notes,
                    skipped_metrics=metrics["skipped_metrics"],
                    injuries=injuries,
                    goal=goal,
                    body_weight_kg=body_weight_kg,
                    vlm_observations=vlm_observations,
                )
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_render = pool.submit(_do_render)
            fut_diag = pool.submit(_do_diagnose)
            rendered = fut_render.result()
            diagnosis = fut_diag.result()

        # 渲染可能耗时较长：写库前再确认未被取消，避免覆盖已删除任务
        _ensure_task_alive(task_id)
        # Per-frame v only needed for HUD burn-in; drop before persist.
        metrics.pop("frame_v_mps", None)
        metrics.pop("frame_a_mps2", None)

        with Session(engine) as session:
            task = session.get(FormCheckTask, task_id)
            if not task:
                raise TaskCancelled(task_id)
            task.status = "done"
            task.source_duration_sec = duration_sec or task.source_duration_sec
            task.rendered_video_url = rendered["rendered_video_url"]
            task.keyframes_json = rendered["keyframes"]
            task.pose_summary_json = analyzed["pose_summary"]
            task.metrics_json = metrics
            task.precheck_level = visual["level"]
            task.precheck_notes = precheck_notes
            task.ai_diagnosis_json = diagnosis
            task.elapsed_ms = int((time.time() - started) * 1000)
            task.completed_at = utcnow()
            task.error_code = None
            task.error_message = None
            session.add(task)
            session.commit()
        _report_progress(task_id, 100, "分析完成")
    except TaskCancelled:
        log.info("form check job cancelled mid-run: %s", task_id)
        return
    except TimeoutError:
        _fail(task_id, user_id, "timeout", "分析超时，请稍后重试", refund=True, started=started)
    except Exception as exc:  # noqa: BLE001
        log.exception("form check job failed: %s", task_id)
        _fail(
            task_id,
            user_id,
            "analyze_failed",
            "分析失败，请换一段更清晰的侧拍视频",
            refund=True,
            started=started,
        )
        del exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        if user_id:
            release_user_lock(user_id)
        if time.time() - started > 2:
            clear_progress(task_id)


def _run_coro(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _ensure_task_alive(task_id: str) -> None:
    with Session(engine) as session:
        if session.get(FormCheckTask, task_id) is None:
            raise TaskCancelled(task_id)


def _report_progress(task_id: str, pct: int, label: str) -> None:
    _ensure_task_alive(task_id)
    set_progress(task_id, {"pct": int(pct), "stage_label": label, "queue_pos": 0})


def _save_duration(task_id: str, duration_sec: float) -> None:
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            raise TaskCancelled(task_id)
        task.source_duration_sec = float(duration_sec)
        session.add(task)
        session.commit()


def task_mode(task_id: str) -> str:
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            raise TaskCancelled(task_id)
        return task.exercise_mode


def _check_timeout(started: float) -> None:
    if time.time() - started > JOB_TIMEOUT_SEC:
        raise TimeoutError("form check timeout")


def _reject(task_id: str, user_id: int, visual: dict, *, started: float) -> None:
    notes = list(visual.get("notes") or ["这段视频暂时没法分析，请按侧身全身重新拍"])
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            return
        task.status = "rejected"
        task.precheck_level = "red"
        task.precheck_notes = notes
        task.error_code = "precheck_red"
        task.error_message = notes[0]
        task.elapsed_ms = int((time.time() - started) * 1000)
        task.completed_at = utcnow()
        consumed = task.quota_consumed
        session.add(task)
        session.commit()
    if consumed:
        refund_quota(user_id)
    set_progress(task_id, {"pct": 100, "stage_label": notes[0], "queue_pos": 0})


def _fail(task_id: str, user_id: int, code: str, message: str, *, refund: bool, started: float) -> None:
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            return
        task.status = "failed"
        task.error_code = code
        task.error_message = message
        task.elapsed_ms = int((time.time() - started) * 1000)
        task.completed_at = utcnow()
        consumed = task.quota_consumed
        session.add(task)
        session.commit()
    if refund and consumed:
        refund_quota(user_id)
    set_progress(task_id, {"pct": 100, "stage_label": message, "queue_pos": 0})

"""End-to-end FormCheck job: probe, precheck, analyze, then progressive render∥diagnose.

After CV metrics (+ early keyframes) are ready, status flips to ``rendering`` so the
client can read conclusions while 720p encode continues. Diagnosis patches the same
row when it finishes; video URL lands on ``done``. Render failure keeps metrics /
diagnosis and still finishes as ``done`` without a replay URL.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

from app.config import settings
from app.db import engine
from app.form_check.diagnosis import diagnose_form_check, fallback_diagnosis
from app.form_check.engine import (
    analyze_track,
    extract_pose_series,
    resolve_track_series,
    sample_pose_uniform,
)
from app.form_check.limits import (
    clear_progress,
    get_progress,
    refund_quota,
    release_user_lock,
    set_progress,
)
from app.form_check.models import FormCheckTask
from app.form_check.precheck import (
    VALID_CAMERA_VIEWS,
    hard_limit_error,
    probe_video,
    refine_precheck_for_plate_track,
    reject_if_too_few_reps,
    visual_precheck,
)
from app.form_check.preprocess import maybe_proxy_video
from app.form_check.renderer import export_form_check_keyframes, render_form_check_video
from app.form_check.storage_ext import delete_object, download_to_temp, object_size
from app.form_check.vlm_observer import observe_posture_keyframes
from app.models import Profile, utcnow

RENDER_FAIL_NOTE = "回放视频生成失败，已保留动作数据与教练结论"

log = logging.getLogger("gym.form_check")
JOB_TIMEOUT_SEC = 120


class TaskCancelled(Exception):
    """任务在 Worker 跑到一半时被 DELETE 掉。"""


def run_form_check_job(task_id: str) -> None:
    started = time.time()
    user_id = 0
    timing: dict[str, float] = {}
    prog_lock = threading.Lock()
    prog_state = {"pct": 0}

    def _report_monotonic(pct: int, label: str) -> None:
        with prog_lock:
            clamped = max(prog_state["pct"], min(100, int(pct)))
            prog_state["pct"] = clamped
        _report_progress(task_id, clamped, label)

    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            return
        user_id = task.user_id
        task.status = "running"
        session.add(task)
        session.commit()
    # Worker 接手后强制 queue_pos=0；进度从预处理 5% 起递进
    _report_monotonic(5, "正在预处理视频")

    tmp: Path | None = None
    proxy: Path | None = None
    prefix: str | None = None
    early_keyframes: list[dict[str, Any]] = []
    try:
        with Session(engine) as session:
            task = session.get(FormCheckTask, task_id)
            if not task:
                return
            key = task.source_object_key
            declared_view = (task.camera_view or "").strip() or None
            if declared_view not in VALID_CAMERA_VIEWS:
                declared_view = None
            skip_mismatch = bool(getattr(task, "skip_mismatch_check", False))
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
        work_path, probe, preprocess_ms = maybe_proxy_video(tmp, probe)
        timing["preprocess_ms"] = preprocess_ms
        if work_path != tmp:
            proxy = work_path

        # Early uniform 12～16-frame precheck (subject + strong cross-mode) before full CV.
        _report_monotonic(15, "正在预检画面")
        mode = task_mode(task_id)
        t_pre = time.perf_counter()
        early = sample_pose_uniform(str(work_path), n_frames=14, exercise_mode=mode)
        visual = visual_precheck(
            early["frames"],
            fps=float(early["fps"]),
            raw_frames=early.get("raw_frames"),
            exercise_mode=mode,
            camera_view=declared_view,
            skip_mismatch_check=skip_mismatch,
        )
        timing["precheck_ms"] = (time.perf_counter() - t_pre) * 1000.0
        if visual["level"] == "needs_confirm":
            _needs_confirm(task_id, user_id, visual, started=started)
            return
        if visual["level"] == "red":
            _reject(task_id, user_id, visual, started=started)
            return

        _report_monotonic(20, "正在识别动作轨迹 · 20%")
        t_pose = time.perf_counter()
        pose = extract_pose_series(
            str(work_path),
            exercise_mode=mode,
            on_progress=lambda pct, label: _report_monotonic(pct, label),
            keep_raw_frames=False,
        )
        timing["pose_ms"] = (time.perf_counter() - t_pose) * 1000.0
        frames = pose["frames"]
        # Re-run soft visual notes on full series (mismatch already gated).
        visual_full = visual_precheck(
            frames,
            fps=float(pose["fps"]),
            raw_frames=pose.get("shake_frames"),
            exercise_mode=mode,
            camera_view=declared_view,
            skip_mismatch_check=True,
        )
        if visual_full["level"] == "red":
            _reject(task_id, user_id, visual_full, started=started)
            return
        # Keep early conflict-free view; merge softer yellow notes from full pass.
        visual = visual_full

        # Declared camera_view is the sole truth for OverlayPolicy + metric routing.
        camera_view = declared_view or str(visual.get("camera_view") or "side")
        visual["camera_view"] = camera_view
        xs, ys, track_name, used_plate, plate_meta = resolve_track_series(
            str(work_path),
            frames,
            mode,
            raw_frames=None,
            fps=float(pose["fps"]),
        )
        visual = refine_precheck_for_plate_track(
            visual,
            used_plate=used_plate,
            plate_meta=plate_meta,
            exercise_mode=mode,
            declared_camera_view=declared_view,
        )
        camera_view = str(visual.get("camera_view") or camera_view)
        _report_monotonic(65, "正在计算次数与速度")
        analyzed = analyze_track(
            ys,
            xs,
            fps=float(pose["fps"]),
            mode=mode,
            frames=frames,
            track_name=track_name,
            camera_view=camera_view,
            # Squat always trims walk-in/unrack; bar lifts also trim when plate locks.
            trim_unrack=used_plate or mode in {"squat", "deadlift", "bench"},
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
        _report_monotonic(66, "正在导出关键帧 · 66%")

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

        # Persist metrics + early keyframes so the client can read while encode runs.
        # Keep frame_v for HUD burn-in during full render; strip only before final write.
        metrics_persist = {k: v for k, v in metrics.items() if k not in {"frame_v_mps", "frame_a_mps2"}}
        early_keyframes = export_form_check_keyframes(
            video_path=str(work_path),
            frames=frames,
            metrics=metrics,
            fps=float(pose["fps"]),
            theme=theme,
            exercise_name=exercise_name,
            weight_kg=weight_kg,
            object_prefix=prefix,
        )
        _persist_rendering(
            task_id,
            metrics=metrics_persist,
            keyframes=early_keyframes,
            pose_summary=analyzed["pose_summary"],
            precheck_level=str(visual["level"]),
            precheck_notes=precheck_notes,
            duration_sec=duration_sec,
            diagnosis=None,
            started=started,
        )
        _report_monotonic(68, "结论已出，正在烧录回放 · 68%")

        def _do_render() -> dict[str, Any] | None:
            t0 = time.perf_counter()
            try:
                out = render_form_check_video(
                    video_path=str(work_path),
                    frames=frames,
                    metrics=metrics,
                    fps=float(pose["fps"]),
                    theme=theme,
                    exercise_name=exercise_name,
                    weight_kg=weight_kg,
                    object_prefix=prefix,
                    on_progress=lambda pct, label: _report_monotonic(pct, label),
                )
                # 防止在 FFmpeg 编码末尾任务被 DELETE 后把 replay.mp4 重新写回磁盘/S3 留成孤儿
                try:
                    _ensure_task_alive(task_id)
                except TaskCancelled:
                    _cleanup_rendered_artifacts(prefix, (out or {}).get("keyframes") or [])
                    raise
                return out
            except TaskCancelled:
                raise
            except Exception:  # noqa: BLE001
                log.exception("form_check render failed task=%s", task_id)
                return None
            finally:
                timing["render_ms"] = (time.perf_counter() - t0) * 1000.0

        def _do_diagnose() -> dict[str, Any]:
            t0 = time.perf_counter()
            try:
                vlm_observations = observe_posture_keyframes(
                    None,
                    metrics.get("reps") or [],
                    exercise_name=exercise_name,
                    video_path=str(work_path),
                )
                return _run_coro(
                    diagnose_form_check(
                        metrics=metrics_persist,
                        weight_kg=weight_kg,
                        exercise_name=exercise_name_diag,
                        exercise_mode=exercise_mode,
                        precheck_notes=precheck_notes,
                        skipped_metrics=metrics_persist["skipped_metrics"],
                        injuries=injuries,
                        goal=goal,
                        body_weight_kg=body_weight_kg,
                        vlm_observations=vlm_observations,
                    )
                )
            except Exception:  # noqa: BLE001
                log.exception("form_check diagnose failed task=%s", task_id)
                return fallback_diagnosis(metrics_persist, weight_kg=weight_kg, notes=[])
            finally:
                timing["diag_ms"] = (time.perf_counter() - t0) * 1000.0

        diagnosis: dict[str, Any] | None = None
        rendered: dict[str, Any] | None = None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_render = pool.submit(_do_render)
            fut_diag = pool.submit(_do_diagnose)
            pending = {fut_render, fut_diag}
            while pending:
                done, pending = concurrent.futures.wait(
                    pending,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for fut in done:
                    if fut is fut_diag:
                        diagnosis = fut.result()
                        _patch_diagnosis(task_id, diagnosis)
                        _report_monotonic(72, "教练结论已就绪，继续烧录回放")
                    else:
                        rendered = fut.result()

        if diagnosis is None:
            diagnosis = fallback_diagnosis(metrics_persist, weight_kg=weight_kg, notes=[])

        _ensure_task_alive(task_id)
        elapsed_ms = int((time.time() - started) * 1000)
        timing["total_ms"] = float(elapsed_ms)
        log.info(
            "form_check timing task=%s preprocess_ms=%.0f precheck_ms=%.0f pose_ms=%.0f render_ms=%.0f diag_ms=%.0f total_ms=%.0f view=%s mode=%s render_ok=%s",
            task_id,
            timing.get("preprocess_ms", 0),
            timing.get("precheck_ms", 0),
            timing.get("pose_ms", 0),
            timing.get("render_ms", 0),
            timing.get("diag_ms", 0),
            timing.get("total_ms", 0),
            camera_view,
            mode,
            bool(rendered and rendered.get("rendered_video_url")),
        )

        final_notes = list(precheck_notes)
        video_url = None
        keyframes = early_keyframes
        if rendered and rendered.get("rendered_video_url"):
            video_url = rendered["rendered_video_url"]
            if rendered.get("keyframes"):
                keyframes = rendered["keyframes"]
        else:
            if RENDER_FAIL_NOTE not in final_notes:
                final_notes.append(RENDER_FAIL_NOTE)

        _persist_done(
            task_id,
            metrics=metrics_persist,
            keyframes=keyframes,
            pose_summary=analyzed["pose_summary"],
            precheck_level=str(visual["level"]),
            precheck_notes=final_notes,
            duration_sec=duration_sec,
            diagnosis=diagnosis,
            rendered_video_url=video_url,
            elapsed_ms=elapsed_ms,
        )
        _report_monotonic(100, "分析完成")
    except TaskCancelled:
        if prefix:
            _cleanup_rendered_artifacts(prefix, early_keyframes)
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
        if proxy is not None and proxy != tmp:
            try:
                proxy.unlink(missing_ok=True)
            except OSError:
                log.warning("form_check proxy cleanup failed: %s", proxy)
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                log.warning("form_check temp cleanup failed: %s", tmp)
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


def _cleanup_rendered_artifacts(prefix: str, keyframes: list[dict[str, Any]] | None = None) -> None:
    """Best-effort remove rendered replay/keyframes when a task was cancelled mid-run."""
    delete_object(f"{prefix}/replay.mp4")
    seen: set[str] = set()
    for kf in keyframes or []:
        label = str((kf or {}).get("label") or "").strip()
        if label:
            key = f"{prefix}/kf_{label}.jpg"
            if key not in seen:
                seen.add(key)
                delete_object(key)


def _report_progress(task_id: str, pct: int, label: str) -> None:
    _ensure_task_alive(task_id)
    # Running tasks always expose queue_pos=0 (never fall back via falsy `or`).
    set_progress(
        task_id,
        {
            "pct": int(pct),
            "stage_label": label,
            "queue_pos": 0,
            "updated_at": int(time.time()),
        },
    )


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


def _needs_confirm(task_id: str, user_id: int, visual: dict, *, started: float) -> None:
    """Pause for cross-mode confirm: keep source, no render/LLM, release lock, refund quota."""
    reason = str(visual.get("suggested_reason") or (visual.get("notes") or ["请确认动作模式"])[0])
    suggested = visual.get("suggested_mode")
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            return
        task.status = "needs_confirm"
        task.precheck_level = "yellow"
        task.precheck_notes = list(visual.get("notes") or [reason])
        task.suggested_mode = str(suggested) if suggested else None
        task.suggested_reason = reason
        task.error_code = None
        task.error_message = None
        task.elapsed_ms = int((time.time() - started) * 1000)
        task.completed_at = None
        consumed = task.quota_consumed
        if consumed:
            task.quota_consumed = False
        session.add(task)
        session.commit()
    if consumed:
        refund_quota(user_id)
    # Release lock so user can confirm or start another upload; progress stays readable.
    release_user_lock(user_id)
    set_progress(
        task_id,
        {"pct": 100, "stage_label": reason, "queue_pos": 0},
    )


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
        task.suggested_mode = None
        task.suggested_reason = None
        consumed = bool(task.quota_consumed)
        if consumed:
            task.quota_consumed = False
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
        # Progressive path already published metrics — don't wipe them on late failure.
        if task.status == "rendering" and task.metrics_json:
            notes = list(task.precheck_notes or [])
            if RENDER_FAIL_NOTE not in notes:
                notes.append(RENDER_FAIL_NOTE)
            task.status = "done"
            task.precheck_notes = notes
            task.error_code = None
            task.error_message = None
            task.elapsed_ms = int((time.time() - started) * 1000)
            task.completed_at = utcnow()
            if not task.ai_diagnosis_json:
                task.ai_diagnosis_json = fallback_diagnosis(
                    dict(task.metrics_json or {}),
                    weight_kg=task.weight_kg,
                    notes=[],
                )
            session.add(task)
            session.commit()
            set_progress(task_id, {"pct": 100, "stage_label": "分析完成", "queue_pos": 0})
            return
        task.status = "failed"
        task.error_code = code
        task.error_message = message
        task.elapsed_ms = int((time.time() - started) * 1000)
        task.completed_at = utcnow()
        consumed = bool(task.quota_consumed)
        if refund and consumed:
            task.quota_consumed = False
        session.add(task)
        session.commit()
    if refund and consumed:
        refund_quota(user_id)
    set_progress(task_id, {"pct": 100, "stage_label": message, "queue_pos": 0})


def reap_orphan_form_check_tasks(*, max_age_sec: int = 300) -> int:
    """Recover tasks stranded in running/rendering after a worker crash or restart.

    Also garbage-collects abandoned ``uploading`` rows older than 10 minutes.
    When ``max_age_sec > 0``, tasks with a fresh progress heartbeat (<120s) are
    spared so long-queued tasks that just started running are never mis-reaped.
    """
    cutoff = utcnow() - timedelta(seconds=max(0, int(max_age_sec)))
    uploading_cutoff = utcnow() - timedelta(seconds=max(600, int(max_age_sec)))
    heartbeat_window = min(max(30, int(max_age_sec)), 120) if max_age_sec > 0 else 0
    now_ts = time.time()
    reaped = 0
    cleaned_uploading = 0
    refund_users: list[tuple[int, str]] = []
    with Session(engine) as session:
        stmt = select(FormCheckTask).where(col(FormCheckTask.status).in_(["running", "rendering"]))
        if max_age_sec > 0:
            stmt = stmt.where(FormCheckTask.created_at <= cutoff)
        rows = session.exec(stmt).all()
        for task in rows:
            if heartbeat_window > 0:
                prog = get_progress(task.id) or {}
                updated_at = prog.get("updated_at")
                if isinstance(updated_at, (int, float)) and (now_ts - float(updated_at)) < heartbeat_window:
                    continue
            reaped += 1
            if task.status == "rendering" and task.metrics_json:
                notes = list(task.precheck_notes or [])
                if RENDER_FAIL_NOTE not in notes:
                    notes.append(RENDER_FAIL_NOTE)
                task.status = "done"
                task.precheck_notes = notes
                task.error_code = None
                task.error_message = None
                task.completed_at = utcnow()
                if not task.ai_diagnosis_json:
                    task.ai_diagnosis_json = fallback_diagnosis(
                        dict(task.metrics_json or {}),
                        weight_kg=task.weight_kg,
                        notes=[],
                    )
                session.add(task)
                refund_users.append((task.user_id, ""))
                clear_progress(task.id)
                continue
            consumed = bool(task.quota_consumed)
            if consumed:
                task.quota_consumed = False
            task.status = "failed"
            task.error_code = "worker_interrupted"
            task.error_message = "分析服务重启导致任务中断，本次额度已退还，请重新上传"
            task.completed_at = utcnow()
            session.add(task)
            refund_users.append((task.user_id, "refund" if consumed else ""))
            clear_progress(task.id)

        stale_uploads = session.exec(
            select(FormCheckTask).where(
                FormCheckTask.status == "uploading",
                FormCheckTask.created_at <= uploading_cutoff,
            )
        ).all()
        for dead in stale_uploads:
            cleaned_uploading += 1
            delete_object(dead.source_object_key)
            clear_progress(dead.id)
            session.delete(dead)

        if reaped or cleaned_uploading:
            session.commit()
    for uid, action in refund_users:
        if action == "refund":
            refund_quota(uid)
        release_user_lock(uid)
    return reaped


def _persist_rendering(
    task_id: str,
    *,
    metrics: dict[str, Any],
    keyframes: list[dict[str, Any]],
    pose_summary: dict[str, Any] | None,
    precheck_level: str,
    precheck_notes: list[str],
    duration_sec: float,
    diagnosis: dict[str, Any] | None,
    started: float,
) -> None:
    """Flip to ``rendering`` so metrics / keyframes (and optional diagnosis) are readable."""
    _ensure_task_alive(task_id)
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            raise TaskCancelled(task_id)
        task.status = "rendering"
        task.metrics_json = metrics
        task.keyframes_json = keyframes
        task.pose_summary_json = pose_summary
        task.precheck_level = precheck_level
        task.precheck_notes = list(precheck_notes)
        if duration_sec:
            task.source_duration_sec = float(duration_sec)
        if diagnosis is not None:
            task.ai_diagnosis_json = diagnosis
        task.error_code = None
        task.error_message = None
        task.suggested_mode = None
        task.suggested_reason = None
        task.completed_at = None
        task.elapsed_ms = int((time.time() - started) * 1000)
        session.add(task)
        session.commit()


def _patch_diagnosis(task_id: str, diagnosis: dict[str, Any]) -> None:
    """Patch AI diagnosis onto an in-flight ``rendering`` row without touching video fields."""
    try:
        _ensure_task_alive(task_id)
    except TaskCancelled:
        return
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task or task.status not in {"rendering", "running"}:
            return
        task.ai_diagnosis_json = diagnosis
        session.add(task)
        session.commit()


def _persist_done(
    task_id: str,
    *,
    metrics: dict[str, Any],
    keyframes: list[dict[str, Any]],
    pose_summary: dict[str, Any] | None,
    precheck_level: str,
    precheck_notes: list[str],
    duration_sec: float,
    diagnosis: dict[str, Any],
    rendered_video_url: str | None,
    elapsed_ms: int,
) -> None:
    _ensure_task_alive(task_id)
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        if not task:
            raise TaskCancelled(task_id)
        task.status = "done"
        task.source_duration_sec = duration_sec or task.source_duration_sec
        task.rendered_video_url = rendered_video_url
        task.keyframes_json = keyframes
        task.pose_summary_json = pose_summary
        task.metrics_json = metrics
        task.precheck_level = precheck_level
        task.precheck_notes = list(precheck_notes)
        task.ai_diagnosis_json = diagnosis
        task.elapsed_ms = elapsed_ms
        task.completed_at = utcnow()
        task.error_code = None
        task.error_message = None
        task.suggested_mode = None
        task.suggested_reason = None
        session.add(task)
        session.commit()

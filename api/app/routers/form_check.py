from __future__ import annotations

import math
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlmodel import Session, col, func, select

from app.auth import User, require_user
from app.config import settings
from app.db import get_session
from app.form_check.enqueue import enqueue_form_check
from app.form_check.limits import (
    acquire_user_lock,
    clear_progress,
    consume_quota,
    get_progress,
    queue_limit,
    quota_left,
    refund_quota,
    release_user_lock,
    set_progress,
)
from app.form_check.models import FormCheckTask
from app.form_check.precheck import (
    CLIENT_MAX_DURATION_SEC,
    CLIENT_MIN_DURATION_SEC,
    hard_limit_error,
)
from app.form_check.renderer import normalize_theme
from app.form_check.storage_ext import (
    create_presigned_put_url,
    delete_object,
    object_exists,
    object_size_or_none,
    storage_backend,
    write_object_async_stream,
)
from app.models import utcnow
from app.time_utils import utc_iso

router = APIRouter(prefix="/api/form-check", tags=["form-check"])

MODES = {"squat", "deadlift", "bench", "lat_pulldown"}
CAMERA_VIEWS = {"side", "oblique", "front", "back"}
# 进行中：已扣额度、可退还；needs_confirm 在暂停时已退还，删除时不再退。
# rendering = 指标/诊断已可见、720p 仍在烧录（仍占并发锁，删除可退额度）。
ACTIVE = {"uploading", "queued", "running", "rendering"}
TERMINAL_PCT = {"done", "rejected", "failed", "needs_confirm"}
MAX_WEIGHT_KG = 600.0
# 上传超时 120s 后仍停留在 uploading 且无排队/运行任务的记录，可视作断传僵尸并自动清理重获锁
STALE_UPLOADING_RECLAIM_SEC = 125
STALE_UPLOADING_GC_SEC = 600


class UploadIntentIn(BaseModel):
    exercise_mode: str
    exercise_name: Optional[str] = None
    exercise_id: Optional[str] = None
    weight_kg: Optional[float] = None
    theme: Optional[str] = None
    camera_view: Optional[Literal["side", "oblique", "front", "back"]] = None
    filename: str = "clip.mp4"
    file_size: int = Field(ge=1)
    duration_sec: float
    content_type: str = "video/mp4"


class ConfirmIn(BaseModel):
    exercise_mode: str
    exercise_name: Optional[str] = None
    camera_view: Optional[Literal["side", "oblique", "front", "back"]] = None
    skip_mismatch_check: bool = True


def _owned(session: Session, task_id: str, user_id: int) -> FormCheckTask:
    task = session.get(FormCheckTask, task_id)
    if not task or task.user_id != user_id:
        raise HTTPException(status_code=404, detail="分析记录不存在")
    return task


def _queue_pos(session: Session, task: FormCheckTask) -> int:
    """前方排队数：排除当前任务本身；running/rendering 恒为 0。"""
    if task.status in {"running", "rendering"}:
        return 0
    if task.status != "queued":
        return 0
    n = session.exec(
        select(func.count()).select_from(FormCheckTask).where(
            FormCheckTask.status == "queued",
            FormCheckTask.id != task.id,
            FormCheckTask.created_at <= task.created_at,
        )
    ).one()
    return int(n or 0)


def _pending_count(session: Session) -> int:
    n = session.exec(
        select(func.count()).select_from(FormCheckTask).where(
            col(FormCheckTask.status).in_(["queued", "running", "rendering"])
        )
    ).one()
    return int(n or 0)


def _progress_pct(task: FormCheckTask, progress: dict[str, Any]) -> int:
    if "pct" in progress and progress.get("pct") is not None:
        return int(progress["pct"])
    if task.status in TERMINAL_PCT:
        return 100
    return 0


def _progress_queue_pos(session: Session, task: FormCheckTask, progress: dict[str, Any]) -> int:
    # Critical: queue_pos=0 is falsy — must not use `or` fallback.
    if "queue_pos" in progress and progress.get("queue_pos") is not None:
        return int(progress["queue_pos"])
    if task.status in {"running", "rendering"}:
        return 0
    return _queue_pos(session, task)


def _task_out(session: Session, task: FormCheckTask, *, detail: bool = False) -> dict[str, Any]:
    progress = get_progress(task.id) or {}
    stage_fallback = {
        "uploading": "等待上传",
        "queued": "排队中",
        "running": "分析中",
        "rendering": "结论已出，正在生成回放",
        "done": "分析完成",
        "needs_confirm": task.suggested_reason or "请确认动作模式",
        "rejected": task.error_message or "请重新拍摄",
        "failed": task.error_message or "分析失败",
    }.get(task.status, "")
    payload: dict[str, Any] = {
        "id": task.id,
        "status": task.status,
        "exercise_mode": task.exercise_mode,
        "exercise_name": task.exercise_name,
        "exercise_id": task.exercise_id,
        "weight_kg": task.weight_kg,
        "theme": task.theme,
        "camera_view": task.camera_view,
        "source_duration_sec": task.source_duration_sec,
        "rendered_video_url": task.rendered_video_url,
        "precheck_level": task.precheck_level,
        "precheck_notes": task.precheck_notes or [],
        "error_code": task.error_code,
        "error_message": task.error_message,
        "elapsed_ms": task.elapsed_ms,
        "created_at": utc_iso(task.created_at),
        "completed_at": utc_iso(task.completed_at),
        "suggested_mode": task.suggested_mode,
        "suggested_reason": task.suggested_reason,
        "progress": {
            "pct": _progress_pct(task, progress),
            "stage_label": progress.get("stage_label") or stage_fallback,
            "queue_pos": _progress_queue_pos(session, task, progress),
        },
    }
    if detail:
        # status=rendering：指标/诊断/关键帧已落库，与 Redis progress 一并返回。
        payload.update(
            {
                "keyframes": task.keyframes_json or [],
                "metrics": task.metrics_json or {},
                "diagnosis": task.ai_diagnosis_json,
            }
        )
    return payload


def _has_live_blocking_task(session: Session, user_id: int) -> bool:
    """True when user has a queued/running/rendering task or a fresh (<125s) uploading task."""
    live_running = session.exec(
        select(func.count())
        .select_from(FormCheckTask)
        .where(
            FormCheckTask.user_id == user_id,
            col(FormCheckTask.status).in_(["queued", "running", "rendering"]),
        )
    ).one()
    if int(live_running or 0) > 0:
        return True
    fresh_cutoff = utcnow() - timedelta(seconds=STALE_UPLOADING_RECLAIM_SEC)
    fresh_uploading = session.exec(
        select(func.count())
        .select_from(FormCheckTask)
        .where(
            FormCheckTask.user_id == user_id,
            FormCheckTask.status == "uploading",
            FormCheckTask.created_at > fresh_cutoff,
        )
    ).one()
    return int(fresh_uploading or 0) > 0


def _cleanup_stale_uploading(session: Session, user_id: int, *, older_than_sec: int) -> int:
    """Remove abandoned uploading rows older than ``older_than_sec`` for this user."""
    cutoff = utcnow() - timedelta(seconds=max(1, int(older_than_sec)))
    rows = session.exec(
        select(FormCheckTask).where(
            FormCheckTask.user_id == user_id,
            FormCheckTask.status == "uploading",
            FormCheckTask.created_at <= cutoff,
        )
    ).all()
    if not rows:
        return 0
    for row in rows:
        delete_object(row.source_object_key)
        clear_progress(row.id)
        session.delete(row)
    session.commit()
    return len(rows)


@router.post("/upload-intent")
def upload_intent(
    body: UploadIntentIn,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    if body.exercise_mode not in MODES:
        raise HTTPException(status_code=400, detail="请选择深蹲、硬拉、卧推或高位下拉")
    declared_view = (body.camera_view or "").strip() or None
    if declared_view is not None and declared_view not in CAMERA_VIEWS:
        raise HTTPException(status_code=400, detail="请选择侧面、斜侧、正面或背面视角")
    weight_kg: float | None = None
    if body.weight_kg is not None:
        if not math.isfinite(body.weight_kg) or body.weight_kg <= 0 or body.weight_kg > MAX_WEIGHT_KG:
            raise HTTPException(status_code=400, detail="负重请填写 0～600kg 之间的有效数字")
        weight_kg = round(float(body.weight_kg), 2)
    if body.duration_sec < CLIENT_MIN_DURATION_SEC:
        raise HTTPException(status_code=400, detail="视频太短，请拍完整的一组动作")
    if body.duration_sec > CLIENT_MAX_DURATION_SEC:
        raise HTTPException(status_code=400, detail="视频超过 1 分钟，请裁到这一组动作再上传")
    err = hard_limit_error(
        duration_sec=None,
        size_bytes=body.file_size,
        filename=body.filename,
        max_bytes=int(settings.form_check_intent_max_bytes),
    )
    if err:
        raise HTTPException(status_code=400, detail=err[1])
    if _pending_count(session) > queue_limit():
        raise HTTPException(status_code=429, detail="当前分析高峰，请 2 分钟后再试")
    if quota_left(user.id) <= 0:
        raise HTTPException(status_code=429, detail="今天的分析次数已用完，明天再来")
    # 顺手清理该用户超过 10 分钟的废弃 uploading 记录，防历史列表残留僵尸条
    _cleanup_stale_uploading(session, user.id, older_than_sec=STALE_UPLOADING_GC_SEC)
    if not acquire_user_lock(user.id):
        # 仅在无排队/运行中任务且确实存在已超时的陈旧 uploading 断传记录时，自动清理并重获锁
        if not _has_live_blocking_task(session, user.id) and _cleanup_stale_uploading(
            session, user.id, older_than_sec=STALE_UPLOADING_RECLAIM_SEC
        ):
            release_user_lock(user.id)
            if not acquire_user_lock(user.id):
                raise HTTPException(status_code=429, detail="你有一条分析还在进行，请等它完成")
        else:
            raise HTTPException(status_code=429, detail="你有一条分析还在进行，请等它完成")

    suffix = Path(body.filename).suffix.lower() or ".mp4"
    try:
        task = FormCheckTask(
            user_id=user.id,
            status="uploading",
            exercise_mode=body.exercise_mode,
            exercise_name=(body.exercise_name or "").strip() or None,
            exercise_id=(body.exercise_id or "").strip() or None,
            weight_kg=weight_kg,
            theme=normalize_theme(body.theme),
            camera_view=declared_view,
            upload_token=secrets.token_urlsafe(24),
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task.source_object_key = f"form-check/raw/{user.id}/{task.id}/source{suffix}"
        session.add(task)
        session.commit()

        signed = create_presigned_put_url(
            task.source_object_key,
            content_type=body.content_type or "video/mp4",
            upload_token=task.upload_token,
        )
    except Exception:
        release_user_lock(user.id)
        raise
    return {
        "task_id": task.id,
        "upload_url": signed["upload_url"],
        "upload_headers": signed["upload_headers"],
        "quota_left": quota_left(user.id),
    }


@router.put("/local-upload/{token}")
async def local_upload(token: str, request: Request, session: Session = Depends(get_session)):
    if storage_backend() != "local":
        raise HTTPException(status_code=404, detail="当前存储模式不支持本地直传")
    task = session.exec(select(FormCheckTask).where(FormCheckTask.upload_token == token)).first()
    if not task or task.status != "uploading":
        raise HTTPException(status_code=404, detail="上传凭证无效或已过期")

    max_bytes = int(settings.form_check_max_bytes)
    try:
        written = await write_object_async_stream(
            task.source_object_key,
            request.stream(),
            max_bytes=max_bytes,
        )
    except ValueError as exc:
        delete_object(task.source_object_key)
        raise HTTPException(status_code=400, detail="视频超过 310MB，请先压缩或裁短后再传") from exc
    return {"ok": True, "bytes": written}


@router.post("/tasks/{task_id}/submit")
def submit_task(
    task_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    task = _owned(session, task_id, user.id)
    if task.status != "uploading":
        raise HTTPException(status_code=400, detail="这条记录已经提交过了")
    actual_bytes = object_size_or_none(task.source_object_key)
    if actual_bytes is None:
        raise HTTPException(status_code=400, detail="还没有收到视频，请重新上传")
    max_bytes = int(settings.form_check_max_bytes)
    if actual_bytes <= 0 or actual_bytes > max_bytes:
        delete_object(task.source_object_key)
        task.status = "failed"
        task.error_code = "file_too_large" if actual_bytes > max_bytes else "empty_file"
        task.error_message = (
            "视频超过 310MB，请先压缩或裁短后再传"
            if actual_bytes > max_bytes
            else "视频文件为空，请重新上传"
        )
        task.completed_at = utcnow()
        session.add(task)
        session.commit()
        release_user_lock(user.id)
        raise HTTPException(status_code=400, detail=task.error_message)
    if _pending_count(session) > queue_limit():
        raise HTTPException(status_code=429, detail="当前分析高峰，请 2 分钟后再试")
    if not consume_quota(user.id):
        release_user_lock(user.id)
        raise HTTPException(status_code=429, detail="今天的分析次数已用完，明天再来")
    task.quota_consumed = True
    task.status = "queued"
    session.add(task)
    session.commit()
    pos = _queue_pos(session, task)
    set_progress(task.id, {"pct": 2, "stage_label": "排队中", "queue_pos": pos})
    try:
        enqueue_form_check(task.id)
    except Exception as exc:  # noqa: BLE001
        task.status = "failed"
        task.quota_consumed = False
        task.error_code = "queue_unavailable"
        task.error_message = "分析队列暂时不可用，请稍后重试"
        task.completed_at = utcnow()
        session.add(task)
        session.commit()
        refund_quota(user.id)
        release_user_lock(user.id)
        raise HTTPException(status_code=503, detail=task.error_message) from exc
    return {"task_id": task.id, "status": "queued", "queue_pos": pos, "quota_left": quota_left(user.id)}


@router.post("/tasks/{task_id}/confirm")
def confirm_task(
    task_id: str,
    body: ConfirmIn,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    """免重传继续：复用 source_object_key，切动作后重新入队。"""
    task = _owned(session, task_id, user.id)
    if task.status != "needs_confirm":
        raise HTTPException(status_code=400, detail="当前状态不需要确认动作")
    if body.exercise_mode not in MODES:
        raise HTTPException(status_code=400, detail="请选择深蹲、硬拉、卧推或高位下拉")
    declared_view = (body.camera_view or "").strip() or None
    if declared_view is not None and declared_view not in CAMERA_VIEWS:
        raise HTTPException(status_code=400, detail="请选择侧面、斜侧、正面或背面视角")
    if not object_exists(task.source_object_key):
        raise HTTPException(status_code=400, detail="原片已丢失，请重新上传")
    if _pending_count(session) > queue_limit():
        raise HTTPException(status_code=429, detail="当前分析高峰，请 2 分钟后再试")
    if quota_left(user.id) <= 0:
        raise HTTPException(status_code=429, detail="今天的分析次数已用完，明天再来")
    if not acquire_user_lock(user.id):
        raise HTTPException(status_code=429, detail="你有一条分析还在进行，请等它完成")
    if not consume_quota(user.id):
        release_user_lock(user.id)
        raise HTTPException(status_code=429, detail="今天的分析次数已用完，明天再来")

    task.exercise_mode = body.exercise_mode
    if body.exercise_name is not None:
        task.exercise_name = (body.exercise_name or "").strip() or None
    if body.camera_view is not None:
        task.camera_view = declared_view
    task.skip_mismatch_check = bool(body.skip_mismatch_check)
    task.suggested_mode = None
    task.suggested_reason = None
    task.precheck_level = None
    task.precheck_notes = []
    task.error_code = None
    task.error_message = None
    task.rendered_video_url = None
    task.keyframes_json = []
    task.pose_summary_json = {}
    task.metrics_json = {}
    task.ai_diagnosis_json = None
    task.elapsed_ms = None
    task.completed_at = None
    task.quota_consumed = True
    task.status = "queued"
    session.add(task)
    session.commit()
    pos = _queue_pos(session, task)
    clear_progress(task.id)
    set_progress(task.id, {"pct": 2, "stage_label": "排队中", "queue_pos": pos})
    try:
        enqueue_form_check(task.id)
    except Exception as exc:  # noqa: BLE001
        task.status = "failed"
        task.quota_consumed = False
        task.error_code = "queue_unavailable"
        task.error_message = "分析队列暂时不可用，请稍后重试"
        task.completed_at = utcnow()
        session.add(task)
        session.commit()
        refund_quota(user.id)
        release_user_lock(user.id)
        raise HTTPException(status_code=503, detail=task.error_message) from exc
    return {
        "task_id": task.id,
        "status": "queued",
        "queue_pos": pos,
        "quota_left": quota_left(user.id),
        "exercise_mode": task.exercise_mode,
    }


@router.get("/tasks")
def list_tasks(
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
):
    rows = session.exec(
        select(FormCheckTask)
        .where(FormCheckTask.user_id == user.id)
        .order_by(FormCheckTask.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return {"items": [_task_out(session, row) for row in rows], "limit": limit, "offset": offset}


@router.get("/tasks/{task_id}")
def get_task(
    task_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    task = _owned(session, task_id, user.id)
    return _task_out(session, task, detail=True)


def _keyframe_object_key(kf: dict[str, Any], prefix: str) -> str | None:
    url = str((kf or {}).get("url") or "").strip()
    if url.startswith("/static/"):
        return url[len("/static/") :]
    s3_base = (settings.s3_public_base_url or "").rstrip("/")
    if s3_base and url.startswith(s3_base + "/"):
        return url[len(s3_base) + 1 :]
    label = str((kf or {}).get("label") or "").strip()
    if label:
        return f"{prefix}/kf_{label}.jpg"
    return None


@router.delete("/tasks/{task_id}")
def delete_task(
    task_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    """随时取消/删除本人任务：任意状态均可；仅在无其它活跃任务或自身活跃时释放锁，防删历史记录误放运行中任务的锁。"""
    task = _owned(session, task_id, user.id)
    status = task.status
    consumed = bool(task.quota_consumed)
    prefix = f"form-check/{task.user_id}/{task.id}"
    delete_object(task.source_object_key)
    delete_object(f"{prefix}/replay.mp4")
    deleted_kf_keys: set[str] = set()
    for kf in task.keyframes_json or []:
        key = _keyframe_object_key(kf or {}, prefix)
        if key and key not in deleted_kf_keys:
            deleted_kf_keys.add(key)
            delete_object(key)
    session.delete(task)
    session.commit()

    has_other_active = bool(
        session.exec(
            select(func.count())
            .select_from(FormCheckTask)
            .where(
                FormCheckTask.user_id == user.id,
                col(FormCheckTask.status).in_(list(ACTIVE)),
            )
        ).one()
    )
    if status in ACTIVE or not has_other_active:
        release_user_lock(user.id)
    clear_progress(task_id)
    # needs_confirm 暂停时已退还额度（quota_consumed=False），此处不重复退还
    if status in ACTIVE and consumed:
        refund_quota(user.id)
    return {"ok": True}

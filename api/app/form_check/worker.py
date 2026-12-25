"""ARQ worker entry: `arq app.form_check.worker.WorkerSettings`.

Pipeline runs CV serially, flips ``status=rendering`` once metrics/keyframes are
persisted, then 720p render ∥ DeepSeek diagnosis so the client can read the
report while encode continues.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from arq.connections import RedisSettings

from app.config import settings
from app.form_check.pipeline import reap_orphan_form_check_tasks, run_form_check_job
from app.form_check.storage_ext import cleanup_stale_temp_files

log = logging.getLogger("gym.form_check")

_YOLO_DIR = Path(__file__).resolve().parents[2] / "data" / "ultralytics"
_YOLO_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("YOLO_CONFIG_DIR", str(_YOLO_DIR))


async def on_startup(ctx) -> None:  # noqa: ARG001
    try:
        removed = cleanup_stale_temp_files(max_age_sec=1800)
        reaped = reap_orphan_form_check_tasks(max_age_sec=0)
        if removed or reaped:
            log.info("form_check worker startup cleanup: temp=%d orphan_tasks=%d", removed, reaped)
    except Exception:  # noqa: BLE001
        log.exception("form_check worker startup cleanup failed")


async def analyze_form_check(ctx, task_id: str) -> None:  # noqa: ARG001
    # Run CPU-bound CV/render off the asyncio event loop so ARQ job_timeout stays effective.
    await asyncio.to_thread(run_form_check_job, task_id)


def _redis_settings() -> RedisSettings:
    url = (settings.redis_url or "redis://localhost:6379/0").strip()
    return RedisSettings.from_dsn(url)


class WorkerSettings:
    functions = [analyze_form_check]
    on_startup = on_startup
    job_timeout = 120
    max_jobs = 1
    redis_settings = _redis_settings()

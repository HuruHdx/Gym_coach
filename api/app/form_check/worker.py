"""ARQ worker entry: `arq app.form_check.worker.WorkerSettings`.

Pipeline runs CV serially, flips ``status=rendering`` once metrics/keyframes are
persisted, then 720p render ∥ DeepSeek diagnosis so the client can read the
report while encode continues.
"""

from __future__ import annotations

import os
from pathlib import Path

from arq.connections import RedisSettings

from app.config import settings
from app.form_check.pipeline import run_form_check_job

_YOLO_DIR = Path(__file__).resolve().parents[2] / "data" / "ultralytics"
_YOLO_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("YOLO_CONFIG_DIR", str(_YOLO_DIR))


async def analyze_form_check(ctx, task_id: str) -> None:  # noqa: ARG001
    run_form_check_job(task_id)


def _redis_settings() -> RedisSettings:
    url = (settings.redis_url or "redis://localhost:6379/0").strip()
    return RedisSettings.from_dsn(url)


class WorkerSettings:
    functions = [analyze_form_check]
    job_timeout = 120
    max_jobs = 1
    redis_settings = _redis_settings()

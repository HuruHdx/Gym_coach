"""Enqueue FormCheck jobs onto ARQ. Tests may monkeypatch this."""

from __future__ import annotations

import asyncio
import logging

from app.config import settings

log = logging.getLogger("gym.form_check")


def enqueue_form_check(task_id: str) -> None:
    url = (settings.redis_url or "").strip()
    if not url:
        raise RuntimeError("REDIS_URL 未配置，无法排队分析任务")
    asyncio.run(_enqueue(task_id, url))


async def _enqueue(task_id: str, url: str) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    redis = await create_pool(RedisSettings.from_dsn(url))
    try:
        await redis.enqueue_job(
            "analyze_form_check",
            task_id,
            _job_id=f"fc:{task_id}:{int(__import__('time').time())}",
        )
    finally:
        await redis.close()

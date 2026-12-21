"""公开、免鉴权的 App 元信息（版本检查等）。"""

from __future__ import annotations

from fastapi import APIRouter

from app.config import settings

router = APIRouter(prefix="/api/app", tags=["app"])


@router.get("/version")
def app_version():
    """原生壳启动时拉版本；不查库、不鉴权。"""
    return {
        "min_version": settings.app_min_version,
        "latest_version": settings.app_latest_version,
        "release_notes": settings.app_release_notes,
        "download_url": settings.app_download_url,
    }

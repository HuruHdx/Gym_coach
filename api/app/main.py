from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import engine, init_db
from app.exercises_catalog import ensure_loaded
from app.routers import (
    admin,
    admin_ai_ops,
    admin_studio,
    app_meta,
    auth,
    brain,
    catalog,
    form_check,
    plan,
    profile,
    training,
)

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    import logging

    if settings.app_token == "dev-token" or not (settings.jwt_secret or "").strip():
        logging.getLogger("gym.security").warning(
            "安全提醒：当前仍使用默认 app_token 或未配置 jwt_secret，生产/独立部署前请务必在 .env 中设置强随机密钥！"
        )
    init_db()
    ensure_loaded()
    try:
        from sqlmodel import Session

        from app.services import eval_run_service

        with Session(engine) as session:
            eval_run_service.reap_orphan_eval_runs(session)
    except Exception:
        import logging

        logging.getLogger("gym.eval").exception("reap orphan eval runs on startup failed")
    try:
        from app.form_check.pipeline import reap_orphan_form_check_tasks
        from app.form_check.storage_ext import cleanup_stale_temp_files

        cleanup_stale_temp_files(max_age_sec=3600)
        reap_orphan_form_check_tasks(max_age_sec=300)
    except Exception:
        import logging

        logging.getLogger("gym.form_check").exception("reap orphan form_check tasks on startup failed")
    yield
    from app.brain.llm import close_shared_async_client
    from app.brain.observability import shutdown_langfuse

    await close_shared_async_client()
    shutdown_langfuse()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

# 禁止 allow_origins=["*"] 与 allow_credentials=True 同时生效
origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
has_wildcard = not origins or "*" in origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=not has_wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(app_meta.router)
app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(brain.router)
app.include_router(training.router)
app.include_router(form_check.router)
app.include_router(catalog.router)
app.include_router(plan.router)
app.include_router(admin.router)
app.include_router(admin_ai_ops.router)
app.include_router(admin_studio.router)

# Exercise demo images (openGym / free-exercise-db); unused by UI this phase.
_exercises_dir = _STATIC_DIR / "exercises"
_exercises_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/exercises", StaticFiles(directory=str(_exercises_dir)), name="exercise_media")

_plans_dir = _STATIC_DIR / "plans"
_plans_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/plans", StaticFiles(directory=str(_plans_dir)), name="plan_media")
_studio_dir = _STATIC_DIR / "studio"
_studio_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/studio", StaticFiles(directory=str(_studio_dir)), name="studio_media")
_form_check_dir = _STATIC_DIR / "form-check"
_form_check_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/form-check", StaticFiles(directory=str(_form_check_dir)), name="form_check_media")


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm_provider": settings.llm_provider,
        "app": settings.app_name,
    }

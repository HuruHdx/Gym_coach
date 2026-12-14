from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import engine, init_db
from app.exercises_catalog import ensure_loaded
from app.routers import admin, admin_ai_ops, admin_studio, auth, brain, catalog, plan, profile, training

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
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
    yield
    from app.brain.observability import shutdown_langfuse

    shutdown_langfuse()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(brain.router)
app.include_router(training.router)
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


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm_provider": settings.llm_provider,
        "app": settings.app_name,
    }

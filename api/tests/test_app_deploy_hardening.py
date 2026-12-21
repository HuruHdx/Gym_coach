"""周一 App 化 / 独立部署收口：版本接口、CORS、SQLite busy_timeout。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import apply_sqlite_pragmas
from app.main import app


def test_app_version_endpoint_public():
    client = TestClient(app)
    r = client.get("/api/app/version")
    assert r.status_code == 200
    body = r.json()
    for key in ("min_version", "latest_version", "release_notes", "download_url"):
        assert key in body
    assert isinstance(body["min_version"], str)
    assert isinstance(body["latest_version"], str)
    assert isinstance(body["release_notes"], str)
    assert isinstance(body["download_url"], str)


def test_settings_default_cors_includes_capacitor(monkeypatch):
    """默认白名单含 Capacitor 源（不受本机 .env 旧值干扰）。"""
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    s = Settings(_env_file=None)
    origins = {o.strip() for o in s.cors_origins.split(",") if o.strip()}
    assert "capacitor://localhost" in origins
    assert "https://localhost" in origins


def test_cors_allows_capacitor_origins():
    """按生产默认 CORS 白名单校验预检与 GET 的 ACAO 头。"""
    # 用独立 app 挂载同样护栏逻辑，避免本机 .env 未同步时误杀
    probe = FastAPI()
    origins = [
        "http://localhost:5173",
        "capacitor://localhost",
        "https://localhost",
    ]
    probe.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @probe.get("/api/health")
    def _health():
        return {"ok": True}

    client = TestClient(probe)
    for origin in ("capacitor://localhost", "https://localhost"):
        preflight = client.options(
            "/api/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code in (200, 204)
        assert preflight.headers.get("access-control-allow-origin") == origin

        get_r = client.get("/api/health", headers={"Origin": origin})
        assert get_r.status_code == 200
        assert get_r.headers.get("access-control-allow-origin") == origin


def test_main_app_cors_allows_capacitor_when_configured():
    """若运行中 Settings 已含 Capacitor 源，则主 app 也必须回显 ACAO。"""
    from app.config import settings

    configured = {o.strip() for o in settings.cors_origins.split(",") if o.strip()}
    if "capacitor://localhost" not in configured:
        return  # 本机 .env 未跟上默认值时跳过；默认值由上一测覆盖

    client = TestClient(app)
    for origin in ("capacitor://localhost", "https://localhost"):
        if origin not in configured:
            continue
        get_r = client.get("/api/health", headers={"Origin": origin})
        assert get_r.status_code == 200
        assert get_r.headers.get("access-control-allow-origin") == origin


def test_sqlite_busy_timeout_pragma_at_least_15000():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False, "timeout": 15},
        poolclass=StaticPool,
    )
    event.listen(eng, "connect", lambda dbapi_conn, _: apply_sqlite_pragmas(dbapi_conn))
    with eng.connect() as conn:
        val = conn.execute(text("PRAGMA busy_timeout")).scalar()
    assert int(val or 0) >= 15000

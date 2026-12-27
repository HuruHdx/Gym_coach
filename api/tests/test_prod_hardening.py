"""上线前安全、并发、多租户、SSE 与存储加固专项单测（覆盖 docs/31 P0 / P1 / P2）。"""

from __future__ import annotations

import asyncio
import sys
import threading
import types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import cache
from app.auth import (
    AuthContext,
    bind_auth,
    decode_admin_token,
    issue_access_token,
    issue_admin_token,
    validate_password,
    verify_admin_password,
)
from app.brain.stream_events import JsonStringFieldStreamer, StreamEmitter
from app.config import settings
from app.db import get_session
from app.main import app, validate_production_security
from app.models import (
    Experience,
    Goal,
    Profile,
    ProfileHistory,
    TrainingSession,
    TrainingSetLog,
    User,
)
from app.routers import profile as profile_router
from app.services import insight_service, session_service, storage
from app.tenancy import set_current_user_id


def _mem_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


# ───────────────────────── P0-1 · 生产密钥启动强校验 & P2 /api/health ─────────────────────────


def test_prod_security_check_rejects_weak_secrets(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "app_token", "dev-token")
    monkeypatch.setattr(settings, "jwt_secret", "short")
    monkeypatch.setattr(settings, "admin_password", "")
    monkeypatch.setattr(settings, "cors_origins", "*")

    with pytest.raises(RuntimeError) as exc_info:
        validate_production_security()
    msg = str(exc_info.value)
    assert "APP_TOKEN" in msg
    assert "JWT_SECRET" in msg
    assert "ADMIN_PASSWORD" in msg
    assert "CORS_ORIGINS" in msg


def test_prod_security_check_passes_with_strong_config(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "app_token", "prod-strong-token-abc")
    monkeypatch.setattr(settings, "jwt_secret", "a" * 40)
    monkeypatch.setattr(settings, "admin_password", "super-secret-admin")
    monkeypatch.setattr(settings, "cors_origins", "https://coach.example.com,capacitor://localhost")

    validate_production_security()


def test_health_hides_llm_provider():
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "llm_provider" not in body


# ───────────────────────── P0-2 + P1-2 + P2 · Storage / OSS 加固 ─────────────────────────


def test_s3_client_uses_session_v4_virtual_and_caches(monkeypatch):
    captured: list[dict] = []

    class FakeSession:
        def client(self, service, **kwargs):
            captured.append({"service": service, **kwargs})
            return object()

    fake_boto3 = types.SimpleNamespace(session=types.SimpleNamespace(Session=FakeSession))
    fake_botocore_config = types.SimpleNamespace(
        Config=lambda **kwargs: types.SimpleNamespace(**kwargs)
    )
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setitem(sys.modules, "botocore.config", fake_botocore_config)
    monkeypatch.setattr(settings, "s3_bucket_name", "test-bucket")
    monkeypatch.setattr(settings, "s3_endpoint_url", "https://oss-cn-hangzhou.aliyuncs.com")
    monkeypatch.setattr(settings, "s3_access_key_id", "ak")
    monkeypatch.setattr(settings, "s3_secret_access_key", "sk")
    monkeypatch.setattr(settings, "s3_region", "oss-cn-hangzhou")
    storage.clear_s3_client_cache()
    try:
        c1 = storage._s3_client()
        c2 = storage._s3_client()
        assert c1 is c2
        assert len(captured) == 1
        cfg = captured[0]["config"]
        assert cfg.signature_version == "s3v4"
        assert cfg.s3 == {"addressing_style": "virtual"}
        assert cfg.request_checksum_calculation == "when_required"
        assert cfg.response_checksum_validation == "when_required"
        assert captured[0]["region_name"] == "oss-cn-hangzhou"
    finally:
        storage.clear_s3_client_cache()


def test_local_presigned_url_requires_upload_token(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    with pytest.raises(ValueError):
        storage.create_presigned_put_url("form-check/raw/1/t1/source.mp4", content_type="video/mp4")
    signed = storage.create_presigned_put_url(
        "form-check/raw/1/t1/source.mp4",
        content_type="video/mp4",
        upload_token="tok-123",
    )
    assert signed["upload_url"] == "/api/form-check/local-upload/tok-123"


def test_write_object_stream_s3_uses_temp_file_not_memory(monkeypatch):
    uploaded: dict = {}

    def _fake_save_public_file(src_path: Path, key: str, content_type: str) -> str:
        uploaded["exists_during_call"] = src_path.is_file()
        uploaded["data"] = src_path.read_bytes()
        uploaded["key"] = key
        uploaded["path"] = src_path
        return f"https://cdn.example.com/{key}"

    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(storage, "save_public_file", _fake_save_public_file)

    written = storage.write_object_stream("form-check/raw/1/t1/source.mp4", [b"abc", b"def"], max_bytes=16)
    assert written == 6
    assert uploaded["exists_during_call"] is True
    assert uploaded["data"] == b"abcdef"
    assert not uploaded["path"].exists()  # 临时文件必须已清理

    with pytest.raises(ValueError):
        storage.write_object_stream("form-check/raw/1/t1/source.mp4", [b"12345", b"67890"], max_bytes=8)


def test_write_object_async_stream_s3_uses_threadpool(monkeypatch):
    uploaded: list[bytes] = []

    async def _chunks():
        yield b"hello-"
        yield b"world"

    def _fake_save_public_file(src_path: Path, key: str, content_type: str) -> str:
        uploaded.append(src_path.read_bytes())
        return f"https://cdn.example.com/{key}"

    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(storage, "save_public_file", _fake_save_public_file)

    written = asyncio.run(
        storage.write_object_async_stream("form-check/raw/1/t2/source.mp4", _chunks(), max_bytes=64)
    )
    assert written == 11
    assert uploaded == [b"hello-world"]


# ───────────────────────── P0-3 + P0-4 + P1-5 + P2 · SSE 流式加固 ─────────────────────────


def test_json_streamer_surrogate_pairs_and_invalid_unicode():
    # UTF-16 代理对（💪 = \uD83D\uDCAA）跨单字节 chunk 拆分必须合成合法 Emoji，绝不输出孤立代理项
    raw = '{"text":"加油\\uD83D\\uDCAA！孤立高\\uD83D正常\\uDCAA结束"}'
    streamer = JsonStringFieldStreamer("text")
    got = "".join(streamer.feed(ch) for ch in raw)
    assert got == "加油💪！孤立高\ufffd正常\ufffd结束"
    got.encode("utf-8")  # Starlette StreamingResponse UTF-8 编码不抛 UnicodeEncodeError

    # 非法 \u 紧跟闭合引号，不得吞掉闭合引号
    bad = '{"text":"abc\\u12","after":"no"}'
    s2 = JsonStringFieldStreamer("text")
    got2 = "".join(s2.feed(ch) for ch in bad)
    assert got2 == "abc\\u12"
    assert s2.done is True


def test_json_streamer_matches_only_top_level_key():
    raw = '{"nested":{"text":"wrong"},"arr":[{"text":"wrong2"}],"text":"real-top"}'
    streamer = JsonStringFieldStreamer("text")
    got = "".join(streamer.feed(raw[i : i + 2]) for i in range(0, len(raw), 2))
    assert got == "real-top"
    assert streamer.done is True


def test_stream_emitter_cross_thread_and_heartbeat():
    async def _run():
        emitter = StreamEmitter()
        events: list[dict] = []

        def _producer():
            emitter.put("stage", {"stage": "t", "label": "from-thread"})
            emitter.close()

        t = threading.Thread(target=_producer)
        t.start()
        async for ev in emitter.iter_events():
            events.append(ev)
        t.join(timeout=2)
        return events, emitter.is_cancelled()

    events, cancelled = asyncio.run(_run())
    assert events == [{"event": "stage", "data": {"stage": "t", "label": "from-thread"}}]
    assert cancelled is True

    async def _run_heartbeat():
        emitter = StreamEmitter()
        got: list[dict] = []

        async def _closer():
            await asyncio.sleep(0.08)
            emitter.close()

        closer = asyncio.create_task(_closer())
        async for ev in emitter.iter_events(heartbeat_sec=0.03):
            got.append(ev)
        await closer
        return got

    pings = asyncio.run(_run_heartbeat())
    assert any(ev["event"] == "__ping__" for ev in pings)


# ───────────────────────── P0-5 + P1-3 + P1-7 + P2 · 鉴权/限流/租户/并发 ─────────────────────────


def test_password_utf8_72_bytes_and_admin_token_12h():
    # 25 个中文字符 = 75 UTF-8 字节 > 72，必须返回 400 而非 bcrypt 500
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        validate_password("中" * 25)
    assert exc.value.status_code == 400

    tok = issue_admin_token("ops")
    assert decode_admin_token(tok) == "ops"
    payload = jwt.decode(tok, options={"verify_signature": False})
    ttl_sec = payload["exp"] - payload["iat"]
    assert 11 * 3600 <= ttl_sec <= 13 * 3600
    assert verify_admin_password(settings.admin_password or settings.app_token) is True


def test_auth_and_admin_login_rate_limits(monkeypatch):
    eng = _mem_engine()

    def _override_session():
        with Session(eng) as s:
            yield s

    counts: dict[str, int] = {}

    def _fake_allow(key: str, *, limit: int = 20, window_sec: int = 60) -> bool:
        counts[key] = counts.get(key, 0) + 1
        return counts[key] <= limit

    monkeypatch.setattr(cache, "allow_rate_limit", _fake_allow)
    app.dependency_overrides[get_session] = _override_session
    try:
        client = TestClient(app)
        # 后台登录 5 次后第 6 次 429
        for i in range(5):
            r = client.post("/api/admin/auth/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
        r6 = client.post("/api/admin/auth/login", json={"username": "admin", "password": "wrong"})
        assert r6.status_code == 429

        # 用户注册单 IP 每日 5 次后第 6 次 429
        for i in range(5):
            r = client.post(
                "/api/auth/register",
                json={"phone": f"1380000000{i}", "password": "password123"},
            )
            assert r.status_code == 200
        r_reg6 = client.post(
            "/api/auth/register",
            json={"phone": "13800000009", "password": "password123"},
        )
        assert r_reg6.status_code == 429

        # 用户登录同 IP+phone 8 次后第 9 次 429
        for _ in range(8):
            r = client.post(
                "/api/auth/login",
                json={"phone": "13800000000", "password": "wrong-password"},
            )
            assert r.status_code == 401
        r_login9 = client.post(
            "/api/auth/login",
            json={"phone": "13800000000", "password": "wrong-password"},
        )
        assert r_login9.status_code == 429
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_prod_rejects_app_token_on_user_business_endpoints_and_delete_profile(monkeypatch):
    eng = _mem_engine()

    def _override_session():
        with Session(eng) as s:
            yield s

    monkeypatch.setattr(settings, "app_env", "prod")
    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="app-tok", user_id=None)
    try:
        client = TestClient(app)
        assert client.post("/api/profile", json={"goal": "增肌"}).status_code == 403
        assert client.delete("/api/profile").status_code == 403
        assert client.post(
            "/api/training/adopt",
            json={"title": "胸训", "items": [{"title": "杠铃卧推", "selected": True}]},
        ).status_code == 403
        assert client.get("/api/plans/following").status_code == 403
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(bind_auth, None)


def test_profile_merge_list_tags_and_delete_cleans_history():
    # 旧库 TEXT 列 JSON 字符串不被拆成单字符
    assert profile_router._merge_list('["腰","膝盖"]', ["肩"], ["腰"]) == ["膝盖", "肩"]
    # 标签长度与数量上限
    many = [f"标签{i}_" + "x" * 40 for i in range(40)]
    cleaned = profile_router._clean_tags(many)
    assert len(cleaned) == 30
    assert all(len(x) <= 32 for x in cleaned)

    # _out 不原地修改 ORM 属性
    p = Profile(
        id=1,
        user_id=10,
        goal=Goal.BULK,
        experience=Experience.NOVICE,
        injuries='["腰"]',  # type: ignore[arg-type]
        preferences=[],
        avoid_foods=[],
    )
    out = profile_router._out(p)
    assert out.injuries == ["腰"]
    assert p.injuries == '["腰"]'

    # dev 态 DELETE /api/profile 同步清理 ProfileHistory
    eng = _mem_engine()
    with Session(eng) as s:
        s.add(Profile(user_id=10, goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
        s.add(ProfileHistory(user_id=10, field="weight_kg", old_value="", new_value="70"))
        s.add(ProfileHistory(user_id=20, field="weight_kg", old_value="", new_value="80"))
        s.commit()

    def _override_session():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=10)
    try:
        client = TestClient(app)
        r = client.delete("/api/profile")
        assert r.status_code == 200
        with Session(eng) as s:
            assert s.exec(select(ProfileHistory).where(ProfileHistory.user_id == 10)).all() == []
            assert len(s.exec(select(ProfileHistory).where(ProfileHistory.user_id == 20)).all()) == 1
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(bind_auth, None)


def test_complete_session_cas_idempotent_and_patch_set_done_guard():
    eng = _mem_engine()
    with Session(eng) as s:
        set_current_user_id(7)
        try:
            sess = TrainingSession(
                user_id=7,
                session_date=datetime.now(timezone.utc).date(),
                split_label="胸训",
                source="adopted",
                status="active",
            )
            s.add(sess)
            s.commit()
            s.refresh(sess)
            st = TrainingSetLog(
                session_id=sess.id or 0,
                exercise_name="杠铃卧推",
                muscle="胸",
                exercise_order=1,
                set_index=1,
                target_reps="8",
                target_weight=60.0,
                actual_weight=60.0,
                actual_reps=8,
                completed=True,
            )
            s.add(st)
            s.commit()
            s.refresh(st)

            first = session_service.complete_session(s, sess.id or 0, duration_minutes=45)
            assert first.status == "done"
            assert first.duration_minutes == 45

            # 二次结算幂等：不覆盖首次 duration_minutes
            second = session_service.complete_session(s, sess.id or 0, duration_minutes=99)
            assert second.status == "done"
            assert second.duration_minutes == 45

            # 已完成态禁止 patch_set 修改组记录
            with pytest.raises(ValueError):
                session_service.patch_set(s, st.id or 0, session_service.SetPatch(actual_weight=80.0))
        finally:
            set_current_user_id(None)


def test_resummarize_inflight_returns_409():
    eng = _mem_engine()
    with Session(eng) as s:
        sess = TrainingSession(
            user_id=9,
            session_date=datetime.now(timezone.utc).date(),
            split_label="背训",
            source="adopted",
            status="done",
        )
        s.add(sess)
        s.commit()
        s.refresh(sess)
        sid = sess.id or 0

    assert insight_service._try_acquire_insight_job(sid) is True
    try:
        with pytest.raises(insight_service.InsightInflightError):
            asyncio.run(
                insight_service.generate_session_insight_short_tx(eng, sid, uid=9, rewrite=True)
            )
    finally:
        insight_service._release_insight_job(sid)


def test_training_path_int_bounds_and_report_offset_validation():
    eng = _mem_engine()

    def _override_session():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=1)
    try:
        client = TestClient(app)
        assert client.get("/api/training/sessions/99999999999999").status_code == 422
        assert client.get("/api/training/report?offset=-100").status_code == 422
        assert client.get("/api/training/report?offset=1").status_code == 422
        assert client.get(f"/api/training/exercise-history?name={'a' * 85}").status_code == 422
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(bind_auth, None)


# ───────────────────────── P1-1 + P1-4 · FormCheck 路径/体积/YOLO 路径 ─────────────────────────


def test_form_check_raw_key_and_submit_rejects_oversized_object(monkeypatch):
    from app.routers import form_check as fc_router

    eng = _mem_engine()
    with Session(eng) as s:
        u = User(phone="13911112222", password_hash="x")
        s.add(u)
        s.commit()
        s.refresh(u)
        uid = u.id or 0

    def _override_session():
        with Session(eng) as s:
            yield s

    deleted: list[str] = []
    released: list[int] = []
    monkeypatch.setattr(fc_router, "object_size_or_none", lambda key: 999_999_999)
    monkeypatch.setattr(fc_router, "delete_object", lambda key: deleted.append(key))
    monkeypatch.setattr(fc_router, "release_user_lock", lambda user_id: released.append(user_id))
    monkeypatch.setattr(fc_router, "acquire_user_lock", lambda user_id: True)
    monkeypatch.setattr(fc_router, "quota_left", lambda user_id: 5)

    app.dependency_overrides[get_session] = _override_session
    try:
        client = TestClient(app)
        token = issue_access_token(uid)
        headers = {"Authorization": f"Bearer {token}"}
        intent = client.post(
            "/api/form-check/upload-intent",
            headers=headers,
            json={
                "exercise_mode": "squat",
                "camera_view": "side",
                "filename": "sq.mp4",
                "file_size": 1024,
                "duration_sec": 15,
                "content_type": "video/mp4",
            },
        )
        assert intent.status_code == 200, intent.text
        task_id = intent.json()["task_id"]

        with Session(eng) as s:
            from app.form_check.models import FormCheckTask

            task = s.get(FormCheckTask, task_id)
            assert task is not None
            assert task.source_object_key == f"form-check/raw/{uid}/{task_id}/source.mp4"

        sub = client.post(f"/api/form-check/tasks/{task_id}/submit", headers=headers)
        assert sub.status_code == 400
        assert deleted == [f"form-check/raw/{uid}/{task_id}/source.mp4"]
        assert uid in released
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_yolo_weights_uses_yolo_config_dir(monkeypatch, tmp_path):
    from app.form_check import engine as fc_engine

    seen: list[str] = []

    class FakeYOLO:
        def __init__(self, model_path: str):
            seen.append(model_path)

    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=FakeYOLO))
    monkeypatch.setattr(fc_engine, "_POSE_MODEL", None)
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path / "models"))
    try:
        fc_engine._load_pose_model()
        assert len(seen) == 1
        assert seen[0].endswith("yolo11n-pose.pt")
        assert str(tmp_path / "models") in seen[0]
        assert (tmp_path / "models").is_dir()
    finally:
        fc_engine._POSE_MODEL = None


# ───────────────────────── P2 · cache 节流告警 + Lua decr_floor ─────────────────────────


def test_cache_decr_floor_uses_lua_and_warn_throttles(monkeypatch):
    fake_client = MagicMock()
    fake_client.eval.return_value = 0
    monkeypatch.setattr(cache, "_get_client", lambda: fake_client)

    val = cache.decr_floor("fc:quota:1:2026-12-27", floor=0)
    assert val == 0
    assert fake_client.eval.called

    # 节流告警测试：60s 内只打 1 次，60s 后再打第 2 次
    logged: list[str] = []
    monkeypatch.setattr(cache.log, "warning", lambda m: logged.append(m))
    cache._last_warn_at = 0.0
    t = [100.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: t[0])
    cache._warn_once("err-1")
    t[0] = 110.0
    cache._warn_once("err-2")
    t[0] = 165.0
    cache._warn_once("err-3")
    assert logged == ["err-1", "err-3"]


def test_prod_get_current_profile_never_falls_back_to_real_user(monkeypatch):
    from app.tenancy import get_current_profile

    eng = _mem_engine()
    with Session(eng) as s:
        s.add(Profile(user_id=101, goal=Goal.BULK, experience=Experience.NOVICE, injuries=["膝盖"]))
        s.commit()

        monkeypatch.setattr(settings, "app_env", "prod")
        set_current_user_id(None)
        assert get_current_profile(s) is None

        # dev 下保持评测/脚本兼容
        monkeypatch.setattr(settings, "app_env", "dev")
        got = get_current_profile(s)
        assert got is not None and got.user_id == 101


def test_register_integrity_error_returns_409(monkeypatch):
    from sqlalchemy.exc import IntegrityError

    eng = _mem_engine()

    def _override_session():
        with Session(eng) as s:
            orig_commit = s.commit

            def _boom():
                raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

            s.commit = _boom  # type: ignore[method-assign]
            try:
                yield s
            finally:
                s.commit = orig_commit  # type: ignore[method-assign]

    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: True)
    app.dependency_overrides[get_session] = _override_session
    try:
        client = TestClient(app)
        r = client.post(
            "/api/auth/register",
            json={"phone": "13988887777", "password": "password123"},
        )
        assert r.status_code == 409
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_resummarize_cross_user_returns_404_and_cancel_marks_failed(monkeypatch):
    eng = _mem_engine()
    with Session(eng) as s:
        sess = TrainingSession(
            user_id=11,
            session_date=datetime.now(timezone.utc).date(),
            split_label="胸训",
            source="adopted",
            status="done",
            insight_json={"status": "ready", "headline": "原标题", "comment": "原评"},
        )
        s.add(sess)
        s.commit()
        s.refresh(sess)
        sid = sess.id or 0

    # 跨用户即使正在生成中也必须得 KeyError(404) 而非 409
    assert insight_service._try_acquire_insight_job(sid) is True
    try:
        with pytest.raises(KeyError):
            asyncio.run(
                insight_service.generate_session_insight_short_tx(
                    eng, sid, uid=99, rewrite=True, check_owner=True
                )
            )
    finally:
        insight_service._release_insight_job(sid)

    # 阶段 2 遇 CancelledError 必须将 insight_json 置 failed（不能永久停在 pending）
    class _CancelLLM:
        async def complete_json(self, *args, **kwargs):
            raise asyncio.CancelledError()

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "llm_api_key", "k")
    monkeypatch.setattr("app.brain.llm.get_llm", lambda *a, **k: _CancelLLM())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            insight_service.generate_session_insight_short_tx(
                eng, sid, uid=11, rewrite=True, check_owner=True
            )
        )
    with Session(eng) as s:
        reloaded = s.get(TrainingSession, sid)
        assert reloaded is not None
        assert reloaded.insight_json["status"] == "failed"
        assert reloaded.insight_json["headline"] == "原标题"


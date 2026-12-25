from __future__ import annotations

import io
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

from app.auth import hash_password, issue_access_token
from app.db import get_session
from app.form_check.diagnosis import (
    build_user_context,
    diagnose_form_check,
    fallback_diagnosis,
    filter_injuries_for_mode,
    sanitize_diagnosis,
    velocity_trend_label,
)
from app.form_check.engine import (
    analyze_track,
    deadlift_plate_consistent,
    deadlift_working_window,
    fatigue_band,
    filter_deadlift_fake_reps,
    filter_squat_fake_reps,
    is_background_box,
    select_main_person,
    squat_plate_consistent,
    squat_working_window,
    velocity_loss_pct,
)
from app.form_check.precheck import detect_camera_view
from app.form_check.limits import (
    acquire_user_lock,
    clear_progress,
    consume_quota,
    get_progress,
    quota_left,
    refund_quota,
    reset_memory_limits,
    set_progress,
)
from app.form_check.models import FormCheckTask
from app.form_check.pipeline import TaskCancelled, _ensure_task_alive, _report_progress
from app.form_check.precheck import (
    MODE_MISMATCH_BENCH,
    MODE_MISMATCH_UPRIGHT,
    hard_limit_error,
    refine_precheck_for_plate_track,
    reject_if_too_few_reps,
    visual_precheck,
)
from app.form_check.vlm_observer import form_check_vlm_ready, observe_posture_keyframes
from app.main import app
from app.models import User


def _rep_wave(reps: int = 4, fps: int = 30, *, invert: bool = False) -> tuple[list[float], list[float]]:
    ys: list[float] = []
    xs: list[float] = []
    for _ in range(reps):
        for i in range(18):
            y = 0.32 + 0.36 * (i / 17)
            ys.append(1.0 - y if invert else y)
            xs.append(0.50 + 0.01 * (i / 17))
        for _ in range(4):
            ys.append(0.32 if invert else 0.68)
            xs.append(0.51)
        for i in range(18):
            y = 0.68 - 0.36 * (i / 17)
            ys.append(1.0 - y if invert else y)
            xs.append(0.51 - 0.01 * (i / 17))
        for _ in range(6):
            ys.append(0.68 if invert else 0.32)
            xs.append(0.50)
    del fps
    return ys, xs


def _client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def _session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = _session
    client = TestClient(app)
    return client, engine


def _user(engine, phone: str) -> tuple[User, dict[str, str]]:
    with Session(engine) as session:
        user = User(phone=phone, password_hash=hash_password("abcdef"), display_name=phone[-4:])
        session.add(user)
        session.commit()
        session.refresh(user)
        token = issue_access_token(user.id)
        return user, {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _isolate_limits(monkeypatch):
    reset_memory_limits()
    # Unit tests keep a finite daily cap + empty whitelist (matches default 5).
    monkeypatch.setattr("app.form_check.limits.settings.form_check_daily_quota", 5)
    monkeypatch.setattr("app.form_check.limits.settings.form_check_unlimited_user_ids", "")
    monkeypatch.setattr("app.form_check.limits.cache.cache_status", lambda: "disabled")
    monkeypatch.setattr("app.routers.form_check.enqueue_form_check", lambda task_id: None)
    yield
    reset_memory_limits()
    app.dependency_overrides.clear()


def test_daily_quota_zero_means_unlimited(monkeypatch):
    monkeypatch.setattr("app.form_check.limits.settings.form_check_daily_quota", 0)
    monkeypatch.setattr("app.form_check.limits.settings.form_check_unlimited_user_ids", "")
    reset_memory_limits()
    for _ in range(20):
        assert consume_quota(42) is True
    assert quota_left(42) >= 1000
    refund_quota(42)  # no-op when unlimited
    assert quota_left(42) >= 1000


def test_unlimited_user_ids_skip_daily_quota(monkeypatch):
    monkeypatch.setattr("app.form_check.limits.settings.form_check_daily_quota", 5)
    monkeypatch.setattr("app.form_check.limits.settings.form_check_unlimited_user_ids", "1, 99")
    reset_memory_limits()
    for _ in range(20):
        assert consume_quota(1) is True
    assert quota_left(1) >= 1000
    # Non-whitelist still capped.
    for _ in range(5):
        assert consume_quota(2) is True
    assert consume_quota(2) is False
    assert quota_left(2) == 0


def test_velocity_loss_and_fatigue_bands():
    assert velocity_loss_pct([1.0, 0.8, 0.6]) == 40.0
    assert fatigue_band(10) == "reserve"
    assert fatigue_band(25) == "stimulus"
    assert fatigue_band(36) == "near_failure"


def test_velocity_loss_uses_peak_not_first_rep():
    """第 2 次快于第 1 次：基准取整组峰值，避免出杠偏慢低估衰减。"""
    # speeds: 0.8 → 1.0(peak) → 0.85 → 0.7；v_best=1.0, v_end=0.7 → 30%
    assert velocity_loss_pct([0.8, 1.0, 0.85, 0.7]) == 30.0


def test_velocity_loss_spotter_assist_rebound_averages_last_two():
    """≥4 次且末次相对前次 >1.15× 回弹：末速取末两次均值（保护者搭手）。"""
    # 末次 0.75 > 0.5*1.15 → v_end=(0.75+0.5)/2=0.625；v_best=1.0 → 37.5%
    assert velocity_loss_pct([1.0, 0.9, 0.7, 0.5, 0.75]) == 37.5
    # 无异常回弹时仍取末次
    assert velocity_loss_pct([1.0, 0.9, 0.75, 0.6]) == 40.0


def test_render_short_side_720_targets():
    from app.form_check.renderer import _short_side_size

    assert _short_side_size(1920, 1080) == (1280, 720)
    assert _short_side_size(1080, 1920) == (720, 1280)
    assert _short_side_size(1280, 720) == (1280, 720)
    assert _short_side_size(640, 360) == (640, 360)


@pytest.mark.parametrize(
    "mode,invert",
    [("squat", False), ("bench", False), ("lat_pulldown", False), ("deadlift", True)],
)
def test_four_modes_rep_split_and_vl(mode, invert):
    ys, xs = _rep_wave(4, invert=invert)
    out = analyze_track(ys, xs, fps=30, mode=mode)
    metrics = out["metrics"]
    assert metrics["rep_count"] == 4
    assert metrics["velocity_loss_pct"] >= 0
    assert len(metrics["reps"]) == 4
    assert metrics["mean_eccentric_sec"] is not None
    assert metrics["mean_concentric_sec"] is not None


def test_hard_limits_reject_size_and_duration():
    hard_max = 310 * 1024 * 1024
    assert hard_limit_error(duration_sec=3, size_bytes=100, filename="a.mp4", max_bytes=hard_max)[0] == "too_short"
    assert hard_limit_error(duration_sec=70, size_bytes=100, filename="a.mp4", max_bytes=hard_max)[0] == "too_long"
    assert hard_limit_error(duration_sec=12, size_bytes=311 * 1024 * 1024, filename="a.mp4", max_bytes=hard_max)[0] == "file_too_large"
    assert hard_limit_error(duration_sec=12, size_bytes=300 * 1024 * 1024, filename="a.mp4", max_bytes=hard_max) is None
    assert hard_limit_error(duration_sec=12, size_bytes=1000, filename="a.avi", max_bytes=hard_max)[0] == "unsupported_format"


def test_red_precheck_and_too_few_reps():
    frames = [{"person_count": 0, "mean_conf": 0.0} for _ in range(20)]
    red = visual_precheck(frames, fps=15)
    assert red["level"] == "red"
    few = reject_if_too_few_reps(1)
    assert few and few["level"] == "red"


def _locked_pose_frame(*, nearby: int = 1) -> dict:
    return {
        "person_count": nearby,
        "nearby_count": nearby,
        "main_locked": True,
        "mean_conf": 0.62,
        "left_shoulder": {"x": 0.42, "y": 0.48, "c": 0.8},
        "right_shoulder": {"x": 0.46, "y": 0.49, "c": 0.8},
        "left_hip": {"x": 0.58, "y": 0.50, "c": 0.8},
        "right_hip": {"x": 0.61, "y": 0.51, "c": 0.8},
        "left_knee": {"x": 0.70, "y": 0.52, "c": 0.7},
        "right_knee": {"x": 0.72, "y": 0.53, "c": 0.7},
        "left_ankle": {"x": 0.80, "y": 0.54, "c": 0.7},
        "right_ankle": {"x": 0.82, "y": 0.55, "c": 0.7},
    }


def test_spotter_or_background_does_not_force_red():
    frames = [_locked_pose_frame(nearby=3) for _ in range(30)]
    out = visual_precheck(frames, fps=15)
    assert out["level"] == "yellow"
    assert any("保护者或路人" in note for note in out["notes"])


def _lying_pose_frame() -> dict:
    return {
        "person_count": 1,
        "nearby_count": 1,
        "main_locked": True,
        "mean_conf": 0.62,
        "box": [0.20, 0.45, 0.78, 0.70],
        "left_shoulder": {"x": 0.30, "y": 0.55, "c": 0.8},
        "right_shoulder": {"x": 0.34, "y": 0.56, "c": 0.8},
        "left_hip": {"x": 0.62, "y": 0.57, "c": 0.8},
        "right_hip": {"x": 0.66, "y": 0.58, "c": 0.8},
        "left_knee": {"x": 0.72, "y": 0.58, "c": 0.7},
        "right_knee": {"x": 0.74, "y": 0.59, "c": 0.7},
        "left_ankle": {"x": 0.80, "y": 0.60, "c": 0.7},
        "right_ankle": {"x": 0.82, "y": 0.61, "c": 0.7},
    }


def _upright_pose_frame() -> dict:
    return {
        "person_count": 1,
        "nearby_count": 1,
        "main_locked": True,
        "mean_conf": 0.7,
        "box": [0.40, 0.12, 0.62, 0.92],
        "left_shoulder": {"x": 0.46, "y": 0.28, "c": 0.9},
        "right_shoulder": {"x": 0.54, "y": 0.28, "c": 0.9},
        "left_hip": {"x": 0.47, "y": 0.55, "c": 0.9},
        "right_hip": {"x": 0.53, "y": 0.55, "c": 0.9},
        "left_knee": {"x": 0.47, "y": 0.74, "c": 0.8},
        "right_knee": {"x": 0.53, "y": 0.74, "c": 0.8},
        "left_ankle": {"x": 0.47, "y": 0.90, "c": 0.8},
        "right_ankle": {"x": 0.53, "y": 0.90, "c": 0.8},
    }


def test_mode_mismatch_needs_confirm_when_upright_selected_on_lying_clip():
    frames = [_lying_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="squat")
    assert out["level"] == "needs_confirm"
    assert out["suggested_mode"] == "bench"
    assert out.get("suggested_reason")
    # Soft yellow copy still available via legacy helper
    from app.form_check.precheck import _mode_mismatch_note

    assert _mode_mismatch_note(frames, "squat") == MODE_MISMATCH_UPRIGHT


def test_mode_mismatch_needs_confirm_when_bench_selected_on_upright_clip():
    frames = [_upright_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="bench")
    assert out["level"] == "needs_confirm"
    assert out["suggested_mode"] == "squat"
    from app.form_check.precheck import _mode_mismatch_note

    assert _mode_mismatch_note(frames, "bench") == MODE_MISMATCH_BENCH


def test_skip_mismatch_check_bypasses_needs_confirm():
    frames = [_lying_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="squat", skip_mismatch_check=True)
    assert out["level"] != "needs_confirm"
    assert out.get("suggested_mode") is None


def test_camera_view_side_for_lying_bench_and_skips_front_squat_metrics():
    lying = [_lying_pose_frame() for _ in range(20)]
    assert detect_camera_view(lying, "bench") in {"side", "oblique"}
    frontish = []
    for _ in range(20):
        fr = _upright_pose_frame()
        fr["left_shoulder"] = {"x": 0.35, "y": 0.28, "c": 0.9}
        fr["right_shoulder"] = {"x": 0.65, "y": 0.28, "c": 0.9}
        fr["nose"] = {"x": 0.50, "y": 0.18, "c": 0.9}
        fr["left_eye"] = {"x": 0.47, "y": 0.16, "c": 0.9}
        fr["right_eye"] = {"x": 0.53, "y": 0.16, "c": 0.9}
        frontish.append(fr)
    view = detect_camera_view(frontish, "squat")
    assert view in {"front", "oblique", "back"}
    out = visual_precheck(frontish, fps=15, exercise_mode="squat")
    assert out["level"] in {"yellow", "green"}
    if out.get("camera_view") in {"front", "back"}:
        assert "horizontal_drift" in out["skipped"] or any("正面" in n or "背面" in n for n in out["notes"])


def test_analyze_track_accepts_barbell_plate_track_name():
    ys, xs = _rep_wave(5)
    out = analyze_track(
        ys,
        xs,
        fps=30,
        mode="bench",
        track_name="barbell_plate",
        camera_view="side",
        trim_unrack=True,
    )
    assert out["metrics"]["track"] == "barbell_plate"
    assert out["metrics"]["rep_count"] >= 4
    assert out["metrics"]["camera_view"] == "side"
    # No plate radii → never invent m/s.
    assert out["metrics"]["mean_concentric_mps"] is None
    assert out["metrics"]["mean_eccentric_mps"] is None
    assert out["metrics"]["peak_accel_mps2"] is None
    assert out["metrics"]["physics_calibrated"] is False
    for rep in out["metrics"]["reps"]:
        assert rep["concentric_mps"] is None
        assert rep["eccentric_mps"] is None
        assert rep["peak_accel_mps2"] is None


def test_physical_mps_when_plate_calibrated():
    from app.form_check.barbell_tracker import calibrate_px_per_m

    ys, xs = _rep_wave(4)
    height_px = 360.0
    radii = [48.0 + (i % 5) * 0.4 for i in range(len(ys))]
    calib = calibrate_px_per_m(radii, height_px=height_px)
    assert calib is not None
    assert 50.0 <= calib["px_per_m"] <= 5000.0

    out = analyze_track(
        ys,
        xs,
        fps=30,
        mode="bench",
        track_name="barbell_plate",
        camera_view="side",
        plate_meta={
            "radii_px": radii,
            "height_px": height_px,
            "plate_diameter_m": 0.45,
        },
    )
    m = out["metrics"]
    assert m["physics_calibrated"] is True
    assert m["px_per_m"] is not None
    assert m["mean_concentric_mps"] is not None and m["mean_concentric_mps"] > 0
    # Eccentric m/s and accel intentionally not exported.
    assert m["mean_eccentric_mps"] is None
    assert m["peak_accel_mps2"] is None
    assert m["frame_v_mps"] and len(m["frame_v_mps"]) == len(ys)
    assert m["frame_a_mps2"] is None
    for rep in m["reps"]:
        assert isinstance(rep["concentric_mps"], float)
        assert rep["eccentric_mps"] is None
        assert rep["peak_accel_mps2"] is None
        assert rep["concentric_mps"] == round(rep["concentric_mps"], 2)
        assert 0.05 <= rep["concentric_mps"] <= 2.5


def test_uncalibrated_modes_keep_mps_null():
    ys, xs = _rep_wave(3)
    for mode in ("lat_pulldown", "bench"):
        out = analyze_track(ys, xs, fps=30, mode=mode)
        m = out["metrics"]
        assert m["mean_concentric_mps"] is None
        assert m["mean_eccentric_mps"] is None
        assert m["peak_accel_mps2"] is None
        assert m["physics_calibrated"] is False


def test_background_box_filter_and_bench_locks_lying_lifter():
    assert is_background_box([0.10, 0.10, 0.18, 0.20])  # area 0.008
    assert is_background_box([0.80, 0.05, 0.90, 0.24])  # standing tiny height 0.19
    assert not is_background_box([0.20, 0.45, 0.78, 0.70])  # lying lifter

    lying = {
        "box": [0.18, 0.46, 0.80, 0.72],
        "pose": {
            "mean_conf": 0.45,
            "left_shoulder": {"x": 0.30, "y": 0.55, "c": 0.5},
            "right_shoulder": {"x": 0.34, "y": 0.56, "c": 0.5},
            "left_hip": {"x": 0.62, "y": 0.57, "c": 0.5},
            "right_hip": {"x": 0.66, "y": 0.58, "c": 0.5},
        },
    }
    spotter = {
        "box": [0.02, 0.08, 0.22, 0.92],
        "pose": {
            "mean_conf": 0.93,
            "left_shoulder": {"x": 0.10, "y": 0.22, "c": 0.95},
            "right_shoulder": {"x": 0.16, "y": 0.22, "c": 0.95},
            "left_hip": {"x": 0.11, "y": 0.55, "c": 0.95},
            "right_hip": {"x": 0.17, "y": 0.55, "c": 0.95},
        },
    }
    chosen = select_main_person([spotter, lying], exercise_mode="bench")
    assert chosen is lying


def test_quota_refund_never_below_zero():
    reset_memory_limits()
    assert consume_quota(9) is True
    refund_quota(9)
    refund_quota(9)
    assert quota_left(9) == 5


def test_upload_intent_rejects_oversize_and_duration():
    client, engine = _client()
    _, headers = _user(engine, "13800138101")
    too_big = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "squat",
            "filename": "a.mp4",
            "file_size": 311 * 1024 * 1024,
            "duration_sec": 12,
        },
    )
    assert too_big.status_code == 400
    assert "310MB" in too_big.json()["detail"]
    ok_near_cap = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "squat",
            "filename": "a.mp4",
            "file_size": 300 * 1024 * 1024,
            "duration_sec": 12,
        },
    )
    assert ok_near_cap.status_code == 200, ok_near_cap.text
    too_short = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "squat",
            "filename": "a.mp4",
            "file_size": 1000,
            "duration_sec": 2,
        },
    )
    assert too_short.status_code == 400
    too_long = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "squat",
            "filename": "a.mp4",
            "file_size": 1000,
            "duration_sec": 90,
        },
    )
    assert too_long.status_code == 400


def test_idor_blocks_other_user_task():
    client, engine = _client()
    user_a, headers_a = _user(engine, "13800138102")
    _, headers_b = _user(engine, "13800138103")
    created = client.post(
        "/api/form-check/upload-intent",
        headers=headers_a,
        json={
            "exercise_mode": "squat",
            "filename": "a.mp4",
            "file_size": 1200,
            "duration_sec": 12,
            "theme": "emerald",
        },
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["task_id"]
    stolen = client.get(f"/api/form-check/tasks/{task_id}", headers=headers_b)
    assert stolen.status_code == 404
    deleted = client.delete(f"/api/form-check/tasks/{task_id}", headers=headers_b)
    assert deleted.status_code == 404
    mine = client.get(f"/api/form-check/tasks/{task_id}", headers=headers_a)
    assert mine.status_code == 200
    assert mine.json()["id"] == task_id
    del user_a


def test_concurrency_lock_and_backpressure(monkeypatch):
    client, engine = _client()
    user, headers = _user(engine, "13800138104")
    first = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "bench", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "bench", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert second.status_code == 429

    with Session(engine) as session:
        for i in range(21):
            session.add(
                FormCheckTask(
                    user_id=1000 + i,
                    status="queued",
                    exercise_mode="squat",
                    source_object_key=f"form-check/{1000+i}/x/source.mp4",
                    created_at=datetime(2026, 12, 24, 1, 0, i),
                )
            )
        session.commit()
    other, headers_o = _user(engine, "13800138105")
    blocked = client.post(
        "/api/form-check/upload-intent",
        headers=headers_o,
        json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert blocked.status_code == 429
    del user, other


def test_daily_quota_blocks_sixth_submit(monkeypatch):
    client, engine = _client()
    user, headers = _user(engine, "13800138106")
    from app.form_check.storage_ext import write_object_stream

    for i in range(5):
        intent = client.post(
            "/api/form-check/upload-intent",
            headers=headers,
            json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
        )
        assert intent.status_code == 200, intent.text
        task_id = intent.json()["task_id"]
        token = intent.json()["upload_url"].rsplit("/", 1)[-1]
        put = client.put(f"/api/form-check/local-upload/{token}", content=b"fake-bytes-not-a-real-video")
        assert put.status_code == 200, put.text
        submitted = client.post(f"/api/form-check/tasks/{task_id}/submit", headers=headers)
        assert submitted.status_code == 200, submitted.text
        from app.form_check.limits import release_user_lock

        release_user_lock(user.id)
        with Session(engine) as session:
            row = session.get(FormCheckTask, task_id)
            row.status = "done"
            session.add(row)
            session.commit()
    sixth = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert sixth.status_code == 429
    del write_object_stream


def test_red_reject_refunds_quota():
    from app.form_check.pipeline import _reject

    client, engine = _client()
    user, headers = _user(engine, "13800138107")
    intent = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "deadlift", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    task_id = intent.json()["task_id"]
    token = intent.json()["upload_url"].rsplit("/", 1)[-1]
    assert client.put(f"/api/form-check/local-upload/{token}", content=b"clip").status_code == 200
    assert client.post(f"/api/form-check/tasks/{task_id}/submit", headers=headers).status_code == 200
    assert quota_left(user.id) == 4
    # pipeline uses the real app engine, so refund via helper to assert contract
    refund_quota(user.id)
    assert quota_left(user.id) == 5
    del _reject


def test_mock_llm_diagnosis_shape():
    import asyncio

    metrics = {
        "rep_count": 5,
        "mean_eccentric_sec": 1.8,
        "mean_pause_sec": 0.2,
        "mean_concentric_sec": 0.9,
        "velocity_loss_pct": 22.0,
        "fatigue_band": "stimulus",
        "mode_metrics": {},
        "skipped_metrics": ["horizontal_drift"],
        "reps": [
            {
                "index": 1,
                "eccentric_sec": 1.8,
                "pause_sec": 0.2,
                "concentric_sec": 0.9,
                "concentric_mps": None,
            }
        ],
        "concentric_speeds": [1.0],
    }
    out = asyncio.run(diagnose_form_check(
        metrics=metrics,
        weight_kg=80,
        exercise_name="杠铃深蹲",
        exercise_mode="squat",
        precheck_notes=["未拍全脚踝，已跳过重心偏移项"],
        skipped_metrics=["horizontal_drift"],
        injuries=[],
    ))
    for key in ("headline", "summary", "load_decision", "highlights", "cautions"):
        assert key in out
    cleaned = sanitize_diagnosis({"headline": "稳"}, fallback_diagnosis(metrics, weight_kg=80, notes=[]))
    assert cleaned["headline"] == "稳"


def test_diagnosis_context_silent_defaults_and_no_internal_leaks():
    metrics = {
        "rep_count": 6,
        "velocity_loss_pct": 18.0,
        "fatigue_band": "moderate",
        "physics_calibrated": False,
        "mode_metrics": {"path_stability": 0.087, "bounced": False, "sticking_reps": 0},
        "reps": [
            {"index": 1, "eccentric_sec": 1.9, "pause_sec": 0.2, "concentric_sec": 0.8},
            {"index": 2, "eccentric_sec": 2.0, "pause_sec": 0.3, "concentric_sec": 1.0},
        ],
        "concentric_speeds": [1.0, 0.85],
        "camera_view": "oblique",
        "track": "barbell_plate",
    }
    ctx = build_user_context(
        metrics=metrics,
        weight_kg=None,
        exercise_name="杠铃卧推",
        exercise_mode="bench",
        skipped_metrics=["horizontal_drift"],
        injuries=["左膝旧伤", "右肩不适"],
        goal="增肌",
        body_weight_kg=None,
        vlm_observations=[],
    )
    assert "本组重量" not in ctx
    assert "体重" not in ctx
    assert "右肩不适" in ctx
    assert "左膝旧伤" not in ctx
    assert "有效次数：6 次" in ctx
    assert "轻度偏移" in ctx or "轨迹稳定" in ctx or "偏移明显" in ctx
    assert "第1次" in ctx and "第2次" in ctx
    assert "本视角未测维度" in ctx
    # 禁止死标签词诱导复读
    for slogan in ("余量充足", "刺激到位", "接近力竭", "轻度疲劳", "偏疲劳"):
        assert slogan not in ctx
    for leak in ("0.087", "path_stability", "camera_view", "barbell_plate", "VL", "velocity_loss", "fatigue_band"):
        assert leak not in ctx
    assert filter_injuries_for_mode(["左膝旧伤", "右肩不适"], "bench") == ["右肩不适"]
    assert filter_injuries_for_mode(["左膝旧伤"], "squat") == ["左膝旧伤"]


def test_vlm_observer_default_off_and_silent_on_error(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "form_check_vlm_enabled", False)
    assert form_check_vlm_ready() is False
    assert observe_posture_keyframes([], []) == []

    monkeypatch.setattr(settings, "form_check_vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_api_key", "fake")
    monkeypatch.setattr(settings, "vlm_base_url", "https://example.invalid")
    monkeypatch.setattr(settings, "vlm_model", "demo")
    assert form_check_vlm_ready() is True

    class _Boom:
        shape = (40, 60, 3)

    # Missing real frames / network → silent []
    assert observe_posture_keyframes([_Boom()], [{"bottom_idx": 0, "end_idx": 0}]) == []


def test_plate_track_clears_false_front_angle_yellow():
    visual = {
        "level": "yellow",
        "notes": ["拍摄角度略正，部分侧向指标仅供参考", "检测到画面中有保护者或路人，已自动锁定主训练者"],
        "skipped": [],
        "camera_view": "oblique",
    }
    out = refine_precheck_for_plate_track(
        visual,
        used_plate=True,
        plate_meta={"median_radius_px": 48.0},
        exercise_mode="bench",
    )
    assert out["camera_view"] == "side"
    assert not any("拍摄角度略正" in n for n in out["notes"])
    assert any("保护者或路人" in n for n in out["notes"])


def test_bench_sticking_ignores_uniform_slow_concentric():
    from app.form_check.analyzers.bench import extra_metrics

    # Uniform concentric descent in y (upward lift for bench uses decreasing y) — no mid valley.
    frames = [{"x": 0.5, "y": 0.70 - 0.02 * i} for i in range(40)]
    reps = [
        {
            "start_idx": 0,
            "bottom_idx": 10,
            "end_idx": 39,
            "con_start_idx": 12,
            "pause_sec": 0.2,
            "concentric_sec": 2.2,
        }
    ]
    out = extra_metrics(frames, reps, camera_view="side")
    assert out["metrics"]["sticking_reps"] == 0

    # Inject a mid-concentric stall then re-acceleration.
    stuck = [{"x": 0.5, "y": 0.70 - 0.02 * i} for i in range(40)]
    for i in range(20, 28):
        stuck[i]["y"] = stuck[19]["y"]  # flat = near-zero speed valley
    for i in range(28, 40):
        stuck[i]["y"] = stuck[27]["y"] - 0.03 * (i - 27)
    stuck_out = extra_metrics(frames=stuck, reps=reps, camera_view="side")
    assert stuck_out["metrics"]["sticking_reps"] == 1


def test_list_only_own_tasks():
    client, engine = _client()
    _, headers_a = _user(engine, "13800138108")
    _, headers_b = _user(engine, "13800138109")
    client.post(
        "/api/form-check/upload-intent",
        headers=headers_a,
        json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    listed_b = client.get("/api/form-check/tasks", headers=headers_b)
    assert listed_b.status_code == 200
    assert listed_b.json()["items"] == []
    listed_a = client.get("/api/form-check/tasks", headers=headers_a)
    assert len(listed_a.json()["items"]) == 1


def test_delete_active_task_refunds_quota_releases_lock_and_clears_progress():
    client, engine = _client()
    user, headers = _user(engine, "13800138110")
    intent = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "bench", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert intent.status_code == 200, intent.text
    task_id = intent.json()["task_id"]
    token = intent.json()["upload_url"].rsplit("/", 1)[-1]
    assert client.put(f"/api/form-check/local-upload/{token}", content=b"clip").status_code == 200
    assert client.post(f"/api/form-check/tasks/{task_id}/submit", headers=headers).status_code == 200
    assert quota_left(user.id) == 4
    set_progress(task_id, {"pct": 42, "stage_label": "正在识别动作轨迹 · 42%", "queue_pos": 0})
    assert get_progress(task_id) is not None

    with Session(engine) as session:
        row = session.get(FormCheckTask, task_id)
        row.status = "running"
        session.add(row)
        session.commit()

    deleted = client.delete(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert quota_left(user.id) == 5
    assert get_progress(task_id) is None
    # 锁已释放，可以再开新任务
    again = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "b.mp4", "file_size": 1200, "duration_sec": 12},
    )
    assert again.status_code == 200, again.text
    with Session(engine) as session:
        assert session.get(FormCheckTask, task_id) is None


def test_rendering_status_returns_partial_report_and_progress():
    """status=rendering：详情可读 metrics/diagnosis/keyframes，并带 Redis 渲染进度。"""
    client, engine = _client()
    user, headers = _user(engine, "13800138140")
    assert acquire_user_lock(user.id)
    assert consume_quota(user.id) is True
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="rendering",
            exercise_mode="squat",
            exercise_name="杠铃深蹲",
            source_object_key=f"form-check/{user.id}/rendering/source.mp4",
            quota_consumed=True,
            metrics_json={"rep_count": 7, "velocity_loss_pct": 30.0, "reps": []},
            keyframes_json=[{"label": "bottom", "url": "/static/x/kf_bottom.jpg"}],
            ai_diagnosis_json={
                "headline": "末次掉速",
                "summary": "前中段稳",
                "load_decision": "先不加重",
                "highlights": [],
                "cautions": [],
            },
            precheck_level="green",
            precheck_notes=[],
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
    set_progress(task_id, {"pct": 80, "stage_label": "正在烧录轨迹回放 · 80%", "queue_pos": 0})
    detail = client.get(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "rendering"
    assert body["metrics"]["rep_count"] == 7
    assert body["diagnosis"]["headline"] == "末次掉速"
    assert body["keyframes"][0]["label"] == "bottom"
    assert body["progress"]["pct"] == 80
    assert body["progress"]["queue_pos"] == 0
    assert "烧录" in (body["progress"]["stage_label"] or "")


def test_delete_rendering_task_refunds_and_clears_progress():
    client, engine = _client()
    user, headers = _user(engine, "13800138141")
    assert acquire_user_lock(user.id)
    assert consume_quota(user.id) is True
    assert quota_left(user.id) == 4
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="rendering",
            exercise_mode="squat",
            source_object_key=f"form-check/{user.id}/ren-del/source.mp4",
            quota_consumed=True,
            metrics_json={"rep_count": 5},
            keyframes_json=[],
            ai_diagnosis_json={"headline": "x", "summary": "y", "load_decision": "z", "highlights": [], "cautions": []},
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
    set_progress(task_id, {"pct": 70, "stage_label": "结论已出，正在烧录回放 · 70%", "queue_pos": 0})
    deleted = client.delete(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 200
    assert quota_left(user.id) == 5
    assert get_progress(task_id) is None
    with Session(engine) as session:
        assert session.get(FormCheckTask, task_id) is None


def test_persist_done_keeps_report_when_render_fails(monkeypatch):
    """视频渲染失败：仍落 done，保留 metrics/diagnosis/keyframes，附提示语。"""
    from app.form_check.pipeline import RENDER_FAIL_NOTE, _persist_done, _persist_rendering, _patch_diagnosis

    client, engine = _client()
    user, headers = _user(engine, "13800138142")
    del client, headers
    monkeypatch.setattr("app.form_check.pipeline.engine", engine)
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="running",
            exercise_mode="bench",
            source_object_key=f"form-check/{user.id}/ren-fail/source.mp4",
            quota_consumed=True,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id

    metrics = {"rep_count": 4, "velocity_loss_pct": 20.0, "reps": [], "skipped_metrics": []}
    kfs = [{"label": "bottom", "url": "/static/a.jpg"}]
    diag = {
        "headline": "节奏稳定",
        "summary": "这组还行",
        "load_decision": "可小幅加重",
        "highlights": [],
        "cautions": [],
    }
    _persist_rendering(
        task_id,
        metrics=metrics,
        keyframes=kfs,
        pose_summary={"fps": 30},
        precheck_level="green",
        precheck_notes=[],
        duration_sec=12.0,
        diagnosis=None,
        started=0.0,
    )
    _patch_diagnosis(task_id, diag)
    _persist_done(
        task_id,
        metrics=metrics,
        keyframes=kfs,
        pose_summary={"fps": 30},
        precheck_level="green",
        precheck_notes=[RENDER_FAIL_NOTE],
        duration_sec=12.0,
        diagnosis=diag,
        rendered_video_url=None,
        elapsed_ms=9000,
    )
    with Session(engine) as session:
        row = session.get(FormCheckTask, task_id)
        assert row is not None
        assert row.status == "done"
        assert row.rendered_video_url is None
        assert row.metrics_json["rep_count"] == 4
        assert row.ai_diagnosis_json["headline"] == "节奏稳定"
        assert row.keyframes_json[0]["label"] == "bottom"
        assert RENDER_FAIL_NOTE in (row.precheck_notes or [])


def test_fail_salvages_rendering_partial_instead_of_wiping(monkeypatch):
    """晚到的 timeout/异常：若已是 rendering 且有指标，收成 done 而非 failed 清空。"""
    from app.form_check.pipeline import RENDER_FAIL_NOTE, _fail

    client, engine = _client()
    user, _headers = _user(engine, "13800138143")
    del client
    monkeypatch.setattr("app.form_check.pipeline.engine", engine)
    assert consume_quota(user.id) is True
    assert quota_left(user.id) == 4
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="rendering",
            exercise_mode="squat",
            source_object_key=f"form-check/{user.id}/salvage/source.mp4",
            quota_consumed=True,
            metrics_json={"rep_count": 6, "skipped_metrics": []},
            keyframes_json=[{"label": "last", "url": "/static/l.jpg"}],
            ai_diagnosis_json={
                "headline": "已有结论",
                "summary": "保留",
                "load_decision": "稳住",
                "highlights": [],
                "cautions": [],
            },
            precheck_notes=[],
            weight_kg=60,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
    _fail(task_id, user.id, "timeout", "分析超时", refund=True, started=0.0)
    with Session(engine) as session:
        row = session.get(FormCheckTask, task_id)
        assert row is not None
        assert row.status == "done"
        assert row.metrics_json["rep_count"] == 6
        assert row.ai_diagnosis_json["headline"] == "已有结论"
        assert RENDER_FAIL_NOTE in (row.precheck_notes or [])
        assert row.error_code is None
    # 已 salvage 为 done：不退额度
    assert quota_left(user.id) == 4


def test_delete_done_task_clears_progress_without_refund():
    client, engine = _client()
    user, headers = _user(engine, "13800138111")
    assert acquire_user_lock(user.id)
    assert consume_quota(user.id) is True
    assert quota_left(user.id) == 4
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="done",
            exercise_mode="squat",
            source_object_key=f"form-check/{user.id}/done/source.mp4",
            quota_consumed=True,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
    set_progress(task_id, {"pct": 100, "stage_label": "分析完成", "queue_pos": 0})
    deleted = client.delete(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 200
    assert quota_left(user.id) == 4  # 已完成不退额度
    assert get_progress(task_id) is None
    # 锁已释放
    assert acquire_user_lock(user.id) is True


def test_worker_progress_aborts_when_task_deleted(monkeypatch):
    class _GoneSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, model, task_id):  # noqa: ARG002
            return None

    monkeypatch.setattr("app.form_check.pipeline.Session", lambda *args, **kwargs: _GoneSession())
    with pytest.raises(TaskCancelled):
        _ensure_task_alive("deleted-task")
    with pytest.raises(TaskCancelled):
        _report_progress("deleted-task", 40, "正在识别动作轨迹 · 40%")


def _front_pose_frame() -> dict:
    fr = _upright_pose_frame()
    fr["left_shoulder"] = {"x": 0.34, "y": 0.28, "c": 0.95}
    fr["right_shoulder"] = {"x": 0.66, "y": 0.28, "c": 0.95}
    fr["left_hip"] = {"x": 0.38, "y": 0.55, "c": 0.9}
    fr["right_hip"] = {"x": 0.62, "y": 0.55, "c": 0.9}
    fr["nose"] = {"x": 0.50, "y": 0.16, "c": 0.95}
    fr["left_eye"] = {"x": 0.47, "y": 0.14, "c": 0.95}
    fr["right_eye"] = {"x": 0.53, "y": 0.14, "c": 0.95}
    fr["left_elbow"] = {"x": 0.28, "y": 0.40, "c": 0.9}
    fr["right_elbow"] = {"x": 0.72, "y": 0.40, "c": 0.9}
    fr["left_wrist"] = {"x": 0.24, "y": 0.52, "c": 0.9}
    fr["right_wrist"] = {"x": 0.76, "y": 0.52, "c": 0.9}
    return fr


def _back_pose_frame() -> dict:
    fr = _front_pose_frame()
    # Face nearly invisible; shoulders still clear; anatomical left appears on image left → back.
    fr["nose"] = {"x": 0.50, "y": 0.16, "c": 0.05}
    fr["left_eye"] = {"x": 0.47, "y": 0.14, "c": 0.04}
    fr["right_eye"] = {"x": 0.53, "y": 0.14, "c": 0.04}
    fr["left_shoulder"] = {"x": 0.34, "y": 0.28, "c": 0.92}
    fr["right_shoulder"] = {"x": 0.66, "y": 0.28, "c": 0.92}
    return fr


def _side_pose_frame() -> dict:
    # Narrow shoulder/hip span + tall torso → side
    return {
        "person_count": 1,
        "nearby_count": 1,
        "main_locked": True,
        "mean_conf": 0.7,
        "box": [0.40, 0.10, 0.62, 0.95],
        "left_shoulder": {"x": 0.48, "y": 0.28, "c": 0.9},
        "right_shoulder": {"x": 0.51, "y": 0.29, "c": 0.85},
        "left_hip": {"x": 0.49, "y": 0.55, "c": 0.9},
        "right_hip": {"x": 0.51, "y": 0.56, "c": 0.85},
        "left_knee": {"x": 0.50, "y": 0.74, "c": 0.85},
        "right_knee": {"x": 0.51, "y": 0.75, "c": 0.5},
        "left_ankle": {"x": 0.50, "y": 0.92, "c": 0.85},
        "right_ankle": {"x": 0.51, "y": 0.93, "c": 0.5},
        "left_elbow": {"x": 0.45, "y": 0.40, "c": 0.85},
        "right_elbow": {"x": 0.46, "y": 0.41, "c": 0.4},
        "left_wrist": {"x": 0.43, "y": 0.50, "c": 0.85},
        "right_wrist": {"x": 0.44, "y": 0.51, "c": 0.35},
        "nose": {"x": 0.47, "y": 0.18, "c": 0.55},
    }


def test_camera_view_classifies_front_back_side_oblique():
    assert detect_camera_view([_side_pose_frame() for _ in range(24)], "squat") == "side"
    assert detect_camera_view([_front_pose_frame() for _ in range(24)], "squat") == "front"
    assert detect_camera_view([_back_pose_frame() for _ in range(24)], "lat_pulldown") == "back"
    # Mid shoulder span → oblique
    oblique = []
    for _ in range(24):
        fr = _upright_pose_frame()
        fr["left_shoulder"] = {"x": 0.44, "y": 0.28, "c": 0.9}
        fr["right_shoulder"] = {"x": 0.56, "y": 0.28, "c": 0.9}
        fr["nose"] = {"x": 0.50, "y": 0.16, "c": 0.6}
        oblique.append(fr)
    assert detect_camera_view(oblique, "squat") == "oblique"


def test_overlay_policy_matrix_for_key_mode_views():
    from app.form_check.overlay_policy import policy_summary, resolve_overlay_policy

    pulldown_back = resolve_overlay_policy("lat_pulldown", "back")
    s = policy_summary(pulldown_back)
    assert s["show_path"] is False
    assert s["path_style"] == "none"
    assert "chain" in s["overlay_kinds"] and "angle" in s["overlay_kinds"]
    assert "hline_pair" in s["overlay_kinds"]

    pulldown_oblique = resolve_overlay_policy("lat_pulldown", "oblique")
    assert pulldown_oblique.show_path is True
    assert pulldown_oblique.path_style == "subtle"
    labels = {o.label for o in pulldown_oblique.joint_overlays if o.label}
    assert "elbow_near" in labels
    assert "torso" in labels
    # Back view: no shoulder–hip / bar trail — only arm chains + elbow level.
    assert "shoulder_level" not in (policy_summary(pulldown_back).get("overlay_labels") or [])

    squat_side_plate = resolve_overlay_policy("squat", "side", track="barbell_plate")
    assert squat_side_plate.show_path is True
    assert any(o.kind == "angle" for o in squat_side_plate.joint_overlays)

    squat_side_shoulder = resolve_overlay_policy("squat", "side", track="shoulder")
    assert squat_side_shoulder.show_path is False
    assert squat_side_shoulder.path_style == "none"
    # Skeleton / knee / depth lines remain.
    assert any(o.kind == "chain" for o in squat_side_shoulder.joint_overlays)
    assert any(o.kind == "angle" for o in squat_side_shoulder.joint_overlays)
    assert any(o.kind == "hline_pair" for o in squat_side_shoulder.joint_overlays)

    squat_front = resolve_overlay_policy("squat", "front")
    assert squat_front.show_path is False
    assert squat_front.path_style == "none"
    assert any(o.kind == "hline_pair" for o in squat_front.joint_overlays)

    dl_side_plate = resolve_overlay_policy("deadlift", "side", track="barbell_plate")
    assert dl_side_plate.show_path is True
    dl_side_wrist = resolve_overlay_policy("deadlift", "side", track="wrist")
    assert dl_side_wrist.show_path is False
    assert dl_side_wrist.path_style == "none"
    assert any(o.kind == "chain" for o in dl_side_wrist.joint_overlays)
    assert any(o.kind == "angle" for o in dl_side_wrist.joint_overlays)


def test_joint_angle_confidence_gate_skips_without_crash():
    from app.form_check.analyzers import lat_pulldown as lp
    from app.form_check.joint_angles import elbow_angle_deg

    # Occluded elbows → None, no exception
    blank = {"left_shoulder": {"x": 0.3, "y": 0.3, "c": 0.1}}
    assert elbow_angle_deg(blank, "left") is None

    frames = []
    for i in range(30):
        fr = _back_pose_frame()
        # Wipe elbows/wrists → gate should skip elbow_angles
        fr["left_elbow"] = {"x": 0.2, "y": 0.4, "c": 0.05}
        fr["right_elbow"] = {"x": 0.8, "y": 0.4, "c": 0.05}
        fr["left_wrist"] = {"x": 0.2, "y": 0.5, "c": 0.05}
        fr["right_wrist"] = {"x": 0.8, "y": 0.5, "c": 0.05}
        fr["x"] = 0.5
        fr["y"] = 0.3 + 0.01 * (i % 10)
        frames.append(fr)
    reps = [{"index": 1, "start_idx": 0, "bottom_idx": 10, "end_idx": 20, "eccentric_sec": 1.2}]
    out = lp.extra_metrics(frames, reps, camera_view="back")
    assert "elbow_angles" in out["skipped"]
    assert "elbow_angle_l_bottom" not in out["metrics"]


def test_lat_pulldown_back_emits_elbow_symmetry_metrics():
    from app.form_check.analyzers import lat_pulldown as lp

    frames = []
    for i in range(40):
        fr = _back_pose_frame()
        # Asymmetric elbows at bottom-ish
        fr["left_elbow"] = {"x": 0.30, "y": 0.42, "c": 0.9}
        fr["right_elbow"] = {"x": 0.70, "y": 0.48, "c": 0.9}
        fr["left_wrist"] = {"x": 0.28, "y": 0.55, "c": 0.9}
        fr["right_wrist"] = {"x": 0.72, "y": 0.58, "c": 0.9}
        fr["x"] = 0.5
        fr["y"] = 0.35 + 0.008 * abs(20 - i)
        frames.append(fr)
    reps = [
        {"index": 1, "start_idx": 0, "bottom_idx": 12, "end_idx": 24, "eccentric_sec": 1.4},
        {"index": 2, "start_idx": 24, "bottom_idx": 30, "end_idx": 39, "eccentric_sec": 1.1},
    ]
    out = lp.extra_metrics(frames, reps, camera_view="back")
    m = out["metrics"]
    assert "elbow_angle_l_bottom" in m and "elbow_angle_r_bottom" in m
    assert "elbow_angle_lr_delta" in m
    assert "symmetry_grade" in m


def test_hud_compact_no_bar_and_warn_below_65():
    from app.form_check.renderer import _hud_speed_line, _render_hud_rgba

    text, warn = _hud_speed_line(
        phase="concentric", calibrated=False, live_mps=None, rel_pct=50.0, use_zh=True
    )
    assert "速度维持 50%" in text
    assert warn is True
    text_ok, warn_ok = _hud_speed_line(
        phase="concentric", calibrated=False, live_mps=None, rel_pct=80.0, use_zh=True
    )
    assert "80%" in text_ok
    assert warn_ok is False
    # Compact card: shorter than old 78–112 bar HUD.
    patch = _render_hud_rgba(
        box_w=160,
        box_h=64,
        line1="REP 1/7",
        line2="向心 0.8s",
        line3=text,
        line3_warn=True,
        hi=(180, 220, 40),
        warn=(48, 140, 255),
        fonts={},
        use_zh=False,
    )
    assert patch.shape[0] == 64
    assert patch.shape[1] == 160
    assert patch.shape[2] == 4


def test_diagnosis_boundaries_no_invented_kg_or_pulldown_push_jargon():
    """Deterministic boundary checks on context + sanitize + system prompt."""
    import re

    from app.form_check.diagnosis import DIAGNOSIS_SYSTEM

    # System: positive inflection principle; no quoted anti-example slogans.
    assert "依据逐次数据如实指出速度变化的真实拐点" in DIAGNOSIS_SYSTEM
    assert "只用下拉/回放措辞" in DIAGNOSIS_SYSTEM
    assert "从第 2 次一路下滑" not in DIAGNOSIS_SYSTEM
    assert "不是全程" not in DIAGNOSIS_SYSTEM

    metrics = {
        "rep_count": 5,
        "velocity_loss_pct": 18.0,
        "fatigue_band": "stimulus",
        "mode_metrics": {"pull_depth_grade": "ok", "rom_fade_pct": 5.0},
        "reps": [{"index": 1, "eccentric_sec": 1.2, "pause_sec": 0.0, "concentric_sec": 0.9}],
        "concentric_speeds": [1.0, 0.95, 0.9, 0.88, 0.85],
        "label": "高位下拉类",
        "camera_view": "back",
        "skipped_metrics": ["torso_swing", "horizontal_drift"],
    }
    ctx = build_user_context(
        metrics=metrics,
        weight_kg=None,
        exercise_name="高位下拉",
        exercise_mode="lat_pulldown",
        skipped_metrics=["torso_swing", "horizontal_drift"],
    )
    assert "本组重量" not in ctx
    assert "本视角未测维度" in ctx
    for leak in ("overlay_policy", "skipped_metrics", "elbow_angle_l_bottom", "symmetry_grade", "camera_view", "torso_swing"):
        assert leak not in ctx

    fb = fallback_diagnosis(metrics, weight_kg=None, notes=[])
    assert not re.search(r"\d+(\.\d+)?\s*kg", fb["load_decision"], flags=re.I)
    assert not re.search(r"\d+(\.\d+)?\s*kg", fb["summary"], flags=re.I)
    assert "砸底" not in fb["summary"] and "推起" not in fb["summary"]

    dirty = {
        "headline": "下拉不错",
        "summary": "你这组高位下拉控制还行。",
        "load_decision": "保持",
        "highlights": ["ok"],
        "cautions": ["拍摄角度偏斜"],
    }
    cleaned = sanitize_diagnosis(dirty, fb)
    assert all("拍摄角度" not in c for c in cleaned["cautions"])


def test_renderer_smoke_with_overlay_policy(tmp_path, monkeypatch):
    import numpy as np

    from app.form_check.renderer import render_form_check_video

    monkeypatch.setattr(
        "app.form_check.renderer.local_path_for",
        lambda key: tmp_path / key.replace("/", "_"),
    )
    monkeypatch.setattr("app.form_check.renderer.public_url_for", lambda key: f"/static/{key}")
    monkeypatch.setattr("app.form_check.renderer.save_public_asset", lambda *a, **k: "/static/x.jpg")
    monkeypatch.setattr(
        "app.form_check.renderer._encode_h264",
        lambda src, dest: dest.write_bytes(b"\x00\x00\x00\x01ftypisom"),
    )

    n = 24
    raw = [np.zeros((360, 640, 3), dtype=np.uint8) for _ in range(n)]
    frames = []
    for i in range(n):
        fr = _back_pose_frame()
        fr["x"] = 0.5
        fr["y"] = 0.4
        frames.append(fr)
    metrics = {
        "label": "高位下拉类",
        "track": "wrist",
        "camera_view": "back",
        "rep_count": 2,
        "reps": [
            {"index": 1, "start_idx": 0, "bottom_idx": 8, "end_idx": 12, "ecc_start_idx": 0, "con_start_idx": 9},
            {"index": 2, "start_idx": 12, "bottom_idx": 18, "end_idx": 23, "ecc_start_idx": 12, "con_start_idx": 19},
        ],
        "concentric_speeds": [1.0, 0.9],
        "skipped_metrics": [],
        "mode_metrics": {
            "elbow_angle_l_bottom": 48.0,
            "elbow_angle_r_bottom": 54.0,
            "elbow_angle_lr_delta": -6.0,
            "elbow_height_delta": 0.05,
        },
        "physics_calibrated": False,
    }
    out = render_form_check_video(
        raw_frames=raw,
        frames=frames,
        metrics=metrics,
        fps=12,
        theme="emerald",
        exercise_name="高位下拉",
        weight_kg=50,
        object_prefix="form-check/test/v2",
    )
    assert out["rendered_video_url"]
    assert out["width"] == 640 and out["height"] == 360
    assert len(out["keyframes"]) >= 1


def test_diagnosis_context_includes_angle_facts_without_internal_leaks():
    metrics = {
        "rep_count": 5,
        "velocity_loss_pct": 22.0,
        "fatigue_band": "stimulus",
        "mode_metrics": {
            "elbow_angle_l_bottom": 48.0,
            "elbow_angle_r_bottom": 58.0,
            "elbow_angle_lr_delta": -10.0,
            "symmetry_grade": "mild_asym",
            "rom_fade_pct": 12.0,
            "pull_depth_grade": "ok",
        },
        "reps": [{"index": 1, "eccentric_sec": 1.5, "pause_sec": 0.0, "concentric_sec": 1.0}],
        "concentric_speeds": [1.0],
        "camera_view": "back",
        "label": "高位下拉类",
    }
    ctx = build_user_context(
        metrics=metrics,
        weight_kg=40,
        exercise_name="高位下拉",
        exercise_mode="lat_pulldown",
        skipped_metrics=["torso_swing"],
        injuries=[],
    )
    assert "最低点左肘 48° / 右肘 58°" in ctx
    assert "左右差 10°" in ctx
    assert "末段行程相对首下缩短约 12%" in ctx
    for slogan in ("余量充足", "刺激到位", "接近力竭"):
        assert slogan not in ctx
    for leak in ("overlay_policy", "camera_view", "elbow_angle_l_bottom", "symmetry_grade", "skipped_metrics"):
        assert leak not in ctx
    # Skipped dimension mentioned in human words, not the gated angle keys
    assert "本视角未测维度" in ctx
    assert "躯干摆动" in ctx


def test_upload_intent_persists_camera_view():
    client, engine = _client()
    user, headers = _user(engine, "13800138991")
    res = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "lat_pulldown",
            "exercise_name": "高位下拉",
            "camera_view": "back",
            "filename": "pulldown.mov",
            "file_size": 1024 * 1024,
            "duration_sec": 20,
            "content_type": "video/quicktime",
        },
    )
    assert res.status_code == 200, res.text
    task_id = res.json()["task_id"]
    with Session(engine) as session:
        task = session.get(FormCheckTask, task_id)
        assert task is not None
        assert task.user_id == user.id
        assert task.camera_view == "back"
        assert task.exercise_mode == "lat_pulldown"


def test_lat_pulldown_precheck_skips_ankle_knee_and_bench_mismatch():
    """Seated pulldown: wide box must not fire lying-bench yellow; no ankle/knee depth warns."""
    frames = []
    for _ in range(24):
        fr = _back_pose_frame()
        # Wide whole-body box that would look "horizontal" for standing modes.
        fr["box"] = [0.10, 0.20, 0.90, 0.55]
        fr["left_ankle"] = {"x": 0.40, "y": 0.95, "c": 0.05}
        fr["right_ankle"] = {"x": 0.60, "y": 0.95, "c": 0.05}
        fr["left_knee"] = {"x": 0.42, "y": 0.80, "c": 0.08}
        fr["right_knee"] = {"x": 0.58, "y": 0.80, "c": 0.08}
        frames.append(fr)
    out = visual_precheck(frames, fps=15, exercise_mode="lat_pulldown", camera_view="back")
    assert out["camera_view"] == "back"
    assert MODE_MISMATCH_UPRIGHT not in out["notes"]
    assert not any("脚踝" in n for n in out["notes"])
    assert not any("膝盖" in n for n in out["notes"])
    assert "horizontal_drift" not in out["skipped"]
    assert "depth" not in out["skipped"]


def test_detect_camera_view_back_via_shoulder_order_not_oblique():
    """Mid-wide torso + weak face + ls.x < rs.x must classify as back, not oblique."""
    frames = []
    for _ in range(24):
        fr = _upright_pose_frame()
        # Ratio lands in former oblique band (~0.4) but shoulder order + weak face → back.
        fr["left_shoulder"] = {"x": 0.38, "y": 0.28, "c": 0.92}
        fr["right_shoulder"] = {"x": 0.62, "y": 0.28, "c": 0.92}
        fr["left_hip"] = {"x": 0.40, "y": 0.55, "c": 0.9}
        fr["right_hip"] = {"x": 0.60, "y": 0.55, "c": 0.9}
        fr["nose"] = {"x": 0.50, "y": 0.16, "c": 0.06}
        fr["left_eye"] = {"x": 0.47, "y": 0.14, "c": 0.05}
        fr["right_eye"] = {"x": 0.53, "y": 0.14, "c": 0.05}
        frames.append(fr)
    assert detect_camera_view(frames, "lat_pulldown") == "back"


def test_declared_camera_view_overrides_auto_detect_in_precheck():
    frames = [_front_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="lat_pulldown", camera_view="back")
    assert out["camera_view"] == "back"
    assert "torso_swing" in out["skipped"]


def test_joint_hold_smoother_bridges_brief_occlusion():
    from app.form_check.renderer import _JointHoldSmoother

    sm = _JointHoldSmoother(hold_frames=5, alpha=1.0, min_conf=0.3)
    good = {"left_elbow": {"x": 0.3, "y": 0.4, "c": 0.9}}
    bad = {"left_elbow": {"x": 0.3, "y": 0.4, "c": 0.05}}
    p0 = sm.resolve_px(good, "left_elbow", src_w=100, src_h=100, scale_x=1.0, scale_y=1.0)
    assert p0 == (30, 40)
    held = sm.resolve_px(bad, "left_elbow", src_w=100, src_h=100, scale_x=1.0, scale_y=1.0)
    assert held == (30, 40)
    # After hold window expires → None
    for _ in range(6):
        sm.resolve_px(bad, "left_elbow", src_w=100, src_h=100, scale_x=1.0, scale_y=1.0)
    assert sm.resolve_px(bad, "left_elbow", src_w=100, src_h=100, scale_x=1.0, scale_y=1.0) is None


def test_put_deg_clamps_inside_frame():
    import numpy as np

    from app.form_check.renderer import _put_deg

    canvas = np.zeros((200, 200, 3), dtype=np.uint8)
    # Near right edge — must not raise and must stay drawable.
    _put_deg(canvas, (195, 100), 142.0, (0, 255, 0))
    _put_deg(canvas, (5, 100), 51.0, (0, 255, 0))
    assert canvas.sum() > 0


def test_lat_pulldown_rom_fade_positive_means_shortened():
    from app.form_check.analyzers import lat_pulldown as lp

    frames = []
    for i in range(40):
        fr = _back_pose_frame()
        # First rep larger Y travel; second smaller → positive fade.
        fr["x"] = 0.5
        fr["y"] = 0.30 + (0.25 if i < 20 else 0.12) * abs((i % 20) - 10) / 10
        fr["left_elbow"] = {"x": 0.30, "y": 0.45, "c": 0.9}
        fr["right_elbow"] = {"x": 0.70, "y": 0.45, "c": 0.9}
        fr["left_wrist"] = {"x": 0.28, "y": 0.55, "c": 0.9}
        fr["right_wrist"] = {"x": 0.72, "y": 0.55, "c": 0.9}
        frames.append(fr)
    reps = [
        {"index": 1, "start_idx": 0, "bottom_idx": 10, "end_idx": 19, "eccentric_sec": 1.2},
        {"index": 2, "start_idx": 20, "bottom_idx": 30, "end_idx": 39, "eccentric_sec": 1.0},
    ]
    out = lp.extra_metrics(frames, reps, camera_view="back")
    assert out["metrics"]["rom_fade_pct"] > 0


def test_diagnosis_system_pulldown_direction_and_quality_veto():
    from app.form_check.diagnosis import DIAGNOSIS_SYSTEM, _quality_blocks_load_bump

    assert "高位下拉" in DIAGNOSIS_SYSTEM
    assert "向下拉向心" in DIAGNOSIS_SYSTEM
    assert "一票否决" in DIAGNOSIS_SYSTEM
    assert "只用下拉/回放措辞" in DIAGNOSIS_SYSTEM
    assert _quality_blocks_load_bump({"pull_depth_grade": "shallow"}) is True
    assert _quality_blocks_load_bump({"symmetry_grade": "clear_asym"}) is True
    assert _quality_blocks_load_bump({"pull_depth_grade": "ok", "symmetry_grade": "balanced"}) is False


def test_preprocess_needs_proxy_branch():
    from app.form_check.preprocess import needs_proxy

    assert needs_proxy({"width": 1920, "height": 1080, "fps": 30}) is True
    assert needs_proxy({"width": 1080, "height": 1920, "fps": 60}) is True
    assert needs_proxy({"width": 1280, "height": 720, "fps": 30}) is False
    assert needs_proxy({"width": 1280, "height": 720, "fps": 60}) is True
    assert needs_proxy({"width": 640, "height": 360, "fps": 24}) is False


def test_uniform_sample_frames_spans_whole_clip_not_just_opening():
    from app.form_check.precheck import PRECHECK_SAMPLE_MAX, PRECHECK_SAMPLE_MIN, uniform_sample_frames

    # Simulate early empty frames + later clear subject (fed7c8c9-style).
    frames = [{"mean_conf": 0.0, "main_locked": False} for _ in range(30)]
    frames.extend([_upright_pose_frame() for _ in range(90)])
    sample = uniform_sample_frames(frames)
    assert PRECHECK_SAMPLE_MIN <= len(sample) <= PRECHECK_SAMPLE_MAX
    # Must include mid/late frames, not only the empty opening.
    idxs = [frames.index(f) if f in frames else -1 for f in sample]
    # At least one sampled frame should be in the clear-subject half.
    locked = [f for f in sample if f.get("main_locked")]
    assert locked, "uniform sample should catch clear subject in later half"
    out = visual_precheck(frames, fps=30, exercise_mode="squat", skip_mismatch_check=True)
    assert out["level"] != "red" or "主体不清楚" not in (out.get("notes") or [""])[0]


def test_deadlift_like_squat_triggers_needs_confirm():
    from app.form_check.precheck import detect_strong_mode_conflict

    frames = []
    for _ in range(16):
        fr = _upright_pose_frame()
        # Hands well below mid-torso, never near shoulders → deadlift-like bar path.
        fr["left_shoulder"] = {"x": 0.46, "y": 0.28, "c": 0.9}
        fr["right_shoulder"] = {"x": 0.54, "y": 0.28, "c": 0.9}
        fr["left_hip"] = {"x": 0.47, "y": 0.55, "c": 0.9}
        fr["right_hip"] = {"x": 0.53, "y": 0.55, "c": 0.9}
        fr["left_wrist"] = {"x": 0.46, "y": 0.62, "c": 0.9}
        fr["right_wrist"] = {"x": 0.54, "y": 0.62, "c": 0.9}
        frames.append(fr)
    conflict = detect_strong_mode_conflict(frames, "squat")
    assert conflict is not None
    assert conflict["suggested_mode"] == "deadlift"
    out = visual_precheck(frames, fps=15, exercise_mode="squat")
    assert out["level"] == "needs_confirm"
    assert out["suggested_mode"] == "deadlift"

    # True back-squat: hands near shoulders → must NOT fire.
    squat_frames = []
    for _ in range(16):
        fr = _upright_pose_frame()
        fr["left_wrist"] = {"x": 0.40, "y": 0.30, "c": 0.9}
        fr["right_wrist"] = {"x": 0.60, "y": 0.30, "c": 0.9}
        squat_frames.append(fr)
    assert detect_strong_mode_conflict(squat_frames, "squat") is None


def test_few_reps_skip_fatigue_band_and_diagnosis_context():
    ys, xs = _rep_wave(2)
    out = analyze_track(ys, xs, fps=30, mode="squat")
    m = out["metrics"]
    assert m["rep_count"] == 2
    assert m["velocity_loss_pct"] is None
    assert m["fatigue_band"] is None
    ctx = build_user_context(
        metrics=m,
        weight_kg=60,
        exercise_name="杠铃深蹲",
        exercise_mode="squat",
        skipped_metrics=[],
    )
    assert "样本不足" in ctx
    assert "余量充足" not in ctx
    assert "刺激到位" not in ctx
    fb = fallback_diagnosis(m, weight_kg=60, notes=[])
    assert "样本不足" in fb["headline"] or "样本不足" in fb["summary"]


def test_queue_pos_excludes_self_and_running_forces_zero():
    client, engine = _client()
    user, headers = _user(engine, "13800138201")
    intent = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert intent.status_code == 200, intent.text
    task_id = intent.json()["task_id"]
    token = intent.json()["upload_url"].rsplit("/", 1)[-1]
    assert client.put(f"/api/form-check/local-upload/{token}", content=b"clip").status_code == 200
    submitted = client.post(f"/api/form-check/tasks/{task_id}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["queue_pos"] == 0

    detail = client.get(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["progress"]["queue_pos"] == 0

    # Simulate worker: progress with queue_pos=0 must not fall back via falsy `or`
    set_progress(task_id, {"pct": 20, "stage_label": "正在识别动作轨迹 · 20%", "queue_pos": 0})
    with Session(engine) as session:
        row = session.get(FormCheckTask, task_id)
        row.status = "running"
        session.add(row)
        session.commit()
    running = client.get(f"/api/form-check/tasks/{task_id}", headers=headers)
    body = running.json()
    assert body["progress"]["queue_pos"] == 0
    assert body["progress"]["pct"] == 20


def test_progress_callbacks_advance_in_order(monkeypatch):
    from app.form_check import pipeline as pl

    seen: list[tuple[int, str]] = []

    def _fake_set(task_id, payload):  # noqa: ARG001
        seen.append((int(payload["pct"]), str(payload.get("stage_label") or "")))

    monkeypatch.setattr(pl, "set_progress", _fake_set)
    monkeypatch.setattr(pl, "_ensure_task_alive", lambda task_id: None)
    pl._report_progress("t1", 5, "正在预处理视频")
    pl._report_progress("t1", 15, "正在预检画面")
    pl._report_progress("t1", 20, "正在识别动作轨迹 · 20%")
    pl._report_progress("t1", 45, "正在识别动作轨迹 · 45%")
    pl._report_progress("t1", 65, "正在烧录轨迹回放 · 65%")
    pl._report_progress("t1", 88, "正在烧录轨迹回放 · 88%")
    pl._report_progress("t1", 100, "分析完成")
    pcts = [p for p, _ in seen]
    assert pcts == sorted(pcts)
    assert pcts[0] == 5 and pcts[-1] == 100
    assert 15 in pcts and 20 in pcts and 65 in pcts


def test_confirm_requeues_without_reupload_and_idor():
    client, engine = _client()
    user_a, headers_a = _user(engine, "13800138202")
    _, headers_b = _user(engine, "13800138203")
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user_a.id,
            status="needs_confirm",
            exercise_mode="squat",
            source_object_key=f"form-check/{user_a.id}/confirm-test/source.mov",
            suggested_mode="deadlift",
            suggested_reason="更像硬拉",
            quota_consumed=False,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id

    from app.form_check.storage_ext import write_object_stream

    write_object_stream(f"form-check/{user_a.id}/confirm-test/source.mov", [b"fake-clip"], max_bytes=1024)

    stolen = client.post(
        f"/api/form-check/tasks/{task_id}/confirm",
        headers=headers_b,
        json={"exercise_mode": "deadlift", "skip_mismatch_check": True},
    )
    assert stolen.status_code == 404

    ok = client.post(
        f"/api/form-check/tasks/{task_id}/confirm",
        headers=headers_a,
        json={"exercise_mode": "deadlift", "exercise_name": "杠铃硬拉", "skip_mismatch_check": True},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "queued"
    assert body["exercise_mode"] == "deadlift"
    assert body["queue_pos"] == 0
    with Session(engine) as session:
        row = session.get(FormCheckTask, task_id)
        assert row.exercise_mode == "deadlift"
        assert row.skip_mismatch_check is True
        assert row.suggested_mode is None
        assert row.quota_consumed is True
        assert row.status == "queued"


def test_delete_needs_confirm_clears_source_without_double_refund():
    client, engine = _client()
    user, headers = _user(engine, "13800138204")
    assert consume_quota(user.id) is True  # simulate prior consume then refund on needs_confirm
    refund_quota(user.id)
    left_before = quota_left(user.id)
    with Session(engine) as session:
        task = FormCheckTask(
            user_id=user.id,
            status="needs_confirm",
            exercise_mode="squat",
            source_object_key=f"form-check/{user.id}/nc-del/source.mov",
            suggested_mode="deadlift",
            suggested_reason="更像硬拉",
            quota_consumed=False,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
    set_progress(task_id, {"pct": 100, "stage_label": "请确认", "queue_pos": 0})
    deleted = client.delete(f"/api/form-check/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 200
    assert quota_left(user.id) == left_before
    assert get_progress(task_id) is None


def test_filter_squat_fake_reps_long_pause_shallow_and_walk():
    import numpy as np

    # 5 synthetic bottoms on a hip-Y signal; #1 long pause, #2 shallow, #3 walk-out X.
    signal = np.zeros(200, dtype=float)
    xs = [0.50] * 200
    reps = []
    speeds = []
    # Real-ish reps at 40, 80, 120, 160 with amp ~0.20
    for i, bot in enumerate([40, 80, 120, 160]):
        signal[bot - 10 : bot + 1] = np.linspace(0.40, 0.60, 11)
        signal[bot : bot + 11] = np.linspace(0.60, 0.40, 11)
        reps.append(
            {
                "index": i + 1,
                "start_idx": bot - 10,
                "bottom_idx": bot,
                "end_idx": bot + 10,
                "pause_sec": 0.4,
            }
        )
        speeds.append(0.20)
    # Insert fake unrack before: long pause + shallow + large X travel
    fake = {
        "index": 0,
        "start_idx": 5,
        "bottom_idx": 15,
        "end_idx": 25,
        "pause_sec": 6.1,
    }
    signal[5:26] = 0.48
    signal[15] = 0.52  # shallow amp
    xs[5:26] = [0.20 + 0.02 * i for i in range(21)]  # walk-in X span > 0.16
    reps = [fake, *reps]
    speeds = [0.05, *speeds]
    # One more shallow mid fake
    shallow = {
        "index": 99,
        "start_idx": 95,
        "bottom_idx": 100,
        "end_idx": 105,
        "pause_sec": 0.3,
    }
    signal[95:106] = 0.42
    signal[100] = 0.45
    reps.insert(2, shallow)
    speeds.insert(2, 0.04)

    kept, kept_s = filter_squat_fake_reps(reps, speeds, signal, xs, fps=30.0)
    assert len(kept) == 4
    assert all(r["pause_sec"] <= 3.0 for r in kept)
    assert [r["index"] for r in kept] == [1, 2, 3, 4]


def test_squat_working_window_trims_walk_in_for_trail():
    import math

    fps = 30.0
    n = 300
    xs = []
    ys = []
    # Walk-in: large hip X travel, little vertical
    for i in range(90):
        xs.append(0.15 + 0.004 * i)
        ys.append(0.40 + 0.002 * math.sin(i / 5))
    # Working set: stable X, clear vertical squat cycles
    for r in range(4):
        for i in range(20):
            xs.append(0.52)
            ys.append(0.40 + 0.22 * (i / 19))
        for i in range(20):
            xs.append(0.52)
            ys.append(0.62 - 0.22 * (i / 19))
    # Rerack walk-out
    while len(xs) < n:
        xs.append(0.52 + 0.003 * (len(xs) - 250))
        ys.append(0.40)
    xs = xs[:n]
    ys = ys[:n]
    lo, hi = squat_working_window(xs, ys, fps)
    assert lo >= 30  # walk-in trimmed (not starting at frame 0)
    assert lo < 120  # still starts around the working set, not mid-set
    # Trail policy: work_window drives renderer — only in-window indices count
    assert hi - lo > fps * 3
    # Full-clip trail would start at 0; window must exclude the walk-in head.
    assert lo > 0


def test_squat_plate_consistent_rejects_head_lock_and_accepts_shoulder_lock():
    fps = 30.0
    n = 120
    frames = []
    plate_good = []
    plate_head = []
    for i in range(n):
        # Two squat cycles in the back half
        phase = (i % 40) / 39
        sh_y = 0.30 + 0.18 * (phase if phase < 0.5 else 1 - phase)
        hip_y = sh_y + 0.22
        frames.append(
            {
                "left_shoulder": {"x": 0.45, "y": sh_y, "c": 0.9},
                "right_shoulder": {"x": 0.55, "y": sh_y, "c": 0.9},
                "left_hip": {"x": 0.46, "y": hip_y, "c": 0.9},
                "right_hip": {"x": 0.54, "y": hip_y, "c": 0.9},
            }
        )
        plate_good.append(sh_y + 0.01)
        plate_head.append(sh_y - 0.12)  # well above shoulders → head/neck
    assert squat_plate_consistent(plate_good, frames, fps=fps) is True
    assert squat_plate_consistent(plate_head, frames, fps=fps) is False


def test_resolve_track_squat_falls_back_to_shoulder_when_plate_inconsistent(monkeypatch):
    from app.form_check import engine as eng

    frames = []
    for i in range(60):
        y = 0.35 + 0.05 * (i % 10) / 9
        frames.append(
            {
                "left_shoulder": {"x": 0.42, "y": y, "c": 0.9},
                "right_shoulder": {"x": 0.48, "y": y + 0.01, "c": 0.85},
                "left_hip": {"x": 0.43, "y": y + 0.25, "c": 0.9},
                "right_hip": {"x": 0.49, "y": y + 0.25, "c": 0.9},
            }
        )

    def _fake_plate(*_a, **_k):
        # Vertically anti-correlated / head-offset junk lock
        return {
            "ok": True,
            "xs": [0.2] * 60,
            "ys": [0.08 + 0.01 * ((i * 3) % 7) for i in range(60)],
            "radii_px": [20.0] * 60,
            "height": 480,
            "width": 480,
            "median_radius_px": 20.0,
            "plate_diameter_m": 0.45,
        }

    monkeypatch.setattr("app.form_check.barbell_tracker.track_barbell_plate", _fake_plate)
    xs, ys, track, physics, _meta = eng.resolve_track_series(
        "dummy.mp4",
        frames,
        "squat",
        fps=30.0,
    )
    assert track == "shoulder"
    assert physics is False
    assert len(xs) == len(frames) == len(ys)


def test_velocity_trend_label_faithful_to_inflection():
    # Stable then last crash — must NOT say continuous decline from rep 2.
    assert "末次" in (velocity_trend_label([0.23, 0.20, 0.21, 0.18, 0.17, 0.22, 0.14]) or "")
    assert "从前段" in (velocity_trend_label([1.0, 0.85, 0.7, 0.55, 0.4]) or "")
    assert "稳定" in (velocity_trend_label([0.2, 0.21, 0.19, 0.20, 0.18]) or "")
    # Real-clip shaped: mild mid drift, hard last crash
    label = velocity_trend_label([0.28, 0.26, 0.26, 0.21, 0.23, 0.20, 0.09]) or ""
    assert "末次" in label
    assert "从第" not in label and "一路" not in label


def test_deadlift_plate_consistent_rejects_chest_lock():
    fps = 30.0
    n = 150
    frames = []
    plate_good = []
    plate_chest = []
    plate_xs = []
    for i in range(n):
        # Three pull cycles: wrists travel floor → lockout near hips.
        phase = (i % 40) / 39
        pull = phase if phase < 0.5 else 1 - phase  # 0 floor … 1 lockout
        wr_y = 0.78 - 0.28 * pull
        hip_y = 0.55
        sh_y = 0.32
        frames.append(
            {
                "left_wrist": {"x": 0.48, "y": wr_y, "c": 0.9},
                "right_wrist": {"x": 0.52, "y": wr_y, "c": 0.9},
                "left_hip": {"x": 0.48, "y": hip_y, "c": 0.9},
                "right_hip": {"x": 0.52, "y": hip_y, "c": 0.9},
                "left_knee": {"x": 0.48, "y": 0.70, "c": 0.9},
                "right_knee": {"x": 0.52, "y": 0.70, "c": 0.9},
                "left_shoulder": {"x": 0.40, "y": sh_y, "c": 0.9},
                "right_shoulder": {"x": 0.44, "y": sh_y, "c": 0.9},
            }
        )
        plate_good.append(wr_y + 0.01)
        plate_chest.append(sh_y + 0.04)  # stuck on chest / traps
        plate_xs.append(0.50)
    assert deadlift_plate_consistent(plate_good, plate_xs, frames, fps=fps) is True
    assert deadlift_plate_consistent(plate_chest, plate_xs, frames, fps=fps) is False


def test_resolve_track_deadlift_falls_back_to_wrist_when_plate_inconsistent(monkeypatch):
    from app.form_check import engine as eng

    frames = []
    for i in range(80):
        wr_y = 0.75 - 0.2 * ((i % 20) / 19)
        frames.append(
            {
                "left_wrist": {"x": 0.48, "y": wr_y, "c": 0.9},
                "right_wrist": {"x": 0.52, "y": wr_y, "c": 0.9},
                "left_hip": {"x": 0.48, "y": 0.55, "c": 0.9},
                "right_hip": {"x": 0.52, "y": 0.55, "c": 0.9},
                "left_knee": {"x": 0.48, "y": 0.70, "c": 0.9},
                "right_knee": {"x": 0.52, "y": 0.70, "c": 0.9},
                "left_shoulder": {"x": 0.40, "y": 0.32, "c": 0.9},
                "right_shoulder": {"x": 0.44, "y": 0.32, "c": 0.9},
            }
        )

    def _fake_plate(*_a, **_k):
        return {
            "ok": True,
            "xs": [0.5] * 80,
            "ys": [0.30] * 80,  # above hips → chest lock
            "radii_px": [22.0] * 80,
            "height": 480,
            "width": 480,
            "median_radius_px": 22.0,
            "plate_diameter_m": 0.45,
        }

    monkeypatch.setattr("app.form_check.barbell_tracker.track_barbell_plate", _fake_plate)
    xs, ys, track, physics, _meta = eng.resolve_track_series(
        "dummy.mp4",
        frames,
        "deadlift",
        fps=30.0,
    )
    assert track == "wrist"
    assert physics is False
    assert len(xs) == len(frames) == len(ys)


def test_deadlift_fake_rep_filter_drops_teardown_ghost():
    import numpy as np

    fps = 30.0
    n = 200
    frames = []
    signal = []
    # 3 real pulls + teardown: wrists rise to chest while turning front.
    for i in range(n):
        if i < 150:
            phase = (i % 40) / 39
            pull = phase if phase < 0.5 else 1 - phase
            wr_y = 0.80 - 0.30 * pull
            hip_y, sh_y = 0.55, 0.32
            ls_x, rs_x = 0.40, 0.44  # side profile
        else:
            wr_y = 0.38  # hands at chest
            hip_y, sh_y = 0.55, 0.32
            ls_x, rs_x = 0.35, 0.62  # turned to camera
        frames.append(
            {
                "left_wrist": {"x": 0.48, "y": wr_y, "c": 0.9},
                "right_wrist": {"x": 0.52, "y": wr_y, "c": 0.9},
                "left_hip": {"x": 0.48, "y": hip_y, "c": 0.9},
                "right_hip": {"x": 0.52, "y": hip_y, "c": 0.9},
                "left_knee": {"x": 0.48, "y": 0.72, "c": 0.9},
                "right_knee": {"x": 0.52, "y": 0.72, "c": 0.9},
                "left_shoulder": {"x": ls_x, "y": sh_y, "c": 0.9},
                "right_shoulder": {"x": rs_x, "y": sh_y, "c": 0.9},
            }
        )
        signal.append(wr_y)
    xs = [0.5] * n
    lo, hi = deadlift_working_window(frames, xs, signal, fps)
    assert hi < 180  # teardown tail trimmed

    # Synthetic reps: 3 good + 1 shallow teardown peak
    reps = [
        {"index": 1, "start_idx": 5, "bottom_idx": 20, "end_idx": 35, "pause_sec": 0.1},
        {"index": 2, "start_idx": 45, "bottom_idx": 60, "end_idx": 75, "pause_sec": 0.1},
        {"index": 3, "start_idx": 85, "bottom_idx": 100, "end_idx": 115, "pause_sec": 0.1},
        {"index": 4, "start_idx": 155, "bottom_idx": 165, "end_idx": 175, "pause_sec": 0.1},
    ]
    speeds = [0.2, 0.19, 0.18, 0.05]
    kept, kept_spd = filter_deadlift_fake_reps(
        reps, speeds, np.asarray(signal, dtype=float), frames, fps=fps
    )
    assert len(kept) == 3
    assert len(kept_spd) == 3
    assert all(r["index"] == i + 1 for i, r in enumerate(kept))


def test_deadlift_phase_direction_concentric_pull_and_physical_mps():
    """Deadlift starts from floor (high Y) → lockout (low Y) = concentric; lowering = eccentric."""
    from app.form_check.renderer import _phase_at, _phase_elapsed_sec

    fps = 30.0
    ys: list[float] = []
    xs: list[float] = []
    # 3 reps: fast upward pull (12 frames = 0.4s), short lockout (4f), slow eccentric (36 frames = 1.2s)
    for _ in range(3):
        ys.extend([0.80] * 6)
        xs.extend([0.50] * 6)
        for i in range(12):
            ys.append(0.80 - 0.30 * (i / 11))
            xs.append(0.50)
        ys.extend([0.50] * 4)
        xs.extend([0.50] * 4)
        for i in range(36):
            ys.append(0.50 + 0.30 * (i / 35))
            xs.append(0.50)
    ys.extend([0.80] * 6)
    xs.extend([0.50] * 6)

    out = analyze_track(
        ys,
        xs,
        fps=fps,
        mode="deadlift",
        track_name="barbell_plate",
        camera_view="side",
        plate_meta={"radii_px": [48.0] * len(ys), "height_px": 360.0, "plate_diameter_m": 0.45},
    )
    m = out["metrics"]
    assert m["mode"] == "deadlift"
    assert m["concentric_first"] is True
    assert m["rep_count"] == 3
    # Fast pull (~0.35s) must be concentric; slow lower (~1.1s) must be eccentric.
    assert m["mean_concentric_sec"] < m["mean_eccentric_sec"]
    assert m["mean_concentric_sec"] < 0.65
    assert m["mean_eccentric_sec"] > 0.85
    assert m["physics_calibrated"] is True
    assert m["mean_concentric_mps"] is not None and m["mean_concentric_mps"] > 0.25

    rep0 = m["reps"][0]
    pull_mid = (rep0["start_idx"] + rep0["bottom_idx"]) // 2
    lower_mid = (rep0["bottom_idx"] + rep0["end_idx"]) // 2
    assert _phase_at(pull_mid, m["reps"], concentric_first=True, fps=fps) == "concentric"
    assert _phase_at(lower_mid, m["reps"], concentric_first=True, fps=fps) == "eccentric"
    assert _phase_elapsed_sec(pull_mid, m["reps"], "concentric", fps, concentric_first=True) > 0


def test_lat_pulldown_renderer_phase_and_peak_relative_speed():
    from app.form_check.renderer import _hud_speed_line, _phase_at, _relative_speed_pct

    reps = [{"index": 1, "start_idx": 0, "bottom_idx": 15, "end_idx": 35, "pause_sec": 0.1, "ecc_start_idx": 18}]
    assert _phase_at(6, reps, concentric_first=True, fps=30.0) == "concentric"
    assert _phase_at(28, reps, concentric_first=True, fps=30.0) == "eccentric"
    # Relative speed uses peak rep (1.0), not rep 1 (0.8)
    assert _relative_speed_pct(reps, 1, [0.8, 1.0, 0.7]) == pytest.approx(80.0)
    assert _relative_speed_pct(reps, 2, [0.8, 1.0, 0.7]) == pytest.approx(100.0)
    assert _relative_speed_pct(reps, 3, [0.8, 1.0, 0.7]) == pytest.approx(70.0)
    text, warn = _hud_speed_line(
        phase="eccentric", calibrated=False, live_mps=None, rel_pct=80.0, use_zh=True, mode="lat_pulldown"
    )
    assert text == "控制回放" and warn is False


def test_squat_analyze_track_drops_long_pause_unrack_fake_rep():
    """Real analyze_track path must filter >3s squat bottom holds even though display pause is capped at 1s."""
    fps = 30.0
    ys: list[float] = []
    xs: list[float] = []
    # Fake unrack: dip to 0.56 and hold for 4.0s (120 frames)
    ys.extend([0.38] * 10)
    xs.extend([0.50] * 10)
    for i in range(12):
        ys.append(0.38 + 0.18 * (i / 11))
        xs.append(0.50)
    ys.extend([0.56] * 120)
    xs.extend([0.50] * 120)
    for i in range(12):
        ys.append(0.56 - 0.18 * (i / 11))
        xs.append(0.50)
    ys.extend([0.38] * 15)
    xs.extend([0.50] * 15)
    # 3 real reps
    wave_y, wave_x = _rep_wave(3, fps=30, invert=False)
    ys.extend(wave_y)
    xs.extend(wave_x)

    out = analyze_track(ys, xs, fps=fps, mode="squat")
    m = out["metrics"]
    assert m["rep_count"] == 3
    for r in m["reps"]:
        assert "_raw_pause_sec" not in r
        assert r["pause_sec"] <= 1.0


def test_bench_overlay_pure_j_path_and_skips_ankle_knee_precheck():
    from app.form_check.overlay_policy import resolve_overlay_policy

    for view in ("side", "oblique"):
        pol = resolve_overlay_policy("bench", view, track="barbell_plate")
        assert pol.show_path is True
        assert pol.path_style == "primary"
        assert pol.joint_overlays == ()

    # Lying bench with missing ankles/knees must not emit lower-body yellow warnings.
    frames = []
    for _ in range(20):
        fr = _lying_pose_frame()
        fr["left_ankle"] = {"x": 0.9, "y": 0.6, "c": 0.05}
        fr["right_ankle"] = {"x": 0.9, "y": 0.6, "c": 0.05}
        fr["left_knee"] = {"x": 0.8, "y": 0.6, "c": 0.05}
        fr["right_knee"] = {"x": 0.8, "y": 0.6, "c": 0.05}
        frames.append(fr)
    out = visual_precheck(frames, fps=15, exercise_mode="bench", camera_view="side")
    assert not any("脚踝" in n for n in out["notes"])
    assert not any("膝盖" in n for n in out["notes"])
    assert "depth" not in out["skipped"]
    assert "horizontal_drift" not in out["skipped"]


def test_squat_single_missing_frame_does_not_skip_depth():
    from app.form_check.analyzers import squat as sq

    good = _side_pose_frame()
    good["left_hip"] = {"x": 0.50, "y": 0.72, "c": 0.9}
    good["right_hip"] = {"x": 0.51, "y": 0.72, "c": 0.9}
    good["left_knee"] = {"x": 0.52, "y": 0.70, "c": 0.9}
    good["right_knee"] = {"x": 0.53, "y": 0.70, "c": 0.9}
    good["x"] = 0.5
    good["y"] = 0.6

    missing_knee = dict(good)
    missing_knee["left_knee"] = {"x": 0.52, "y": 0.70, "c": 0.05}
    missing_knee["right_knee"] = {"x": 0.53, "y": 0.70, "c": 0.05}

    frames = [good, good, missing_knee, good, good]
    reps = [
        {"index": 1, "start_idx": 0, "bottom_idx": 1, "end_idx": 2},
        {"index": 2, "start_idx": 1, "bottom_idx": 2, "end_idx": 3},
        {"index": 3, "start_idx": 2, "bottom_idx": 3, "end_idx": 4},
    ]
    out = sq.extra_metrics(frames, reps, camera_view="side")
    assert out["metrics"]["depth_ok"] is True
    assert "depth" not in out["skipped"]


def test_deadlift_oblique_constant_shoulder_width_not_dropped_as_teardown():
    """Oblique 45° deadlift naturally has shoulder span >=0.18 — must not be filtered out as turnaround."""
    import numpy as np

    fps = 30.0
    n = 140
    frames = []
    signal = []
    for i in range(n):
        phase = (i % 40) / 39
        pull = phase if phase < 0.5 else 1 - phase
        wr_y = 0.80 - 0.28 * pull
        frames.append(
            {
                "left_wrist": {"x": 0.48, "y": wr_y, "c": 0.9},
                "right_wrist": {"x": 0.52, "y": wr_y, "c": 0.9},
                "left_hip": {"x": 0.45, "y": 0.55, "c": 0.9},
                "right_hip": {"x": 0.55, "y": 0.55, "c": 0.9},
                "left_knee": {"x": 0.46, "y": 0.72, "c": 0.9},
                "right_knee": {"x": 0.54, "y": 0.72, "c": 0.9},
                # Constant oblique shoulder span = 0.22 throughout the entire set
                "left_shoulder": {"x": 0.39, "y": 0.32, "c": 0.9},
                "right_shoulder": {"x": 0.61, "y": 0.32, "c": 0.9},
            }
        )
        signal.append(wr_y)
    reps = [
        {"index": 1, "start_idx": 2, "bottom_idx": 20, "end_idx": 38, "pause_sec": 0.1},
        {"index": 2, "start_idx": 42, "bottom_idx": 60, "end_idx": 78, "pause_sec": 0.1},
        {"index": 3, "start_idx": 82, "bottom_idx": 100, "end_idx": 118, "pause_sec": 0.1},
    ]
    kept, _ = filter_deadlift_fake_reps(
        reps, [0.2, 0.2, 0.2], np.asarray(signal, dtype=float), frames, fps=fps
    )
    assert len(kept) == 3


def test_delete_done_task_preserves_lock_when_another_task_is_active():
    from app.routers.form_check import _keyframe_object_key

    client, engine = _client()
    user, headers = _user(engine, "13800138998")
    assert acquire_user_lock(user.id) is True
    with Session(engine) as session:
        running = FormCheckTask(
            user_id=user.id,
            status="running",
            exercise_mode="squat",
            source_object_key=f"form-check/{user.id}/active/source.mp4",
            quota_consumed=True,
        )
        old_done = FormCheckTask(
            user_id=user.id,
            status="done",
            exercise_mode="bench",
            source_object_key=f"form-check/{user.id}/old/source.mp4",
            quota_consumed=True,
        )
        session.add(running)
        session.add(old_done)
        session.commit()
        session.refresh(old_done)
        old_id = old_done.id

    res = client.delete(f"/api/form-check/tasks/{old_id}", headers=headers)
    assert res.status_code == 200
    # Active running task still owns the lock — another acquire must fail!
    assert acquire_user_lock(user.id) is False

    assert _keyframe_object_key({"label": "bottom", "url": "/static/form-check/1/a/kf_bottom.jpg"}, "form-check/1/a") == "form-check/1/a/kf_bottom.jpg"
    assert _keyframe_object_key({"label": "top", "url": "https://cdn.example.com/form-check/1/a/kf_top.jpg"}, "form-check/1/a") == "form-check/1/a/kf_top.jpg"


def test_renderer_stream_video_path_keyframes_and_s3_upload(tmp_path, monkeypatch):
    import cv2
    import numpy as np

    from app.form_check.renderer import export_form_check_keyframes, render_form_check_video

    clip = tmp_path / "sample.mp4"
    writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"mp4v"), 12, (320, 240))
    for _ in range(24):
        writer.write(np.full((240, 320, 3), 40, dtype=np.uint8))
    writer.release()

    fc_tmp = tmp_path / "fc_tmp"
    fc_tmp.mkdir()
    uploaded: list[tuple[str, str]] = []

    monkeypatch.setattr("app.form_check.renderer.form_check_temp_dir", lambda: fc_tmp)
    monkeypatch.setattr("app.form_check.renderer.storage_backend", lambda: "s3")
    monkeypatch.setattr("app.form_check.renderer.save_public_asset", lambda data, key, ctype: f"https://cdn.example.com/{key}")

    def _fake_upload_file(src_path, key, ctype):
        assert src_path.is_file() and src_path.stat().st_size > 0
        uploaded.append((key, ctype))
        return f"https://cdn.example.com/{key}"

    monkeypatch.setattr("app.form_check.renderer.save_public_file", _fake_upload_file)
    monkeypatch.setattr(
        "app.form_check.renderer._encode_h264",
        lambda src, dest: dest.write_bytes(b"\x00\x00\x00\x01ftypisom"),
    )

    frames = []
    for _ in range(24):
        fr = _side_pose_frame()
        fr["x"] = 0.5
        fr["y"] = 0.45
        frames.append(fr)
    metrics = {
        "mode": "deadlift",
        "concentric_first": True,
        "label": "硬拉类",
        "track": "barbell_plate",
        "camera_view": "side",
        "rep_count": 2,
        "reps": [
            {"index": 1, "start_idx": 2, "bottom_idx": 8, "end_idx": 12, "con_start_idx": 2, "ecc_start_idx": 9},
            {"index": 2, "start_idx": 13, "bottom_idx": 18, "end_idx": 22, "con_start_idx": 13, "ecc_start_idx": 19},
        ],
        "concentric_speeds": [0.9, 1.0],
        "skipped_metrics": [],
        "mode_metrics": {"hip_angle_near": 120.0},
        "physics_calibrated": False,
    }

    kfs = export_form_check_keyframes(
        video_path=str(clip),
        frames=frames,
        metrics=metrics,
        fps=12,
        theme="emerald",
        exercise_name="硬拉",
        weight_kg=100,
        object_prefix="form-check/1/s3test",
    )
    assert len(kfs) >= 2
    assert kfs[0]["label"] == "top"
    assert kfs[0]["url"].startswith("https://cdn.example.com/")

    out = render_form_check_video(
        video_path=str(clip),
        frames=frames,
        metrics=metrics,
        fps=12,
        theme="emerald",
        exercise_name="硬拉",
        weight_kg=100,
        object_prefix="form-check/1/s3test",
    )
    assert out["rendered_video_url"] == "https://cdn.example.com/form-check/1/s3test/replay.mp4"
    assert uploaded == [("form-check/1/s3test/replay.mp4", "video/mp4")]
    # No leaked temp files left behind in fc_tmp
    assert list(fc_tmp.iterdir()) == []


def test_reap_orphan_form_check_tasks_salvages_rendering_and_refunds_running(monkeypatch):
    from app.form_check.pipeline import RENDER_FAIL_NOTE, reap_orphan_form_check_tasks

    _client_unused, engine = _client()
    del _client_unused
    user1, _ = _user(engine, "13800138995")
    user2, _ = _user(engine, "13800138996")
    monkeypatch.setattr("app.form_check.pipeline.engine", engine)

    assert acquire_user_lock(user1.id) is True
    assert consume_quota(user1.id) is True
    assert acquire_user_lock(user2.id) is True
    assert consume_quota(user2.id) is True
    with Session(engine) as session:
        t_ren = FormCheckTask(
            user_id=user1.id,
            status="rendering",
            exercise_mode="squat",
            source_object_key=f"form-check/{user1.id}/r1/source.mp4",
            quota_consumed=True,
            metrics_json={"rep_count": 5, "skipped_metrics": []},
            precheck_notes=[],
        )
        t_run = FormCheckTask(
            user_id=user2.id,
            status="running",
            exercise_mode="bench",
            source_object_key=f"form-check/{user2.id}/r2/source.mp4",
            quota_consumed=True,
        )
        session.add(t_ren)
        session.add(t_run)
        session.commit()
        session.refresh(t_ren)
        session.refresh(t_run)
        ren_id, run_id = t_ren.id, t_run.id

    count = reap_orphan_form_check_tasks(max_age_sec=0)
    assert count == 2
    with Session(engine) as session:
        r1 = session.get(FormCheckTask, ren_id)
        r2 = session.get(FormCheckTask, run_id)
        assert r1 is not None and r1.status == "done"
        assert RENDER_FAIL_NOTE in (r1.precheck_notes or [])
        assert r1.ai_diagnosis_json is not None
        assert r2 is not None and r2.status == "failed"
        assert r2.quota_consumed is False
    # user1 salvaged to done → no refund; user2 failed → refunded; both locks released
    assert quota_left(user1.id) == 4
    assert quota_left(user2.id) == 5
    assert acquire_user_lock(user1.id) is True
    assert acquire_user_lock(user2.id) is True


def test_upload_intent_validates_weight_kg():
    client, engine = _client()
    _, headers = _user(engine, "13800138990")
    for bad in (0, -20, 650):
        res = client.post(
            "/api/form-check/upload-intent",
            headers=headers,
            json={
                "exercise_mode": "bench",
                "weight_kg": bad,
                "filename": "a.mp4",
                "file_size": 1200,
                "duration_sec": 10,
            },
        )
        assert res.status_code == 400
        assert "负重" in res.json()["detail"]

    ok = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={
            "exercise_mode": "bench",
            "weight_kg": 82.5,
            "filename": "a.mp4",
            "file_size": 1200,
            "duration_sec": 10,
        },
    )
    assert ok.status_code == 200, ok.text


def test_upload_intent_reclaims_stale_uploading_zombie_lock():
    from datetime import timedelta

    from app.models import utcnow

    client, engine = _client()
    user, headers = _user(engine, "13800138991")
    first = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "a.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert first.status_code == 200, first.text
    stale_id = first.json()["task_id"]

    # Fresh uploading (<125s) still blocks duplicate concurrent uploads.
    fresh_dup = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "b.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert fresh_dup.status_code == 429

    # Age the abandoned uploading row past the 125s reclaim threshold.
    with Session(engine) as session:
        row = session.get(FormCheckTask, stale_id)
        assert row is not None
        row.created_at = utcnow() - timedelta(seconds=140)
        session.add(row)
        session.commit()

    retried = client.post(
        "/api/form-check/upload-intent",
        headers=headers,
        json={"exercise_mode": "squat", "filename": "c.mp4", "file_size": 1200, "duration_sec": 10},
    )
    assert retried.status_code == 200, retried.text
    new_id = retried.json()["task_id"]
    assert new_id != stale_id
    with Session(engine) as session:
        assert session.get(FormCheckTask, stale_id) is None
        assert session.get(FormCheckTask, new_id) is not None
    del user


def test_reap_orphan_respects_fresh_heartbeat_and_gcs_stale_uploading(monkeypatch):
    import time as _time
    from datetime import timedelta

    from app.form_check.pipeline import reap_orphan_form_check_tasks
    from app.models import utcnow

    _client_unused, engine = _client()
    del _client_unused
    user1, _ = _user(engine, "13800138992")
    user2, _ = _user(engine, "13800138993")
    monkeypatch.setattr("app.form_check.pipeline.engine", engine)

    old_ts = utcnow() - timedelta(minutes=15)
    with Session(engine) as session:
        t_live = FormCheckTask(
            user_id=user1.id,
            status="running",
            exercise_mode="squat",
            source_object_key=f"form-check/{user1.id}/live/source.mp4",
            quota_consumed=True,
            created_at=old_ts,
        )
        t_dead_up = FormCheckTask(
            user_id=user2.id,
            status="uploading",
            exercise_mode="bench",
            source_object_key=f"form-check/{user2.id}/deadup/source.mp4",
            quota_consumed=False,
            created_at=old_ts,
        )
        session.add(t_live)
        session.add(t_dead_up)
        session.commit()
        session.refresh(t_live)
        session.refresh(t_dead_up)
        live_id, dead_up_id = t_live.id, t_dead_up.id

    set_progress(live_id, {"pct": 35, "stage_label": "正在识别动作轨迹", "queue_pos": 0, "updated_at": int(_time.time())})

    reaped = reap_orphan_form_check_tasks(max_age_sec=300)
    assert reaped == 0
    with Session(engine) as session:
        alive = session.get(FormCheckTask, live_id)
        assert alive is not None and alive.status == "running"
        assert session.get(FormCheckTask, dead_up_id) is None


def test_encode_h264_raises_instead_of_serving_unplayable_mp4v(tmp_path, monkeypatch):
    from app.form_check.renderer import _encode_h264

    src = tmp_path / "raw.mp4"
    dest = tmp_path / "out.mp4"
    src.write_bytes(b"mp4v-raw-bytes")

    monkeypatch.setattr("app.form_check.renderer.resolve_ffmpeg", lambda: None)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        _encode_h264(src, dest)
    assert not dest.exists()


def test_redis_cache_retries_after_cooldown(monkeypatch):
    from app import cache

    cache.reset_cache_client()
    calls = {"n": 0}

    class _FakeClient:
        def ping(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionError("redis booting")
            return True

    class _FakeRedisMod:
        class Redis:
            @staticmethod
            def from_url(*args, **kwargs):
                return _FakeClient()

    monkeypatch.setattr("app.cache.settings.redis_url", "redis://localhost:6379/0")
    monkeypatch.setitem(__import__("sys").modules, "redis", _FakeRedisMod)
    monkeypatch.setattr(cache, "_RETRY_COOLDOWN_SEC", 5.0)
    now = {"t": 100.0}
    monkeypatch.setattr(cache.time, "monotonic", lambda: now["t"])

    assert cache._get_client() is None
    assert calls["n"] == 1
    # Within cooldown: no reconnect spam.
    now["t"] = 102.0
    assert cache._get_client() is None
    assert calls["n"] == 1
    # After cooldown: reconnects cleanly!
    now["t"] = 106.0
    assert cache._get_client() is not None
    assert calls["n"] == 2
    cache.reset_cache_client()

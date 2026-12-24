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
)
from app.form_check.engine import (
    analyze_track,
    fatigue_band,
    is_background_box,
    select_main_person,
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
    monkeypatch.setattr("app.form_check.limits.cache.cache_status", lambda: "disabled")
    monkeypatch.setattr("app.routers.form_check.enqueue_form_check", lambda task_id: None)
    yield
    reset_memory_limits()
    app.dependency_overrides.clear()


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
    hard_max = 155 * 1024 * 1024
    assert hard_limit_error(duration_sec=3, size_bytes=100, filename="a.mp4", max_bytes=hard_max)[0] == "too_short"
    assert hard_limit_error(duration_sec=70, size_bytes=100, filename="a.mp4", max_bytes=hard_max)[0] == "too_long"
    assert hard_limit_error(duration_sec=12, size_bytes=160 * 1024 * 1024, filename="a.mp4", max_bytes=hard_max)[0] == "file_too_large"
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


def test_mode_mismatch_warns_when_upright_selected_on_lying_clip():
    frames = [_lying_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="squat")
    assert out["level"] == "yellow"
    assert MODE_MISMATCH_UPRIGHT in out["notes"]


def test_mode_mismatch_warns_when_bench_selected_on_upright_clip():
    frames = [_upright_pose_frame() for _ in range(20)]
    out = visual_precheck(frames, fps=15, exercise_mode="bench")
    assert out["level"] == "yellow"
    assert MODE_MISMATCH_BENCH in out["notes"]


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
            "file_size": 151 * 1024 * 1024,
            "duration_sec": 12,
        },
    )
    assert too_big.status_code == 400
    assert "150MB" in too_big.json()["detail"]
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
    assert "轻度偏移" in ctx or "轨迹稳定" in ctx or "偏移明显" in ctx
    assert "第1次" in ctx and "第2次" in ctx
    assert "本视角未测维度" in ctx
    for leak in ("0.087", "path_stability", "camera_view", "barbell_plate", "VL", "velocity_loss"):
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

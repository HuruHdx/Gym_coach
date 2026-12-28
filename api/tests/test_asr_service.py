"""/coach 语音转文字 L0 确定性单测（0 Token · 不连火山上游）。"""

from __future__ import annotations

import io
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from app import cache
from app.auth import AuthContext, bind_auth
from app.brain import asr_service
from app.config import settings
from app.main import app


def _make_wav(*, duration_sec: float = 1.0, rate: int = 16000, channels: int = 1, sampwidth: int = 2) -> bytes:
    nframes = max(1, int(rate * duration_sec))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(rate)
        # 静音 PCM
        frame = b"\x00" * (sampwidth * channels)
        wf.writeframes(frame * nframes)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.pop(bind_auth, None)


def test_validate_wav_rejects_bad_magic_channels_rate_and_duration():
    with pytest.raises(Exception) as exc:
        asr_service._validate_wav_and_extract_pcm(b"not-a-wav")
    assert exc.value.status_code == 400

    stereo = _make_wav(channels=2)
    with pytest.raises(Exception) as exc2:
        asr_service._validate_wav_and_extract_pcm(stereo)
    assert "单声道" in exc2.value.detail

    bad_rate = _make_wav(rate=44100)
    with pytest.raises(Exception) as exc3:
        asr_service._validate_wav_and_extract_pcm(bad_rate)
    assert "16kHz" in exc3.value.detail

    too_short = _make_wav(duration_sec=0.1)
    with pytest.raises(Exception) as exc4:
        asr_service._validate_wav_and_extract_pcm(too_short)
    assert "太短" in exc4.value.detail

    pcm, dur = asr_service._validate_wav_and_extract_pcm(_make_wav(duration_sec=0.5))
    assert len(pcm) == int(16000 * 0.5) * 2
    assert 0.49 <= dur <= 0.51


def test_asr_available_requires_enabled_and_credentials(monkeypatch):
    monkeypatch.setattr(settings, "asr_enabled", False)
    monkeypatch.setattr(settings, "asr_api_key", "k")
    monkeypatch.setattr(settings, "asr_ws_url", "wss://example")
    assert asr_service.asr_available() is False

    monkeypatch.setattr(settings, "asr_enabled", True)
    monkeypatch.setattr(settings, "asr_api_key", "")
    monkeypatch.setattr(settings, "asr_app_id", "app")
    monkeypatch.setattr(settings, "asr_access_key", "")
    assert asr_service.asr_available() is False

    monkeypatch.setattr(settings, "asr_access_key", "tok")
    assert asr_service.asr_available() is True

    monkeypatch.setattr(settings, "asr_api_key", "new-key")
    monkeypatch.setattr(settings, "asr_app_id", "")
    monkeypatch.setattr(settings, "asr_access_key", "")
    assert asr_service.asr_available() is True


def test_chat_asr_mock_without_credentials(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "asr_enabled", False)
    monkeypatch.setattr(settings, "asr_api_key", "")
    monkeypatch.setattr(settings, "asr_app_id", "")
    monkeypatch.setattr(settings, "asr_access_key", "")
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: True)

    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=1)
    client = TestClient(app)
    r = client.post(
        "/api/chat/asr",
        files=[("file", ("voice.wav", _make_wav(duration_sec=0.8), "audio/wav"))],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mock"] is True
    assert "练胸" in body["text"]
    assert body["duration_sec"] > 0


def test_chat_asr_unavailable_non_mock_returns_503(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "asr_enabled", False)
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: True)

    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=1)
    client = TestClient(app)
    r = client.post(
        "/api/chat/asr",
        files=[("file", ("voice.wav", _make_wav(duration_sec=0.8), "audio/wav"))],
    )
    assert r.status_code == 503
    assert "暂未开启语音识别" in r.json()["detail"]


def test_chat_asr_rate_limit_429(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "asr_enabled", False)
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: False)

    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=7)
    client = TestClient(app)
    r = client.post(
        "/api/chat/asr",
        files=[("file", ("voice.wav", _make_wav(duration_sec=0.8), "audio/wav"))],
    )
    assert r.status_code == 429


def test_chat_asr_quota_refund_on_upstream_failure(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "asr_enabled", True)
    monkeypatch.setattr(settings, "asr_api_key", "test-key")
    monkeypatch.setattr(settings, "asr_ws_url", "wss://example.invalid/asr")
    monkeypatch.setattr(settings, "asr_daily_quota", 5)
    monkeypatch.setattr(settings, "asr_unlimited_user_ids", "")
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: True)

    counters = {"incr": 0, "decr": 0}

    def _incr(key, ttl_sec=None):
        counters["incr"] += 1
        return counters["incr"]

    def _decr(key, floor=0):
        counters["decr"] += 1
        return max(floor, counters["incr"] - counters["decr"])

    monkeypatch.setattr(cache, "incr", _incr)
    monkeypatch.setattr(cache, "decr_floor", _decr)

    async def _boom(*_a, **_k):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(asr_service, "_recognize_via_volc", _boom)

    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=9)
    client = TestClient(app)
    r = client.post(
        "/api/chat/asr",
        files=[("file", ("voice.wav", _make_wav(duration_sec=0.8), "audio/wav"))],
    )
    assert r.status_code == 502
    assert counters["incr"] == 1
    assert counters["decr"] == 1


def test_pack_and_parse_frames_roundtrip_text():
    frame = asr_service._build_full_client_request(42)
    assert frame[0] == 0x11
    assert frame[1] == 0x10
    assert frame[2] == 0x11

    audio = asr_service._build_audio_chunk(b"\x00\x01" * 100, is_last=False)
    assert audio[1] == 0x20
    last = asr_service._build_audio_chunk(b"", is_last=True)
    assert last[1] == 0x22

    # 构造一个无 sequence、无压缩的假服务端 JSON 帧（手工 gzip）
    import gzip
    import json

    payload = gzip.compress(json.dumps({"result": {"text": "练背"}}, ensure_ascii=False).encode())
    server = struct.pack(">BBBB", 0x11, 0x90, 0x01, 0x00) + struct.pack(">I", len(payload)) + payload
    kind, text = asr_service._parse_server_frame(server)
    assert kind == "text"
    assert text == "练背"

    final = struct.pack(">BBBB", 0x11, 0x92, 0x01, 0x00) + struct.pack(">I", len(payload)) + payload
    kind2, text2 = asr_service._parse_server_frame(final)
    assert kind2 == "final_text"
    assert text2 == "练背"

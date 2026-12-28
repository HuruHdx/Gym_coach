"""/coach 语音转文字：严格 WAV→PCM 校验 + 租户限流/日配额 + 火山豆包 Seed-ASR 2.0 WebSocket 客户端。"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import logging
import struct
import uuid
import wave
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, UploadFile

from app import cache
from app.config import settings
from app.time_utils import today_cn

log = logging.getLogger("gym.asr")

_PCM_CHUNK_BYTES = 6400  # 16kHz / 16bit / mono · 200ms
_QUOTA_TTL_SEC = 36 * 3600
_MOCK_TEXT = "今天练胸，帮我安排四个动作"

# 二进制协议：v1 + 4-byte header
_B0 = (0x1 << 4) | 0x1  # protocol v1, header_size=1 → 4 bytes


@dataclass(frozen=True)
class AsrResult:
    text: str
    duration_sec: float
    mock: bool = False


def asr_available() -> bool:
    """凭证齐全且开关打开时才视为可调用上游。"""
    if not bool(settings.asr_enabled):
        return False
    if not (settings.asr_ws_url or "").strip():
        return False
    if (settings.asr_api_key or "").strip():
        return True
    return bool((settings.asr_app_id or "").strip() and (settings.asr_access_key or "").strip())


def _unlimited_uid_set() -> set[int]:
    out: set[int] = set()
    raw = str(getattr(settings, "asr_unlimited_user_ids", "") or "")
    for part in raw.replace(";", ",").split(","):
        p = part.strip()
        if p.isdigit():
            out.add(int(p))
    return out


def _is_quota_unlimited(uid: int) -> bool:
    if int(settings.asr_daily_quota or 0) <= 0:
        return True
    return int(uid) in _unlimited_uid_set()


def _quota_key(uid: int) -> str:
    return f"asr:quota:{uid}:{today_cn().isoformat()}"


def _try_consume_quota(uid: int) -> bool:
    if _is_quota_unlimited(uid):
        return True
    limit = int(settings.asr_daily_quota)
    key = _quota_key(uid)
    val = cache.incr(key, ttl_sec=_QUOTA_TTL_SEC)
    if val is None:
        return True  # Redis 不可用时优雅放行
    if val > limit:
        cache.decr_floor(key, floor=0)
        return False
    return True


def _refund_quota(uid: int) -> None:
    if _is_quota_unlimited(uid):
        return
    cache.decr_floor(_quota_key(uid), floor=0)


def _validate_wav_and_extract_pcm(data: bytes) -> tuple[bytes, float]:
    """魔数 + 声道/位深/采样率/时长门禁；返回纯 PCM 与时长（秒）。"""
    max_bytes = int(settings.asr_max_upload_bytes)
    max_sec = int(settings.asr_max_audio_sec)
    if not data:
        raise HTTPException(status_code=400, detail="上传的音频为空")
    if len(data) > max_bytes:
        mb = round(max_bytes / (1024 * 1024), 1)
        raise HTTPException(status_code=400, detail=f"音频文件不能超过 {mb:g}MB")
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise HTTPException(status_code=400, detail="仅支持 WAV 音频（16kHz / 16bit / 单声道）")

    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            pcm_bytes = wf.readframes(nframes)
    except wave.Error as exc:
        raise HTTPException(status_code=400, detail="WAV 文件损坏或格式无法解析") from exc

    if channels != 1:
        raise HTTPException(status_code=400, detail="仅支持单声道录音，请用麦克风直录后重试")
    if sampwidth != 2:
        raise HTTPException(status_code=400, detail="仅支持 16bit PCM WAV")
    if framerate != 16000:
        raise HTTPException(status_code=400, detail="仅支持 16kHz 采样率，请检查录音设置")
    if not pcm_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空，请重新录制")

    duration = len(pcm_bytes) / (framerate * sampwidth * channels)
    if duration < 0.3:
        raise HTTPException(status_code=400, detail="录音太短，请至少说半秒再松开")
    if duration > max_sec:
        raise HTTPException(status_code=400, detail=f"录音不能超过 {max_sec} 秒，请分段再说")
    return pcm_bytes, float(duration)


def _auth_headers() -> dict[str, str]:
    headers = {
        "X-Api-Resource-Id": (settings.asr_resource_id or "").strip() or "volc.seedasr.sauc.duration",
        "X-Api-Connect-Id": str(uuid.uuid4()),
    }
    api_key = (settings.asr_api_key or "").strip()
    if api_key:
        headers["X-Api-Key"] = api_key
    else:
        headers["X-Api-App-Key"] = (settings.asr_app_id or "").strip()
        headers["X-Api-Access-Key"] = (settings.asr_access_key or "").strip()
    return headers


def _pack_frame(b1: int, b2: int, payload: bytes) -> bytes:
    return struct.pack(">BBBB", _B0, b1, b2, 0x00) + struct.pack(">I", len(payload)) + payload


def _build_full_client_request(uid: int) -> bytes:
    body = {
        "user": {"uid": str(uid)},
        "audio": {
            "format": "pcm",
            "codec": "raw",
            "rate": 16000,
            "bits": 16,
            "channel": 1,
        },
        "request": {
            "model_name": "bigmodel",
            "enable_itn": True,
            "enable_punc": True,
            "enable_ddc": True,
        },
    }
    compressed = gzip.compress(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    # msg_type=0x1 flags=0x0 → b1=0x10；JSON+Gzip → b2=0x11
    return _pack_frame(0x10, 0x11, compressed)


def _build_audio_chunk(pcm_slice: bytes, *, is_last: bool) -> bytes:
    compressed = gzip.compress(pcm_slice)
    # msg_type=0x2；普通 flags=0x0 → 0x20；末包 flags=0x2 → 0x22；Raw+Gzip → b2=0x01
    b1 = 0x22 if is_last else 0x20
    return _pack_frame(b1, 0x01, compressed)


def _parse_server_frame(data: bytes) -> tuple[str, Any]:
    """返回 ('text'|'final_text'|'error'|'other', payload)。"""
    if not data or len(data) < 4:
        return ("other", None)
    b0, b1, b2 = data[0], data[1], data[2]
    header_size = (b0 & 0x0F) * 4
    if header_size < 4 or len(data) < header_size:
        return ("other", None)
    msg_type = (b1 >> 4) & 0x0F
    flags = b1 & 0x0F
    compression = b2 & 0x0F
    rest = data[header_size:]

    if msg_type == 0xF:
        if len(rest) < 8:
            return ("error", "上游返回错误但载荷过短")
        error_code = struct.unpack(">I", rest[:4])[0]
        msg_size = struct.unpack(">I", rest[4:8])[0]
        raw_msg = rest[8 : 8 + msg_size]
        if compression == 0x1 and raw_msg:
            try:
                raw_msg = gzip.decompress(raw_msg)
            except OSError:
                pass
        detail = raw_msg.decode("utf-8", errors="replace") if raw_msg else ""
        return ("error", f"ASR upstream error {error_code}: {detail}".strip())

    if msg_type == 0x9:
        # flags & 0x1 / 0x3 → 含 4 字节有符号 sequence
        if (flags & 0x1) or (flags & 0x3) == 0x3:
            if len(rest) < 4:
                return ("other", None)
            rest = rest[4:]
        if len(rest) < 4:
            return ("other", None)
        payload_size = struct.unpack(">I", rest[:4])[0]
        payload = rest[4 : 4 + payload_size]
        if compression == 0x1 and payload:
            try:
                payload = gzip.decompress(payload)
            except OSError as exc:
                log.warning("asr gzip decompress failed: %s", exc)
                return ("other", None)
        text = ""
        if payload:
            try:
                obj = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                log.warning("asr json parse failed: %s", exc)
                return ("other", None)
            result = obj.get("result") if isinstance(obj, dict) else None
            if isinstance(result, dict):
                text = str(result.get("text") or "").strip()
            elif isinstance(result, str):
                text = result.strip()
        kind = "final_text" if (flags & 0x2) else "text"
        return (kind, text)

    return ("other", None)


async def _ws_connect(url: str, headers: dict[str, str]):
    import websockets

    try:
        return await websockets.connect(url, additional_headers=headers, max_size=8 * 1024 * 1024)
    except TypeError:
        # 兼容 websockets<13 的 extra_headers
        return await websockets.connect(url, extra_headers=headers, max_size=8 * 1024 * 1024)


async def _recognize_via_volc(uid: int, pcm_bytes: bytes) -> str:
    url = (settings.asr_ws_url or "").strip()
    headers = _auth_headers()
    latest = ""

    ws = await _ws_connect(url, headers)
    try:
        await ws.send(_build_full_client_request(uid))

        total = len(pcm_bytes)
        offset = 0
        while offset < total:
            end = min(offset + _PCM_CHUNK_BYTES, total)
            chunk = pcm_bytes[offset:end]
            offset = end
            is_last = offset >= total
            await ws.send(_build_audio_chunk(chunk, is_last=is_last))

        # 若刚好整片切完且未发末包标志（理论上上面已标 is_last），兜底空尾包
        if total == 0:
            await ws.send(_build_audio_chunk(b"", is_last=True))

        while True:
            raw = await ws.recv()
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            kind, payload = _parse_server_frame(raw)
            if kind == "error":
                raise RuntimeError(str(payload))
            if kind in ("text", "final_text") and isinstance(payload, str) and payload.strip():
                latest = payload.strip()
            if kind == "final_text":
                break
    finally:
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass

    return latest


async def recognize_chat_audio(uid: int, upload: UploadFile) -> AsrResult:
    """POST /api/chat/asr 业务实现：校验 → 频控/配额 → 上游识别（失败原子退额）。"""
    data = await upload.read(int(settings.asr_max_upload_bytes) + 1)
    pcm_bytes, duration = _validate_wav_and_extract_pcm(data)

    if not cache.allow_rate_limit(
        f"asr:min:{uid}",
        limit=max(1, int(settings.asr_rate_limit_per_min)),
        window_sec=60,
    ):
        raise HTTPException(status_code=429, detail="语音识别太频繁，请稍后再试")

    available = asr_available()
    is_mock = (settings.llm_provider or "").strip().lower() == "mock"

    if not available:
        if is_mock:
            # mock 且未配真凭证：确定性测试文本，不扣额
            return AsrResult(text=_MOCK_TEXT, duration_sec=duration, mock=True)
        raise HTTPException(status_code=503, detail="当前暂未开启语音识别服务")

    if not _try_consume_quota(uid):
        raise HTTPException(status_code=429, detail="今日语音识别次数已用完，明天再来或改用打字")

    try:
        text = await asyncio.wait_for(
            _recognize_via_volc(uid, pcm_bytes),
            timeout=float(settings.asr_timeout_sec),
        )
    except asyncio.TimeoutError:
        _refund_quota(uid)
        log.warning("asr timeout uid=%s duration=%.2fs", uid, duration)
        raise HTTPException(status_code=504, detail="语音识别超时，请再说一次或改用打字") from None
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        _refund_quota(uid)
        log.exception("asr upstream failed uid=%s: %s", uid, exc)
        raise HTTPException(status_code=502, detail="语音识别暂时不可用，请稍后再试或改用打字") from None

    text = (text or "").strip()
    if not text:
        _refund_quota(uid)
        raise HTTPException(status_code=400, detail="没有听清，请靠近麦克风再说一次")

    return AsrResult(text=text, duration_sec=duration, mock=False)

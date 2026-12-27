"""模块 A · /coach 多模态拍照输入（1～3 张图）：上传防刷、魔数/脱敏校验、VLM 单图/多图联合提纯、缓存与配额回滚。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlmodel import Session, select

from app import cache
from app.brain.stream_events import emit_stage
from app.config import settings
from app.form_check.vlm_observer import VLM_POSTURE_GROUNDING_GUIDE
from app.models import ChatTurn, FeedbackEvent
from app.services import storage
from app.time_utils import today_cn

log = logging.getLogger("gym.vision")

_VALID_CATEGORIES = frozenset({"posture", "food", "equipment", "medical", "irrelevant", "unusable", "blocked"})

_BLOCKED_KEYWORDS = (
    "sensitivecontent",
    "contentfilter",
    "data_inspection_failed",
    "inappropriate",
    "content_blocked",
    "nsfw",
    "moderation",
    "审核",
    "敏感内容",
)

VISION_INTAKE_SYSTEM_PROMPT = f"""你是 GymCoach 的前置视觉事实提纯员。请客观、精准地识别用户上传的 1～3 张照片，提取可供主私教直接作答的结构化事实。

场景分类（category 必须严格取以下之一）：
- "posture"：力量训练 / 拉伸 / 健身动作静态照片（单张或多张起始/最低点对照）。
- "food"：餐食、外卖、盒饭、饮品、零食或食品营养成分表/配料表（多张可为包装正面净含量 + 背面每100g热量表，请联合推算整份数值）。
- "equipment"：健身房器械、自由重量、居家小器械或酒店健身房全景。
- "medical"：明显伤口、红肿淤青、皮肤破损、X光/CT/MRI/化验单/医院诊断书等医疗影像。
- "unusable"：极度模糊、过暗、被盖子/汤面完全遮挡而完全无法辨认主体内容。
- "irrelevant"：与训练、姿态、饮食、营养、器械、身材完全无关的风景/宠物/合同/聊天截图等。
- "blocked"：涉黄、暴力、违法违规内容。

动作静态姿态专项规则（复用）：
{VLM_POSTURE_GROUNDING_GUIDE}

餐食与营养标签规则：
- 对普通餐食/盒饭：识别每道菜品及大致分量，给出务实的食材清单 food_items（每项含 name、portion、kcal、protein_g、carbs_g、fat_g 估算），绝不没事找事拒答。
- 对营养成分表：准确抄录标注的热量与碳水/蛋白/脂肪，若附正面净含量则换算整份。

严格只输出 JSON（不要 Markdown 围栏以外的多余文字）：
{{
  "category": "posture|food|equipment|medical|irrelevant|unusable|blocked",
  "summary": "20~80字客观一句话摘要（餐食类请带上估算总热量与蛋白质克数，供后续多轮追问指代）",
  "facts": ["客观观察事实1", "客观观察事实2"],
  "food_items": [{{"name":"鸡胸肉","portion":"约150g","kcal":240,"protein_g":36,"carbs_g":0,"fat_g":5}}],
  "posture_observations": ["仅 posture 填 0~2 条清晰可见的静态姿态事实"],
  "equipment_names": ["仅 equipment 填可见器械名"],
  "unusable_reason": ""
}}
"""


class VisionContentBlockedError(Exception):
    """触发内容安全拦截：原图已物理删除，前端禁止原 key 重发。"""

    def __init__(self, message: str = "图片内容未通过安全审核，请更换合规照片重试") -> None:
        super().__init__(message)
        self.message = message


@dataclass
class VisionIntakeResult:
    image_keys: list[str]
    image_urls: list[str]
    category: str = "other"
    summary: str = ""
    facts_text: str = ""
    food_items: list[dict[str, Any]] = field(default_factory=list)
    posture_observations: list[str] = field(default_factory=list)
    equipment_names: list[str] = field(default_factory=list)
    unusable_reason: str = ""
    cache_hit: bool = False
    timed_out: bool = False
    elapsed_ms: int = 0
    tokens: int = 0
    attachments_payload: list[dict[str, Any]] = field(default_factory=list)

    def stats_dict(self) -> dict[str, Any]:
        return {
            "count": len(self.image_keys),
            "cache_hit": self.cache_hit,
            "timed_out": self.timed_out,
            "categories": [self.category] if self.category else [],
            "elapsed_ms": self.elapsed_ms,
            "tokens": self.tokens,
        }


def _unlimited_uid_set() -> set[int]:
    out: set[int] = set()
    for part in (settings.vision_unlimited_user_ids or "").split(","):
        p = part.strip()
        if p.isdigit():
            out.add(int(p))
    return out


def _is_quota_unlimited(uid: int) -> bool:
    if int(settings.vision_daily_quota or 0) <= 0:
        return True
    return uid in _unlimited_uid_set()


def _looks_like_video_magic(data: bytes, content_type: str = "", filename: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (filename or "").lower()
    if ct.startswith("video/") or fn.endswith((".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp")):
        return True
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        # 放行 HEIC/HEIF/AVIF 静态图，拦截 MP4/MOV/3GP 视频
        if brand not in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis"):
            return True
    if data[:4] == b"\x1a\x45\xdf\xa3":  # EBML (WebM/MKV)
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return True
    return False


def _validate_and_sanitize_image(data: bytes, *, content_type: str = "", filename: str = "") -> bytes:
    """魔数校验 + 拒收视频 + Pillow 纠偏/最小边门禁/最长边缩放 + 剥离 EXIF 编码为干净 JPEG。"""
    max_bytes = int(settings.vision_max_upload_bytes)
    if not data:
        raise HTTPException(status_code=400, detail="上传的图片为空")
    if len(data) > max_bytes:
        mb = round(max_bytes / (1024 * 1024), 1)
        raise HTTPException(status_code=400, detail=f"单张图片不能超过 {mb:g}MB")
    if _looks_like_video_magic(data, content_type=content_type, filename=filename):
        raise HTTPException(
            status_code=400,
            detail="对话区仅支持发照片，分析动作视频请前往「训练 → 动作分析」",
        )
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            w, h = img.size
            min_edge = int(settings.vision_min_edge_px)
            if min(w, h) < min_edge:
                raise HTTPException(
                    status_code=400,
                    detail=f"图片分辨率太小（需至少 {min_edge}px），请拍清楚主体后再发",
                )
            max_edge = int(settings.vision_max_edge_px)
            if max(w, h) > max_edge:
                scale = max_edge / float(max(w, h))
                nw = max(1, int(round(w * scale)))
                nh = max(1, int(round(h * scale)))
                img = img.resize((nw, nh), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB",):
                if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    rgba = img.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    img = bg
                else:
                    img = img.convert("RGB")
            buf = io.BytesIO()
            # 不传 exif= 即可彻底剥离全部 EXIF 隐私元数据（GPS/设备号）
            img.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="无法识别的图片格式或分辨率异常，请上传 JPG / PNG / WebP 照片") from exc


async def upload_chat_images(uid: int, files: list[UploadFile]) -> list[dict[str, str]]:
    """POST /api/chat/images 业务实现：频控 + 魔数校验 + 去 EXIF + 原子落盘（任一张失败零残留）。"""
    max_n = max(1, int(settings.vision_max_images))
    if not files:
        raise HTTPException(status_code=400, detail="请至少选择 1 张照片")
    if len(files) > max_n:
        raise HTTPException(status_code=400, detail=f"单次最多上传 {max_n} 张照片")

    if not cache.allow_rate_limit(
        f"vc:upmin:{uid}",
        limit=max(1, int(settings.vision_upload_per_min)),
        window_sec=60,
    ):
        raise HTTPException(status_code=429, detail="上传太频繁了，请稍后再试")

    if not _is_quota_unlimited(uid):
        daily_up_limit = int(settings.vision_daily_quota) * 2
        up_key = f"vc:upday:{uid}:{today_cn().isoformat()}"
        cur = cache.get_int(up_key) or 0
        if cur + len(files) > daily_up_limit:
            raise HTTPException(status_code=429, detail="今天的照片上传次数已达上限，明天再来")

    max_bytes = int(settings.vision_max_upload_bytes)
    prepared: list[tuple[bytes, str, str]] = []
    for f in files:
        raw = await f.read(max_bytes + 1)
        if len(raw) > max_bytes:
            mb = round(max_bytes / (1024 * 1024), 1)
            raise HTTPException(status_code=400, detail=f"单张图片不能超过 {mb:g}MB")
        clean_jpeg = await run_in_threadpool(
            _validate_and_sanitize_image,
            raw,
            content_type=f.content_type or "",
            filename=f.filename or "",
        )
        digest = hashlib.sha256(clean_jpeg).hexdigest()
        key = f"chat-images/{uid}/{uuid4().hex}_{digest[:12]}.jpg"
        prepared.append((clean_jpeg, key, digest))

    results: list[dict[str, str]] = []
    saved_keys: list[str] = []
    try:
        for clean_jpeg, key, digest in prepared:
            url = await run_in_threadpool(storage.save_public_asset, clean_jpeg, key, "image/jpeg")
            saved_keys.append(key)
            results.append({"image_key": key, "url": url, "sha256": digest})
    except Exception:
        await run_in_threadpool(_delete_keys, saved_keys)
        raise

    if not _is_quota_unlimited(uid):
        up_key = f"vc:upday:{uid}:{today_cn().isoformat()}"
        for _ in results:
            cache.incr(up_key, ttl_sec=26 * 3600)

    return results


def validate_owned_image_keys(uid: int, image_keys: list[str]) -> list[str]:
    """严格校验每个 image_key 属于当前用户目录，防 SSRF 与跨用户越权。"""
    max_n = max(1, int(settings.vision_max_images))
    cleaned: list[str] = []
    prefix = f"chat-images/{uid}/"
    for raw in image_keys or []:
        key = str(raw or "").strip().lstrip("/").replace("\\", "/")
        if not key:
            continue
        if ".." in key.split("/") or not key.startswith(prefix):
            raise HTTPException(status_code=403, detail="无权引用该图片")
        if key not in cleaned:
            cleaned.append(key)
    if len(cleaned) > max_n:
        raise HTTPException(status_code=400, detail=f"单轮最多发送 {max_n} 张照片")
    return cleaned


def _read_image_bytes(key: str) -> bytes:
    if storage.storage_backend() == "s3":
        try:
            tmp = storage.download_to_temp(key, suffix=".jpg")
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=404, detail="图片已过期或不存在，请重新上传") from exc
        try:
            return tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)
    path = storage.local_path_for(key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="图片已过期或不存在，请重新上传")
    return path.read_bytes()


def _quota_key(uid: int) -> str:
    return f"vc:quota:{uid}:{today_cn().isoformat()}"


def _try_consume_vision_quota(uid: int, count: int) -> bool:
    if _is_quota_unlimited(uid) or count <= 0:
        return True
    limit = int(settings.vision_daily_quota)
    key = _quota_key(uid)
    consumed = 0
    for _ in range(count):
        val = cache.incr(key, ttl_sec=26 * 3600)
        if val is None:
            # Redis 不可用时优雅放行
            return True
        consumed += 1
        if val > limit:
            for _ in range(consumed):
                cache.decr_floor(key, floor=0)
            return False
    return True


def _refund_vision_quota(uid: int, count: int) -> None:
    if _is_quota_unlimited(uid) or count <= 0:
        return
    key = _quota_key(uid)
    for _ in range(count):
        cache.decr_floor(key, floor=0)


def _cache_key(uid: int, hashes: list[str]) -> str:
    if len(hashes) == 1:
        return f"vc:img:{uid}:{hashes[0]}"
    joined = hashlib.sha256(":".join(hashes).encode("utf-8")).hexdigest()
    return f"vc:imgset:{uid}:{joined}"


def _vlm_ready() -> bool:
    return bool(
        (settings.vlm_api_key or "").strip()
        and (settings.vlm_base_url or "").strip()
        and (settings.vlm_model or "").strip()
    )


def _is_content_blocked_response(status_code: int, body_text: str) -> bool:
    if status_code not in (400, 403, 422):
        return False
    low = (body_text or "").lower()
    return any(kw in low for kw in _BLOCKED_KEYWORDS)


def _parse_vlm_json(content: Any) -> dict[str, Any]:
    text = content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        text = "\n".join(parts)
    blob = str(text or "").strip()
    if "```" in blob:
        parts = blob.split("```")
        if len(parts) >= 2:
            blob = parts[1]
            if blob.startswith("json"):
                blob = blob[4:]
            blob = blob.strip()
    start = blob.find("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        parsed = json.loads(blob[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


async def _call_vlm_intake(images_bytes: list[bytes], *, user_text: str = "") -> tuple[dict[str, Any], int]:
    """单图或 2～3 图单次联合调用豆包视觉模型。"""
    if not _vlm_ready():
        # 本地/测试未配 VLM Key 时返回安全占位，不阻断测试
        return {
            "category": "posture",
            "summary": f"用户上传了 {len(images_bytes)} 张训练相关照片",
            "facts": ["本地未配置视觉模型密钥，已按占位事实继续。"],
            "food_items": [],
            "posture_observations": [],
            "equipment_names": [],
            "unusable_reason": "",
        }, 0

    user_content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"用户附言：{user_text.strip() or '（无附言，直接识图）'}\n"
                f"共 {len(images_bytes)} 张照片，请按顺序联合识别并严格只输出 JSON。"
            ),
        }
    ]
    for raw in images_bytes:
        b64 = base64.b64encode(raw).decode("ascii")
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            }
        )

    body: dict[str, Any] = {
        "model": settings.vlm_model,
        "temperature": 0.1,
        "max_tokens": 1200,
        "messages": [
            {"role": "system", "content": VISION_INTAKE_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    if "ark.cn-beijing" in (settings.vlm_base_url or "").lower() or "doubao" in (
        settings.vlm_model or ""
    ).lower():
        body["thinking"] = {"type": "disabled"}

    timeout_sec = (
        float(settings.vision_single_timeout_sec)
        if len(images_bytes) == 1
        else float(settings.vision_batch_timeout_sec)
    )
    url = settings.vlm_base_url.rstrip("/") + "/chat/completions"
    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {settings.vlm_api_key.strip()}"},
            json=body,
        )
    if _is_content_blocked_response(resp.status_code, resp.text):
        raise VisionContentBlockedError()
    resp.raise_for_status()
    payload = resp.json()
    usage = payload.get("usage") if isinstance(payload, dict) else None
    tokens = int((usage or {}).get("total_tokens") or 0) if isinstance(usage, dict) else 0
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ValueError("vlm returned empty choices")
    first = choices[0] if isinstance(choices[0], dict) else {}
    finish_reason = str(first.get("finish_reason") or "").lower()
    if "content_filter" in finish_reason or "safety" in finish_reason:
        raise VisionContentBlockedError()
    msg = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = msg.get("content")
    parsed = _parse_vlm_json(content)
    if not parsed or (
        not str(parsed.get("category") or "").strip()
        and not str(parsed.get("summary") or "").strip()
        and not parsed.get("facts")
    ):
        raise ValueError("vlm returned unparseable or empty json")
    return parsed, tokens


def _build_facts_text(parsed: dict[str, Any]) -> str:
    cat = str(parsed.get("category") or "other").strip().lower()
    summary = str(parsed.get("summary") or "").strip()
    facts = [str(x).strip() for x in (parsed.get("facts") or []) if str(x or "").strip()]
    food_items = [x for x in (parsed.get("food_items") or []) if isinstance(x, dict)]
    posture_obs = [str(x).strip() for x in (parsed.get("posture_observations") or []) if str(x or "").strip()]
    equips = [str(x).strip() for x in (parsed.get("equipment_names") or []) if str(x or "").strip()]

    lines: list[str] = [f"【附图客观识别结果（类别：{cat}）】"]
    if summary:
        lines.append(f"画面摘要：{summary}")
    for f in facts[:6]:
        lines.append(f"- {f}")
    if posture_obs:
        lines.append("静态姿态观察：" + "；".join(posture_obs[:3]))
    if equips:
        lines.append("可见器械：" + "、".join(equips[:8]))
    if food_items:
        food_bits = []
        for it in food_items[:10]:
            name = str(it.get("name") or "").strip()
            if not name:
                continue
            portion = str(it.get("portion") or "").strip()
            kcal = it.get("kcal")
            p = it.get("protein_g")
            c = it.get("carbs_g")
            fat = it.get("fat_g")
            bit = f"{name}"
            if portion:
                bit += f"({portion})"
            macros = []
            if kcal is not None:
                macros.append(f"约{kcal}kcal")
            if p is not None:
                macros.append(f"蛋白{p}g")
            if c is not None:
                macros.append(f"碳水{c}g")
            if fat is not None:
                macros.append(f"脂肪{fat}g")
            if macros:
                bit += "：" + "/".join(macros)
            food_bits.append(bit)
        if food_bits:
            lines.append("餐食明细：" + "；".join(food_bits))
    return "\n".join(lines)


def _delete_keys(keys: list[str]) -> None:
    for k in keys:
        try:
            storage.delete_object(k)
        except Exception:  # noqa: BLE001
            pass


async def analyze_chat_images(
    uid: int,
    image_keys: list[str],
    *,
    user_text: str = "",
) -> VisionIntakeResult:
    """带图对话前置视觉提纯：鉴权 → 频控 → Read-Through 缓存 → 按张扣额 → 调 VLM → 失败退额 / 违规删片。"""
    t0 = time.perf_counter()
    owned_keys = validate_owned_image_keys(uid, image_keys)
    urls = [storage.public_url_for(k) for k in owned_keys]

    if not cache.allow_rate_limit(
        f"vc:chatmin:{uid}",
        limit=max(1, int(settings.vision_rate_limit_per_min)),
        window_sec=60,
    ):
        raise HTTPException(status_code=429, detail="带图提问太频繁了，请稍后再试")

    images_bytes: list[bytes] = []
    hashes: list[str] = []
    for k in owned_keys:
        raw = await run_in_threadpool(_read_image_bytes, k)
        images_bytes.append(raw)
        hashes.append(hashlib.sha256(raw).hexdigest())

    ckey = _cache_key(uid, hashes)
    cached = cache.get_json(ckey)
    if isinstance(cached, dict) and cached.get("category"):
        parsed = cached
        cache_hit = True
        tokens = 0
        timed_out = False
    else:
        cache_hit = False
        if not _try_consume_vision_quota(uid, len(owned_keys)):
            raise HTTPException(status_code=429, detail="今天的拍照识别次数已用完，明天再来")

        emit_stage("vision", "正在识别你上传的照片…")
        timed_out = False
        tokens = 0
        try:
            parsed, tokens = await _call_vlm_intake(images_bytes, user_text=user_text)
        except VisionContentBlockedError:
            await run_in_threadpool(_delete_keys, owned_keys)
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("vision intake failed (refunding %d quota): %s", len(owned_keys), exc)
            _refund_vision_quota(uid, len(owned_keys))
            timed_out = True
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return VisionIntakeResult(
                image_keys=owned_keys,
                image_urls=urls,
                category="timeout",
                summary="",
                facts_text="",
                cache_hit=False,
                timed_out=True,
                elapsed_ms=elapsed_ms,
                tokens=0,
                attachments_payload=[{"key": k, "url": u, "category": "timeout"} for k, u in zip(owned_keys, urls)],
            )

        cat = str(parsed.get("category") or "other").strip().lower()
        if cat == "blocked":
            await run_in_threadpool(_delete_keys, owned_keys)
            raise VisionContentBlockedError()
        if cat not in _VALID_CATEGORIES:
            parsed["category"] = "other"
        if parsed.get("summary") or parsed.get("facts") or cat in _VALID_CATEGORIES:
            cache.set_json(ckey, parsed, ttl_sec=max(60, int(settings.vision_cache_ttl_sec)))

    cat = str(parsed.get("category") or "other").strip().lower()
    if cat == "blocked":
        await run_in_threadpool(_delete_keys, owned_keys)
        raise VisionContentBlockedError()

    summary = str(parsed.get("summary") or "").strip()
    facts_text = _build_facts_text(parsed) if cat not in ("irrelevant", "unusable") else ""
    # 无关图 / 糊图不记录 vision_summary，防止污染后续多轮上下文
    persist_summary = summary if cat not in ("irrelevant", "unusable", "medical") else ""
    attachments_payload = [
        {
            "key": k,
            "url": u,
            "vision_summary": persist_summary if idx == 0 else "",
            "category": cat,
        }
        for idx, (k, u) in enumerate(zip(owned_keys, urls))
    ]
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    result = VisionIntakeResult(
        image_keys=owned_keys,
        image_urls=urls,
        category=cat,
        summary=summary,
        facts_text=facts_text,
        food_items=[x for x in (parsed.get("food_items") or []) if isinstance(x, dict)],
        posture_observations=[str(x).strip() for x in (parsed.get("posture_observations") or []) if str(x or "").strip()],
        equipment_names=[str(x).strip() for x in (parsed.get("equipment_names") or []) if str(x or "").strip()],
        unusable_reason=str(parsed.get("unusable_reason") or "").strip(),
        cache_hit=cache_hit,
        timed_out=timed_out,
        elapsed_ms=elapsed_ms,
        tokens=tokens,
        attachments_payload=attachments_payload,
    )
    try:
        from app.brain.observability import observe_span

        with observe_span(
            "vision_intake",
            input={"count": len(owned_keys), "cache_hit": cache_hit},
            metadata=result.stats_dict(),
        ) as span:
            span.set_output({"category": cat, "summary": summary[:80], "timed_out": timed_out})
    except Exception:  # noqa: BLE001
        pass
    return result


def _extract_keys_from_obj(obj: Any, sink: set[str]) -> None:
    """递归提取字符串中出现的 chat-images/ 对象 key（兼容 attachments_json 与 FeedbackEvent.snapshot）。"""
    if isinstance(obj, str):
        if "chat-images/" in obj:
            idx = obj.find("chat-images/")
            candidate = obj[idx:].split("?", 1)[0].split('"', 1)[0].split("'", 1)[0].strip()
            if candidate:
                sink.add(candidate)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _extract_keys_from_obj(v, sink)
    elif isinstance(obj, list):
        for item in obj:
            _extract_keys_from_obj(item, sink)


def cleanup_orphan_chat_images(session: Session, *, max_age_sec: int = 86400) -> int:
    """清理本地 static/chat-images/ 下超过 max_age_sec 且未被 ChatTurn 或 FeedbackEvent 引用的孤儿图片。"""
    if storage.storage_backend() != "local":
        return 0
    root = storage._STATIC_ROOT / "chat-images"
    if not root.is_dir():
        return 0

    protected: set[str] = set()
    for row in session.exec(select(ChatTurn).where(ChatTurn.attachments_json.is_not(None))).all():  # type: ignore[union-attr]
        _extract_keys_from_obj(row.attachments_json, protected)
    for fb in session.exec(select(FeedbackEvent)).all():
        _extract_keys_from_obj(fb.snapshot, protected)

    cutoff = time.time() - max(0, int(max_age_sec))
    removed = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(storage._STATIC_ROOT).as_posix()
            if rel in protected:
                continue
            if path.stat().st_mtime <= cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed

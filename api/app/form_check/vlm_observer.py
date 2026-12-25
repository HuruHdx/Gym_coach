"""Optional FormCheck VLM posture observer (default off; never blocks main pipeline).

Stitches 3 clean keyframes into one sheet and asks the vision model for
equipment-agnostic, clearly-visible posture facts only.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

import httpx

from app.config import settings

log = logging.getLogger("gym.form_check.vlm")

# Reusable grounding rules for FormCheck and future /coach photo Q&A.
VLM_POSTURE_GROUNDING_GUIDE = """【VLM_POSTURE_GROUNDING】
你是力量训练现场的静态姿态观察员，只报告肉眼 100% 清晰可见的客观人体姿态事实。
硬性守则：
- 器械无关：画面可能是杠铃、哑铃、壶铃、弹力带、绳索、固定器械或徒手，禁止默认「一定是杠铃」。
- 只输出 0～2 条短句客观事实（如脊柱明显圆背、脚/臀离开支撑面、关节明显未对齐、旁人正在辅助托举）。
- 被器械、身体或拍摄角度遮挡的部位必须显式跳过，绝不猜测。
- 严禁臆测重量、次数、速度、疲劳或发力意图。
- 看不清就返回空列表，不要凑数。
只输出 JSON：{"observations":["..."]}
"""

_VLM_TIMEOUT_SEC = 8.0
_SHEET_MAX_WIDTH = 960


def form_check_vlm_ready() -> bool:
    return bool(
        settings.form_check_vlm_enabled
        and settings.vlm_api_key.strip()
        and settings.vlm_base_url.strip()
        and settings.vlm_model.strip()
    )


def observe_posture_keyframes(
    raw_frames: list[Any] | None,
    reps: list[dict[str, Any]],
    *,
    exercise_name: str = "",
    video_path: str | None = None,
) -> list[str]:
    """Return 0～2 Chinese posture facts, or [] on disable / any failure."""
    if not form_check_vlm_ready():
        return []
    try:
        picked_frames: list[Any] = []
        if raw_frames:
            indices = _pick_clean_indices(len(raw_frames), reps)
            picked_frames = [raw_frames[i] for i in indices]
        elif video_path:
            picked_frames = _read_clean_frames_from_video(video_path, reps)
        if not picked_frames:
            return []
        sheet = _stitch_horizontal(picked_frames, max_width=_SHEET_MAX_WIDTH)
        if sheet is None:
            return []
        encoded = base64.b64encode(sheet).decode("ascii")
        return _call_vlm(encoded, exercise_name=exercise_name)
    except Exception as exc:  # noqa: BLE001
        log.debug("form_check vlm observer skipped: %s", exc)
        return []


def _read_clean_frames_from_video(video_path: str, reps: list[dict[str, Any]]) -> list[Any]:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        cap.release()
        return []
    out: list[Any] = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return []
        indices = _pick_clean_indices(total, reps)
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, float(idx))
            ok, frame = cap.read()
            if ok and frame is not None:
                out.append(frame)
    finally:
        cap.release()
    return out


def _pick_clean_indices(frame_count: int, reps: list[dict[str, Any]]) -> list[int]:
    n = int(frame_count)
    picks: list[int] = []
    if reps:
        picks.append(int(reps[0]["bottom_idx"]))
        picks.append(int(reps[0]["end_idx"]))
        picks.append(int(reps[-1]["bottom_idx"]))
    else:
        picks.append(n // 2)
    out: list[int] = []
    seen: set[int] = set()
    for idx in picks:
        idx = max(0, min(n - 1, idx))
        if idx in seen:
            continue
        seen.add(idx)
        out.append(idx)
    while len(out) < 3 and n > 0:
        cand = min(n - 1, (len(out) + 1) * n // 4)
        if cand not in seen:
            seen.add(cand)
            out.append(cand)
        else:
            break
    return out[:3]


def _stitch_horizontal(frames: list[Any], *, max_width: int) -> bytes | None:
    import cv2
    import numpy as np

    if not frames:
        return None
    resized = []
    target_h = min(int(f.shape[0]) for f in frames)
    target_h = max(80, min(target_h, 360))
    for fr in frames:
        h, w = fr.shape[:2]
        scale = target_h / float(h)
        nw = max(2, int(round(w * scale)))
        resized.append(cv2.resize(fr, (nw, target_h), interpolation=cv2.INTER_AREA))
    sheet = np.concatenate(resized, axis=1)
    sh, sw = sheet.shape[:2]
    if sw > max_width:
        scale = max_width / float(sw)
        sheet = cv2.resize(
            sheet,
            (max_width, max(2, int(round(sh * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buf = cv2.imencode(".jpg", sheet, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return None
    return buf.tobytes()


def _call_vlm(encoded_jpeg: str, *, exercise_name: str) -> list[str]:
    name = (exercise_name or "力量训练动作").strip() or "力量训练动作"
    body: dict[str, Any] = {
        "model": settings.vlm_model,
        "temperature": 0.1,
        "max_tokens": 220,
        "messages": [
            {"role": "system", "content": VLM_POSTURE_GROUNDING_GUIDE},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"动作名：{name}\n图为从左到右 3 张关键帧原图横向拼接。请只输出 JSON。",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{encoded_jpeg}"},
                    },
                ],
            },
        ],
    }
    if "ark.cn-beijing" in (settings.vlm_base_url or "").lower() or "doubao" in (
        settings.vlm_model or ""
    ).lower():
        body["thinking"] = {"type": "disabled"}
    url = settings.vlm_base_url.rstrip("/") + "/chat/completions"
    resp = httpx.post(
        url,
        headers={"Authorization": f"Bearer {settings.vlm_api_key.strip()}"},
        json=body,
        timeout=_VLM_TIMEOUT_SEC,
    )
    resp.raise_for_status()
    payload = resp.json()
    content = payload["choices"][0]["message"]["content"]
    return _parse_observations(content)


def _parse_observations(content: Any) -> list[str]:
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
    if not blob:
        return []
    if "```" in blob:
        blob = blob.split("```", 2)[1]
        if blob.startswith("json"):
            blob = blob[4:]
        blob = blob.strip()
    start = blob.find("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        return []
    raw = json.loads(blob[start : end + 1])
    items = raw.get("observations") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    out = [str(x).strip() for x in items if str(x or "").strip()]
    return out[:2]

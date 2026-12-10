"""工坊二次视觉校验：粗定位窗口抽帧拼成 4 列 Contact Sheet，交给豆包等视觉模型裁判。

未开启或调用失败时只返回黄灯兜底，不向外抛异常。
"""

from __future__ import annotations

import base64
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.services.media_clip import resolve_ffmpeg

_FONT_CANDIDATES = (
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/segoeui.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
    Path("/Library/Fonts/Arial.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
)

_FAIL_REASON = "视觉校验失败，请人工确认"
_VERDICTS = ("green", "yellow", "red")


def vlm_available() -> bool:
    return bool(
        settings.vlm_enabled
        and settings.vlm_api_key.strip()
        and settings.vlm_base_url.strip()
        and settings.vlm_model.strip()
    )


def find_drawtext_font() -> Path | None:
    for candidate in _FONT_CANDIDATES:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def normalize_contact_window(
    win_start: float,
    win_end: float,
    video_duration: float | None = None,
    next_anchor_sec: float | None = None,
) -> tuple[float, float]:
    """按锚点扩窗：起点最多前扩 5 秒；终点跟下一动作锚点（留 1.5s）或片尾；总长 ≤120 秒。

    ``next_anchor_sec`` 可选，缺省时保持向后兼容（短窗再后扩 5 秒；有片长则拉到片尾）。
    """
    start = float(win_start)
    end = float(win_end)
    if end < start:
        start, end = end, start
    # 起点：相对当前锚点最多前扩 5 秒
    start = max(0.0, start - 5.0)
    buffer = 1.5
    if next_anchor_sec is not None:
        nxt = float(next_anchor_sec)
        if nxt > start:
            end = max(end, nxt - buffer)
    elif video_duration is not None and float(video_duration) > 0:
        # 无下一个动作：向后延伸至视频结束（再被 120s 截断）
        end = max(end, float(video_duration))
    elif end - start < 12.0:
        # 无下一锚、无片长：短窗再后扩 5 秒（兼容旧 ±5 行为）
        end += 5.0
    if end - start > 120.0:
        end = start + 120.0
    dur = float(video_duration) if video_duration is not None else None
    if dur is not None and dur > 0:
        start = min(max(0.0, start), dur)
        end = min(max(start, end), dur)
    else:
        start = max(0.0, start)
    if end <= start:
        room = (dur - start) if dur is not None and dur > start else 1.0
        end = start + max(0.2, min(1.0, room))
    return round(start, 3), round(end, 3)


def contact_frame_plan(start: float, end: float) -> tuple[float, list[float], int]:
    """步长随窗口动态调整，总帧数约 12～16（片长短于 12 秒时可更少）；返回 (step, 绝对秒列表, 行数)。"""
    span = max(0.0, float(end) - float(start))
    step = max(1.0, round(span / 16.0, 2)) if span > 0 else 1.0
    times: list[float] = []
    cursor = 0.0
    while cursor < span - 1e-6 and len(times) < 16:
        times.append(round(float(start) + cursor, 3))
        cursor += step
    if not times:
        times = [round(float(start), 3)]
    rows = max(1, math.ceil(len(times) / 4))
    return step, times, rows


def _ffmpeg_fontfile(path: Path) -> str:
    text = path.as_posix()
    if len(text) >= 2 and text[1] == ":":
        text = text[0] + r"\:" + text[2:]
    return text.replace("'", r"\'")


def _contact_vf(start: float, step: float, rows: int, n: int, font: Path | None) -> str:
    parts = [f"fps=1/{step:.2f}", "scale=320:-2"]
    if font is not None:
        fontfile = _ffmpeg_fontfile(font)
        stamp = f"%{{eif\\:t+{start:.3f}\\:d}}s"
        parts.append(
            "drawtext="
            f"fontfile='{fontfile}':"
            f"text='{stamp}':"
            "x=8:y=8:fontsize=22:fontcolor=white:"
            "box=1:boxcolor=black@0.55:boxborderw=4"
        )
    parts.append(f"tile=4x{rows}:nb_frames={max(1, n)}")
    return ",".join(parts)


def build_contact_sheet(
    video_path: Path,
    *,
    win_start: float,
    win_end: float,
    out_path: Path,
    video_duration: float | None = None,
    next_anchor_sec: float | None = None,
) -> tuple[Path, float, float]:
    """生成 1 张 4 列低分 JPG。找不到字体时退化为无水印 tile。返回 (图路径, 规范化起点, 规范化终点)。"""
    start, end = normalize_contact_window(
        win_start, win_end, video_duration, next_anchor_sec=next_anchor_sec
    )
    step, times, rows = contact_frame_plan(start, end)
    span = max(0.2, end - start)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    font = find_drawtext_font()
    vf = _contact_vf(start, step, rows, len(times), font)
    bin_path = resolve_ffmpeg() or "ffmpeg"
    cmd = [
        bin_path,
        "-y",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{span:.3f}",
        "-i",
        str(video_path),
        "-vf",
        vf,
        "-frames:v",
        "1",
        "-update",
        "1",
        "-q:v",
        "6",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size <= 0:
        tail = (proc.stderr or proc.stdout or "ffmpeg 拼图失败")[-800:]
        raise RuntimeError(tail)
    return out_path, start, end


def _doubao_endpoint() -> bool:
    blob = f"{settings.vlm_base_url} {settings.vlm_model}".lower()
    return "volces.com" in blob or "doubao" in blob


def _parse_judge_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S)
    if fence:
        raw = fence.group(1)
    else:
        left = raw.find("{")
        right = raw.rfind("}")
        if left >= 0 and right > left:
            raw = raw[left : right + 1]
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("视觉裁判没有返回 JSON 对象")
    return data


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return num


def _sanitize_verdict(data: dict[str, Any], win_start: float, win_end: float) -> dict[str, Any]:
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in _VERDICTS:
        raise ValueError(f"invalid verdict: {verdict}")
    reason = re.sub(r"\s+", " ", str(data.get("reason") or "")).strip()
    if len(reason) > 20:
        reason = reason[:20]
    if not reason:
        reason = {"green": "标准示范清晰", "yellow": "画面不够稳定", "red": "无标准示范"}[verdict]
    start = _as_float(data.get("start_sec"))
    end = _as_float(data.get("end_sec"))
    cover = _as_float(data.get("cover_sec"))
    if (
        start is None
        or end is None
        or start < win_start - 0.05
        or end > win_end + 0.05
        or not (2.0 <= (end - start) <= 8.0)
    ):
        start = end = cover = None
    elif cover is None or cover < start or cover > end:
        cover = None
    return {
        "verdict": verdict,
        "reason": reason,
        "start_sec": None if start is None else round(float(start), 3),
        "end_sec": None if end is None else round(float(end), 3),
        "cover_sec": None if cover is None else round(float(cover), 3),
    }


def _fail(exc: BaseException) -> dict[str, Any]:
    secret = settings.vlm_api_key.strip()
    text = str(exc).strip() or exc.__class__.__name__
    if secret:
        text = text.replace(secret, "***")
    return {"verdict": "yellow", "reason": _FAIL_REASON, "error": text[:300]}


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
        return "\n".join(parts)
    return str(content or "")


def _legend(times: list[float], font: Path | None) -> str:
    if font is not None:
        return "拼图每格左上角是源视频绝对秒数（如 84s）。阅读顺序：从左到右、从上到下。"
    cells = "、".join(f"第{i + 1}格={sec:.1f}s" for i, sec in enumerate(times))
    return f"本图没有秒数水印。阅读顺序从左到右、从上到下：{cells}"


def judge_exercise_window(
    video_path: Path,
    *,
    exercise_name: str,
    win_start: float,
    win_end: float,
    subtitle_text: str = "",
    video_duration: float | None = None,
    next_anchor_sec: float | None = None,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """看一张拼图 + 口播，返回绿/黄/红与标准示范时段。任何失败都降级为黄灯。"""
    try:
        if not vlm_available():
            return {"verdict": "yellow", "reason": "视觉校验未开启", "error": "vlm_disabled"}
        folder = work_dir or video_path.parent
        folder.mkdir(parents=True, exist_ok=True)
        sheet = folder / "contact.jpg"
        out_path, w0, w1 = build_contact_sheet(
            video_path,
            win_start=win_start,
            win_end=win_end,
            out_path=sheet,
            video_duration=video_duration,
            next_anchor_sec=next_anchor_sec,
        )
        try:
            encoded = base64.b64encode(out_path.read_bytes()).decode("ascii")
        finally:
            try:
                out_path.unlink()
            except OSError:
                pass
        _, times, _rows = contact_frame_plan(w0, w1)
        font = find_drawtext_font()
        name = (exercise_name or "动作").strip()[:80] or "动作"
        spoken = (subtitle_text or "").strip()[:1800] or "（无）"
        system = (
            "你是健身教学视频的视觉裁判。你会看到一张 4 列抽帧拼图"
            "（从左到右、从上到下按时间排列），以及对应口播字幕。"
            "请判断窗口内是否存在该动作的标准示范画面。"
            "必须剔除纯口播大脸、黑屏或文字转场，以及博主口播标注为「错误示范」或「不要这样做」的秒段。"
            "尽量选出 3～6 秒的完整标准动作周期，给出 start_sec 与 end_sec（源视频绝对秒）。"
            "再挑动作发力最舒展、最清晰的 1 秒作为 cover_sec，且必须落在 [start_sec, end_sec] 内。"
            "verdict 只能是 green（标准示范清晰）、yellow（大概有但不稳，需人工看一眼）或 red（没有标准示范）。"
            "reason 不超过 20 字。"
            "只输出严格 JSON："
            '{"verdict":"green|yellow|red","reason":"不超过20字","start_sec":0.0,"end_sec":0.0,"cover_sec":0.0}'
            "。没有合格片段时三个秒数用 null。"
        )
        user = (
            f"动作名：{name}\n"
            f"抽帧窗口：{w0:.2f}s – {w1:.2f}s\n"
            f"{_legend(times, font)}\n"
            f"口播字幕：\n{spoken}\n"
            "请只输出 JSON。"
        )
        body: dict[str, Any] = {
            "model": settings.vlm_model,
            "temperature": 0.1,
            "max_tokens": 400,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                        },
                    ],
                },
            ],
        }
        if _doubao_endpoint():
            body["thinking"] = {"type": "disabled"}
        url = settings.vlm_base_url.rstrip("/") + "/chat/completions"
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {settings.vlm_api_key.strip()}"},
            json=body,
            timeout=45.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        content = payload["choices"][0]["message"]["content"]
        parsed = _parse_judge_json(_message_text(content))
        return _sanitize_verdict(parsed, w0, w1)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

"""Translate objective FormCheck metrics into coach language via get_llm('default').

User context is silent-by-default: only humanized objective facts, never behavior bans.
"""

from __future__ import annotations

import json
from typing import Any

from app.brain.llm import get_llm

DIAGNOSIS_SYSTEM = """【FORM_CHECK_DIAGNOSIS】
你是站在学员身旁的资深力量私教。根据下方客观事实，用「你」称呼，像现场 10 秒能看完的点评。

评判准则：
1. summary（60～95 字）讲整组走势与动作质量结论。卡片上已展示的均值秒数严禁逐项复读成流水账。严禁吐露任何内部系数、英文黑话或字段名。
2. 离心与向心区分：离心强调慢控下放（约 1.5～2.5s，不砸底）；向心强调在安全控制下主动加速推起/拉起。严禁建议「放慢/控制向心速度」去过粘滞点。
3. 动作质量一票否决（双渐进）：增肌目标下，轻松完成 ≥8 次且速度衰减 <15%，且动作控制稳、无砸底借力时，才建议下组或下次小幅加重——有填重量时给具体参考（如 +2.5～5kg）；未填重量只用相对幅度，严禁编造公斤数。若离心砸底或明显借力代偿，哪怕余量足也不催加重，先抠动作质量。
4. 伤病分层（仅当上下文注入了相关旧伤时才提）：动作稳、疲劳适中时轻提醒保持无痛即可；相关旧伤叠加高疲劳（衰减 >35%）或明显代偿时，明确建议下组降载 5～10% 或留 1～2 次余力，并给出「如出现刺痛/拉扯感立即停练，可改用低关节压力替代动作」止损线。不做医疗诊断。
5. 诚实边界：严禁评价「本视角未测维度」里的任何项；严禁把拍摄角度提示写进 cautions。cautions 只写影响发力或安全的动作/伤病注意点；无明显问题返回空数组。

只输出 JSON：
{"headline":"","summary":"","load_decision":"","highlights":[],"cautions":[]}
headline 不超过 18 字。load_decision 给下组或下次的明确调整。
"""

_MODE_JOINTS: dict[str, set[str]] = {
    "bench": {"shoulder", "elbow", "wrist"},
    "lat_pulldown": {"shoulder", "elbow", "wrist"},
    "squat": {"waist", "knee", "hip"},
    "deadlift": {"waist", "knee", "hip"},
}

_INJURY_JOINT_HINTS: tuple[tuple[str, str], ...] = (
    ("肩袖", "shoulder"),
    ("肩", "shoulder"),
    ("肘", "elbow"),
    ("手腕", "wrist"),
    ("腕", "wrist"),
    ("膝盖", "knee"),
    ("髌骨", "knee"),
    ("半月板", "knee"),
    ("膝", "knee"),
    ("腰椎", "waist"),
    ("下背", "waist"),
    ("脊椎", "waist"),
    ("腰", "waist"),
    ("髋", "hip"),
    ("胯", "hip"),
)

_SKIPPED_ZH = {
    "horizontal_drift": "左右/前后重心偏移",
    "depth": "下蹲深度",
    "path_stability": "轨迹稳定性",
    "pause_sec": "底部停顿",
    "sticking": "粘滞点",
    "torso_lean_delta": "躯干前倾变化",
    "bar_shin_gap": "杠铃贴腿距离",
    "hip_shoulder_sync": "髋肩同步",
    "torso_swing": "躯干摆动",
}

_FATIGUE_ZH = {
    "reserve": "余量充足",
    "moderate": "轻度疲劳",
    "stimulus": "刺激到位",
    "high": "偏疲劳",
    "near_failure": "接近力竭",
}


def filter_injuries_for_mode(injuries: list[str] | None, exercise_mode: str) -> list[str]:
    """Keep only injuries related to joints loaded by the current movement pattern."""
    clean = [str(x).strip() for x in (injuries or []) if str(x or "").strip()]
    if not clean:
        return []
    allowed = _MODE_JOINTS.get((exercise_mode or "").strip(), set())
    if not allowed:
        return clean
    kept: list[str] = []
    for inj in clean:
        joints = _injury_joints(inj)
        if not joints or (joints & allowed):
            kept.append(inj)
    return kept


def _injury_joints(text: str) -> set[str]:
    out: set[str] = set()
    for key, joint in _INJURY_JOINT_HINTS:
        if key in text:
            out.add(joint)
    return out


def _path_stability_zh(value: Any) -> str | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v < 0.05:
        return "轨迹稳定"
    if v < 0.10:
        return "轻度偏移"
    return "偏移明显"


def _skipped_zh(keys: list[str]) -> list[str]:
    out: list[str] = []
    for key in keys:
        label = _SKIPPED_ZH.get(str(key), "")
        if label and label not in out:
            out.append(label)
    return out


def build_user_context(
    *,
    metrics: dict[str, Any],
    weight_kg: float | None,
    exercise_name: str,
    exercise_mode: str,
    skipped_metrics: list[str],
    injuries: list[str] | None = None,
    goal: str | None = None,
    body_weight_kg: float | None = None,
    vlm_observations: list[str] | None = None,
) -> str:
    """Assemble silent-by-default humanized facts. Never leak internal field names."""
    lines: list[str] = []
    name = (exercise_name or "").strip() or {
        "bench": "卧推",
        "squat": "深蹲",
        "deadlift": "硬拉",
        "lat_pulldown": "高位下拉",
    }.get(exercise_mode, "力量训练动作")
    lines.append(f"动作：{name}")
    if weight_kg is not None:
        lines.append(f"本组重量：{float(weight_kg):g}kg")

    goal_zh = str(goal or "").strip()
    if goal_zh:
        lines.append(f"训练目标：{goal_zh}")
    if body_weight_kg is not None:
        lines.append(f"体重：{float(body_weight_kg):g}kg")

    related = filter_injuries_for_mode(injuries, exercise_mode)
    if related:
        lines.append("相关旧伤：" + "、".join(related))

    reps = int(metrics.get("rep_count") or 0)
    vl = float(metrics.get("velocity_loss_pct") or 0)
    band = _FATIGUE_ZH.get(str(metrics.get("fatigue_band") or ""), "")
    lines.append(f"完成次数：{reps} 次")
    lines.append(f"速度衰减约 {vl:.0f}%")
    if band:
        lines.append(f"疲劳感受：{band}")

    mode_m = metrics.get("mode_metrics") if isinstance(metrics.get("mode_metrics"), dict) else {}
    skipped = set(skipped_metrics or [])
    quality_bits: list[str] = []
    if "path_stability" not in skipped and "path_stability" in mode_m:
        zh = _path_stability_zh(mode_m.get("path_stability"))
        if zh:
            quality_bits.append(zh)
    if "pause_sec" not in skipped and "bounced" in mode_m:
        quality_bits.append("底部有反弹" if mode_m.get("bounced") else "底部有停顿")
    if "sticking" not in skipped and mode_m.get("sticking_reps") is not None:
        sticks = int(mode_m.get("sticking_reps") or 0)
        if sticks > 0:
            quality_bits.append(f"约 {sticks} 次出现明显粘滞")
        else:
            quality_bits.append("未见明显粘滞")
    if quality_bits:
        lines.append("动作控制：" + "，".join(quality_bits))

    tempo_lines = _tempo_trend_lines(metrics)
    if tempo_lines:
        lines.append("逐次节奏与速度走势：")
        lines.extend(tempo_lines)

    skipped_zh = _skipped_zh(list(skipped_metrics or []))
    if skipped_zh:
        lines.append("本视角未测维度：" + "、".join(skipped_zh))

    obs = [str(x).strip() for x in (vlm_observations or []) if str(x or "").strip()]
    if obs:
        lines.append("关键帧画面观察：")
        for item in obs[:2]:
            lines.append(f"- {item}")

    return "\n".join(lines)


def _tempo_trend_lines(metrics: dict[str, Any]) -> list[str]:
    reps = metrics.get("reps") if isinstance(metrics.get("reps"), list) else []
    speeds = metrics.get("concentric_speeds") if isinstance(metrics.get("concentric_speeds"), list) else []
    first = float(speeds[0]) if speeds else 0.0
    calibrated = bool(metrics.get("physics_calibrated"))
    lines: list[str] = []
    for i, rep in enumerate(reps):
        if not isinstance(rep, dict):
            continue
        idx = int(rep.get("index") or (i + 1))
        ecc = float(rep.get("eccentric_sec") or 0)
        pause = float(rep.get("pause_sec") or 0)
        con = float(rep.get("concentric_sec") or 0)
        piece = f"第{idx}次：离心 {ecc:.1f}s / 停顿 {pause:.1f}s / 向心 {con:.1f}s"
        mps = rep.get("concentric_mps")
        if calibrated and mps is not None:
            piece += f"，向心均速 {float(mps):.2f} m/s"
        elif first > 1e-9 and i < len(speeds):
            pct = max(0.0, float(speeds[i]) / first * 100.0)
            piece += f"，相对速度 {pct:.0f}%"
        lines.append(piece)
    return lines


def fallback_diagnosis(metrics: dict[str, Any], *, weight_kg: float | None, notes: list[str]) -> dict[str, Any]:
    vl = float(metrics.get("velocity_loss_pct") or 0)
    band = str(metrics.get("fatigue_band") or "")
    reps = int(metrics.get("rep_count") or 0)
    mode_m = metrics.get("mode_metrics") if isinstance(metrics.get("mode_metrics"), dict) else {}
    bounced = bool(mode_m.get("bounced"))
    if band in {"near_failure", "high"} or vl >= 35:
        decision = "这组已经接近力竭，下组先稳住动作质量，不要再加重。"
        headline = "这组接近力竭"
    elif bounced:
        decision = "先把离心下放控住、避免砸底，动作稳了再谈加重。"
        headline = "先抠下放控制"
    elif band == "stimulus" or vl >= 20:
        decision = "刺激已经到位，下组保持这个重量，把动作做稳。"
        headline = "这组刺激到位"
    elif reps >= 8 and vl < 15 and not bounced:
        if weight_kg is not None:
            decision = f"动作控制还稳，下次可试着在 {float(weight_kg):g}kg 基础上加 2.5 到 5kg。"
        else:
            decision = "动作控制还稳、余量也够，下次可以小幅加重。"
        headline = "还有余量可加"
    else:
        decision = "还有余量，动作稳定的话下次可以小幅加重。"
        headline = "还有余量可加"
    summary = f"这组识别到 {reps} 次，速度衰减约 {vl:.0f}%。"
    if bounced:
        summary += "下放偏砸，优先把离心控稳。"
    elif vl < 15 and reps >= 8:
        summary += "整组速度掉得不多，动作若继续稳住就有加重空间。"
    else:
        summary += "按整组走势先稳住动作，再决定要不要加重。"
    return {
        "headline": headline,
        "summary": summary,
        "load_decision": decision,
        "highlights": [f"完成 {reps} 次", f"速度衰减约 {vl:.0f}%"],
        "cautions": [],
    }


def sanitize_diagnosis(raw: dict[str, Any] | None, fallback: dict[str, Any]) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    headline = str(data.get("headline") or fallback["headline"]).strip()[:24]
    summary = str(data.get("summary") or fallback["summary"]).strip()
    decision = str(data.get("load_decision") or fallback["load_decision"]).strip()
    highlights = data.get("highlights") if isinstance(data.get("highlights"), list) else fallback["highlights"]
    cautions = data.get("cautions") if isinstance(data.get("cautions"), list) else fallback["cautions"]
    # Drop camera-angle style tips that may leak into cautions.
    cleaned_cautions: list[str] = []
    for item in cautions:
        text = str(item).strip()
        if not text:
            continue
        if any(k in text for k in ("拍摄角度", "机位", "侧身拍", "正面拍", "背面拍")):
            continue
        cleaned_cautions.append(text)
    return {
        "headline": headline or fallback["headline"],
        "summary": summary or fallback["summary"],
        "load_decision": decision or fallback["load_decision"],
        "highlights": [str(x) for x in highlights][:4],
        "cautions": cleaned_cautions[:4],
    }


async def diagnose_form_check(
    *,
    metrics: dict[str, Any],
    weight_kg: float | None,
    exercise_name: str,
    exercise_mode: str,
    precheck_notes: list[str],
    skipped_metrics: list[str],
    injuries: list[str] | None = None,
    goal: str | None = None,
    body_weight_kg: float | None = None,
    vlm_observations: list[str] | None = None,
) -> dict[str, Any]:
    del precheck_notes  # 拍摄角度等黄灯提示不进教练诊断上下文
    fallback = fallback_diagnosis(metrics, weight_kg=weight_kg, notes=[])
    user_ctx = build_user_context(
        metrics=metrics,
        weight_kg=weight_kg,
        exercise_name=exercise_name,
        exercise_mode=exercise_mode,
        skipped_metrics=skipped_metrics,
        injuries=injuries,
        goal=goal,
        body_weight_kg=body_weight_kg,
        vlm_observations=vlm_observations,
    )
    try:
        llm = get_llm("default")
        raw = await llm.complete_json(
            DIAGNOSIS_SYSTEM,
            user_ctx,
            temperature=0.4,
            max_tokens=420,
        )
        return sanitize_diagnosis(raw, fallback)
    except Exception:  # noqa: BLE001
        return fallback

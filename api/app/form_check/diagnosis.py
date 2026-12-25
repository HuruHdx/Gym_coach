"""Translate objective FormCheck metrics into coach language via get_llm('default').

User context is silent-by-default: only pure objective facts, never behavior bans
or fixed Chinese fatigue slogans that induce parroting.
"""

from __future__ import annotations

from typing import Any

from app.brain.llm import get_llm

DIAGNOSIS_SYSTEM = """【FORM_CHECK_DIAGNOSIS】
你是站在学员身旁的资深力量私教。根据下方本组客观事实，用「你」称呼，抓住最核心的 1～2 个事实自然点评，像真人私教随口说几句。

专业原则（内化执行，勿逐条背诵给用户）：
1. 发力方向按动作区分：高位下拉＝向下拉向心、向上回放离心；卧推＝下放离心、推起向心；深蹲/硬拉＝下放离心、站起或拉起向心。向心宜在安全控制下主动加速；高位下拉只用下拉/回放措辞。
2. 速度与负荷：依据逐次数据如实指出速度变化的真实拐点；衰减低且动作稳可讨论小幅加重，衰减高或接近力竭则先稳住质量。有效次数不足三、未给出衰减数据时，不编造走势或力竭结论。
3. 动作质量一票否决：速度轻松但若甩腰、半程、明显单侧不对称或拉幅偏浅，先要求控质量，不催加重。
4. 伤病：仅当上下文写明相关旧伤时才提；高疲劳或明显代偿时建议降载或留余力，并点明刺痛/拉扯感立即停练。不做医疗诊断。
5. 诚实边界：未测或已跳过的维度不评价；拍摄角度不写进 cautions；未给出的重量、次数、角度不编造。cautions 只写影响发力或安全的点；无明显问题返回空数组。

只输出 JSON：
{"headline":"","summary":"","load_decision":"","highlights":[],"cautions":[]}
headline 不超过 18 字。summary 约 60～95 字，卡片上已展示的均值秒数勿逐项复读。load_decision 给下组或下次的明确调整。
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
    "torso_lean_max": "躯干后仰角",
    "bar_shin_gap": "杠铃贴腿距离",
    "hip_shoulder_sync": "髋肩同步",
    "torso_swing": "躯干摆动",
    "elbow_angles": "手肘夹角",
    "elbow_height_delta": "双肘高低差",
    "shoulder_level_tilt": "双肩水平",
    "hip_level_tilt": "双髋水平",
    "knee_angles": "膝关节角",
    "knee_ankle_align": "膝踝对齐",
    "hip_angles": "髋关节角",
    "forearm_vref": "前臂垂线",
    "left_right_symmetry": "左右对称",
    "rom_fade": "行程衰减",
}

_SYMMETRY_ZH = {
    "balanced": "左右较对称",
    "mild_asym": "左右轻度不对称",
    "clear_asym": "左右不对称较明显",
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


def velocity_trend_label(speeds: list[float]) -> str | None:
    """Faithful inflection label — never collapse to「从第2次一路下滑」from end-to-end VL% alone."""
    if len(speeds) < 2:
        return None
    arr = [float(s) for s in speeds]
    n = len(arr)

    def _mean(xs: list[float]) -> float:
        return sum(xs) / max(1, len(xs))

    def _cv(xs: list[float]) -> float:
        m = _mean(xs)
        if m <= 1e-9 or len(xs) < 2:
            return 0.0
        var = sum((x - m) ** 2 for x in xs) / len(xs)
        return (var**0.5) / m

    if n == 2:
        drop = (arr[0] - arr[1]) / max(arr[0], 1e-9)
        if drop < 0.10:
            return "两次向心速度接近"
        return "末次相对首次明显变慢" if drop >= 0.20 else "末次略慢于首次"

    # Front/mid held: flat (<18%) + moderate last drop (≥12%), or mild drift (<35%) + hard last crash (≥25%).
    almost_drop = (arr[0] - arr[-2]) / max(arr[0], 1e-9)
    last_step = (arr[-2] - arr[-1]) / max(arr[-2], 1e-9)
    if almost_drop < 0.18 and last_step >= 0.12:
        return "前中段平稳，仅末次明显掉速"
    if almost_drop < 0.35 and last_step >= 0.25:
        return "前中段小幅回落，末次明显掉速"

    if n >= 4:
        head = arr[:-2]
        head_drop = (head[0] - head[-1]) / max(head[0], 1e-9)
        late_step = (head[-1] - _mean(arr[-2:])) / max(head[-1], 1e-9)
        if head_drop < 0.22 and late_step >= 0.15:
            return "前中段平稳，仅末 1～2 次明显掉速"

    # Sustained early decline across the first half.
    half = arr[: max(2, n // 2 + 1)]
    step_drops = [(half[i] - half[i + 1]) / max(half[i], 1e-9) for i in range(len(half) - 1)]
    if len(step_drops) >= 2 and _mean(step_drops) >= 0.08 and min(step_drops) >= 0.03:
        return "从前段开始持续变慢"

    body = arr[:-1]
    last_drop = (_mean(body) - arr[-1]) / max(_mean(body), 1e-9)
    first_last = (arr[0] - arr[-1]) / max(arr[0], 1e-9)
    if last_drop >= 0.20:
        return "后段掉速更明显"
    if first_last < 0.15 and _cv(body) <= 0.18:
        return "整组向心速度走势稳定"
    return "速度逐步下降"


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
    """Assemble pure objective facts. Never leak internal keys or fatigue slogan labels."""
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
    lines.append(f"有效次数：{reps} 次")

    # <3 次：不输出速度衰减趋势与力竭档位（样本不足）
    vl_raw = metrics.get("velocity_loss_pct")
    band_raw = metrics.get("fatigue_band")
    speeds = metrics.get("concentric_speeds") if isinstance(metrics.get("concentric_speeds"), list) else []
    if reps >= 3 and vl_raw is not None:
        try:
            vl = float(vl_raw)
            trend = velocity_trend_label([float(s) for s in speeds if s is not None])
            if trend:
                lines.append(f"速度衰减：{vl:.1f}%（{trend}）")
            else:
                lines.append(f"速度衰减：{vl:.1f}%")
        except (TypeError, ValueError):
            pass
    elif reps < 3:
        lines.append("速度衰减与力竭分档：样本不足（有效次数少于 3 次）")
    del band_raw  # 故意不把 reserve/stimulus 等内部档位或中文口号写入上下文

    mode_m = metrics.get("mode_metrics") if isinstance(metrics.get("mode_metrics"), dict) else {}
    skipped = set(skipped_metrics or [])

    ecc = metrics.get("mean_eccentric_sec")
    pause = metrics.get("mean_pause_sec")
    con = metrics.get("mean_concentric_sec")
    tempo_bits: list[str] = []
    if ecc is not None:
        tempo_bits.append(f"离心均时：{float(ecc):.1f}s")
    if pause is not None:
        tempo_bits.append(f"停顿均时：{float(pause):.1f}s")
    if con is not None:
        tempo_bits.append(f"向心均时：{float(con):.1f}s")
    if tempo_bits:
        lines.append("，".join(tempo_bits))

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

    posture_bits = _posture_fact_lines(mode_m, skipped)
    if posture_bits:
        lines.append("姿态与关节：" + "；".join(posture_bits))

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


def _posture_fact_lines(mode_m: dict[str, Any], skipped: set[str]) -> list[str]:
    """Humanized angle / symmetry facts only. Never emit internal keys."""
    bits: list[str] = []
    if "elbow_angles" not in skipped and mode_m.get("elbow_angle_l_bottom") is not None and mode_m.get("elbow_angle_r_bottom") is not None:
        l = float(mode_m["elbow_angle_l_bottom"])
        r = float(mode_m["elbow_angle_r_bottom"])
        d = float(mode_m.get("elbow_angle_lr_delta") if mode_m.get("elbow_angle_lr_delta") is not None else (l - r))
        ad = abs(d)
        bits.append(f"最低点左肘 {l:.0f}° / 右肘 {r:.0f}°（左右差 {ad:.0f}°）")
    if "elbow_angles" not in skipped and mode_m.get("elbow_angle_near_bottom") is not None:
        ne = float(mode_m["elbow_angle_near_bottom"])
        bits.append(f"最低点近侧肘角 {ne:.0f}°")
    if mode_m.get("pull_depth_grade") == "shallow" and "elbow_angles" not in skipped:
        if not any("拉幅" in b for b in bits):
            bits.append("底部肘角偏大，拉幅偏浅")
    if mode_m.get("elbow_angle_top_mean") is not None and "elbow_angles" not in skipped:
        bits.append(f"顶部伸展肘角 {float(mode_m['elbow_angle_top_mean']):.0f}°")
    if "knee_angles" not in skipped and mode_m.get("knee_angle_near_bottom") is not None:
        bits.append(f"最低点近侧膝角 {float(mode_m['knee_angle_near_bottom']):.0f}°")
    if "hip_angles" not in skipped and mode_m.get("hip_angle_near") is not None:
        bits.append(f"起拉过程近侧髋角 {float(mode_m['hip_angle_near']):.0f}°")
    if "torso_lean_delta" not in skipped and mode_m.get("torso_lean_delta") is not None:
        d = float(mode_m["torso_lean_delta"])
        bits.append(f"第 1 次到末次躯干倾角变化 {d:+.0f}°")
    elif "torso_lean_max" not in skipped and mode_m.get("torso_lean_max") is not None:
        bits.append(f"躯干最大倾角 {float(mode_m['torso_lean_max']):.0f}°")
    if "depth" not in skipped and "depth_ok" in mode_m:
        bits.append("最低点髋膝深度达标（平行或更深）" if mode_m.get("depth_ok") else "最低点髋膝深度偏浅")
    if "elbow_height_delta" not in skipped and mode_m.get("elbow_height_delta") is not None:
        bits.append(f"双肘最低点相对高度差约 {abs(float(mode_m['elbow_height_delta'])) * 100:.0f}% 画面高")
    if "hip_level_tilt" not in skipped and mode_m.get("hip_level_tilt") is not None:
        ht = abs(float(mode_m["hip_level_tilt"]))
        bits.append("骨盆水平较稳" if ht < 0.03 else "骨盆左右偏移偏明显")
    if "knee_ankle_align" not in skipped and mode_m.get("knee_ankle_align") is not None:
        ka = abs(float(mode_m["knee_ankle_align"]))
        bits.append("膝踝对齐较好" if ka < 0.04 else "膝内扣或外展趋势偏明显")
    grade = mode_m.get("symmetry_grade")
    if grade and "elbow_angles" not in skipped and not any("左右差" in b for b in bits):
        zh = _SYMMETRY_ZH.get(str(grade))
        if zh:
            bits.append(zh)
    if "rom_fade" not in skipped and mode_m.get("rom_fade_pct") is not None:
        fade = float(mode_m["rom_fade_pct"])
        # Positive = later ROM shortened; negative/near-zero = no fade (do not alarm).
        if fade >= 8:
            bits.append(f"末段行程相对首下缩短约 {fade:.0f}%")
        elif fade <= -8:
            bits.append("末段行程未缩水")
    return bits


def _tempo_trend_lines(metrics: dict[str, Any]) -> list[str]:
    reps = metrics.get("reps") if isinstance(metrics.get("reps"), list) else []
    speeds = metrics.get("concentric_speeds") if isinstance(metrics.get("concentric_speeds"), list) else []
    peak = max((float(s) for s in speeds if s is not None), default=0.0)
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
        elif peak > 1e-9 and i < len(speeds):
            pct = max(0.0, float(speeds[i]) / peak * 100.0)
            piece += f"，相对峰值速度 {pct:.0f}%"
        lines.append(piece)
    return lines


def fallback_diagnosis(metrics: dict[str, Any], *, weight_kg: float | None, notes: list[str]) -> dict[str, Any]:
    del notes
    reps = int(metrics.get("rep_count") or 0)
    vl_raw = metrics.get("velocity_loss_pct")
    band = str(metrics.get("fatigue_band") or "") if reps >= 3 else ""
    try:
        vl = float(vl_raw) if vl_raw is not None and reps >= 3 else None
    except (TypeError, ValueError):
        vl = None
    mode_m = metrics.get("mode_metrics") if isinstance(metrics.get("mode_metrics"), dict) else {}
    bounced = bool(mode_m.get("bounced"))
    mode = str(metrics.get("mode") or "")
    label = str(metrics.get("label") or "")
    is_pulldown = mode == "lat_pulldown" or label.startswith("高位")
    quality_block = _quality_blocks_load_bump(mode_m)

    if reps < 3:
        decision = "这组有效次数偏少，先拍完整一组再判断要不要加重。"
        headline = "次数样本不足"
        summary = f"这组识别到 {reps} 次，样本不足以判断速度衰减与力竭走势。"
    elif band in {"near_failure", "high"} or (vl is not None and vl >= 35):
        decision = "这组已经接近力竭，下组先稳住动作质量，不要再加重。"
        headline = "这组接近力竭"
        summary = f"这组识别到 {reps} 次，速度衰减约 {vl:.0f}%。"
    elif bounced and not is_pulldown:
        decision = "先把离心下放控住、避免失控砸到底，动作稳了再谈加重。"
        headline = "先抠下放控制"
        summary = f"这组识别到 {reps} 次" + (f"，速度衰减约 {vl:.0f}%。" if vl is not None else "。")
        summary += "下放偏失控，优先把离心控稳。"
    elif quality_block and (vl is None or vl < 15):
        decision = "速度还有空间，但动作质量未稳，先控对称与幅度，暂不加重。"
        headline = "先稳住动作质量"
        summary = f"这组识别到 {reps} 次" + (f"，速度衰减约 {vl:.0f}%。" if vl is not None else "。")
        summary += "速度尚可，但对称或幅度仍需收紧后再谈加重。"
    elif band == "stimulus" or (vl is not None and vl >= 20):
        decision = "刺激已经到位，下组保持这个重量，把动作做稳。"
        headline = "这组刺激到位"
        summary = f"这组识别到 {reps} 次，速度衰减约 {vl:.0f}%。按整组走势先稳住动作。"
    elif reps >= 8 and (vl is None or vl < 15) and not bounced and not quality_block:
        if weight_kg is not None:
            decision = f"动作控制还稳，下次可试着在 {float(weight_kg):g}kg 基础上加 2.5 到 5kg。"
        else:
            decision = "动作控制还稳，下次可以小幅加重。"
        headline = "动作稳定可加重"
        summary = f"这组识别到 {reps} 次" + (f"，速度衰减约 {vl:.0f}%。" if vl is not None else "。")
        summary += "整组速度掉得不多，动作若继续稳住就有加重空间。"
    else:
        decision = "动作稳定的话下次可以小幅加重；若不稳，先把质量做牢。"
        headline = "按走势微调"
        summary = f"这组识别到 {reps} 次" + (f"，速度衰减约 {vl:.0f}%。" if vl is not None else "。")
        summary += "按整组走势先稳住动作，再决定要不要加重。"

    highlights = [f"完成 {reps} 次"]
    if vl is not None:
        highlights.append(f"速度衰减约 {vl:.0f}%")
    return {
        "headline": headline,
        "summary": summary,
        "load_decision": decision,
        "highlights": highlights,
        "cautions": [],
    }


def _quality_blocks_load_bump(mode_m: dict[str, Any]) -> bool:
    """True when form defects veto a load bump despite easy velocity."""
    if mode_m.get("pull_depth_grade") == "shallow":
        return True
    if mode_m.get("symmetry_grade") == "clear_asym":
        return True
    if mode_m.get("yanked_back"):
        return True
    try:
        fade = float(mode_m.get("rom_fade_pct") or 0)
        if fade >= 15:
            return True
    except (TypeError, ValueError):
        pass
    try:
        d = float(mode_m.get("torso_lean_delta") or 0)
        if abs(d) >= 10:
            return True
    except (TypeError, ValueError):
        pass
    if mode_m.get("depth_ok") is False:
        return True
    return False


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

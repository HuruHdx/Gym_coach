"""Post-workout structured insight aggregation + async LLM generation."""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from app.config import settings
from app.models import DebugTrace, TrainingSession, TrainingSetLog, utcnow
from app.tenancy import current_user_id, get_current_profile, set_current_user_id

log = logging.getLogger("gym.insight")

INSIGHT_SYSTEM_PROMPT = """你是一位靠谱、懂行、有温度、说人话的真人私人健身教练。
请根据学员档案和本场训练的结构化数据（已与历史同动作/同部位做过对比），写一句像当面说的短评。

严格只输出 JSON：
{
  "headline": "10~18字有温度的简短总评（同时印在战绩海报上，像真人私教的真诚认可/鼓励）",
  "comment": "45~85字、1~2句连贯自然的真人私教点评；用 **...** 精准标出 2~3 处最值得记住的动作/重量/下次实操微调，严禁整句加粗，严禁分点列 1/2/3 或写“突破：/留意：/下次：”"
}

语气与红线：
1. 首次练某部位/动作：重点肯定起步、给成就感（例如肯定第一次就把动作稳稳拿下、开局很顺）；严禁出现「未突破 / 没有突破 / 表现一般 / 基准 / 建档」这类扫兴词、考官腔或工程师词。
2. 没有明显异常（掉组 / 多组力竭 / 伤病备注）时不硬挑刺；有异常则温和客观地提醒恢复或调整。
3. 严禁编造输入中不存在的动作名、重量或百分比；没有历史对比不硬说“破纪录”。
4. 仅当输入标明「计时器记录」才允许提时长/节奏；禁止孤立报“总容量 XXXXkg”；禁止“今天主要是…”“系统综合…”等机器套话，也不写浮夸鸡汤。
5. 按动作类型区分重量：
   - 若输入标明「自重/无负重训练」：天然不需要重量，**严禁建议加 X kg，也严禁催促用户补录重量**，只聊动作质量、次数、节奏与体感控制。
   - 若输入标明「抗阻动作重量记录不完整」：严禁建议“下次加 X kg / +2.5kg / 加 X 公斤 / 增重”，围绕动作质量、次数与体感点评（可温和提醒下次顺手记重量，也可不提）。"""

_SAFE_COMMENT_NO_WEIGHT = (
    "本场重量还没记齐，先把 **动作节奏和体感** 稳住，下次把动作质量做扎实就行。"
)
_SAFE_COMMENT_NO_LOAD = (
    "这场自重动作的 **节奏和体感控制** 很稳，继续把动作幅度和核心稳定做扎实就好。"
)
_WEIGHT_BUMP_RE = re.compile(
    r"(?:[＋+]\s*\d+(?:\.\d+)?\s*(?:kg|公斤)|加\s*\d+(?:\.\d+)?\s*(?:kg|公斤)|增重\s*\d+(?:\.\d+)?\s*(?:kg|公斤))",
    re.IGNORECASE,
)
# 兼容旧测试/调用方别名
_SAFE_NEXT_NO_WEIGHT = _SAFE_COMMENT_NO_WEIGHT
_NO_LOAD_GEARS = frozenset({"自重", "弹力带与小器械", "有氧器械"})
_NO_LOAD_MODALITIES = frozenset({"有氧", "HIIT", "灵活性"})
_WEIGHTED_GEAR_HINTS = ("杠铃", "哑铃", "壶铃", "史密斯", "绳索", "器械", "腿举", "下拉", "划船", "卧推", "哈克", "蝴蝶机")
_NO_LOAD_NAME_HINTS = ("自重", "徒手", "俯卧撑", "平板支撑", "卷腹", "仰卧起坐", "拉伸", "开合跳", "登山跑", "波比", "高抬腿", "跑步", "慢跑", "快走", "死虫", "鸟狗", "猫牛")


def _is_no_load_set(session: Session, set_log: TrainingSetLog) -> bool:
    """判断单组是否属于天然免负重动作（自重/弹力带/有氧/HIIT/灵活性）。优先查 DB 与动作库结构化字段。"""
    if set_log.target_weight is not None and set_log.target_weight > 0:
        return False
    if set_log.actual_weight is not None and set_log.actual_weight > 0:
        return False
    from app.exercises_catalog import EXERCISE_BY_NAME, ensure_loaded
    from app.models import Exercise
    from app.taxonomy import canonicalize_exercise

    if set_log.exercise_id:
        ex = session.get(Exercise, set_log.exercise_id)
        if ex is not None:
            return (ex.gear in _NO_LOAD_GEARS) or (ex.modality in _NO_LOAD_MODALITIES)

    ensure_loaded()
    name = (set_log.exercise_name or "").strip()
    detail = EXERCISE_BY_NAME.get(name) or EXERCISE_BY_NAME.get(canonicalize_exercise(name))
    if detail is not None:
        return (detail.get("category") in _NO_LOAD_GEARS) or (detail.get("modality") in _NO_LOAD_MODALITIES)

    if any(k in name for k in _WEIGHTED_GEAR_HINTS):
        return False
    return any(k in name for k in _NO_LOAD_NAME_HINTS)

def _epley_1rm(weight: Optional[float], reps: Optional[int]) -> Optional[float]:
    if weight is None or weight <= 0 or reps is None or reps <= 0:
        return None
    return round(float(weight) * (1.0 + int(reps) / 30.0), 1)


def _working_volume(sets: list[TrainingSetLog]) -> float:
    total = 0.0
    for s in sets:
        if not s.completed or s.is_warmup:
            continue
        if s.actual_weight is None or s.actual_reps is None:
            continue
        if s.actual_weight <= 0 or s.actual_reps <= 0:
            continue
        total += float(s.actual_weight) * int(s.actual_reps)
    return round(total, 1)


def _dominant_muscle(sess: TrainingSession, sets: list[TrainingSetLog]) -> Optional[str]:
    counts: dict[str, int] = {}
    for s in sets:
        if not s.completed or s.is_warmup:
            continue
        m = (s.muscle or "").strip()
        if m and m != "全身":
            counts[m] = counts.get(m, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    label = (sess.split_label or "").replace("训", "").strip()
    return label or None


def _owner_uid(sess: TrainingSession, uid: int | None) -> int | None:
    if uid is not None:
        return uid
    if sess.user_id is not None:
        return sess.user_id
    return current_user_id()


def build_session_insight_facts(
    session: Session,
    session_id: int,
    uid: int | None = None,
) -> tuple[dict[str, Any], str]:
    """Compute traceable session metrics & prompt facts (user-isolated, warmup-excluded)."""
    sess = session.get(TrainingSession, session_id)
    if not sess:
        return {}, ""

    owner_uid = _owner_uid(sess, uid)
    sets = list(
        session.exec(
            select(TrainingSetLog)
            .where(TrainingSetLog.session_id == session_id)
            .order_by(col(TrainingSetLog.exercise_order), col(TrainingSetLog.set_index), col(TrainingSetLog.id))
        ).all()
    )
    working_sets = [s for s in sets if not s.is_warmup]
    done_sets = [s for s in sets if s.completed]
    done_working = [s for s in working_sets if s.completed]

    total_count = len(working_sets) or len(sets)
    done_count = len(done_working) if working_sets else len(done_sets)
    completion_pct = round(100 * done_count / total_count) if total_count > 0 else 0
    curr_vol = _working_volume(sets)
    dom_muscle = _dominant_muscle(sess, sets)

    # 1) 同部位/同板块上一场对比（严格按 owner_uid 隔离，排除 rest 和本场）
    prev_q = (
        select(TrainingSession)
        .where(TrainingSession.status == "done")
        .where(TrainingSession.source != "rest")
        .where(TrainingSession.id != session_id)
        .where(TrainingSession.session_date <= sess.session_date)
    )
    if owner_uid is not None:
        prev_q = prev_q.where(TrainingSession.user_id == owner_uid)
    recent_done = list(
        session.exec(
            prev_q.order_by(col(TrainingSession.session_date).desc(), col(TrainingSession.id).desc()).limit(30)
        ).all()
    )

    prev_same_vol: Optional[float] = None
    prev_same_date: Optional[str] = None
    for cand in recent_done:
        if cand.id == session_id:
            continue
        cand_sets = list(
            session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == cand.id)).all()
        )
        cand_muscle = _dominant_muscle(cand, cand_sets)
        same_muscle = bool(dom_muscle and cand_muscle and dom_muscle == cand_muscle)
        same_split = bool(sess.split_label and cand.split_label and sess.split_label == cand.split_label)
        if same_muscle or same_split:
            v = _working_volume(cand_sets)
            if v > 0:
                prev_same_vol = v
                prev_same_date = cand.session_date.isoformat()
            break

    volume_delta_pct: Optional[int] = None
    if prev_same_vol and prev_same_vol > 0 and curr_vol > 0:
        volume_delta_pct = round((curr_vol - prev_same_vol) / prev_same_vol * 100)

    # 2) 近 14 天训练频次与疲劳感
    cutoff_14d = sess.session_date - timedelta(days=13)
    sessions_14d = 1 + sum(1 for c in recent_done if c.session_date >= cutoff_14d)

    feeling_counts: dict[str, int] = {"轻松": 0, "合适": 0, "力竭": 0}
    for s in done_working:
        if s.feeling in feeling_counts:
            feeling_counts[s.feeling] += 1

    # 3) 逐动作纵向对比（严格 join TrainingSession 按 user_id 隔离 + 排除热身与未完成）
    by_name: dict[str, list[TrainingSetLog]] = {}
    for s in (working_sets or sets):
        by_name.setdefault(s.exercise_name, []).append(s)

    pr_lifts: list[dict[str, Any]] = []
    exercise_lines: list[str] = []
    first_exercise_names: list[str] = []
    for name, group in by_name.items():
        done_g = [s for s in group if s.completed]
        if not done_g:
            exercise_lines.append(f"- {name}：计划 {len(group)} 组，本场未练")
            continue

        hist_q = (
            select(TrainingSetLog)
            .join(TrainingSession, TrainingSetLog.session_id == TrainingSession.id)
            .where(TrainingSetLog.exercise_name == name)
            .where(TrainingSetLog.session_id != session_id)
            .where(TrainingSetLog.completed == True)  # noqa: E712
            .where(TrainingSetLog.is_warmup == False)  # noqa: E712
            .where(TrainingSession.status == "done")
            .where(TrainingSession.source != "rest")
        )
        if owner_uid is not None:
            hist_q = hist_q.where(TrainingSession.user_id == owner_uid)
        prev_logs = list(
            session.exec(
                hist_q.order_by(col(TrainingSession.session_date).desc(), col(TrainingSetLog.id).desc()).limit(30)
            ).all()
        )

        weights = [float(s.actual_weight) for s in done_g if s.actual_weight is not None and s.actual_weight > 0]
        today_max_w = max(weights) if weights else None
        today_best_1rm = max(
            (v for v in (_epley_1rm(s.actual_weight, s.actual_reps) for s in done_g) if v is not None),
            default=None,
        )

        prev_weights = [float(s.actual_weight) for s in prev_logs if s.actual_weight is not None and s.actual_weight > 0]
        prev_best_w = max(prev_weights) if prev_weights else None
        prev_last_w = float(prev_logs[0].actual_weight) if prev_logs and prev_logs[0].actual_weight is not None else None
        prev_best_1rm = max(
            (v for v in (_epley_1rm(s.actual_weight, s.actual_reps) for s in prev_logs) if v is not None),
            default=None,
        )

        parts = [f"完成{len(done_g)}/{len(group)}组"]
        if today_max_w is not None:
            parts.append(f"最高{today_max_w:g}kg")
        if today_best_1rm is not None:
            parts.append(f"估1RM {today_best_1rm:g}kg")

        is_first_ex = not prev_logs
        if prev_best_w is not None and today_max_w is not None and today_max_w > prev_best_w:
            diff = round(today_max_w - prev_best_w, 1)
            parts.append(f"重量PR(+{diff:g}kg)")
            pr_lifts.append({"name": name, "kind": "weight", "value": today_max_w, "delta": diff})
        elif prev_best_1rm is not None and today_best_1rm is not None and today_best_1rm >= prev_best_1rm + 1.0:
            diff = round(today_best_1rm - prev_best_1rm, 1)
            parts.append(f"1RM新高(+{diff:g}kg)")
            pr_lifts.append({"name": name, "kind": "1rm", "value": today_best_1rm, "delta": diff})
        elif prev_last_w is not None and today_max_w is not None:
            if today_max_w > prev_last_w:
                parts.append(f"较上次({prev_last_w:g}kg)加重")
            elif today_max_w < prev_last_w:
                parts.append(f"较上次({prev_last_w:g}kg)略降")
        elif is_first_ex:
            parts.append("首次记录（请给予起步鼓励，勿提“未突破”或“一般”）")

        feelings = [s.feeling for s in done_g if s.feeling]
        if feelings:
            parts.append(f"体感{'/'.join(dict.fromkeys(feelings))}")
        notes = [s.note.strip() for s in done_g if s.note and s.note.strip()]
        if notes:
            parts.append(f"备注「{'；'.join(notes[:2])}」")
        # 故意不传「判定:一般/达标」等评价词，避免模型跟成考官腔
        exercise_lines.append(f"- {name}：{'，'.join(parts)}")
        if is_first_ex:
            first_exercise_names.append(name)

    profile = get_current_profile(session)
    p_bits: list[str] = []
    if profile:
        goal_val = profile.goal.value if hasattr(profile.goal, "value") else str(profile.goal)
        exp_val = profile.experience.value if hasattr(profile.experience, "value") else str(profile.experience)
        p_bits.append(f"目标:{goal_val}")
        p_bits.append(f"经验:{exp_val}")
        if profile.weight_kg:
            p_bits.append(f"体重:{profile.weight_kg}kg")
        if profile.injuries:
            p_bits.append(f"伤病:{'、'.join(profile.injuries)}")

    if sess.duration_source == "timer" and sess.duration_minutes:
        dur_text = f"{sess.duration_minutes}分钟（计时器记录）"
    elif sess.duration_minutes:
        dur_text = f"补记{sess.duration_minutes}分钟（非计时器，勿评节奏快慢）"
    else:
        dur_text = "未记录时长（勿提时长与节奏）"

    no_load_done = [s for s in done_working if _is_no_load_set(session, s)]
    all_no_load = len(done_working) > 0 and len(no_load_done) == len(done_working)
    weighted_done = sum(
        1
        for s in done_working
        if s.actual_weight is not None and s.actual_weight > 0 and s.actual_reps is not None and s.actual_reps > 0
    )
    weights_complete = len(done_working) > 0 and weighted_done * 2 >= len(done_working)
    if not weights_complete:
        volume_delta_pct = None

    first_muscle_session = prev_same_date is None
    if all_no_load:
        vol_line = "自重/无负重训练（天然无需填重量，勿提总容量也勿催补录重量）"
    elif not weights_complete:
        vol_line = "抗阻动作重量记录不完整（勿提总容量）"
    elif volume_delta_pct is not None and prev_same_date:
        sign = "+" if volume_delta_pct > 0 else ""
        vol_line = f"同部位容量较上次({prev_same_date}) {sign}{volume_delta_pct}%"
    else:
        vol_line = "首次记录该部位容量（勿单独报总容量kg）"

    metrics: dict[str, Any] = {
        "completion_pct": completion_pct,
        "done_sets": done_count,
        "total_sets": total_count,
        "working_volume_kg": curr_vol,
        "volume_delta_pct": volume_delta_pct,
        "prev_same_date": prev_same_date,
        "pr_count": len(pr_lifts),
        "pr_lifts": pr_lifts[:3],
        "sessions_14d": sessions_14d,
        "feeling_counts": feeling_counts,
        "primary_muscle": dom_muscle,
        "weights_complete": weights_complete,
        "all_no_load": all_no_load,
        "first_muscle_session": first_muscle_session,
        "first_exercise_names": first_exercise_names[:6],
    }

    extra_guards: list[str] = []
    if all_no_load:
        extra_guards.append(
            "【自重/无负重护栏】本场为自重/无负重训练（天然无需负重）：严禁建议下次加 X kg / +2.5kg，"
            "也严禁催促用户「补录重量」；只围绕动作质量、次数与体感控制点评。"
        )
    elif not weights_complete:
        extra_guards.append(
            "【重量护栏】抗阻动作重量记录不完整：严禁建议下次加 X kg / +2.5kg / 加 X 公斤 / 增重；"
            "请围绕动作质量、次数与体感控制点评。"
        )
    if first_muscle_session or first_exercise_names:
        named = "、".join(first_exercise_names[:4]) if first_exercise_names else (dom_muscle or "本部位")
        extra_guards.append(
            f"【起步鼓励】首次记录（{named}）：请给予起步肯定与成就感，"
            "严禁「未突破 / 没有突破 / 表现一般 / 基准 / 建档」。"
        )

    prompt_facts = (
        f"【学员】{' | '.join(p_bits) if p_bits else '无档案'}\n"
        f"【本场】{sess.split_label or dom_muscle or '训练'} | 完成:{done_count}/{total_count}组({completion_pct}%) | {vol_line}\n"
        f"【时长与频率】时长:{dur_text} | 近14天第{sessions_14d}练 | 体感统计:轻松{feeling_counts['轻松']}/合适{feeling_counts['合适']}/力竭{feeling_counts['力竭']}\n"
        f"【各动作明细】\n" + ("\n".join(exercise_lines) if exercise_lines else "- 无动作明细")
        + (("\n" + "\n".join(extra_guards)) if extra_guards else "")
    )
    return metrics, prompt_facts


def _clip_comment(text: str, *, limit: int = 120) -> str:
    cleaned = re.sub(r"\s*\n+\s*", " ", str(text or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip(" ，,;；") + "…"


def _stitch_legacy_points(raw_points: list[Any]) -> str:
    bits: list[str] = []
    for item in raw_points[:3]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        bits.append(text if text.endswith(("。", "！", "？", ".", "!", "?")) else f"{text}。")
    return "".join(bits)


def rule_fallback_insight(metrics: dict[str, Any], sess: TrainingSession) -> dict[str, Any]:
    """Deterministic grounded insight used when LLM is disabled or fails."""
    split = sess.split_label or metrics.get("primary_muscle") or "本场训练"
    pct = int(metrics.get("completion_pct") or 0)
    vol_delta = metrics.get("volume_delta_pct")
    pr_lifts = metrics.get("pr_lifts") or []
    feelings = metrics.get("feeling_counts") or {}
    exhausted = int(feelings.get("力竭") or 0)
    done_sets = int(metrics.get("done_sets") or 0)
    total_sets = int(metrics.get("total_sets") or 0)
    first_muscle = bool(metrics.get("first_muscle_session"))
    first_names = [str(n) for n in (metrics.get("first_exercise_names") or []) if n]
    no_weight = not metrics.get("weights_complete", True)

    if pr_lifts:
        top = pr_lifts[0]
        headline = f"{top['name']}今天真有进步"
        comment = (
            f"**{top['name']}** 创了近期新高（+{top['delta']:g}kg），手感在线；"
            f"下次先 **稳住这个重量**，把离心节奏控好就更扎实。"
        )
    elif first_muscle or first_names:
        focus = first_names[0] if first_names else split
        headline = f"{split}开局很顺，给自己点个赞"
        comment = (
            f"第一次就把 **{focus}** 稳稳拿下，开局很漂亮；"
            f"先把动作节奏练熟，下次继续保持这份手感就很好。"
        )
    elif exhausted >= 3:
        headline = f"{split}练到位了，记得好好恢复"
        comment = (
            f"这场有 **{exhausted} 组打到力竭**，说明刺激够了；"
            f"回去补点睡眠和蛋白，同部位建议 **隔 48~72 小时** 再开练。"
        )
    elif no_weight:
        headline = f"{split}收工了，节奏先稳住"
        comment = _SAFE_COMMENT_NO_LOAD if metrics.get("all_no_load") else _SAFE_COMMENT_NO_WEIGHT
    elif vol_delta is not None and vol_delta >= 5:
        headline = f"{split}比上次更充实"
        comment = (
            f"同部位容量大概 **+{vol_delta}%**，共完成 **{done_sets} 组**；"
            f"下次首组稳稳达标后，可尝试微调 **+2.5kg** 或多做 1 次。"
        )
    elif pct >= 95:
        headline = f"{split}全组打满，扎实收工"
        comment = (
            f"**{split}** 计划组次基本打满（{done_sets}/{total_sets}），动作完成度很好；"
            f"下次首组达标后，可试着 **多做 1 次** 或微调重量。"
        )
    elif pct >= 60:
        headline = f"{split}主项到位，收得干净"
        comment = (
            f"主项完成 **{pct}%** 组次，整体已经够用；"
            f"若某组偏吃力，下次可先 **略降重量把次数做满**。"
        )
    else:
        headline = f"{split}量力收工，也很值得"
        comment = (
            f"这场完成了 **{done_sets}/{total_sets} 组**，量力而为同样重要；"
            f"下次把 **动作质量** 放第一，组数再慢慢往上凑。"
        )

    return {
        "status": "ready",
        "headline": headline[:24],
        "comment": _clip_comment(comment),
        "points": [],
        "metrics": metrics,
        "source": "rule",
        "generated_at": utcnow().isoformat() + "Z",
    }


def _sanitize_llm_insight(
    raw: dict[str, Any],
    metrics: dict[str, Any],
    sess: TrainingSession,
) -> dict[str, Any] | None:
    headline = str(raw.get("headline") or "").strip().strip("。.")
    comment = str(raw.get("comment") or "").strip()
    raw_points = raw.get("points")
    if not comment and isinstance(raw_points, list) and raw_points:
        comment = _stitch_legacy_points(raw_points)
    if not headline or not comment:
        return None

    no_weight = not metrics.get("weights_complete", True)
    all_no_load = bool(metrics.get("all_no_load"))
    if no_weight and _WEIGHT_BUMP_RE.search(comment):
        comment = _SAFE_COMMENT_NO_LOAD if all_no_load else _SAFE_COMMENT_NO_WEIGHT
    elif all_no_load and any(k in comment for k in ("补录重量", "补上重量", "补记重量", "重量还没记齐")):
        comment = _SAFE_COMMENT_NO_LOAD

    return {
        "status": "ready",
        "headline": headline[:26],
        "comment": _clip_comment(comment),
        "points": [],
        "metrics": metrics,
        "source": "llm",
        "generated_at": utcnow().isoformat() + "Z",
    }


def prepare_pending_insight(session: Session, session_id: int, uid: int | None = None) -> dict[str, Any]:
    """Synchronously compute metrics & build initial insight payload (<10ms).

    Uses rule insight immediately when no real LLM is configured; otherwise marks status='pending'
    so the UI renders instant metrics while background LLM finishes.
    """
    sess = session.get(TrainingSession, session_id)
    if not sess:
        return {}
    metrics, _facts = build_session_insight_facts(session, session_id, uid=uid)
    has_real_llm = settings.llm_provider == "openai_compatible" and bool(settings.llm_api_key)
    if not has_real_llm:
        return rule_fallback_insight(metrics, sess)
    rule_preview = rule_fallback_insight(metrics, sess)
    return {
        "status": "pending",
        "headline": rule_preview["headline"],
        "comment": "",
        "points": [],
        "metrics": metrics,
        "source": "pending",
        "generated_at": None,
    }


async def generate_session_insight(
    session: Session,
    session_id: int,
    uid: int | None = None,
) -> dict[str, Any]:
    """Generate structured insight via LLM (or rule fallback) and persist on TrainingSession."""
    from app.brain.llm import TEMPERATURE_COPY, get_llm

    sess = session.get(TrainingSession, session_id)
    if not sess:
        raise KeyError("session not found")

    metrics, prompt_facts = build_session_insight_facts(session, session_id, uid=uid)
    has_real_llm = settings.llm_provider == "openai_compatible" and bool(settings.llm_api_key)
    insight: dict[str, Any] | None = None
    err: str | None = None

    if has_real_llm and prompt_facts:
        try:
            try:
                _llm = get_llm("chat")  # type: ignore[call-arg]
            except TypeError:
                _llm = get_llm()
            raw = await _llm.complete_json(
                INSIGHT_SYSTEM_PROMPT,
                prompt_facts,
                temperature=TEMPERATURE_COPY,
                max_tokens=320,
            )
            insight = _sanitize_llm_insight(raw, metrics, sess)
            if insight is None:
                err = "模型返回 JSON 字段缺失"
        except Exception as exc:  # noqa: BLE001
            log.exception("session insight llm failed for session=%s", session_id)
            err = str(exc)

    if insight is None:
        insight = rule_fallback_insight(metrics, sess)

    sess.insight_json = insight
    sess.summary = insight["headline"]
    session.add(sess)
    session.add(
        DebugTrace(
            user_text=f"复盘洞察 #{session_id}",
            payload={
                "kind": "session_insight",
                "session_id": session_id,
                "facts": prompt_facts,
                "insight": insight,
                "error": err,
            },
        )
    )
    session.commit()
    session.refresh(sess)
    return insight


async def run_session_insight_background(
    bind: Engine,
    session_id: int,
    uid: int | None = None,
) -> None:
    """FastAPI BackgroundTasks entrypoint with isolated Session and user context."""
    set_current_user_id(uid)
    try:
        with Session(bind) as bg_session:
            await generate_session_insight(bg_session, session_id, uid=uid)
    except Exception:  # noqa: BLE001
        log.exception("background session insight task failed for session=%s", session_id)
    finally:
        set_current_user_id(None)

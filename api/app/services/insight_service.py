"""Post-workout structured insight aggregation + async LLM generation."""

from __future__ import annotations

import logging
import re
import threading
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from app import cache
from app.config import settings
from app.models import DebugTrace, TrainingSession, TrainingSetLog, utcnow
from app.tenancy import current_user_id, get_current_profile, set_current_user_id

log = logging.getLogger("gym.insight")

_INSIGHT_GUARD = threading.Lock()
_INSIGHT_INFLIGHT: set[int] = set()


class InsightInflightError(RuntimeError):
    """同一场次的复盘洞察已在生成中，防并发重复触发。"""


def _try_acquire_insight_job(session_id: int) -> bool:
    with _INSIGHT_GUARD:
        if session_id in _INSIGHT_INFLIGHT:
            return False
        _INSIGHT_INFLIGHT.add(session_id)
    if not cache.acquire_lock(f"lock:insight:{session_id}", ttl_sec=120):
        with _INSIGHT_GUARD:
            _INSIGHT_INFLIGHT.discard(session_id)
        return False
    return True


def _release_insight_job(session_id: int) -> None:
    cache.release_lock(f"lock:insight:{session_id}")
    with _INSIGHT_GUARD:
        _INSIGHT_INFLIGHT.discard(session_id)

INSIGHT_SYSTEM_PROMPT = """你是一位靠谱、懂行、有温度、说人话的真人私人健身教练。
请根据学员档案和本场训练的结构化数据（已与历史同动作/同部位做过对比），写一句像当面说的短评。

严格只输出 JSON：
{
  "headline": "10~18字有温度的简短总评（同时印在战绩海报上，像真人私教的真诚认可/鼓励）",
  "comment": "45~85字、1~2句连贯自然的真人私教点评；用 **...** 精准标出 2~3 处最值得记住的动作/重量/下次实操微调，严禁整句加粗，严禁分点列 1/2/3 或写“突破：/留意：/下次：”"
}

语气与红线：
1. 标有「首次」的动作或首次记录：先肯定起步、给成就感（如肯定开局稳、动作拿下）；严禁出现「未突破 / 没有突破 / 表现一般 / 基准 / 建档」等扫兴词或工程师词。若同时满足第 5 条「进阶/老炮 + 纯自重 + 体感轻松」，在肯定动作稳的基础上可自然补一句进阶变式/加难度方向（与第 5 条不冲突，仍禁扫兴词）。
2. 没有明显异常（掉组 / 多组力竭 / 伤病备注）时不硬挑刺；有异常则温和客观地提醒恢复或调整。
3. 严禁编造输入中不存在的动作名、重量或百分比；没有历史对比不硬说“破纪录”。
4. 时长标明「计时器」时才可评时长与节奏快慢；标「补记」或「未记录」时勿评时长节奏；禁止孤立报“总容量 XXXXkg”；禁止“今天主要是…”“系统综合…”等套话。
5. 按单个动作的数据状态区分重量（解决一类问题）：
   - 带「最高 Xkg」的动作（含自重外挂负重，如引体/双杠挂片）：正常按真实重量评进展或 PR；
   - 标「自重」或「无负重」的动作：天然无需重量，**严禁编造具体 kg、严禁建议加 X kg、严禁催促用户补录重量**；常规聊次数、幅度与体感控制。体感轻松时：新手侧重控节奏或增次；**进阶/老炮学员做纯自重且体感标「轻松」时，在肯定动作稳的同时，自然补一句进阶变式/加难度方向**（如单腿蹲、保加利亚分腿蹲、偏重/下斜俯卧撑或放慢离心控制，绝不编具体公斤数）；
   - 标「未记重量」的器械动作：**严禁编造当前重量，也严禁给出任何具体 kg 建议（如加 2.5kg / 上 50kg）**，围绕动作质量、次数与体感点评（可温和提醒下次顺手记重，也可不提）。
6. 标有「首次」时：先肯定起步，再必须点出本场至少一个具体事实（动作结构、完成组数、时长或体感里真实出现的那一项），并给一个下次可做的微小调整。不要只说「继续保持」这类空话。
7. 若用户消息含【上一版复盘】，这是重写：换一个观察切入点与表述，避免复读上一版的句式；仍然只依据本场事实，不编造。"""

_SAFE_COMMENT_NO_WEIGHT = (
    "本场重量还没记齐，先把 **动作节奏和体感** 稳住，下次把动作质量做扎实就行。"
)
_SAFE_COMMENT_NO_LOAD = (
    "这场自重动作的 **节奏和体感控制** 很稳，继续把动作幅度和核心稳定做扎实就好。"
)
_WEIGHT_BUMP_RE = re.compile(
    r"(?:[＋+]\s*\d+(?:\.\d+)?\s*(?:kg|公斤|千克)|加\s*\d+(?:\.\d+)?\s*(?:kg|公斤|千克)|增重\s*\d+(?:\.\d+)?\s*(?:kg|公斤|千克))",
    re.IGNORECASE,
)
_ANY_KG_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:kg|公斤|千克)", re.IGNORECASE)
# 兼容旧测试/调用方别名
_SAFE_NEXT_NO_WEIGHT = _SAFE_COMMENT_NO_WEIGHT
_BODYWEIGHT_GEAR = "自重"
_PURE_NO_LOAD_GEARS = frozenset({"弹力带与小器械", "有氧器械"})
_NO_LOAD_GEARS = frozenset({_BODYWEIGHT_GEAR, *_PURE_NO_LOAD_GEARS})
_NO_LOAD_MODALITIES = frozenset({"有氧", "HIIT", "灵活性"})
_WEIGHTED_GEAR_HINTS = ("杠铃", "哑铃", "壶铃", "史密斯", "绳索", "器械", "腿举", "下拉", "划船", "卧推", "哈克", "蝴蝶机")
_BODYWEIGHT_NAME_HINTS = ("自重", "徒手", "俯卧撑", "引体向上", "双杠臂屈伸", "臂屈伸", "平板支撑", "卷腹", "仰卧起坐", "悬垂举腿", "死虫", "鸟狗", "猫牛")
_PURE_NO_LOAD_NAME_HINTS = ("拉伸", "开合跳", "登山跑", "波比", "高抬腿", "跑步", "慢跑", "快走", "弹力带")


def _lookup_exercise_attrs(session: Session, set_log: TrainingSetLog) -> tuple[str | None, str | None]:
    """优先查 DB 与动作库结构化字段，返回 (gear, modality)。"""
    from app.exercises_catalog import EXERCISE_BY_NAME, ensure_loaded
    from app.models import Exercise
    from app.taxonomy import canonicalize_exercise

    if set_log.exercise_id:
        ex = session.get(Exercise, set_log.exercise_id)
        if ex is not None:
            return ex.gear, ex.modality

    ensure_loaded()
    name = (set_log.exercise_name or "").strip()
    detail = EXERCISE_BY_NAME.get(name) or EXERCISE_BY_NAME.get(canonicalize_exercise(name))
    if detail is not None:
        return detail.get("category"), detail.get("modality")
    return None, None


def _classify_exercise_load(session: Session, done_sets: list[TrainingSetLog]) -> str:
    """按单个动作的真实打卡与器械属性分类：
    - loaded: 至少一组记录了 actual_weight > 0（含自重挂片，如引体/双杠挂 10kg 片）
    - bodyweight: 未填重量，且为自重抗阻动作（天然合法徒手，绝不判漏填）
    - no_load: 未填重量，且为有氧/HIIT/灵活性/弹力带等天然无负重动作
    - missing_weight: 未填重量，且为杠铃/哑铃/器械等必负重动作（真实漏填）
    """
    if any(s.actual_weight is not None and s.actual_weight > 0 for s in done_sets):
        return "loaded"
    sample = done_sets[0]
    gear, modality = _lookup_exercise_attrs(session, sample)
    if modality in _NO_LOAD_MODALITIES or gear in _PURE_NO_LOAD_GEARS:
        return "no_load"
    if gear == _BODYWEIGHT_GEAR:
        return "bodyweight"
    if gear is not None:
        return "missing_weight"

    # 库外自定义动作名兜底
    if any(s.target_weight is not None and s.target_weight > 0 for s in done_sets):
        return "missing_weight"
    name = (sample.exercise_name or "").strip()
    if any(k in name for k in _WEIGHTED_GEAR_HINTS):
        return "missing_weight"
    if any(k in name for k in _PURE_NO_LOAD_NAME_HINTS):
        return "no_load"
    if any(k in name for k in _BODYWEIGHT_NAME_HINTS):
        return "bodyweight"
    return "missing_weight"


def _is_no_load_set(session: Session, set_log: TrainingSetLog) -> bool:
    """兼容旧调用：判断单组是否属于未负重的自重或天然无负重动作。"""
    return _classify_exercise_load(session, [set_log]) in ("bodyweight", "no_load")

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
    if sess.user_id is not None:
        return sess.user_id
    if uid is not None:
        return uid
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
    loaded_exercises: list[str] = []
    bodyweight_exercises: list[str] = []
    no_load_exercises: list[str] = []
    missing_weight_exercises: list[str] = []
    for name, group in by_name.items():
        done_g = [s for s in group if s.completed]
        if not done_g:
            exercise_lines.append(f"- {name}：计划 {len(group)} 组，本场未练")
            continue
        load_kind = _classify_exercise_load(session, done_g)
        if load_kind == "loaded":
            loaded_exercises.append(name)
        elif load_kind == "bodyweight":
            bodyweight_exercises.append(name)
        elif load_kind == "no_load":
            no_load_exercises.append(name)
        else:
            missing_weight_exercises.append(name)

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

        parts = [f"{len(done_g)}/{len(group)}组"]
        if load_kind == "loaded" and today_max_w is not None:
            parts.append(f"最高{today_max_w:g}kg")
            if today_best_1rm is not None:
                parts.append(f"估1RM {today_best_1rm:g}kg")
        elif load_kind == "bodyweight":
            parts.append("自重")
        elif load_kind == "no_load":
            parts.append("无负重")
        else:
            parts.append("未记重量")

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
            parts.append("首次")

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

    if owner_uid is not None:
        from app.models import Profile

        profile = session.exec(select(Profile).where(Profile.user_id == owner_uid)).first()
    else:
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
        dur_text = f"计时器{sess.duration_minutes}分钟"
    elif sess.duration_minutes:
        dur_text = f"补记{sess.duration_minutes}分钟"
    else:
        dur_text = "未记录"

    # 按单动作聚合，不再把徒手自重动作算进「器械漏填」分母：
    # - 混合课（如杠铃卧推70kg + 徒手引体向上）→ loaded=["杠铃卧推"], missing=[] → weights_complete=True
    # - 纯自重/无负重课（无任何负重记录且无器械漏填）→ all_no_load=True, weights_complete=False
    # - 只要存在任一器械动作未填重量 → has_missing_weight=True, weights_complete=False
    all_no_load = (
        len(done_working) > 0
        and len(loaded_exercises) == 0
        and len(missing_weight_exercises) == 0
    )
    has_missing_weight = len(missing_weight_exercises) > 0
    weights_complete = (
        len(done_working) > 0
        and len(loaded_exercises) > 0
        and not has_missing_weight
    )
    if not weights_complete:
        volume_delta_pct = None

    first_muscle_session = prev_same_date is None
    if all_no_load:
        vol_line = "类型:纯自重/无负重"
    elif has_missing_weight:
        vol_line = f"状态:部分器械未记重量({'、'.join(missing_weight_exercises[:3])})"
    elif volume_delta_pct is not None and prev_same_date:
        sign = "+" if volume_delta_pct > 0 else ""
        vol_line = f"同部位容量较上次({prev_same_date}) {sign}{volume_delta_pct}%"
    else:
        vol_line = "状态:首次记录该部位"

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
        "has_missing_weight": has_missing_weight,
        "loaded_exercises": loaded_exercises[:8],
        "bodyweight_exercises": bodyweight_exercises[:8],
        "missing_weight_exercises": missing_weight_exercises[:8],
        "first_muscle_session": first_muscle_session,
        "first_exercise_names": first_exercise_names[:6],
    }

    # 上下文数据保持纯粹客观事实，绝不夹带行为指令（全部规则统一在 INSIGHT_SYSTEM_PROMPT）
    prompt_facts = (
        f"【学员】{' | '.join(p_bits) if p_bits else '无档案'}\n"
        f"【本场】{sess.split_label or dom_muscle or '训练'} | 完成:{done_count}/{total_count}组({completion_pct}%) | {vol_line}\n"
        f"【时长与频率】时长:{dur_text} | 近14天第{sessions_14d}练 | 体感:轻松{feeling_counts['轻松']}/合适{feeling_counts['合适']}/力竭{feeling_counts['力竭']}\n"
        f"【各动作明细】\n" + ("\n".join(exercise_lines) if exercise_lines else "- 无动作明细")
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
        feel_bits = []
        if int(feelings.get("轻松") or 0) > 0:
            feel_bits.append("体感轻松")
        elif int(feelings.get("力竭") or 0) > 0:
            feel_bits.append("有组做到力竭")
        elif int(feelings.get("合适") or 0) > 0:
            feel_bits.append("体感合适")
        fact = f"完成 **{done_sets} 组**" if done_sets else "动作结构已经立住"
        feel = f"，{feel_bits[0]}" if feel_bits else ""
        comment = (
            f"第一次把 **{focus}** 做下来了，{fact}{feel}；"
            f"下次同一动作先把幅度做满，再多 **1 次** 就很好。"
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
        "regenerate_count": int(metrics.get("regenerate_count") or 0),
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
    loaded_names = list(metrics.get("loaded_exercises") or [])
    missing_names = list(metrics.get("missing_weight_exercises") or [])
    has_loaded = bool(loaded_names)
    # 全场无任何真实重量记录时（纯自重或全器械漏填），拦截 +2.5kg 与任何编造的具体 Xkg
    if not has_loaded and no_weight and (_WEIGHT_BUMP_RE.search(comment) or _ANY_KG_RE.search(comment)):
        comment = _SAFE_COMMENT_NO_LOAD if all_no_load else _SAFE_COMMENT_NO_WEIGHT
    elif has_loaded and no_weight and _WEIGHT_BUMP_RE.search(comment):
        # 混合课（如挂片引体10kg + 漏填重量的高位下拉）：仅在缺重动作被建议加重或未点名有重动作时兜底，避免误伤有重动作的合法进阶建议
        mentions_missing = any(n and n in comment for n in missing_names)
        mentions_loaded = any(n and n in comment for n in loaded_names)
        if mentions_missing or not mentions_loaded:
            comment = _SAFE_COMMENT_NO_WEIGHT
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
        "regenerate_count": int(metrics.get("regenerate_count") or 0),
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
        "regenerate_count": 0,
    }


def _prior_insight_bits(sess: TrainingSession) -> tuple[int, str, str]:
    """重写计数与上一版客观文案。pending 占位里的 previous_* 不算新一版。"""
    prev = sess.insight_json if isinstance(sess.insight_json, dict) else {}
    count = int(prev.get("regenerate_count") or 0)
    if prev.get("status") == "pending" and prev.get("source") == "pending":
        headline = str(prev.get("previous_headline") or "")
        comment = str(prev.get("previous_comment") or "")
        return count, headline, comment
    return count, str(prev.get("headline") or ""), str(prev.get("comment") or "")


def begin_insight_rewrite(session: Session, session_id: int) -> dict[str, Any]:
    """重写入口：立刻盖成 pending，并记下上一版文案与次数。不重跑 complete_session。"""
    sess = session.get(TrainingSession, session_id)
    if not sess:
        raise KeyError("session not found")
    prev = sess.insight_json if isinstance(sess.insight_json, dict) else {}
    count, prev_h, prev_c = _prior_insight_bits(sess)
    if not (prev.get("status") == "pending" and prev.get("source") == "pending"):
        count += 1
        prev_h = str(prev.get("headline") or sess.summary or "")
        prev_c = str(prev.get("comment") or "")
    pending = {
        "status": "pending",
        "headline": "",
        "comment": "",
        "points": [],
        "metrics": prev.get("metrics") if isinstance(prev.get("metrics"), dict) else {},
        "source": "pending",
        "generated_at": None,
        "regenerate_count": count,
        "previous_headline": prev_h,
        "previous_comment": prev_c,
    }
    sess.insight_json = pending
    session.add(sess)
    session.commit()
    session.refresh(sess)
    return pending


async def generate_session_insight(
    session: Session,
    session_id: int,
    uid: int | None = None,
    *,
    rewrite: bool = False,
) -> dict[str, Any]:
    """Generate structured insight via LLM (or rule fallback) and persist on TrainingSession."""
    from app.brain.llm import TEMPERATURE_COPY, get_llm

    sess = session.get(TrainingSession, session_id)
    if not sess:
        raise KeyError("session not found")

    regen_count, prev_headline, prev_comment = _prior_insight_bits(sess)
    if rewrite and not (
        isinstance(sess.insight_json, dict)
        and sess.insight_json.get("status") == "pending"
        and sess.insight_json.get("source") == "pending"
    ):
        regen_count += 1

    metrics, prompt_facts = build_session_insight_facts(session, session_id, uid=uid)
    metrics = dict(metrics)
    metrics["regenerate_count"] = regen_count
    user_prompt = prompt_facts
    if rewrite and (prev_headline or prev_comment):
        user_prompt += (
            f"\n【上一版复盘】headline：{prev_headline}\ncomment：{prev_comment}"
        )
    has_real_llm = settings.llm_provider == "openai_compatible" and bool(settings.llm_api_key)
    insight: dict[str, Any] | None = None
    err: str | None = None
    temperature = 0.7 if rewrite else TEMPERATURE_COPY

    if has_real_llm and prompt_facts:
        try:
            try:
                _llm = get_llm("chat")  # type: ignore[call-arg]
            except TypeError:
                _llm = get_llm()
            raw = await _llm.complete_json(
                INSIGHT_SYSTEM_PROMPT,
                user_prompt,
                temperature=temperature,
                max_tokens=320,
            )
            insight = _sanitize_llm_insight(raw, metrics, sess)
            if insight is None:
                err = "模型返回 JSON 字段缺失"
        except Exception as exc:  # noqa: BLE001
            log.exception("session insight llm failed for session=%s", session_id)
            err = str(exc)

    if insight is None:
        if rewrite and has_real_llm:
            insight = {
                "status": "failed",
                "headline": prev_headline,
                "comment": prev_comment,
                "points": [],
                "metrics": metrics,
                "source": "failed",
                "generated_at": utcnow().isoformat() + "Z",
                "regenerate_count": regen_count,
            }
        else:
            insight = rule_fallback_insight(metrics, sess)
    insight["regenerate_count"] = regen_count

    sess.insight_json = insight
    if insight.get("status") != "failed":
        sess.summary = insight.get("headline") or sess.summary
    session.add(sess)
    session.add(
        DebugTrace(
            user_text=f"复盘洞察 #{session_id}",
            payload={
                "kind": "session_insight",
                "session_id": session_id,
                "rewrite": rewrite,
                "regenerate_count": regen_count,
                "facts": user_prompt,
                "insight": insight,
                "error": err,
            },
        )
    )
    session.commit()
    session.refresh(sess)
    return insight


async def generate_session_insight_short_tx(
    bind: Engine,
    session_id: int,
    uid: int | None = None,
    *,
    rewrite: bool = False,
    check_owner: bool = False,
) -> dict[str, Any]:
    """短事务版复盘生成：归属校验 → 抢防重锁 → 短事务读 → 释放连接后 await LLM → 短事务写回。"""
    import asyncio

    from app.brain.llm import TEMPERATURE_COPY, get_llm

    # 先只读校验存在性与归属，防止跨用户探测正在生成中的 session_id 得到 409 而非 404
    with Session(bind) as pre_db:
        pre_sess = pre_db.get(TrainingSession, session_id)
        if not pre_sess or (check_owner and uid is not None and pre_sess.user_id != uid):
            raise KeyError("session not found")

    if not _try_acquire_insight_job(session_id):
        raise InsightInflightError("正在重新生成复盘，请稍候")

    prev_uid = current_user_id()
    set_current_user_id(uid)
    try:
        # 阶段 1：短事务读事实并（重写时）标 pending，随后立即释放 Session
        with Session(bind) as db:
            sess = db.get(TrainingSession, session_id)
            if not sess or (check_owner and uid is not None and sess.user_id != uid):
                raise KeyError("session not found")
            if rewrite:
                begin_insight_rewrite(db, session_id)
                db.refresh(sess)
            regen_count, prev_headline, prev_comment = _prior_insight_bits(sess)
            if rewrite and not (
                isinstance(sess.insight_json, dict)
                and sess.insight_json.get("status") == "pending"
                and sess.insight_json.get("source") == "pending"
            ):
                regen_count += 1
            metrics, prompt_facts = build_session_insight_facts(db, session_id, uid=uid)
            metrics = dict(metrics)
            metrics["regenerate_count"] = regen_count

        user_prompt = prompt_facts
        if rewrite and (prev_headline or prev_comment):
            user_prompt += (
                f"\n【上一版复盘】headline：{prev_headline}\ncomment：{prev_comment}"
            )
        has_real_llm = settings.llm_provider == "openai_compatible" and bool(settings.llm_api_key)
        raw_llm: dict[str, Any] | None = None
        err: str | None = None
        temperature = 0.7 if rewrite else TEMPERATURE_COPY

        # 阶段 2：不持任何 DB 事务或连接，纯异步等待 LLM；遇 CancelledError 补写 failed 防永久卡 pending
        if has_real_llm and prompt_facts:
            try:
                try:
                    _llm = get_llm("chat")  # type: ignore[call-arg]
                except TypeError:
                    _llm = get_llm()
                raw_llm = await _llm.complete_json(
                    INSIGHT_SYSTEM_PROMPT,
                    user_prompt,
                    temperature=temperature,
                    max_tokens=320,
                )
            except asyncio.CancelledError:
                with Session(bind) as cancel_db:
                    cancel_sess = cancel_db.get(TrainingSession, session_id)
                    if cancel_sess is not None:
                        cancel_sess.insight_json = {
                            "status": "failed",
                            "headline": prev_headline,
                            "comment": prev_comment,
                            "points": [],
                            "metrics": metrics,
                            "source": "failed",
                            "generated_at": utcnow().isoformat() + "Z",
                            "regenerate_count": regen_count,
                        }
                        cancel_db.add(cancel_sess)
                        cancel_db.commit()
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("session insight llm failed for session=%s", session_id)
                err = str(exc)

        # 阶段 3：短事务写回结果与 DebugTrace
        with Session(bind) as db:
            sess = db.get(TrainingSession, session_id)
            if not sess:
                raise KeyError("session not found")
            insight: dict[str, Any] | None = None
            if raw_llm is not None:
                insight = _sanitize_llm_insight(raw_llm, metrics, sess)
                if insight is None:
                    err = "模型返回 JSON 字段缺失"
            if insight is None:
                if rewrite and has_real_llm:
                    insight = {
                        "status": "failed",
                        "headline": prev_headline,
                        "comment": prev_comment,
                        "points": [],
                        "metrics": metrics,
                        "source": "failed",
                        "generated_at": utcnow().isoformat() + "Z",
                        "regenerate_count": regen_count,
                    }
                else:
                    insight = rule_fallback_insight(metrics, sess)
            insight["regenerate_count"] = regen_count

            sess.insight_json = insight
            if insight.get("status") != "failed":
                sess.summary = insight.get("headline") or sess.summary
            db.add(sess)
            db.add(
                DebugTrace(
                    user_text=f"复盘洞察 #{session_id}",
                    payload={
                        "kind": "session_insight",
                        "session_id": session_id,
                        "rewrite": rewrite,
                        "regenerate_count": regen_count,
                        "facts": user_prompt,
                        "insight": insight,
                        "error": err,
                    },
                )
            )
            db.commit()
            return insight
    finally:
        _release_insight_job(session_id)
        set_current_user_id(prev_uid)


async def run_session_insight_background(
    bind: Engine,
    session_id: int,
    uid: int | None = None,
) -> None:
    """FastAPI BackgroundTasks entrypoint with isolated short-tx Session and user context."""
    try:
        await generate_session_insight_short_tx(bind, session_id, uid=uid, rewrite=False)
    except InsightInflightError:
        log.info("background session insight already inflight for session=%s", session_id)
    except Exception:  # noqa: BLE001
        log.exception("background session insight task failed for session=%s", session_id)

"""Post-workout structured insight aggregation + async LLM generation."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from app.config import settings
from app.models import DebugTrace, TrainingSession, TrainingSetLog, utcnow
from app.performance import judge_performance
from app.tenancy import current_user_id, get_current_profile, set_current_user_id

log = logging.getLogger("gym.insight")

INSIGHT_SYSTEM_PROMPT = """你是一位专业、克制、重数据的专属私人健身教练。
请根据学员档案和本场训练的结构化数据（已与历史同动作/同部位做过对比），输出精炼的单场训练复盘。

严格只输出 JSON：
{
  "headline": "不超过20字的简短总评（用于战绩海报与卡片标题，直白有力，不写空话）",
  "points": [
    {"kind": "highlight", "label": "突破", "text": "不超过26字，基于输入数据的亮点或完成度"},
    {"kind": "caution", "label": "留意", "text": "不超过26字，疲劳/薄弱/缺组提示（无明显异常可改为恢复建议）"},
    {"kind": "next", "label": "下次", "text": "不超过26字，下次具体重量、次数或动作微调建议"}
  ]
}

硬性规则：
1. points 固定输出 2 到 3 条，kind 只能是 highlight / caution / next。
2. 严禁编造输入中不存在的动作名、重量或百分比；没有对比历史时不要硬说“破纪录”。
3. 只有当输入写明「计时器记录」时，才允许评价时长或组间节奏；否则禁止提“练得仓促”或时长评价。
4. 禁止在 headline 或 points 中孤立报出“容量XXXXkg”或“总容量XXXXkg”（对用户无直观意义）；重点写具体动作重量/次数表现、体感反馈和下次微调建议。
5. 禁止“今天主要是…”“系统综合状态…”等机器模板腔，总字数控制在 60~100 字内。"""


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

        perf = judge_performance(group) or "完成"
        parts = [f"完成{len(done_g)}/{len(group)}组"]
        if today_max_w is not None:
            parts.append(f"最高{today_max_w:g}kg")
        if today_best_1rm is not None:
            parts.append(f"估1RM {today_best_1rm:g}kg")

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
        elif not prev_logs:
            parts.append("首次记录")

        feelings = [s.feeling for s in done_g if s.feeling]
        if feelings:
            parts.append(f"体感{'/'.join(dict.fromkeys(feelings))}")
        notes = [s.note.strip() for s in done_g if s.note and s.note.strip()]
        if notes:
            parts.append(f"备注「{'；'.join(notes[:2])}」")
        parts.append(f"判定:{perf}")
        exercise_lines.append(f"- {name}：{'，'.join(parts)}")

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

    weighted_done = sum(
        1
        for s in done_working
        if s.actual_weight is not None and s.actual_weight > 0 and s.actual_reps is not None and s.actual_reps > 0
    )
    weights_complete = len(done_working) > 0 and weighted_done * 2 >= len(done_working)
    if not weights_complete:
        volume_delta_pct = None

    if not weights_complete:
        vol_line = "重量记录不完整（勿提总容量）"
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
    }

    prompt_facts = (
        f"【学员】{' | '.join(p_bits) if p_bits else '无档案'}\n"
        f"【本场】{sess.split_label or dom_muscle or '训练'} | 完成:{done_count}/{total_count}组({completion_pct}%) | {vol_line}\n"
        f"【时长与频率】时长:{dur_text} | 近14天第{sessions_14d}练 | 体感统计:轻松{feeling_counts['轻松']}/合适{feeling_counts['合适']}/力竭{feeling_counts['力竭']}\n"
        f"【各动作明细】\n" + ("\n".join(exercise_lines) if exercise_lines else "- 无动作明细")
    )
    return metrics, prompt_facts


def rule_fallback_insight(metrics: dict[str, Any], sess: TrainingSession) -> dict[str, Any]:
    """Deterministic grounded insight used when LLM is disabled or fails."""
    split = sess.split_label or metrics.get("primary_muscle") or "本场训练"
    pct = int(metrics.get("completion_pct") or 0)
    vol_delta = metrics.get("volume_delta_pct")
    pr_lifts = metrics.get("pr_lifts") or []
    feelings = metrics.get("feeling_counts") or {}
    exhausted = int(feelings.get("力竭") or 0)

    if pr_lifts:
        top_pr = pr_lifts[0]
        headline = f"{top_pr['name']}突破新高，状态在线"
    elif vol_delta is not None and vol_delta >= 5:
        headline = f"{split}容量涨{vol_delta}%，稳步超负荷"
    elif pct >= 95:
        headline = f"{split}全组按计划打满，节奏扎实"
    elif pct >= 60:
        headline = f"{split}完成{pct}%组次，主项已到位"
    else:
        headline = f"{split}已收尾，量力留余力"

    points: list[dict[str, str]] = []
    if pr_lifts:
        p = pr_lifts[0]
        tag = "1RM" if p.get("kind") == "1rm" else "重量"
        points.append({
            "kind": "highlight",
            "label": "突破",
            "text": f"{p['name']}{tag}创近期新高(+{p['delta']:g}kg)。",
        })
    elif vol_delta is not None:
        sign = "+" if vol_delta > 0 else ""
        points.append({
            "kind": "highlight",
            "label": "容量",
            "text": f"较上次同部位总容量 {sign}{vol_delta}%，共完成 {metrics.get('done_sets', 0)} 组。",
        })
    else:
        points.append({
            "kind": "highlight",
            "label": "完成",
            "text": f"完成 {metrics.get('done_sets', 0)}/{metrics.get('total_sets', 0)} 组有效训练（{pct}%）。",
        })

    if exhausted >= 3:
        points.append({
            "kind": "caution",
            "label": "留意",
            "text": f"有 {exhausted} 组打到力竭，赛后注意补充睡眠与蛋白。",
        })
    elif pct < 75 and metrics.get("total_sets", 0) > 0:
        points.append({
            "kind": "caution",
            "label": "留意",
            "text": "部分组次未打满，可留意是否疲劳或选重略高。",
        })

    if pr_lifts:
        next_text = f"下次{pr_lifts[0]['name']}先稳住新重量，把控离心节奏。"
    elif exhausted >= 3:
        next_text = "同部位建议间隔 48~72 小时恢复后再开练。"
    else:
        next_text = "下次首组稳稳达标后，可尝试微调 +2.5kg 或多做 1 次。"
    points.append({"kind": "next", "label": "下次", "text": next_text})

    return {
        "status": "ready",
        "headline": headline[:24],
        "points": points[:3],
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
    raw_points = raw.get("points")
    if not headline or not isinstance(raw_points, list) or not raw_points:
        return None
    label_defaults = {"highlight": "亮点", "caution": "留意", "next": "下次"}
    points: list[dict[str, str]] = []
    for item in raw_points[:3]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "highlight").strip()
        if kind not in label_defaults:
            kind = "highlight"
        label = str(item.get("label") or label_defaults[kind]).strip()[:4] or label_defaults[kind]
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        points.append({"kind": kind, "label": label, "text": text[:36]})
    if not points:
        return None
    return {
        "status": "ready",
        "headline": headline[:26],
        "points": points,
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
            raw = await get_llm().complete_json(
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

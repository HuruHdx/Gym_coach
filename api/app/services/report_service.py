"""Period training report service (week/month) with sealed & daily DB caching."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlmodel import Session, col, or_, select

from app import cache
from app.brain.llm import TEMPERATURE_COPY, get_llm
from app.models import (
    ExerciseStats,
    MealEntry,
    MyExercise,
    Profile,
    TrainingPeriodReport,
    TrainingSession,
    TrainingSetLog,
    utcnow,
)
from app.services.analytics_service import (
    MUSCLES,
    SessionSnap,
    _period_bounds,
    _to_snap,
    build_key_lifts,
    build_muscle_pulse,
    muscles_from_session,
)
from app.services.nutrition_calc import compute_nutrition_targets
from app.tenancy import current_user_id, get_current_profile
from app.time_utils import today_cn

# 周期饮食记录天数硬边界：不足则报告与 Prompt 彻底静默
_NUTRITION_MIN_RECORDED_DAYS = 3
_NUTRITION_TARGET_TOLERANCE = 0.15  # 热量目标 ±15%

log = logging.getLogger("gym.report")

_REPORT_GUARD = threading.Lock()
_REPORT_INFLIGHT: set[str] = set()
_REPORT_RETRY_LAST: dict[str, float] = {}
_REPORT_RETRY_COOLDOWN_SEC = 30.0


def _allow_report_retry(key: str) -> bool:
    """限制同一用户同一周期的 retry=True 触发频率（30s 内仅放行 1 次），防刷 LLM。"""
    if not cache.allow_rate_limit(f"rl:report_retry:{key}", limit=1, window_sec=int(_REPORT_RETRY_COOLDOWN_SEC)):
        return False
    now = time.monotonic()
    with _REPORT_GUARD:
        last = _REPORT_RETRY_LAST.get(key)
        if last is not None and (now - last) < _REPORT_RETRY_COOLDOWN_SEC:
            return False
        _REPORT_RETRY_LAST[key] = now
        if len(_REPORT_RETRY_LAST) > 512:
            cutoff = now - _REPORT_RETRY_COOLDOWN_SEC * 2
            for k in [kk for kk, ts in _REPORT_RETRY_LAST.items() if ts < cutoff]:
                _REPORT_RETRY_LAST.pop(k, None)
    return True


def _report_job_key(uid: int | None, period: str, period_key: str) -> str:
    return f"{uid}|{period}|{period_key}"


def _try_begin_report_job(key: str) -> bool:
    with _REPORT_GUARD:
        if key in _REPORT_INFLIGHT:
            return False
        _REPORT_INFLIGHT.add(key)
        return True


def _end_report_job(key: str) -> None:
    with _REPORT_GUARD:
        _REPORT_INFLIGHT.discard(key)


def _failed_stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _failed_is_cooling(summary: dict[str, Any], *, window_sec: int = 30) -> bool:
    """失败写入后的短冷却。没有 failed_at 视为已过期，避免封板周期被一次失败永久锁死。"""
    raw = str(summary.get("failed_at") or "").strip()
    if not raw:
        return False
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
    return age < window_sec


def _mark_failed(summary: dict[str, Any]) -> dict[str, Any]:
    out = dict(summary)
    out["status"] = "failed"
    out.setdefault("source", "failed")
    out["failed_at"] = str(out.get("failed_at") or _failed_stamp())
    return out

REPORT_SYSTEM_PROMPT = """你是一位专业、克制的私人健身教练，正在为学员生成阶段训练报告诊断。
严格只输出 JSON：
{
  "headline": "不超过20字的周期总评（有节奏感、不写空话）",
  "volume_comment": "不超过42字，点评本周期练了几天/几场、时长或重点部位投入",
  "balance_comment": "不超过42字，结合部位分布指出练得足与偏少的肌群（无偏科就夸平衡）",
  "progress_comment": "不超过52字，结合体重、训练目标与动作次数区间客观评估当前主力负荷表现（相对水平/简明专业评估），自然带出1~2个关键动作具体重量（无历史对比时不武断贴空洞等级标签；无主力数据时写负荷起步稳妥，严禁编造）",
  "next_period_focus": "不超过48字，给下周 1～2 个可执行观察锚点（如记录每组体感、动作稳且留有余力再尝试小幅递增）",
  "nutrition_comment": "可选；仅当用户上下文含【本周期饮食概况】时输出，40～70字，结合训练量与目标自然点评热量与蛋白执行度；无该区块时不要输出本字段"
}

硬性规则：
1. 只能基于输入数据点评，严禁编造动作、重量、场次或饮食数字；
2. 禁止“系统综合评估…”等模板腔，称呼一律用「你」，严禁把档案经验档位（如「老炮」「新手」）当称呼。
3. 复合动作已覆盖协同肌（推带前束三头、拉带后束二头、蹲拉带臀核心），三大主项覆盖均衡时不因小肌群没单练就判「偏科」，建议在补齐频次或主项末尾顺带加入辅助即可。
4. 结合体重、训练目标与动作次数区间客观评估当前主力负荷；无体感/无连续趋势时不盲目硬催加重。增肌目标（6～12 次区间）下周重点围绕动作质量、有效容量/次数推进或小幅负荷渐进，不要动辄叫增肌学员「冲 PR」（仅力量目标或已有明确突破趋势时才提 PR）；无体感数据时提醒下周记录每组体感作为调重依据。next_period_focus 给出可执行观察锚点。
5. 仅当上下文含【本周期饮食概况】时才输出 nutrition_comment（40～70 字，结合训练量/目标自然点评热量与蛋白执行度，禁黑话、禁复读「未记录饮食」等反例词）；无该区块时绝不输出 nutrition_comment，也不在其他字段里提饮食。"""


def _shifted_anchor(today: date, period: str, offset: int) -> date:
    if offset == 0:
        return today
    if period == "month":
        y, m = today.year, today.month
        total_m = y * 12 + (m - 1) + offset
        ny, nm = divmod(total_m, 12)
        nm += 1
        return date(ny, nm, 15)
    return today + timedelta(days=7 * offset)


def _period_key(start: date, period: str) -> str:
    if period == "month":
        return start.strftime("%Y-%m")
    iso_year, iso_week, _ = start.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def _period_label(start: date, end: date, period: str, offset: int) -> str:
    if period == "month":
        if offset == 0:
            return f"本月（{start.month}月）"
        return f"{start.year}年{start.month}月"
    span = f"{start.month}/{start.day}–{end.month}/{end.day}"
    if offset == 0:
        return f"本周（{span}）"
    if offset == -1:
        return f"上周（{span}）"
    return span


def build_period_nutrition(
    session: Session,
    *,
    user_id: int | None,
    start: date,
    end: date,
    profile: Profile | None,
) -> dict[str, Any] | None:
    """按 user_id 聚合 [start, end] 饮食；recorded_days < 3 返回 None（彻底静默）。"""
    if user_id is None:
        return None
    start_s = start.isoformat()
    end_s = end.isoformat()
    period_days = (end - start).days + 1

    from sqlalchemy import func

    rows = session.exec(
        select(
            MealEntry.log_date,
            func.count(MealEntry.id),
            func.coalesce(func.sum(MealEntry.kcal), 0),
            func.coalesce(func.sum(MealEntry.protein_g), 0),
            func.coalesce(func.sum(MealEntry.carb_g), 0),
            func.coalesce(func.sum(MealEntry.fat_g), 0),
        )
        .where(
            MealEntry.user_id == user_id,
            MealEntry.log_date >= start_s,
            MealEntry.log_date <= end_s,
        )
        .group_by(MealEntry.log_date)
    ).all()

    daily: list[dict[str, float]] = []
    for log_date, cnt, kcal, protein_g, carb_g, fat_g in rows:
        if int(cnt or 0) < 1:
            continue
        daily.append(
            {
                "kcal": float(kcal or 0),
                "protein_g": float(protein_g or 0),
                "carb_g": float(carb_g or 0),
                "fat_g": float(fat_g or 0),
            }
        )

    recorded_days = len(daily)
    if recorded_days < _NUTRITION_MIN_RECORDED_DAYS:
        return None

    avg_kcal = int(round(sum(d["kcal"] for d in daily) / recorded_days))
    avg_protein_g = round(sum(d["protein_g"] for d in daily) / recorded_days, 1)
    avg_carb_g = round(sum(d["carb_g"] for d in daily) / recorded_days, 1)
    avg_fat_g = round(sum(d["fat_g"] for d in daily) / recorded_days, 1)

    targets = compute_nutrition_targets(profile)
    calorie_target = targets.get("calorie_target")
    protein_target_g = targets.get("protein_target_g")
    calorie_target_i = int(calorie_target) if calorie_target is not None else None
    protein_target_f = float(protein_target_g) if protein_target_g is not None else None

    hit_rate: int | None = None
    if calorie_target_i is not None and calorie_target_i > 0:
        lo = float(calorie_target_i) * (1.0 - _NUTRITION_TARGET_TOLERANCE)
        hi = float(calorie_target_i) * (1.0 + _NUTRITION_TARGET_TOLERANCE)
        hits = sum(1 for d in daily if lo <= d["kcal"] <= hi)
        hit_rate = int(round(100.0 * hits / recorded_days))

    return {
        "recorded_days": recorded_days,
        "period_days": period_days,
        "avg_kcal": avg_kcal,
        "avg_protein_g": avg_protein_g,
        "avg_carb_g": avg_carb_g,
        "avg_fat_g": avg_fat_g,
        "calorie_target": calorie_target_i,
        "protein_target_g": protein_target_f,
        "target_hit_rate_pct": hit_rate,
    }


def _format_nutrition_facts_line(nutrition: dict[str, Any]) -> str:
    """纯客观饮食事实行，严禁夹带行为禁令。"""
    bits = [
        f"记录 {int(nutrition.get('recorded_days') or 0)}/{int(nutrition.get('period_days') or 0)} 天",
        f"日均热量 {int(nutrition.get('avg_kcal') or 0)} kcal",
        f"日均蛋白 {float(nutrition.get('avg_protein_g') or 0):g} g",
        f"日均碳水 {float(nutrition.get('avg_carb_g') or 0):g} g",
        f"日均脂肪 {float(nutrition.get('avg_fat_g') or 0):g} g",
    ]
    cal_t = nutrition.get("calorie_target")
    if cal_t is not None:
        bits.append(f"热量目标 {int(cal_t)} kcal")
    pro_t = nutrition.get("protein_target_g")
    if pro_t is not None:
        bits.append(f"蛋白目标 {float(pro_t):g} g")
    hit = nutrition.get("target_hit_rate_pct")
    if hit is not None:
        bits.append(f"热量达标率 {int(hit)}%")
    return "【本周期饮食概况】" + "；".join(bits)


def _rule_period_summary(
    *,
    period_label: str,
    sessions_cnt: int,
    trained_days: int,
    target_days: int,
    total_minutes: int,
    pr_count: int,
    pulse: list[dict[str, Any]],
    key_lifts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if pr_count > 0:
        headline = f"{period_label}稳步进阶，拿下 {pr_count} 个新高"
    elif trained_days >= target_days and target_days > 0:
        headline = f"{period_label}节奏拉满，{trained_days} 练达标"
    else:
        headline = f"{period_label}完成 {sessions_cnt} 练，保持节奏"

    dur_txt = f"累计 {total_minutes} 分钟" if total_minutes > 0 else "保持了稳定打卡"
    vol_comment = f"本周期共练了 {sessions_cnt} 场（{trained_days} 天），{dur_txt}。"

    active_m = [p for p in pulse if (p.get("count_period") or 0) > 0]
    cold_m = [p["muscle"] for p in pulse if (p.get("count_30d") or 0) == 0 and p["muscle"] in ("胸", "背", "腿")]
    if active_m:
        top = sorted(active_m, key=lambda x: -int(x.get("count_period") or 0))[0]
        bal_tail = f"；{'/'.join(cold_m)}近期偏少可适当补上。" if cold_m else "，整体分布较均衡。"
        balance_comment = f"本周期练得最多的是「{top['muscle']}」（{top.get('count_period', 0)} 次）{bal_tail}"
    else:
        balance_comment = "各部位暂无明显偏科，注意大肌群间隔 2～3 天恢复。"

    lifts = [l for l in (key_lifts or []) if l.get("exercise_name") and l.get("load")]
    if lifts:
        top_bits = "、".join(f"{l['exercise_name']} {l['load']}" for l in lifts[:2])
        if pr_count > 0:
            progress_comment = f"主力动作有突破：{top_bits}，继续稳住动作质量。"
        else:
            progress_comment = f"主力负荷扎实起步：{top_bits}，先把频次和节奏稳住。"
    else:
        progress_comment = "本周期以建立动作节奏为主，持续记录重量后趋势会更清晰。"

    if cold_m:
        next_focus = f"下周期优先把「{'/'.join(cold_m[:2])}」安排进周初主练，主项稳住组次质量。"
    elif trained_days < target_days:
        next_focus = f"下周期争取稳住每周 {target_days} 练节奏，主项优先保质保量。"
    else:
        next_focus = "延续当前分化节奏，主力动作达标后小幅递增负荷或次数。"

    out = {
        "headline": headline,
        "volume_comment": vol_comment,
        "balance_comment": balance_comment,
        "progress_comment": progress_comment,
        "next_period_focus": next_focus,
        "source": "rule",
    }
    # 规则兜底不造饮食点评；兼容旧缓存缺字段
    out["nutrition_comment"] = None
    return out


async def _generate_ai_summary(
    *,
    session: Session | None = None,
    profile: Profile | None,
    period_label: str,
    stats: dict[str, Any],
    pulse: list[dict[str, Any]],
    key_lifts: list[dict[str, Any]],
    nutrition: dict[str, Any] | None = None,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    fallback = _rule_period_summary(
        period_label=period_label,
        sessions_cnt=int(stats.get("sessions") or 0),
        trained_days=int(stats.get("trained_days") or 0),
        target_days=int(stats.get("target_days") or 4),
        total_minutes=int(stats.get("total_minutes") or 0),
        pr_count=int(stats.get("pr_count") or 0),
        pulse=pulse,
        key_lifts=key_lifts,
    )
    try:
        llm = get_llm("chat")  # type: ignore[call-arg]
    except TypeError:
        llm = get_llm()
    if llm is None:
        return fallback

    goal_val = profile.goal.value if profile and hasattr(profile.goal, "value") else "增肌"
    exp_raw = (
        profile.experience.value
        if profile and hasattr(profile.experience, "value")
        else (str(profile.experience) if profile and profile.experience is not None else "")
    )
    weight_kg = profile.weight_kg if profile and profile.weight_kg is not None else None
    pulse_line = "、".join(
        f"{p['muscle']}本周期{p.get('count_period', 0)}次/近30天{p.get('count_30d', 0)}次"
        for p in pulse
    )
    lift_bits: list[str] = []
    for lift in key_lifts[:4]:
        name = str(lift.get("exercise_name") or "").strip()
        load = str(lift.get("load") or "").strip()
        if not name or not load:
            continue
        if lift.get("has_baseline") and lift.get("baseline_weight") is not None:
            base_w = lift["baseline_weight"]
            lift_bits.append(f"{name} {load}（前期基线 {base_w:g}kg）")
        else:
            lift_bits.append(f"{name} {load}（本周期单次记录，无更早对比）")
    lift_line = "、".join(lift_bits)
    profile_bits = [f"目标：{goal_val}"]
    if weight_kg is not None:
        profile_bits.append(f"体重：{float(weight_kg):g}kg")
    if exp_raw:
        profile_bits.append(f"经验：{exp_raw}")
    if profile is not None:
        from app.services.body_metrics_service import format_body_metrics_for_llm

        profile_bits.extend(format_body_metrics_for_llm(session, profile))
    prompt = (
        f"周期：{period_label} | {' | '.join(profile_bits)}\n"
        f"汇总：完成 {stats['sessions']} 场（{stats['trained_days']}/{stats['target_days']} 天），"
        f"总时长 {stats['total_minutes']} 分钟，完成 {stats['total_sets']} 组，PR {stats['pr_count']} 个。\n"
        f"部位分布：{pulse_line}\n"
        f"主力动作：{lift_line or '暂无对比'}"
    )
    # <3 天彻底静默：零营养字段，绝不提「未记录饮食」
    if nutrition is not None:
        prompt = f"{prompt}\n{_format_nutrition_facts_line(nutrition)}"
    try:
        raw = await llm.complete_json(REPORT_SYSTEM_PROMPT, prompt, temperature=TEMPERATURE_COPY)
        headline = str(raw.get("headline") or "").strip()
        vol_c = str(raw.get("volume_comment") or "").strip()
        bal_c = str(raw.get("balance_comment") or "").strip()
        prog_c = str(raw.get("progress_comment") or "").strip() or fallback["progress_comment"]
        nxt_c = str(raw.get("next_period_focus") or "").strip()
        if headline and vol_c and bal_c and nxt_c:
            result: dict[str, Any] = {
                "headline": headline[:24],
                "volume_comment": vol_c[:64],
                "balance_comment": bal_c[:64],
                "progress_comment": prog_c[:72],
                "next_period_focus": nxt_c[:64],
                "source": "llm",
            }
            if nutrition is not None:
                nutri_c = str(raw.get("nutrition_comment") or "").strip()
                result["nutrition_comment"] = nutri_c[:90] if nutri_c else None
            else:
                result["nutrition_comment"] = None
            return result
    except Exception as exc:  # noqa: BLE001
        log.warning("period report llm failed: %s", exc)
        if raise_on_error:
            raise
    if raise_on_error and type(llm).__name__ not in ("MockLLM",):
        raise RuntimeError("period report llm returned incomplete json")
    return fallback


async def get_or_build_period_report(
    session: Session,
    *,
    period: str = "week",
    offset: int = 0,
    retry: bool = False,
    sync_ai: bool = False,
    _internal: bool = False,
) -> dict[str, Any]:
    clean_period = "month" if period == "month" else "week"
    clean_offset = max(-52, min(0, int(offset)))
    today = today_cn()
    anchor = _shifted_anchor(today, clean_period, clean_offset)
    start, end, _prev_s, _prev_e, _cmp_lbl, span = _period_bounds(anchor, clean_period)
    pkey = _period_key(start, clean_period)
    plabel = _period_label(start, end, clean_period, clean_offset)
    is_sealed = end < today

    uid = current_user_id()
    effective_retry = bool(retry)
    if effective_retry and not _internal:
        rkey = _report_job_key(uid, clean_period, pkey)
        if not _allow_report_retry(rkey):
            effective_retry = False
    profile = get_current_profile(session)
    weekly_target = profile.days_per_week if profile else 4
    target_days = (
        max(1, round(weekly_target * span / 7))
        if clean_period == "month"
        else weekly_target
    )
    body_weight = profile.weight_kg if profile else None

    # 读用户记录（拉大窗口以支持历史周期）
    sess_q = select(TrainingSession).where(TrainingSession.user_id == uid)
    rows = list(
        session.exec(
            sess_q
            .where(TrainingSession.status == "done")
            .where(TrainingSession.source != "rest")
            .where(TrainingSession.session_date <= today)
            .order_by(col(TrainingSession.session_date).desc(), col(TrainingSession.id).desc())
            .limit(300)
        ).all()
    )

    period_rows = [r for r in rows if start <= r.session_date <= end]
    recent_30d_rows = [r for r in rows if r.session_date >= (today - timedelta(days=29))]
    completed_count = len(period_rows)
    recent_30d_count = len(recent_30d_rows)

    cached = session.exec(
        select(TrainingPeriodReport)
        .where(TrainingPeriodReport.user_id == uid)
        .where(TrainingPeriodReport.period_type == clean_period)
        .where(TrainingPeriodReport.period_key == pkey)
        .limit(1)
    ).first()
    has_sealed_cache = bool(
        cached
        and cached.is_sealed
        and completed_count > 0
        and isinstance(cached.ai_summary_json, dict)
        and cached.ai_summary_json.get("headline")
        and cached.ai_summary_json.get("status") != "failed"
    )
    locked = completed_count == 0 or (recent_30d_count < 3 and not has_sealed_cache)

    # 缓存命中：已封板周期永久命中；当前周期当天且完成场数未变直接命中
    if cached and not locked:
        cached_cnt = int((cached.metrics_json or {}).get("stats", {}).get("sessions") or 0)
        if cached.is_sealed or (cached.report_date == today and cached_cnt == completed_count):
            payload = dict(cached.metrics_json or {})
            summary = dict(cached.ai_summary_json or {})
            status = str(summary.get("status") or "")
            payload["offset"] = clean_offset
            payload["period_label"] = plabel
            payload["is_sealed"] = bool(is_sealed)
            # 未封板：刷新最新饮食事实；封板保留缓存中的 nutrition（兼容旧缓存缺字段）
            if not cached.is_sealed:
                payload["nutrition"] = build_period_nutrition(
                    session, user_id=uid, start=start, end=end, profile=profile
                )
            else:
                payload.setdefault("nutrition", None)
            # 兼容旧 ai_summary 缺少 nutrition_comment
            if "nutrition_comment" not in summary:
                summary["nutrition_comment"] = None
            if summary.get("headline") and status != "failed":
                if not (effective_retry and summary.get("source") == "rule"):
                    payload["ai_summary"] = summary
                    payload["ai_status"] = "ready"
                    return payload
            if status == "failed" and _failed_is_cooling(summary) and not effective_retry:
                payload["ai_summary"] = None
                payload["ai_status"] = "failed"
                return payload

    # 计算周期详细统计（历史周期按周期末 end 截断，不混入未来训练）
    ref_day = end if is_sealed else today
    snaps: list[SessionSnap] = []
    for r in rows:
        if r.session_date > ref_day:
            continue
        sets = list(session.exec(select(TrainingSetLog).where(TrainingSetLog.session_id == r.id)).all())
        snaps.append(_to_snap(r, sets))

    period_snaps = [s for s in snaps if start <= s.session_date <= end]
    trained_days = len({s.session_date for s in period_snaps})
    total_minutes = sum(
        s.duration_minutes for s in period_snaps if s.duration_minutes is not None and s.duration_minutes >= 1
    )
    total_sets = sum(
        sum(1 for st in s.sets if st.completed and not st.is_warmup) for s in period_snaps
    )

    # 每个部位在当前周期的出现场次
    period_muscle_cnt: dict[str, int] = {m: 0 for m in MUSCLES}
    for s in period_snaps:
        for m in muscles_from_session(s):
            if m in period_muscle_cnt:
                period_muscle_cnt[m] += 1

    pulse_30d = build_muscle_pulse(snaps, ref_day, body_weight=body_weight)
    for row in pulse_30d:
        row["count_period"] = period_muscle_cnt.get(row["muscle"], 0)

    stats_rows = list(session.exec(select(ExerciseStats).where(ExerciseStats.user_id == uid)).all())
    mine = {m.name: m.muscle for m in session.exec(select(MyExercise)).all()}
    lifts = build_key_lifts(snaps, stats_rows, mine, ref_day)
    pr_count = sum(1 for l in lifts if l.get("is_pr"))

    stats = {
        "sessions": completed_count,
        "trained_days": trained_days,
        "target_days": target_days,
        "total_minutes": total_minutes,
        "total_sets": total_sets,
        "pr_count": pr_count,
    }
    nutrition = build_period_nutrition(
        session, user_id=uid, start=start, end=end, profile=profile
    )

    if locked:
        return {
            "period": clean_period,
            "offset": clean_offset,
            "period_key": pkey,
            "period_label": plabel,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "is_sealed": is_sealed,
            "locked": True,
            "completed_count": min(recent_30d_count, 3) if completed_count > 0 else 0,
            "min_required": 3,
            "stats": stats,
            "muscle_pulse": pulse_30d,
            "key_lifts": lifts[:4],
            "nutrition": nutrition,
            "ai_summary": None,
            "ai_status": "locked",
        }

    try:
        llm = get_llm("chat")  # type: ignore[call-arg]
    except TypeError:
        llm = get_llm()
    metrics_payload = {
        "period": clean_period,
        "offset": clean_offset,
        "period_key": pkey,
        "period_label": plabel,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "is_sealed": is_sealed,
        "locked": False,
        "completed_count": completed_count,
        "min_required": 3,
        "stats": stats,
        "muscle_pulse": pulse_30d,
        "key_lifts": lifts[:4],
        "nutrition": nutrition,
    }
    # 无真实模型时仍同步落规则摘要。有模型时 H5 先回 pending；评测等直调传 sync_ai 同步出文案。
    defer = (
        not sync_ai
        and llm is not None
        and type(llm).__name__ not in ("MockLLM",)
    )
    if defer:
        job_key = _report_job_key(uid, clean_period, pkey)
        kicked = _try_begin_report_job(job_key)
        payload = {**metrics_payload, "ai_summary": None, "ai_status": "pending"}
        if kicked:
            payload["_kick"] = {"period": clean_period, "offset": clean_offset, "job_key": job_key}
        return payload

    ai_summary = await _generate_ai_summary(
        session=session,
        profile=profile,
        period_label=plabel,
        stats=stats,
        pulse=pulse_30d,
        key_lifts=lifts,
        nutrition=nutrition,
    )
    _save_period_cache(
        session,
        cached=cached,
        uid=uid,
        period=clean_period,
        pkey=pkey,
        is_sealed=is_sealed,
        today=today,
        metrics_payload=metrics_payload,
        ai_summary=ai_summary,
    )
    return {**metrics_payload, "ai_summary": ai_summary, "ai_status": "ready"}


def _save_period_cache(
    session: Session,
    *,
    cached: TrainingPeriodReport | None,
    uid: int | None,
    period: str,
    pkey: str,
    is_sealed: bool,
    today: date,
    metrics_payload: dict[str, Any],
    ai_summary: dict[str, Any],
) -> None:
    if cached:
        cached.is_sealed = is_sealed
        cached.report_date = today
        cached.metrics_json = metrics_payload
        cached.ai_summary_json = ai_summary
        cached.updated_at = utcnow()
        session.add(cached)
    else:
        session.add(
            TrainingPeriodReport(
                user_id=uid,
                period_type=period,
                period_key=pkey,
                is_sealed=is_sealed,
                report_date=today,
                metrics_json=metrics_payload,
                ai_summary_json=ai_summary,
            )
        )
    session.commit()


async def run_period_report_background(
    bind: Any,
    uid: int | None,
    *,
    period: str,
    offset: int,
    job_key: str,
) -> None:
    """后台写周期诊断。同一 job_key 已在跑时由调用方不要重复调度。"""
    from app.tenancy import set_current_user_id

    set_current_user_id(uid)
    try:
        with Session(bind) as db:
            report = await get_or_build_period_report(
                db, period=period, offset=offset, retry=True, _internal=True
            )
            # 若再次进入仍是 pending（锁还在），直接生成并落库
            if report.get("ai_status") == "pending" or report.get("_kick"):
                report.pop("_kick", None)
                profile = get_current_profile(db)
                try:
                    nutri = report.get("nutrition")
                    summary = await _generate_ai_summary(
                        session=db,
                        profile=profile,
                        period_label=str(report.get("period_label") or ""),
                        stats=dict(report.get("stats") or {}),
                        pulse=list(report.get("muscle_pulse") or []),
                        key_lifts=list(report.get("key_lifts") or []),
                        nutrition=nutri if isinstance(nutri, dict) else None,
                        raise_on_error=True,
                    )
                except Exception:
                    log.exception("period report background failed")
                    summary = _mark_failed({})
                if not summary.get("headline"):
                    summary = _mark_failed(summary if isinstance(summary, dict) else {})
                cached = db.exec(
                    select(TrainingPeriodReport)
                    .where(TrainingPeriodReport.user_id == uid)
                    .where(TrainingPeriodReport.period_type == report.get("period"))
                    .where(TrainingPeriodReport.period_key == report.get("period_key"))
                    .limit(1)
                ).first()
                metrics = {k: v for k, v in report.items() if k not in ("ai_summary", "ai_status", "_kick")}
                _save_period_cache(
                    db,
                    cached=cached,
                    uid=uid,
                    period=str(report.get("period") or period),
                    pkey=str(report.get("period_key") or ""),
                    is_sealed=bool(report.get("is_sealed")),
                    today=today_cn(),
                    metrics_payload=metrics,
                    ai_summary=summary if summary.get("headline") else summary,
                )
    finally:
        _end_report_job(job_key)
        set_current_user_id(None)

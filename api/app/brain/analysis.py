"""Training analysis specialist branch: session review + period drill-down (read-only tools)."""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any, Optional

from sqlmodel import Session, col, select

from app.brain.harness import HarnessConfig, classify_llm_error, friendly_error_message, run_agent_harness
from app.brain.llm import TEMPERATURE_COPY, _extract_json, get_llm, supports_tool_loop
from app.brain.memory import COACH_CORE, Intent, format_profile_for_llm
from app.brain.tools import build_tool_context
from app.models import Profile, TrainingSession, TrainingSetLog
from app.services.analytics_service import build_dashboard
from app.services.insight_service import build_session_insight_facts
from app.tenancy import current_user_id

log = logging.getLogger("gym.analysis")

ANALYSIS_SYSTEM = f"""【训练分析专家】
{COACH_CORE}

当前正与学员针对真实训练记录做深度复盘分析。紧扣数据、直接给有价值的洞见和可执行建议。

【分析铁律（极重要）】
1. **绝不排课、绝不输出卡片**：当前处于复盘分析模式，不要输出训练草稿 JSON，也不要列一整份含具体动作+组数+重量的完整课表；答完分析自然收尾。仅当上下文【当前入口】为「单场深聊」时界面才存在「按这场排下一练」按钮；「周期宏观分析」无该按钮，严禁提及。
2. **绝不下医学诊断**：面对组间掉力、肩紧、腰酸、关节不适备注时，只做**训练学归因**（如热身不足、前序复合动作消耗大、组间休息过短、动作幅度或负荷偏高导致代偿），提出降载/调整/热身建议；严禁确诊「肌腱炎」「半月板损伤」「腰椎间盘突出」等医学名词；若疼痛持续或加重，提醒及时停训并线下就医评估。
3. **工具按需钻取**：
   - 上下文已经注入了「本场逐组明细」和「近30天场次索引 + 周期概览」。
   - 问本场表现、为什么掉力、或问近 30 天宏观趋势/哪几场练得不错时，**直接基于上下文分析**，不要盲目调用 `history_get_session_detail`。
   - 仅当学员追问「上一场深蹲」「某天那场」的**具体逐组细节/备注**而当前上下文没展开时，才按 `session_id` 调用 `history_get_session_detail` 钻取。
   - 若上下文未展开具体重量数字，严禁凭空建议具体加几公斤（如「加 2.5kg」），只给方向性调整建议。
   - 当学员问到近期（7 天/30 天）饮食热量、蛋白执行或结合训练复盘饮食时，调用 `nutrition_get_day_overview`（查月度/30 天传 `range_days=30`）核对真实饮食记录后再给建议，勿在未调用工具时断言「没有饮食记录」。
   - 互相独立的只读查询工具（如今日饮食、历史场次细节等）尽量在同一轮一次性并行发出，不要拆成多轮串行。
4. **手机端易读**：短段落或 `1. / 2. / 3.` 分点，突出具体数字与可执行调整，总字数一般控制在 100~220 字，答完即收，不加机械邀请套话。
5. **目标口径以档案为准**：学员训练/营养目标一律以【学员档案】里的「长期目标」为准；对话前文若出现过其他短期话题（如闲聊减脂），不要串戏当成当前周期复盘的主目标。
6. **吃练综合复盘原则**：
   - 结合饮食数据时必须核对今日已记录的具体餐次（如早/晚已记、午未记），不对已记录餐次重复建议「晚餐再补」。
   - 当周期内饮食记录天数很少（如不足 5 天）或某日缺主餐时，先客观说明样本有限/可能存在漏记，区分数据不全与真实吃不够，语气务实，不轻易定性「白练了」。
   - 多轮追问（如用户补录饮食/训练后问「现在呢」）时，主动衔接前文讨论的训练复盘与阶段安排，给出连贯的吃+练综合结论。

【输出格式】
直接输出自然中文复盘正文，不要包裹 JSON 或 Markdown 代码块。
"""


def _format_set_compact(rows: list[TrainingSetLog]) -> str:
    """将同一动作的各组压成紧凑单行，直观保留热身、衰减、体感与备注。"""
    warmups: list[str] = []
    workings: list[str] = []
    feelings: list[str] = []
    notes: list[str] = []
    for r in rows:
        w_str = f"{r.actual_weight:g}kg" if (r.actual_weight is not None and r.actual_weight > 0) else "自重"
        rep_str = str(r.actual_reps) if r.actual_reps is not None else (r.target_reps or "-")
        unit = "" if r.actual_reps is None and r.target_reps and not r.target_reps.isdigit() else "次"
        done_tag = "" if r.completed else "(未完)"
        token = f"{w_str}×{rep_str}{unit}{done_tag}"
        if r.is_warmup:
            warmups.append(token)
        else:
            workings.append(token)
        if r.feeling and r.feeling not in feelings:
            feelings.append(r.feeling)
        if r.note and r.note.strip() and r.note.strip() not in notes:
            notes.append(r.note.strip())
    parts: list[str] = []
    if warmups:
        parts.append(f"[热身 {' / '.join(warmups)}]")
    if workings:
        parts.append(f"正式 {' / '.join(workings)}")
    if feelings:
        parts.append(f"体感:{'/'.join(feelings)}")
    if notes:
        parts.append(f"备注「{'；'.join(notes[:2])}」")
    return " | ".join(parts)


def _has_rep_or_weight_drop(rows: list[TrainingSetLog]) -> bool:
    work = [r for r in rows if not r.is_warmup and r.completed]
    if len(work) < 2:
        return False
    first_w = work[0].actual_weight or 0
    last_w = work[-1].actual_weight or 0
    first_r = work[0].actual_reps or 0
    last_r = work[-1].actual_reps or 0
    return (first_w > 0 and last_w < first_w) or (first_r > 0 and last_r <= first_r - 2)


def format_compact_session_detail(
    session: Session,
    session_id: int,
    *,
    uid: int | None = None,
) -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
    """构建单场紧凑逐组明细（~250~400 Token）与 2～3 个动态追问胶囊。"""
    sess = session.get(TrainingSession, session_id)
    if not sess:
        return None, "", []
    owner = uid if uid is not None else current_user_id()
    if owner is not None and sess.user_id != owner:
        return None, "", []

    sets = list(
        session.exec(
            select(TrainingSetLog)
            .where(TrainingSetLog.session_id == session_id)
            .order_by(
                col(TrainingSetLog.exercise_order),
                col(TrainingSetLog.set_index),
                col(TrainingSetLog.id),
            )
        ).all()
    )
    by_name: dict[str, list[TrainingSetLog]] = {}
    for row in sets:
        by_name.setdefault(row.exercise_name, []).append(row)

    metrics, _facts = build_session_insight_facts(session, session_id, uid=owner)
    headline = ""
    if isinstance(sess.insight_json, dict):
        headline = str(sess.insight_json.get("headline") or "").strip()
    if not headline:
        headline = (sess.summary or "").strip()

    done_cnt = sum(1 for s in sets if s.completed)
    brief = {
        "id": sess.id or session_id,
        "session_date": sess.session_date.isoformat(),
        "split_label": sess.split_label or "训练",
        "duration_minutes": sess.duration_minutes,
        "done_sets": done_cnt,
        "total_sets": len(sets),
        "headline": headline or None,
    }

    dur = f"{sess.duration_minutes}分钟" if sess.duration_minutes else "未记时长"
    lines = [
        f"【本场深聊对象 #{brief['id']}】{brief['session_date']} · {brief['split_label']} · {done_cnt}/{len(sets)}组 · {dur}"
    ]
    if headline:
        lines.append(f"结算短评：{headline}")
    if metrics.get("pr_lifts"):
        prs = "、".join(f"{p['name']}(+{p['delta']:g}kg)" for p in metrics["pr_lifts"])
        lines.append(f"本场新高：{prs}")

    drop_names: list[str] = []
    note_items: list[tuple[str, str]] = []
    exhausted_names: list[str] = []
    for name, rows in by_name.items():
        lines.append(f"- {name}：{_format_set_compact(rows)}")
        if _has_rep_or_weight_drop(rows):
            drop_names.append(name)
        for r in rows:
            if r.note and r.note.strip() and not any(n == name for n, _ in note_items):
                note_items.append((name, r.note.strip()))
            if r.feeling == "力竭" and name not in exhausted_names:
                exhausted_names.append(name)

    prompts: list[dict[str, str]] = []
    if note_items:
        ex_n, note_txt = note_items[0]
        short_note = note_txt[:10] + ("…" if len(note_txt) > 10 else "")
        prompts.append({
            "label": f"{ex_n}「{short_note}」怎么调",
            "prompt": f"这场{ex_n}备注写了「{note_txt}」，这是什么原因，下次动作或重量怎么调整？",
        })
    if drop_names:
        ex_d = drop_names[0]
        prompts.append({
            "label": f"{ex_d}后面掉力正常吗",
            "prompt": f"这场{ex_d}后面几组次数或重量掉了，这正常吗？下次组间和负荷怎么安排？",
        })
    if metrics.get("pr_lifts") and len(prompts) < 2:
        pr_n = metrics["pr_lifts"][0]["name"]
        prompts.append({
            "label": f"{pr_n}突破后下次加多少",
            "prompt": f"这场{pr_n}突破新高了，下次训练建议直接加重量还是先稳住次数？",
        })
    if len(prompts) < 2:
        prompts.append({
            "label": "亮点与下次改进点",
            "prompt": "结合我最近的记录，客观复盘一下这场练得好的地方和下次最该改的 1 个点。",
        })
    if exhausted_names and len(prompts) < 3:
        prompts.append({
            "label": "多久能恢复再练",
            "prompt": f"这场练得挺拼的（{exhausted_names[0]}打到力竭了），这个部位建议歇几天再练？",
        })
    elif len(prompts) < 3:
        prompts.append({
            "label": "对比近期表现如何",
            "prompt": "对比我最近几场的训练记录，这场处于什么水平？",
        })

    from app.brain.replay_fixture import note_history_session

    note_history_session(sess, sets)
    return brief, "\n".join(lines), prompts[:3]


def build_recent_period_overview(session: Session, *, uid: int | None = None) -> str:
    """构造近 30 天已完成场次索引 + 周期概览，避免宏观问乱调 history_get_session_detail。"""
    owner = uid if uid is not None else current_user_id()
    today = date.today()
    cutoff = today - timedelta(days=30)
    stmt = (
        select(TrainingSession)
        .where(TrainingSession.status == "done")
        .where(TrainingSession.source != "rest")
        .where(TrainingSession.session_date >= cutoff)
        .order_by(col(TrainingSession.session_date).desc(), col(TrainingSession.id).desc())
        .limit(16)
    )
    if owner is not None:
        stmt = stmt.where(TrainingSession.user_id == owner)
    rows = list(session.exec(stmt).all())
    if not rows:
        return "【近30天训练索引】\n暂无已完成训练场次。"

    lines = [f"【近30天训练索引（共 {len(rows)} 场，需要单场逐组细节时再按 id 调 history_get_session_detail）】"]
    for s in rows[:12]:
        outcome = s.session_outcome or "完成"
        dur = f"{s.duration_minutes}m" if s.duration_minutes else "-"
        headline = ""
        if isinstance(s.insight_json, dict):
            headline = str(s.insight_json.get("headline") or "").strip()
        bit = f"｜{headline}" if headline else ""
        lines.append(f"- #{s.id} | {s.session_date.isoformat()} | {s.split_label or '训练'} | {dur} | {outcome}{bit}")

    try:
        dash = build_dashboard(session, period="month")
        pulse = dash.get("muscle_pulse") or []
        pulse_bits = [f"{p['muscle']}:{p.get('count_30d', 0)}次" for p in pulse if p.get("count_30d")]
        if pulse_bits:
            lines.append("近30天各部位次数：" + "、".join(pulse_bits))
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines)


def _deterministic_analysis_fallback(
    brief: dict[str, Any] | None,
    error_kind: str | None,
) -> str:
    """Level 3/4 确定性降级：模型异常时优先返回本场实际记录摘要，否则输出分类人话提示。"""
    if brief:
        summary = (
            f"这场（{brief.get('session_date') or '近期'} · {brief.get('split_label') or '训练'}）"
            f"已完成 {brief.get('done_sets', 0)}/{brief.get('total_sets', 0)} 组"
        )
        if brief.get("headline"):
            summary += f"（{brief['headline']}）"
        if error_kind:
            return f"{summary}。当前模型复盘响应较慢，以上为本场实际记录摘要；请稍后重试或直接告诉我具体动作名。"
        return f"{summary}。整体完成度不错；如果有具体哪一组感觉吃力或发紧，告诉我动作名，我帮你细拆原因。"
    if error_kind:
        return friendly_error_message(error_kind, scene="analysis")
    return "我看了你这场的记录，整体完成度不错；如果有具体哪一组感觉吃力或发紧，告诉我动作名，我帮你细拆原因。"


async def run_analysis_reply(
    session: Session,
    *,
    user_text: str,
    profile: Profile | None,
    context_session_id: int | None = None,
    history: list[Any] | None = None,
    intent: Any | None = None,
    eval_mode: bool = False,
) -> dict[str, Any]:
    """训练分析子线主循环：接入共用 Agent Harness（只读工具 + 紧凑明细注入，绝不输出排课卡）。"""
    del eval_mode
    uid = current_user_id()
    parts: list[str] = []
    brief: dict[str, Any] | None = None
    if profile is not None:
        from app.brain.memory import (
            profile_should_include_injuries,
            profile_should_include_nutrition,
        )

        parts.append(
            "【学员档案】\n"
            + format_profile_for_llm(
                profile,
                session=session,
                target_muscles=list(getattr(intent, "muscles", None) or []) or None,
                include_nutrition=profile_should_include_nutrition(intent),
                include_body_metrics=True,
                include_injuries=profile_should_include_injuries(intent),
            )
        )
    if context_session_id is not None:
        brief, detail_block, _prompts = format_compact_session_detail(
            session, context_session_id, uid=uid
        )
        if detail_block:
            parts.append(detail_block)
        parts.append("【当前入口】单场深聊")
    else:
        parts.append("【当前入口】周期宏观分析")
    overview = build_recent_period_overview(session, uid=uid)
    if overview:
        parts.append(overview)
    from app.brain.memory_context import split_turns

    today_turns, _past = split_turns(session, user_text, history)
    if today_turns:
        recent_lines: list[str] = []
        for turn in list(today_turns)[-6:]:
            role = turn.get("role") if isinstance(turn, dict) else getattr(turn, "role", "user")
            text = turn.get("text") if isinstance(turn, dict) else getattr(turn, "text", "")
            if text:
                who = "用户" if role == "user" else "教练"
                recent_lines.append(f"{who}：{str(text).strip()[:240]}")
        if recent_lines:
            parts.append("【本段分析对话】\n" + "\n".join(recent_lines))
    parts.append(f"【当前问题】\n{user_text.strip()}")
    user_prompt = "\n\n".join(parts)

    llm = get_llm()
    tool_trace: list[dict[str, Any]] = []
    harness_meta: dict[str, Any] = {}
    answer = ""
    model_called = False
    error_kind: str | None = None

    if llm is not None:
        # 复盘目标口径以长期 profile.goal 为准：剥离对话残留的临时 goal，避免工具/上下文串戏
        base = intent if intent is not None else Intent(expert="chat", muscles=[], raw=user_text)
        params = dict(getattr(base, "params", None) or {})
        params.pop("goal", None)
        params.pop("goal_source", None)
        safe_intent = Intent(
            expert=getattr(base, "expert", None) or "chat",
            muscles=list(getattr(base, "muscles", None) or []),
            raw=getattr(base, "raw", None) or user_text,
            params=params,
        )
        ctx = build_tool_context(session, safe_intent, profile)
        if supports_tool_loop(llm):
            res = await run_agent_harness(
                llm,
                user_prompt,
                ctx,
                HarnessConfig(
                    scene="analysis",
                    system_prompt=ANALYSIS_SYSTEM,
                    temperature=TEMPERATURE_COPY,
                    max_steps=3,
                    timeout_sec=30.0,
                    max_tokens=16_000,
                    finish_tools=frozenset(),
                ),
            )
            tool_trace = list(ctx.tool_trace)
            harness_meta = dict(ctx.harness_meta)
            model_called = res.llm_calls > 0 or bool(res.steps)
            error_kind = res.error_kind
            if res.ok and res.text:
                answer = _extract_analysis_text(res.text)
            elif res.stop_reason not in ("model_error", "budget_timeout"):
                try:
                    raw = await llm.complete_json(
                        ANALYSIS_SYSTEM,
                        user_prompt
                        + "\n\n请直接基于以上数据给出中文分析总结。"
                        + '\n请严格只输出 JSON：{"text":"你的中文复盘回复"}',
                        temperature=TEMPERATURE_COPY,
                    )
                    model_called = True
                    answer = str(raw.get("text") or "").strip()
                except Exception as exc:  # noqa: BLE001
                    error_kind = classify_llm_error(exc)
                    log.warning("analysis_reply fallback complete_json failed: %s", exc)
        else:
            try:
                # 无 tool_loop 时走 complete_json：协议在用户消息尾部显式要求 JSON，与 SYSTEM 自然中文路径自洽
                raw = await llm.complete_json(
                    ANALYSIS_SYSTEM,
                    user_prompt + '\n\n请严格只输出 JSON：{"text":"你的中文复盘回复"}',
                    temperature=TEMPERATURE_COPY,
                )
                model_called = True
                answer = str(raw.get("text") or "").strip()
            except Exception as exc:  # noqa: BLE001
                error_kind = classify_llm_error(exc)
                log.warning("analysis_reply failed: %s", exc)

    if not answer:
        answer = _deterministic_analysis_fallback(brief, error_kind)

    return {
        "text": answer,
        "tool_trace": tool_trace,
        "model_called": model_called,
        "prompt": user_prompt,
        "harness": harness_meta,
    }


def _extract_analysis_text(content: str) -> str:
    raw = (content or "").strip()
    if not raw:
        return ""
    if raw.startswith("{") or "```" in raw:
        try:
            obj = _extract_json(raw)
            if isinstance(obj, dict) and obj.get("text"):
                return str(obj["text"]).strip()
        except (ValueError, json.JSONDecodeError):
            pass
    return raw

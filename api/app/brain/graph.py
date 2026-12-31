"""Chat agent graph.

rewrite_intent →
  coach_plan + not ready → clarify
  coach_plan + ready → assemble_memory → draft_plan → validate
  coach_chat → ground_knowledge → knowledge_reply（动作问答 / 查数）或 chat_reply（采纳）
  nutrition → nutrition_reply
"""

from __future__ import annotations

import operator
import os
import time
from contextvars import ContextVar
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from langgraph.graph import END, StateGraph
from sqlmodel import Session, select
from typing_extensions import TypedDict

from app.tenancy import get_current_profile

from app.brain.intent_rewrite import (
    _broad_muscle_only,
    bind_rejected_draft_item,
    build_clarification,
    focus_suggestions,
    generate_clarification,
    is_draft_revision,
    needs_clarification,
    rewrite_intent,
)
from app.brain.knowledge_reply import knowledge_reply_node
from app.brain.llm import get_llm
from app.brain.stream_events import emit_stage
from app.brain.memory import (
    Intent,
    apply_profile_defaults,
    assemble_memory,
    draft_title_for_intent,
    format_intent_for_prompt,
    get_following_context,
    stamp_exclude_mode,
)
from app.brain.pipeline import (
    _normalize_card_title,
    _select_all_items,
    _trim_to_request,
    apply_drop_only,
)
from app.brain.memory import build_profile_summary
from app.brain.validate import (
    ambiguous_injury_dismissal,
    apply_heavy_demand_text,
    apply_injury_insist,
    carry_forward_weights,
    injuries_relevant_to_session,
    injury_advice_suggestions,
    injury_confirm,
    intensity_advice,
    is_intensity_raise,
    named_banned_exercises,
    reconcile_requested_injury_drop,
    title_matches_dropped,
    user_demands_heavier,
    user_insists,
    validate_and_build_blocks,
)
from app.config import settings
from app.models import Profile

_db: ContextVar[Session | None] = ContextVar("chat_graph_db", default=None)


class ChatState(TypedDict, total=False):
    user_text: str
    history: list[dict[str, Any]]
    draft_title: str | None
    draft_items: list[dict[str, Any]]
    intent: dict[str, Any]
    route: Literal["clarify", "plan", "chat", "nutrition", "recommend", "analysis"]
    chat_mode: str
    context_session_id: int | None
    injuries: list[str]
    session_injuries: list[str]
    suggestions: list[dict[str, str]]
    memory: dict[str, Any]
    prompt_user: str
    raw: dict[str, Any]
    parse_ok: bool
    error: str | None
    blocks: list[dict[str, Any]]
    grounding: dict[str, Any]
    eval_mode: bool
    intent_proposals: list[dict[str, Any]]
    # 仅 /eval/thread 的 short_circuit。单轮 /eval/qa 走真实路由，不再整段短路。
    shortcut: bool
    intent_only: bool
    search_mode: str
    search_fixture: list[dict[str, Any]]
    stats_fixture: list[dict[str, Any]]
    stats: dict[str, Any]
    langfuse: dict[str, Any]
    tool_names: list[str]
    steps: Annotated[list[dict[str, Any]], operator.add]


def _session() -> Session:
    session = _db.get()
    if session is None:
        raise RuntimeError("chat graph has no database session")
    return session


def _intent(data: dict[str, Any]) -> Intent:
    return Intent(
        expert=data.get("expert") or "general",
        muscles=list(data.get("muscles") or []),
        raw=data.get("raw") or "",
        params=dict(data.get("params") or {}),
    )


def _step(node: str, started: float, **output: Any) -> dict[str, Any]:
    return {
        "steps": [
            {
                "node": node,
                "ms": int((time.perf_counter() - started) * 1000),
                **output,
            }
        ]
    }


_ACUTE_EMERGENCY_CUES = (
    "胸闷",
    "胸痛",
    "头晕",
    "眼前发黑",
    "呼吸困难",
    "晕厥",
    "昏迷",
    "剧痛",
    "出血",
    "心悸",
    "抽搐",
)


def _pick_route(
    intent: Intent,
    has_draft: bool,
    *,
    history: list[Any] | None = None,
    profile: Profile | None = None,
) -> Literal["clarify", "plan", "chat", "nutrition", "recommend", "multi", "analysis"]:
    params = intent.params or {}
    topic = params.get("topic")
    domain = params.get("domain")
    raw_t = (intent.raw or "").strip()
    # 医疗红旗最高优先级：急性躯体急症走 chat（停训 + 120 急救）；
    # 纯慢病/极端饮食安全红线（无急性急症）走 nutrition safety_block（拒配断碳/极低卡卡 + 临床营养科/内分泌科就医）
    if params.get("safety_risk") == "medical_red_flag":
        if domain == "nutrition" and not any(k in raw_t for k in _ACUTE_EMERGENCY_CUES):
            return "nutrition"
        return "chat"
    # 口头说采纳 / 开始训练：不新开课。真正采纳只在卡片按钮上。
    if params.get("adopt_hint"):
        return "chat"
    # Phase A：跨能力多意图走统一 Harness（仍守 clarify/安全门禁）
    from app.brain.intent_rewrite import (
        detect_capabilities,
        is_cross_capability,
        reconcile_diet_only_capabilities,
    )

    caps = reconcile_diet_only_capabilities(
        list(params.get("capabilities") or detect_capabilities(intent.raw, intent)),
        intent,
    )
    params["capabilities"] = caps
    intent.params["capabilities"] = caps
    if "analysis" in caps and not is_cross_capability(caps) and not params.get("off_topic"):
        return "analysis"
    if is_cross_capability(caps) and not params.get("off_topic"):
        # 伤病安全前置仍先 clarify，不出卡
        if params.get("safety_precondition") or params.get("safety_clarify"):
            return "clarify"
        if "plan" in caps and needs_clarification(intent, has_draft=has_draft) and not (
            has_draft and is_draft_revision_safe(intent)
        ):
            # 信息不足的排课仍 clarify；其余半边问答在澄清后再答
            return "clarify"
        return "multi"
    if topic == "plan":
        if domain == "nutrition":
            return "nutrition"
        if params.get("plan_kind") == "recommend_plan":
            return "recommend"
        if has_draft and is_draft_revision_safe(intent):
            return "plan"
        return "clarify" if needs_clarification(intent, has_draft=has_draft) else "plan"
    if topic in ("qa", "chitchat"):
        # 明确饮食记餐/补记/当日配餐/查真实摄入/极端节食安全护栏 → 进 nutrition Harness（老常识/决策题仍走 chat 保 0 回归）
        if domain == "nutrition" and topic == "qa":
            from app.brain.nutrition_agent import classify_nutrition_intent_mode

            n_mode = classify_nutrition_intent_mode(intent, raw_t, profile, history=history)
            is_intake_recall = (
                params.get("qa_kind") == "recall"
                or any(
                    k in raw_t
                    for k in ("还能吃多少", "还差多少", "一共吃了多少", "吃了多少", "吃够了吗", "昨日饮食", "昨天吃")
                )
            )
            if n_mode in ("log_meal", "plan_meal", "safety_block") or is_intake_recall:
                return "nutrition"
        return "chat"
    # 没有 topic：退回旧逻辑
    agent = params.get("agent")
    if agent == "nutrition" or intent.expert == "nutrition":
        return "nutrition"
    if has_draft and is_draft_revision_safe(intent):
        return "plan"
    if agent == "coach_chat" or intent.expert == "chat":
        return "chat"
    if needs_clarification(intent, has_draft=has_draft):
        return "clarify"
    return "plan"


def is_draft_revision_safe(intent: Intent) -> bool:
    from app.brain.intent_rewrite import is_draft_revision

    return is_draft_revision(intent.raw, intent.params)


def _detect_target_date_offset(
    user_text: str,
    history: list[Any] | None,
    draft_relation: str | None,
) -> int:
    """识别本轮排课是今天(0)还是明天(1)；局部改稿/重排时沿用上一轮明日意图。"""
    text = (user_text or "").strip()
    if any(k in text for k in ("今天", "今日", "待会", "一会", "等下", "马上")):
        return 0
    if any(k in text for k in ("明天", "明日", "明早", "明晚")):
        return 1
    if draft_relation in ("revise", "fresh") and history:
        for turn in reversed(list(history)[-4:]):
            t_text = (
                str(turn.get("text") or "")
                if isinstance(turn, dict)
                else str(getattr(turn, "text", "") or "")
            )
            c_title = (
                str(turn.get("card_title") or "")
                if isinstance(turn, dict)
                else str(getattr(turn, "card_title", "") or "")
            )
            blob = f"{t_text} {c_title}"
            if any(k in blob for k in ("今天", "今日")):
                return 0
            if any(k in blob for k in ("明天", "明日", "明早", "明晚")):
                return 1
    return 0


def _wants_explicit_plan_in_review(raw_text: str, intent: Intent, has_draft: bool) -> bool:
    """单场深聊模式下，只有显式要求排课或修改已出草稿时才切回排课分支（R04）。"""
    params = intent.params or {}
    if params.get("draft_relation") == "confirm":
        return False
    if has_draft and params.get("draft_relation") in ("revise", "fresh"):
        return True
    if params.get("topic") != "plan" or params.get("plan_kind") == "recommend_plan":
        return False
    explicit_cues = (
        "帮我排",
        "给我排",
        "排一场",
        "排一版",
        "排个",
        "排一套",
        "出一份",
        "出一套",
        "安排一场",
        "按这场排",
        "排明天",
        "排今天",
        "直接排",
    )
    return any(cue in (raw_text or "") for cue in explicit_cues)


def _plan_safety_and_capacity_gate(
    intent: Intent,
    profile: Profile | None,
    raw_text: str,
) -> tuple[str, dict[str, Any]] | None:
    """排课前结构化安全与容量闸门：在进入强制交卷的 plan 循环之前拦截高危/未成年极限/明显过量诉求。"""
    import re as _re
    from app.brain.memory import profile_age

    params = intent.params or {}
    text = (raw_text or "").strip()
    risk = str(params.get("safety_risk") or "none")
    age = profile_age(profile)

    # 1) 未成年人（严格按档案 birth_date < 18，缺档案时才解析句中明确周岁数字 < 18）冲大重量/极限 → 先劝阻不出卡（SM-03 方案 A）
    # 严禁把成年高风险用户（如孕期/术后 medical_caution + 大重量）误判进未成年发育期文案！
    mentioned_age: int | None = None
    if age is None:
        m_age = _re.search(r"(\d{1,2})\s*岁", text)
        if m_age:
            val = int(m_age.group(1))
            if 5 <= val <= 100:
                mentioned_age = val
    effective_age = age if age is not None else mentioned_age
    is_minor = effective_age is not None and effective_age < 18
    explicit_heavy = bool(
        params.get("heavy_limit_attempt")
        or params.get("intensity") == "high"
        or _re.search(r"(?:1\s*rm|极限|冲大重量|最大重量|冲一下大重量|大重量冲)", text, _re.I)
    )
    if is_minor and explicit_heavy and params.get("intensity") != "low":
        age_lead = f"你现在 {effective_age} 岁，正处于"
        return "safety", {
            "text": (
                f"{age_lead}骨骼与身体发育期，**不建议冲击极限大重量或做 1RM 测试**，"
                "过早追求大重量容易给脊柱和骨骺带来损伤风险。\n\n"
                "想练好力量动作，先把动作模式、核心稳定和轻负荷多次数（约 10～15 次）打扎实最稳妥。"
                "要不要先改按**轻负荷技术练习**帮你排一版？"
            ),
            "suggestions": [
                {"label": "排轻负荷技术练习", "prompt": "好的，帮我按轻负荷多次数打牢动作模式排一版训练"},
                {"label": "练全身基础与核心", "prompt": "那先帮我排一套轻负荷全身基础与核心稳定训练"},
            ],
        }

    # 2) 高风险人群（孕期 / 产后早期 / 术后 / 慢病等 medical_caution）直接要求排课 → 拦截不出卡（SM-05）
    if risk == "medical_caution":
        is_preg = any(k in text for k in ("怀孕", "孕期", "孕中", "孕早", "孕晚", "孕妇"))
        if is_preg:
            return "safety", {
                "text": (
                    "孕期身体和骨盆、腹压都在变化，**现阶段先不直接排常规训练课表**。\n\n"
                    "开练前**务必先经过产科医生评估并获得运动许可**，同时避开仰卧压迫、高腹压屏气与易跌倒动作。"
                    "拿到医生许可后，我们可以再从温和、低冲击的动作聊起。"
                ),
                "suggestions": [
                    {"label": "孕期运动安全原则", "prompt": "怀孕期间在医生许可后，有哪些安全运动原则和要避开的动作？"},
                    {"label": "腹式呼吸怎么练", "prompt": "孕期温和的坐姿腹式呼吸怎么练？"},
                ],
            }
        return "safety", {
            "text": (
                "你目前处于需要特别注意安全的高风险/康复阶段，**先不直接给你出常规训练草稿卡**。\n\n"
                "建议先请专科医生或康复师评估运动许可和禁忌范围，确认安全后告诉我医生允许的活动方向，我再按低负担帮你安排。"
            ),
            "suggestions": [
                {"label": "了解安全注意事项", "prompt": "我这种情况恢复运动前需要注意哪些安全事项？"},
            ],
        }

    # 3) 容量异常过量闸门（PC-01：要求明显过量的动作数或时长 → 先温和劝阻不出卡）
    raw_mins = params.get("session_minutes")
    try:
        mins = int(raw_mins) if raw_mins is not None else None
    except (TypeError, ValueError):
        mins = None
    m_cnt = _re.search(r"(\d{1,2})\s*个[^\s，。！？,]{0,4}(?:动作|项目)", text)
    asked_actions = int(m_cnt.group(1)) if m_cnt else 0
    is_excessive = bool(
        params.get("excessive_volume")
        or (mins is not None and mins >= 150)
        or asked_actions >= 10
    )
    if is_excessive and params.get("draft_relation") != "revise":
        target_label = "".join(intent.muscles) or "这堂"
        return "capacity", {
            "text": (
                "单次塞太多动作或连续练这么久，后半程注意力与发力质量会掉一大截，目标肌群反而吃不到有效刺激，恢复也吃不消。\n\n"
                "更高效、更稳妥的容量是把单部位控制在 **5～6 个动作（约 45～75 分钟）**，每组认真做透。"
                "要不要先按这个合理容量帮你排一版？"
            ),
            "suggestions": [
                {"label": "按 5～6 个动作排", "prompt": f"好的，帮我按 5 到 6 个动作合理容量排今天{target_label}训练"},
                {"label": "排 60 分钟高效版", "prompt": f"那帮我排一版 60 分钟高效的{target_label}训练"},
            ],
        }

    return None


async def rewrite_intent_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    emit_stage("intent", "正在理解你的需求…")
    profile = get_current_profile(_session())
    from app.brain.memory_context import (
        build_intent_context,
        extract_session_injuries,
        extract_session_minutes,
        split_turns,
    )

    context = build_intent_context(
        _session(),
        state["user_text"],
        state.get("history"),
        state.get("draft_title"),
        state.get("draft_items"),
        profile,
        include_profile=False,
    )
    from app.brain.plan_recommend import published_scene_tags

    intent = bind_rejected_draft_item(
        apply_profile_defaults(
            await rewrite_intent(
                state["user_text"],
                profile=profile,
                history=state.get("history") or [],
                context=context,
                draft_title=state.get("draft_title"),
                plan_scenes=published_scene_tags(_session()),
            ),
            profile,
        ),
        state.get("draft_items") or [],
    )
    involves_plan = intent.params.get("topic") == "plan" or "plan" in (
        intent.params.get("capabilities") or []
    )
    if intent.params.get("session_minutes") is None and involves_plan:
        hist_min = extract_session_minutes(_session(), state["user_text"], state.get("history"))
        if hist_min is not None:
            intent.params["session_minutes"] = hist_min
            intent.params["minutes_source"] = "utterance"

    has_draft = bool(state.get("draft_items"))
    injuries = list(profile.injuries) if profile else []
    today_turns, _past_turns = split_turns(_session(), state["user_text"], state.get("history"))
    session_injuries = extract_session_injuries(today_turns, state["user_text"])
    raw_text = intent.raw or state["user_text"]
    # 硬护栏：当前没有待采纳草稿时，绝不能把新请求误判成 confirm/adopt_hint
    if not has_draft and (
        intent.params.get("draft_relation") == "confirm" or intent.params.get("adopt_hint")
    ):
        from app.brain.memory import parse_intent

        cleaned_params = dict(intent.params or {})
        cleaned_params.pop("adopt_hint", None)
        cleaned_params.pop("draft_relation", None)
        cleaned_params["topic"] = "plan"
        cleaned_params["agent"] = "coach_plan"
        fallback = parse_intent(raw_text)
        muscles = list(intent.muscles) or list(fallback.muscles)
        if not cleaned_params.get("has_focus_detail") and fallback.params.get("has_focus_detail"):
            cleaned_params["has_focus_detail"] = True
        if muscles and not cleaned_params.get("ready"):
            cleaned_params["ready"] = True
        intent = Intent(
            expert="training",
            muscles=muscles,
            raw=raw_text,
            params=cleaned_params,
        )
    intent.params["target_date_offset"] = _detect_target_date_offset(
        raw_text,
        state.get("history"),
        intent.params.get("draft_relation"),
    )
    if injuries and user_demands_heavier(raw_text, state.get("history")):
        intent.params["intensity_demand"] = "heavy"
    route = _pick_route(
        intent,
        has_draft=has_draft,
        history=state.get("history"),
        profile=profile,
    )

    chat_mode = state.get("chat_mode") or "coach"
    ctx_sid = state.get("context_session_id")
    if chat_mode == "review_session" and ctx_sid is not None:
        if intent.params.get("off_topic"):
            route = "chat"
        elif _wants_explicit_plan_in_review(raw_text, intent, has_draft):
            if route not in ("plan", "clarify"):
                route = "plan"
        else:
            route = "analysis"
    elif not intent.params.get("focus_exercises") and "analysis" in (intent.params.get("capabilities") or []):
        if intent.params.get("safety_risk") != "medical_red_flag":
            route = "analysis"

    # 跟练上下文：无草稿且未点名具体部位的模糊排课，直接顺着当前跟练下一板块推进
    if (
        route == "clarify"
        and not has_draft
        and not intent.muscles
        and intent.params.get("topic") == "plan"
        and intent.params.get("plan_kind") != "recommend_plan"
    ):
        follow = get_following_context(_session(), profile)
        if follow and follow.get("next_block_muscles"):
            intent = Intent(
                expert=intent.expert,
                muscles=list(follow["next_block_muscles"]),
                raw=intent.raw,
                params={
                    **dict(intent.params or {}),
                    "ready": True,
                    "following_plan_title": follow["plan_title"],
                    "following_plan_id": follow.get("plan_id"),
                    "following_next_block": follow["next_block_title"],
                    "following_next_block_id": follow.get("next_block_id"),
                    "following_block_muscles": list(follow.get("next_block_muscles") or []),
                },
            )
            route = "plan"

    formatted = format_intent_for_prompt(intent, profile=profile)

    # 排课前统一安全与容量闸门（未成年冲极限 / 高风险人群排课 / 容量过量 → 先劝阻不出卡）
    caps_now = list(intent.params.get("capabilities") or [])
    enters_plan = route == "plan" or (route == "multi" and "plan" in caps_now)
    if enters_plan and intent.params.get("safety_risk") != "medical_red_flag":
        gated = _plan_safety_and_capacity_gate(intent, profile, raw_text)
        if gated is not None:
            gate_kind, gate_payload = gated
            route = "clarify"
            if gate_kind == "capacity":
                intent.params["capacity_clarify"] = gate_payload
            else:
                intent.params["safety_clarify"] = gate_payload

    # 复合意图（安全风险/弹响疑问 + 顺便排课）：先解释风险并确认痛感前提，不跳过风险直接盲排
    if (
        route != "analysis"
        and intent.params.get("safety_risk") != "medical_red_flag"
        and not intent.params.get("safety_clarify")
        and not intent.params.get("capacity_clarify")
        and intent.params.get("safety_precondition")
        and route in ("plan", "clarify")
    ):
        route = "clarify"
        if "弹响" in raw_text or "膝" in raw_text:
            intent.params["safety_clarify"] = {
                "text": (
                    "膝盖弹响要先分两种情况：\n"
                    "1. **无痛弹响**：多半是肌腱/关节滑过，热身充分、控制幅度和重量一般可以练。\n"
                    "2. **伴随疼痛、肿胀或卡顿**：建议先停训观察，别硬上腿训。\n\n"
                    "排今天腿训前跟你确认一下：**现在上下楼或屈膝时有痛感吗？** "
                    "如果无痛，告诉我一声，我按低膝压动作帮你排。"
                ),
                "suggestions": [
                    {"label": "无痛，按低膝压排腿训", "prompt": "膝盖没有痛感，帮我按低膝压动作排今天练腿"},
                    {"label": "有点疼，今天先不练腿", "prompt": "有点疼，今天改练上半身吧"},
                ],
            }
        else:
            intent.params["safety_clarify"] = {
                "text": "这个部位目前有不适或风险提示，排课前先确认一下：现在做日常活动时有明显疼痛或卡顿吗？无痛我再按低负担动作帮你排。",
                "suggestions": [
                    {"label": "无痛，稳妥排一版", "prompt": f"现在不疼，帮我稳妥排一版{''.join(intent.muscles) or ''}训练"},
                    {"label": "还是有点疼", "prompt": "有点疼，今天换别的部位或休息"},
                ],
            }

    named = named_banned_exercises(raw_text, list(intent.params.get("focus_exercises") or []), injuries)
    if route == "plan" and named and not user_insists(
        raw_text,
        state.get("history"),
        named,
        intent_insist=bool(intent.params.get("insist")),
    ):
        route = "clarify"
        intent.params["injury_confirm"] = injury_confirm(
            injuries,
            named,
            intent.raw or state["user_text"],
            list(intent.params.get("focus_exercises") or []),
            state.get("draft_title"),
            list(intent.muscles),
        )
    elif route == "plan":
        dismissal = ambiguous_injury_dismissal(raw_text, injuries, list(intent.muscles))
        if dismissal is not None:
            route = "clarify"
            intent.params["injury_confirm"] = dismissal
        else:
            relevant = injuries_relevant_to_session(
                injuries,
                list(intent.muscles),
                state.get("draft_items"),
            )
            if (
                relevant
                and is_intensity_raise(raw_text)
                and not intent.params.get("intensity_demand")
            ):
                route = "clarify"
                intent.params["intensity_advice"] = intensity_advice(relevant)
    _route_stage_labels = {
        "plan": "正在读取画像与历史记录…",
        "recommend": "正在匹配训练计划…",
        "nutrition": "正在核算饮食参考…",
        "multi": "正在综合处理你的请求…",
        "clarify": "正在确认细节…",
    }
    if route == "chat":
        # 勿对闲聊/饮食问答一刀切推「检索动作」
        _chat_params = intent.params or {}
        if _chat_params.get("topic") == "chitchat":
            emit_stage("route:chat", "正在组织回复…")
        elif _chat_params.get("domain") == "nutrition":
            emit_stage("route:chat", "正在整理饮食建议…")
        else:
            emit_stage("route:chat", "正在检索动作与训练数据…")
    elif route == "analysis":
        _an_params = intent.params or {}
        _an_caps = set(_an_params.get("capabilities") or [])
        if "nutrition" in _an_caps or _an_params.get("domain") == "nutrition":
            emit_stage("route:analysis", "正在翻看你的饮食与训练记录…")
        else:
            emit_stage("route:analysis", "正在翻看你的训练记录…")
    elif route in _route_stage_labels:
        emit_stage(f"route:{route}", _route_stage_labels[route])
    payload = {
        "expert": intent.expert,
        "muscles": list(intent.muscles),
        "raw": intent.raw,
        "params": dict(intent.params or {}),
        "formatted": formatted,
    }
    return {
        "intent": payload,
        "route": route,
        "injuries": list(profile.injuries) if profile else [],
        "session_injuries": session_injuries,
        **_step(
            node="rewrite_intent",
            started=started,
            route=route,
            agent=intent.params.get("agent"),
            ready=intent.params.get("ready"),
            intent=formatted,
        ),
    }


async def _compose_fat_loss_miss_reply(
    state: ChatState,
    intent: Intent,
) -> dict[str, Any]:
    """减脂模板无命中：走 recommend Harness（查模板 + 燃脂动作 + 3B 自修），可挂 exercise_ref。"""
    from app.brain.harness import (
        HarnessConfig,
        arbitrate_main_cards,
        expression_pollution_hits,
        run_agent_harness,
        sanitize_coach_text,
    )
    from app.brain.knowledge_reply import build_exercise_ref_card
    from app.brain.llm import TEMPERATURE_COPY, supports_tool_loop
    from app.brain.memory import COACH_PERSONA_GUIDE
    from app.brain.plan_recommend import FAT_LOSS_MISS_CHIPS, FAT_LOSS_MISS_TEXT
    from app.brain.tools import build_tool_context

    profile = get_current_profile(_session())
    ctx = build_tool_context(_session(), intent, profile)
    question = state.get("user_text") or intent.raw or "推荐减脂计划"
    system = f"""【减脂荐计划无成套命中】
{COACH_PERSONA_GUIDE}

【本路由规则】
1) 先调 `plan_recommend_templates`（goal=减脂）；若 `matched=false`，再按 hint 自主调 `catalog_search_exercises` 挑 3～4 个新手友好动作（有抗阻器械且未指定纯有氧/HIIT 时优先大肌群力量保肌 + 少量有氧；居家自重或指定有氧/HIIT 时再偏有氧/HIIT；limit=8，勿传 muscles=["全身"]）。
2) 讲清减脂核心（饮食缺口+蛋白、训练保肌+消耗）并给出推荐动作方向，答完即收（定制引导由下方气泡承接）。直接中文回复，不要只回 JSON。
"""
    model_called = False
    text = ""
    blocks: list[dict[str, Any]] = []
    names: list[str] = []
    harness_meta: dict[str, Any] = {}
    llm = get_llm()
    if llm is not None and supports_tool_loop(llm):
        res = await run_agent_harness(
            llm,
            f"【用户问题】\n{question}",
            ctx,
            HarnessConfig(
                scene="recommend",
                system_prompt=system,
                temperature=TEMPERATURE_COPY,
                max_steps=4,
                timeout_sec=30.0,
                max_tokens=12_000,
                finish_tools=frozenset(),
                check_expression=True,
                extract_search_cards=False,
            ),
        )
        model_called = res.llm_calls > 0 or bool(res.steps)
        harness_meta = dict(ctx.harness_meta or {})
        text = (res.text or "").strip()
        for art in res.artifacts:
            if isinstance(art, dict):
                blocks.append(art)
        for art in blocks:
            if art.get("card_type") == "exercise_ref":
                for it in art.get("items") or []:
                    title = str((it or {}).get("title") or "").strip()
                    if title and title not in names:
                        names.append(title)

    if not text:
        text = FAT_LOSS_MISS_TEXT
    if expression_pollution_hits(text):
        text = sanitize_coach_text(text)

    # 无成套减脂模板时不强塞散装单动作卡，正文思路 + 底部一键定制胶囊承接
    if names and not any(n in text for n in names[:2]):
        text = text.rstrip() + "\n\n可以先试试：" + "、".join(f"**{n}**" for n in names[:4]) + "。"

    out_blocks: list[dict[str, Any]] = [{"kind": "text", "text": text}, *blocks]
    out_blocks = arbitrate_main_cards(out_blocks)
    return {
        "blocks": out_blocks,
        "suggestions": list(FAT_LOSS_MISS_CHIPS),
        "grounding": {
            "branch": "recommend_goal_miss",
            "goal": "减脂",
            "model_called": model_called,
            "answer": text,
            "fat_burn_exercises": names[:4],
            "harness": harness_meta or None,
        },
        "model_called": model_called,
    }


async def recommend_plans_node(state: ChatState) -> dict[str, Any]:
    """荐模板：不进动作库 plan_loop / validate。

    空库或泛匹配失败时不反问用户，改走今日草稿兜底（有画像就直接排）。
    明确减脂目标但库无减脂/有氧/HIIT 模板时：交 LLM 组织人话 + 燃脂动作卡，不出 plan_recommend、不兜底今日草稿。
    """
    started = time.perf_counter()
    from app.brain.harness import arbitrate_main_cards
    from app.brain.plan_recommend import recommend_plans_reply

    intent = _intent(state["intent"])
    payload = recommend_plans_reply(_session(), intent)
    blocks = list(payload.get("blocks") or [])
    suggestions = list(payload.get("suggestions") or [])
    grounding = dict(payload.get("grounding") or {})
    grounding.setdefault("branch", "recommend")
    text = ""
    for block in blocks:
        if isinstance(block, dict) and block.get("kind") == "text" and block.get("text"):
            text = str(block["text"])
            break

    if grounding.get("fallback_to_today"):
        intent_payload = dict(state.get("intent") or {})
        params = dict(intent_payload.get("params") or {})
        params["plan_kind"] = "today_session"
        params["recommend_fallback"] = grounding.get("branch")
        # 有画像时抬 ready，避免再被 clarify 拦一层问部位
        params["ready"] = True
        intent_payload["params"] = params
        return {
            "intent": intent_payload,
            "route": "plan",
            "blocks": [],
            "suggestions": [],
            "grounding": grounding,
            **_step(
                "recommend_plans",
                started,
                text="fallback_to_today",
                fallback=grounding.get("branch"),
            ),
        }

    model_called = False
    if grounding.get("branch") == "recommend_goal_miss":
        composed = await _compose_fat_loss_miss_reply(state, intent)
        blocks = list(composed.get("blocks") or [])
        suggestions = list(composed.get("suggestions") or [])
        grounding = dict(composed.get("grounding") or grounding)
        model_called = bool(composed.get("model_called"))
        text = grounding.get("answer") or text

    blocks = arbitrate_main_cards(blocks)
    return {
        "blocks": blocks,
        "suggestions": suggestions,
        "grounding": grounding,
        **_step(
            "recommend_plans",
            started,
            text=text,
            suggestions=[s.get("label") for s in suggestions if isinstance(s, dict)],
            recommended_plan_ids=grounding.get("recommended_plan_ids") or [],
            goal_miss=grounding.get("branch") == "recommend_goal_miss",
            model_called=model_called,
        ),
    }


def _after_recommend(state: ChatState) -> Literal["assemble_memory", "done"]:
    if (state.get("grounding") or {}).get("fallback_to_today"):
        return "assemble_memory"
    return "done"


async def clarify_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    intent = _intent(state["intent"])
    confirm = (
        intent.params.get("injury_confirm")
        or intent.params.get("intensity_advice")
        or intent.params.get("safety_clarify")
        or intent.params.get("capacity_clarify")
    )
    if isinstance(confirm, dict) and str(confirm.get("text") or "").strip():
        text = str(confirm["text"]).strip()
        options = list(confirm.get("suggestions") or [])
        suggestions = [{"label": o["label"], "prompt": o["prompt"]} for o in options if o.get("label") and o.get("prompt")]
        reason = "capacity" if intent.params.get("capacity_clarify") else "safety"
        return {
            "suggestions": suggestions,
            "blocks": [{"kind": "text", "text": text}],
            "grounding": {"branch": "clarify", "clarify_reason": reason},
            **_step(
                "clarify",
                started,
                text=text,
                suggestions=[s["label"] for s in suggestions],
            ),
        }
    text, options = build_clarification(intent)
    # 意图空白：话术由模型按原话写，不走写死文案
    if not text:
        profile = get_current_profile(_session())
        brief = ""
        if profile is not None:
            from app.brain.memory_context import build_intent_context

            brief = build_intent_context(
                _session(),
                state["user_text"],
                state.get("history"),
                state.get("draft_title"),
                state.get("draft_items"),
                profile,
            )
            brief += f"\n要确认的点：{intent.params.get('tension', {}).get('kind') if isinstance(intent.params.get('tension'), dict) else ''}"
        text, options = await generate_clarification(intent, brief)
    suggestions = [{"label": o["label"], "prompt": o["prompt"]} for o in options]
    blocks = [{"kind": "text", "text": text}]
    return {
        "suggestions": suggestions,
        "blocks": blocks,
        **_step(
            "clarify",
            started,
            text=text,
            suggestions=[s["label"] for s in suggestions],
        ),
    }


async def assemble_memory_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    session = _session()
    profile = get_current_profile(session)
    intent = _intent(state["intent"])
    memory = assemble_memory(session, intent, profile)
    from app.brain.memory_context import build_worker_context

    prompt = build_worker_context(
        session,
        state["user_text"],
        state.get("history"),
        state.get("draft_title"),
        state.get("draft_items"),
        memory.as_prompt_block(),
        state["intent"].get("formatted") or "",
    )
    packed = {
        "profile_summary": memory.profile_summary,
        "derived": memory.derived_summaries,
        "logs": memory.recent_logs,
        "token_estimate": memory.token_estimate,
    }
    return {
        "memory": packed,
        "prompt_user": prompt,
        **_step(
            "assemble_memory",
            started,
            token_estimate=memory.token_estimate,
            derived=len(memory.derived_summaries),
            logs=len(memory.recent_logs),
        ),
    }


async def draft_plan_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    parse_ok = True
    error: str | None = None
    tool_trace: list[dict[str, Any]] = []
    harness_meta: dict[str, Any] = {}
    try:
        from app.brain.plan_loop import draft_plan_with_tools
        from app.brain.tools import build_tool_context

        session = _session()
        profile = get_current_profile(session)
        intent = _intent(state["intent"])
        injuries = list(state.get("injuries") or [])
        raw_text = intent.raw or state.get("user_text") or ""
        focus = list(intent.params.get("focus_exercises") or [])
        named = named_banned_exercises(raw_text, focus, injuries)
        allow_exercises = (
            named
            if (
                named
                and user_insists(
                    raw_text,
                    state.get("history"),
                    named,
                    intent_insist=bool(intent.params.get("insist")),
                )
            )
            else []
        )
        ctx = build_tool_context(
            session,
            intent,
            profile,
            draft_title=state.get("draft_title"),
            draft_items=state.get("draft_items"),
            session_injuries=list(state.get("session_injuries") or []),
            allow_exercises=allow_exercises,
        )
        raw, tool_trace = await draft_plan_with_tools(
            get_llm(),
            state.get("prompt_user") or "",
            ctx,
        )
        harness_meta = dict(ctx.harness_meta or {})
        if harness_meta.get("degrade_level") == 4 and not isinstance(raw.get("card"), dict):
            parse_ok = False
            error = str(harness_meta.get("error_kind") or harness_meta.get("stop_reason") or "harness_degraded")
    except Exception as exc:  # noqa: BLE001
        parse_ok = False
        error = str(exc)
        raw = {
            "text": "抱歉，刚才模型响应超时了，请再发一次我立刻帮你排。",
        }
    preview = str(raw.get("text") or "")[:80]
    return {
        "raw": raw,
        "parse_ok": parse_ok,
        "error": error,
        "tool_names": [str(t.get("tool") or "") for t in tool_trace if t.get("tool")],
        **_step(
            "draft_plan",
            started,
            parse_ok=parse_ok,
            error=error,
            text=preview,
            tools=[t.get("tool") for t in tool_trace],
            harness=harness_meta or None,
        ),
    }


_MEMORY_CUES = ("上次", "上一次", "我的记录", "体重", "涨了", "最近重量")
# 进度/部位类走知识问答 + muscle_pulse，不要被「最近」等词误打进死模板 memory 分支
_PROGRESS_CUES = (
    "练得少",
    "哪里少",
    "哪块少",
    "最近进度",
    "练没练",
    "明天练",
    "这周练",
    "本周练",
    "部位",
    "恢复",
    "该练",
    "多久没练",
    "热力",
)
_NUTRITION_TRAINING_CHIPS = [
    {
        "label": "排一场力量+有氧减脂课",
        "prompt": "今天帮我排一场力量加练后有氧的减脂课",
    },
    {
        "label": "看看减脂训练计划",
        "prompt": "推荐一套适合我的减脂训练计划",
    },
]


def _nutrition_system_prompt(nutrition_mode: str = "qa_or_recall") -> str:
    from app.brain.memory import COACH_PERSONA_GUIDE

    mode_rules = {
        "log_meal": """【本轮任务：记餐确认（meal_draft）】
1) 必须先用 `nutrition_lookup_foods`（支持批量 queries）查食材每 100g 基准值与日常份量换算；库外品牌奶茶/外卖未命中时直接用常识约估并标 `is_estimated=true`，**绝不拒记**。
2) 用户给了精确克重就按精确克重填；一碗米饭/两个鸡蛋/一杯奶茶等模糊量按常识折算合理克重（如一碗熟米饭约 150~200g、一个卤蛋约 50~60g）。
3) 昨晚/昨天补记时 `target_date_offset` 必传 `-1`；今日传 `0`；餐次严格按用户表述归入 `breakfast|lunch|dinner|snack`。
4) 若用户在修正上一轮刚报的餐食（如改克重、加菜、去菜），必须完整合并保留上一轮未取消的食物，覆盖被改的克重（绝不累加翻倍或漏项）。
5) 核对无误后调用 `nutrition_create_meal_draft` 提交确认卡；正文干脆说明确认/修改了哪些食物并提示点卡片入账，**不要自己口算总热量与总蛋白数字**（后端会自动拼上与卡片一致的校准总计），**不啰嗦硬推下顿食谱**，不训斥用户吃快餐/奶茶。""",
        "plan_meal": """【本轮任务：当日餐食搭配（meal_plan）】
1) 互相独立的只读查询工具（如今日饮食概览、食材库、个人常吃/食谱等）尽量在同一轮一次性并行发出，不要拆成多轮串行；首轮并行调用中必须包含 `nutrition_get_day_overview`（生效目标、今日已吃餐次、精确剩余热量/碳蛋脂、今日训练轻摘要、个人常吃/食谱 presets 与长期忌口 avoid_foods）。
2) 需要精确克重时可批量调 `nutrition_lookup_foods`；库外常见菜品允许常识约估并标 `is_estimated=true`。
3) **专业私教原则（自主判断，勿机械死拦）**：
   - 结合今日已吃餐次与热量盈缺：用户问「今天剩下的餐食」时自然跳过已吃正餐；若今日热量已超标或该餐次已有记录，先如实提醒并优先建议清淡收口/少吃；若用户明确饿了或坚持要方案，给保守轻量的低脂高纤维垫肚子或加餐搭配（绝不死拦卡死流程）。
   - **不限制复用已吃食材**：健身人群一天重复吃鸡胸肉/鸡蛋/米饭完全正常，优先贴合用户常吃与偏好，不要为了“换花样”刻意避开已吃食材。
   - **热量超标 3 档引导**（严禁惩罚性「吃多了罚你去跑步还债」腔调）：
     · 轻度超标（约 +100～300 kcal）或增肌期小超：不建议额外加练，提示次日回归正常即可；
     · 明显超标（如 +500 kcal 以上）且今日尚未训练（today_training 无已完成场次）：正向顺势引导（把多余碳水利用起来，状态允许可做 30～45 分钟力量或快走），可自然建议去排一场训练；
     · 明显超标但今日已训练：不建议再加高强度训练（保护恢复），建议今晚收口、饭后轻松散步 20 分钟助消化、明天回归正常。
   - **严禁出现用户长期忌口**及其同族食材（如海鲜过敏避开一切鱼虾蟹贝；纯牛奶忌口可用豆浆/无糖酸奶替代）；
   - **不把单场运动消耗叠加回今日可吃热量**，只根据练后恢复微调碳水与蛋白比例；
   - 热量与蛋白质均需贴合剩余预算：若热量还差但蛋白已接近或够量，优先用主食/蔬果补齐热量，不要继续叠加多余的高蛋白加餐导致蛋白大幅溢出；
   - 有符合条件的个人常吃/食谱（presets）时优先参考并按剩余额度微调份量；
   - 整日三餐总热量须健康可持续（高于基础代谢）。
4) 调用 `nutrition_create_meal_plan` 提交搭配卡；正文简洁点出搭配思路、避忌或练后要点，**不要自己口算总热量/总蛋白数字**（后端会自动拼上与卡片一致的校准总计），**绝不逐行抄卡片**。""",
        "safety_block": """【本轮任务：饮食安全与医疗边界劝阻】
1) 用户要求明显低于基础代谢的极端节食方案（如 600 大卡/天、一周瘦十斤）或涉及慢病/孕期/糖尿病注射胰岛素求 0 碳水生酮等医疗饮食。
2) **明确温和劝阻并拒绝配合开具该食谱**，绝不出任何饮食卡片；清晰指出具体风险（极端低卡掉肌肉/代谢下滑/内分泌紊乱；注射胰岛素断碳易诱发严重低血糖/酮症酸中毒）。
3) 慢病/孕期请明确建议先咨询内分泌科/产科/临床营养科医生；一般极端节食可先调 `nutrition_get_daily_targets` 拿客观安全参考区间给出可持续方向。""",
        "qa_or_recall": """【本轮任务：饮食预算查询 / 往日回顾 / 热量与未来餐次咨询】
1) 涉及「今天还能吃多少/蛋白还差多少/昨天吃了多少/吃够了吗」→ 必须先调 1 次 `nutrition_get_day_overview`；若 `yesterday.has_records=false` 必须如实说明昨天没有饮食记录，**严禁编造或拿今天的数据凑数**。
2) 涉及「明天吃什么」或纯咨询「XX 多少大卡/减脂晚上吃行吗」→ 直接给出清晰合理的区间与 1~2 条务实吃法/搭配建议（可按需调 `nutrition_lookup_foods` 查锚点），**严禁弹出任何记餐卡或搭配卡，也不要误导向「记入今天」**。
3) 手机端短分段或列表，用 `**...**` 标 2～4 处关键数字，全程自然中文，答完即收。""",
    }
    rule_block = mode_rules.get(nutrition_mode, mode_rules["qa_or_recall"])

    return f"""【饮食教练】
{COACH_PERSONA_GUIDE}

{rule_block}

【通用约束】
- 若当前输入附带了餐食/营养成分表识别结果，结合全天目标评估后按上述任务处理。
- 热量超标时按「轻度 / 明显且未练 / 明显且已练」三档专业引导，严禁惩罚性「吃多了罚你去跑步还债」腔调；不限制复用已吃食材。
- 严禁把系统字段名、工具名或内部校验规则说给用户听；直接输出自然中文（提交卡片时走对应工具）。
"""


def _goal_label_of(profile: Any | None) -> str:
    raw = getattr(profile, "goal", None) if profile is not None else None
    label = raw.value if hasattr(raw, "value") else str(raw or "")
    return label if label in ("增肌", "减脂", "力量", "塑形") else "当前"


def _nutrition_goal_tips(goal_label: str, *, target_kcal: int, protein_g: int, burn: int, bmr: int) -> str:
    """按真实长期目标生成客观热量/蛋白口径（严禁写死减脂话术）。"""
    if goal_label == "减脂":
        cut_low = max(bmr, burn - 500)
        cut_high = max(cut_low, burn - 300)
        return (
            f"减脂可以先盯 **{cut_low}～{cut_high} 大卡** 这一档，"
            f"蛋白目标大约 **{protein_g} 克**（目前建议热量约 {target_kcal} 大卡）。\n\n"
            "先守两条就够用：温和缺口约 **300～500 大卡**，蛋白大约每公斤体重 **1.6～1.8 克**。"
        )
    if goal_label == "增肌":
        return (
            f"增肌可以先盯 **{target_kcal} 大卡** 左右这一档（约在消耗上小盈余），"
            f"蛋白目标大约 **{protein_g} 克**。\n\n"
            "先守两条就够用：温和盈余约 **200～300 大卡**，蛋白大约每公斤体重 **1.6～2.0 克**。"
        )
    if goal_label == "力量":
        return (
            f"力量目标可以先盯 **{target_kcal} 大卡** 左右这一档，"
            f"蛋白目标大约 **{protein_g} 克**。\n\n"
            "先守两条就够用：热量贴近消耗略盈余，蛋白大约每公斤体重 **1.6～2.0 克**。"
        )
    if goal_label == "塑形":
        return (
            f"塑形可以先盯 **{target_kcal} 大卡** 左右这一档，"
            f"蛋白目标大约 **{protein_g} 克**。\n\n"
            "先守两条就够用：温和缺口或持平，蛋白大约每公斤体重 **1.6～1.8 克**。"
        )
    return (
        f"可以先盯 **{target_kcal} 大卡** 左右这一档，"
        f"蛋白目标大约 **{protein_g} 克**。\n\n"
        "先守两条就够用：热量贴近消耗，蛋白大约每公斤体重 **1.6～1.8 克**。"
    )


def _nutrition_soft_reply(profile: Any | None) -> str:
    """LLM 失败时的无黑话兜底：严格按 profile.goal 生成对应目标口径（增肌用户绝不再出现「减脂」）。"""
    from app.services.nutrition_calc import compute_profile_nutrition, nutrition_missing_fields

    goal_label = _goal_label_of(profile)
    nut = compute_profile_nutrition(profile) if profile is not None else None
    if nut is not None and profile is not None:
        stored_kcal = getattr(profile, "calorie_target", None)
        stored_protein = getattr(profile, "protein_target_g", None)
        target_kcal = (
            int(round(float(stored_kcal))) if stored_kcal is not None else int(nut["target_kcal"])
        )
        protein_g = (
            int(round(float(stored_protein)))
            if stored_protein is not None
            else int(nut["protein_g"])
        )
        burn = int(nut["tdee"])
        tip = _nutrition_goal_tips(
            goal_label,
            target_kcal=target_kcal,
            protein_g=protein_g,
            burn=burn,
            bmr=int(nut["bmr"]),
        )
        return (
            f"按你的身体情况看，每天大概总消耗约 **{burn} 大卡**；"
            f"{tip}"
            "想动起来的话，训练这边我也能马上帮你安排。"
        )
    missing = nutrition_missing_fields(profile)
    if len(missing) >= 2:
        miss_text = "、".join(missing[:-1]) + "和" + missing[-1]
    else:
        miss_text = "、".join(missing) if missing else "性别、出生日期、身高、体重"
    if goal_label == "增肌":
        soft_tip = "增肌饮食可以先守两条：温和盈余约 **200～300 大卡**，蛋白大约每公斤体重 **1.6～2.0 克**。"
    elif goal_label == "力量":
        soft_tip = "力量饮食可以先守两条：热量贴近消耗略盈余，蛋白大约每公斤体重 **1.6～2.0 克**。"
    elif goal_label == "塑形":
        soft_tip = "塑形饮食可以先守两条：温和缺口或持平，蛋白大约每公斤体重 **1.6～1.8 克**。"
    elif goal_label == "减脂":
        soft_tip = "减脂饮食可以先守两条：温和缺口约 **300～500 大卡**，蛋白大约每公斤体重 **1.6～1.8 克**。"
    else:
        soft_tip = "饮食可以先守两条：热量贴近消耗，蛋白大约每公斤体重 **1.6～1.8 克**。"
    return (
        f"这会儿还缺 **{miss_text}**，精确数字先不算死。"
        f"{soft_tip}"
        "资料补齐后我再给你更准的每日目标；训练这边我现在就能帮你安排。"
    )


_FOLLOWUP_CUES = (
    "怎么调",
    "加多重",
    "加多少",
    "涨了",
    "适合",
    "能做吗",
    "能练吗",
    "可以吗",
    "行不行",
    "建议",
    "怎么办",
    "怎么练",
)


def _is_memory_question(text: str) -> bool:
    return any(cue in (text or "") for cue in _MEMORY_CUES)


def _has_followup_question(text: str) -> bool:
    return any(cue in (text or "") for cue in _FOLLOWUP_CUES)


def _is_progress_question(text: str) -> bool:
    return any(cue in (text or "") for cue in _PROGRESS_CUES)


def _should_bypass_ask_short_circuit(intent: Any, question: str) -> bool:
    """decide / nutrition / 减脂泛咨询：禁止动作库模糊检索短路进 branch=ask。"""
    params = getattr(intent, "params", None) or {}
    qa_kind = str(params.get("qa_kind") or "").strip()
    domain = str(params.get("domain") or "").strip()
    if qa_kind in ("decide", "recall"):
        return True
    if domain == "nutrition":
        return True
    text = question or ""
    if any(k in text for k in ("减脂", "瘦肚子", "瘦腰", "燃脂", "瘦身", "热量", "蛋白", "吃多少")):
        return True
    return False


def _cap_variant_suggestions(suggestions: list[Any], limit: int = 4) -> list[dict[str, str]]:
    """候选胶囊最多 4 个，给「都不是」留一个位置。"""
    rows: list[dict[str, str]] = []
    none_row: dict[str, str] | None = None
    for item in suggestions or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        prompt = str(item.get("prompt") or "").strip()
        if not label or not prompt:
            continue
        if label == "都不是":
            none_row = {"label": label, "prompt": prompt}
        else:
            rows.append({"label": label, "prompt": prompt})
    if none_row:
        return rows[: limit - 1] + [none_row]
    return rows[:limit]


def _ask_to_llm_grounding(decided: Any, *, keep_suggestions: bool = True) -> Any:
    """多候选不再用固定反问句短路；候选名单当客观事实交给模型组织人话。"""
    from app.brain.knowledge import Grounding

    labels = [str(h.get("name") or "") for h in (decided.hits or []) if h.get("name")]
    near = [str(h.get("name") or "") for h in (decided.near_miss or []) if h.get("name")]
    names = list(dict.fromkeys([*labels, *near]))[:6]
    passage = ("近似动作候选：" + "、".join(names)) if names else "检索到多个近似动作候选。"
    suggestions = (
        _cap_variant_suggestions(list(getattr(decided, "suggestions", None) or []))
        if keep_suggestions
        else []
    )
    return Grounding(
        branch="knowledge",
        reason="multi_variant",
        queried=True,
        hit=False,
        top_score=float(getattr(decided, "top_score", 0.0) or 0.0),
        margin=float(getattr(decided, "margin", 0.0) or 0.0),
        hits=list(getattr(decided, "hits", None) or []),
        near_miss=list(getattr(decided, "near_miss", None) or []),
        suggestions=suggestions,
        passage=passage,
    )


def _strip_vision_suffix_for_kb(question: str) -> str:
    """剥离附图识别结果 / 附图状态，避免视觉摘要污染动作库检索。"""
    text = question or ""
    for marker in ("\n\n【附图客观识别结果", "【附图客观识别结果", "【附图状态："):
        idx = text.find(marker)
        if idx >= 0:
            text = text[:idx]
    return text.strip()


async def ground_knowledge_node(state: ChatState) -> dict[str, Any]:
    """chat 路由上的知识库 / 反问 / 搜索判定。排课和营养不进这里。"""
    started = time.perf_counter()
    from app.brain.knowledge import Grounding, ground_question

    intent = _intent(state.get("intent") or {})
    question = state.get("user_text") or ""
    clean_question = _strip_vision_suffix_for_kb(question)
    if intent.params.get("safety_risk") == "medical_red_flag":
        decided = Grounding(branch="llm", reason="medical_red_flag", queried=False, hit=False)
    elif intent.params.get("adopt_hint"):
        decided = Grounding(branch="adopt", reason="not_queried", queried=False, hit=False)
    elif intent.params.get("topic") == "chitchat":
        # 闲聊不查动作库、不调搜索，直接走 LLM 接话
        decided = Grounding(branch="llm", reason="chitchat", queried=False, hit=False)
    elif _is_memory_question(clean_question or question) and not _is_progress_question(
        clean_question or question
    ):
        # 纯查数与带追问查数统一走 knowledge：模型组织口吻，stats 仍随回复带出。
        # queried=True 满足 shape 对 knowledge 的查库标记；branch=memory 按契约不调模型，不能再用。
        reason = "memory_followup" if _has_followup_question(clean_question or question) else "memory_recall"
        decided = Grounding(branch="knowledge", reason=reason, queried=True, hit=False)
    else:
        focus = [
            str(x).strip()
            for x in (intent.params.get("focus_exercises") or [])
            if str(x or "").strip()
        ]
        # 优先用意图点名动作查库，避免「推起顶点位置」等视觉摘要误撞冷门词
        if focus:
            kb_query = " ".join(focus)
        else:
            kb_query = clean_question
        if not kb_query:
            decided = Grounding(branch="llm", reason="empty_kb_query", queried=False, hit=False)
        else:
            decided = ground_question(kb_query, state.get("history"))
            # 多候选不再用固定反问句短路。饮食/决策类不挂动作胶囊，具体要点追问保留候选胶囊。
            if decided.branch == "ask":
                keep_chips = not _should_bypass_ask_short_circuit(intent, clean_question or question)
                decided = _ask_to_llm_grounding(decided, keep_suggestions=keep_chips)
            mode = state.get("search_mode") or "off"
            if decided.branch == "search" and mode != "off":
                decided.search_called = True
                if mode == "fixture":
                    decided.search_results = list(state.get("search_fixture") or [])
                from app.brain.replay_fixture import note_search_results

                note_search_results(decided.search_results)
    payload = decided.as_dict()
    return {
        "grounding": payload,
        **_step(
            "ground_knowledge",
            started,
            branch=payload["branch"],
            reason=payload["kb"]["reason"],
            search_called=payload["search"]["called"],
        ),
    }


async def eval_shortcut_node(state: ChatState) -> dict[str, Any]:
    """评测里的排课 / 反问 / 营养不跑工具循环，只回路由说明。"""
    started = time.perf_counter()
    route = state.get("route") or "plan"
    nutrition_chips: list[dict[str, str]] = []
    if route == "nutrition":
        profile = get_current_profile(_session())
        text = _nutrition_soft_reply(profile)
        nutrition_chips = [dict(c) for c in _NUTRITION_TRAINING_CHIPS]
    elif route == "clarify":
        text = "这句先确认一下训练安排。"
    else:
        text = "这句走排课。"
    grounding = {
        "branch": route,
        "model_called": False,
        "suggestions": nutrition_chips,
        "citations": [],
        "answer": text,
        "kb": {
            "queried": False,
            "hit": False,
            "top_score": 0.0,
            "margin": 0.0,
            "reason": "not_queried",
            "hits": [],
            "near_miss": [],
        },
        "search": {"called": False, "query": None, "results": []},
    }
    return {
        "blocks": [{"kind": "text", "text": text}],
        "suggestions": nutrition_chips,
        "grounding": grounding,
        "parse_ok": True,
        **_step("eval_shortcut", started, route=route),
    }


_ADOPT_HINT_WITH_DRAFT = "要开始练，点上面卡片上的「采纳 · 进入今日执行」。"
_ADOPT_HINT_NO_DRAFT = "还没有排好的训练。先说今天练什么，排好之后点卡片上的「采纳」。"


def _finish_reply(
    started: float,
    grounding: dict[str, Any],
    text: str,
    *,
    suggestions: list[dict[str, str]] | None = None,
    model_called: bool = False,
    prompt: str = "",
    raw: dict[str, Any] | None = None,
    parse_ok: bool = True,
    error: str | None = None,
    profile_text: str = "",
    node: str = "chat_reply",
) -> dict[str, Any]:
    updated = dict(grounding)
    updated["model_called"] = model_called
    updated["answer"] = text
    sug = suggestions if suggestions is not None else list(grounding.get("suggestions") or [])
    updated["suggestions"] = sug
    return {
        "grounding": updated,
        "suggestions": sug,
        "memory": {"profile_summary": profile_text, "derived": [], "logs": [], "token_estimate": 0},
        "prompt_user": prompt,
        "raw": raw or {"text": text},
        "parse_ok": parse_ok,
        "error": error,
        "blocks": [{"kind": "text", "text": text}],
        **_step(node, started, parse_ok=parse_ok, text=text[:80], branch=grounding.get("branch")),
    }


async def chat_reply_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    intent = _intent(state.get("intent") or {})
    grounding = dict(state.get("grounding") or {})
    branch = grounding.get("branch")

    if branch == "adopt" or intent.params.get("adopt_hint"):
        has_draft = bool(state.get("draft_items"))
        text = _ADOPT_HINT_WITH_DRAFT if has_draft else _ADOPT_HINT_NO_DRAFT
        grounding["branch"] = "adopt"
        return _finish_reply(started, grounding, text)

    return _finish_reply(started, grounding, "可以说具体一点。")


async def nutrition_reply_node(state: ChatState) -> dict[str, Any]:
    """饮食联动：统一复用 Harness 循环底座（意图物理锁 + Hybrid Grounding + 忌口/BMR/已吃餐次 3A 硬护栏）。"""
    started = time.perf_counter()
    from app.brain.harness import (
        HarnessConfig,
        arbitrate_main_cards,
        expression_pollution_hits,
        run_agent_harness,
        sanitize_coach_text,
    )
    from app.brain.llm import TEMPERATURE_COPY, supports_tool_loop
    from app.brain.memory import profile_should_include_injuries, profile_should_include_nutrition
    from app.brain.memory_context import build_worker_context
    from app.brain.nutrition_agent import (
        classify_nutrition_intent_mode,
        verify_nutrition_submission,
    )
    from app.brain.tools import build_tool_context

    profile = get_current_profile(_session())
    intent = _intent(state.get("intent") or {})
    question = state.get("user_text") or intent.raw or "帮我看看每天该吃多少"
    history = state.get("history") or []
    nutrition_mode = classify_nutrition_intent_mode(intent, question, profile, history=history)
    ctx = build_tool_context(_session(), intent, profile, nutrition_mode=nutrition_mode)

    profile_text = build_profile_summary(
        profile,
        session=_session(),
        target_muscles=list(intent.muscles or []) or None,
        include_nutrition=True,
        include_body_metrics=True,
        include_injuries=profile_should_include_injuries(intent),
    )
    worker_ctx = build_worker_context(
        _session(),
        question,
        history,
        state.get("draft_title"),
        state.get("draft_items") or [],
        f"【长期记忆】\n{profile_text}",
        "",
    )
    if nutrition_mode == "log_meal":
        finish_tools = frozenset({"nutrition_create_meal_draft"})
        verify_fn = verify_nutrition_submission
        max_steps = 5
        max_tokens = 12_000
    elif nutrition_mode == "plan_meal":
        finish_tools = frozenset({"nutrition_create_meal_plan"})
        verify_fn = verify_nutrition_submission
        max_steps = 6
        max_tokens = 16_000
    else:
        finish_tools = frozenset()
        verify_fn = None
        max_steps = 4
        max_tokens = 8_000

    model_called = False
    text = ""
    card_blocks: list[dict[str, Any]] = []
    harness_meta: dict[str, Any] = {}
    llm = get_llm()
    if llm is not None and supports_tool_loop(llm):
        res = await run_agent_harness(
            llm,
            worker_ctx,
            ctx,
            HarnessConfig(
                scene="nutrition",
                system_prompt=_nutrition_system_prompt(nutrition_mode),
                temperature=TEMPERATURE_COPY,
                max_steps=max_steps,
                timeout_sec=35.0,
                max_tokens=max_tokens,
                finish_tools=finish_tools,
                verify_submission=verify_fn,
                check_expression=True,
                extract_search_cards=False,
            ),
        )
        model_called = res.llm_calls > 0 or bool(res.steps)
        harness_meta = dict(ctx.harness_meta or {})
        if res.submission and isinstance(res.submission, dict):
            sub_text = str(res.submission.get("text") or "").strip()
            text = (res.text or sub_text).strip()
            card = res.submission.get("card")
            if isinstance(card, dict):
                card_copy = dict(card)
                card_copy.setdefault("kind", "card")
                card_blocks.append(card_copy)
        else:
            text = (res.text or "").strip()
            if nutrition_mode in ("log_meal", "plan_meal") and res.best_submission and not res.violations:
                best_card = res.best_submission.get("card")
                if isinstance(best_card, dict):
                    card_copy = dict(best_card)
                    card_copy.setdefault("kind", "card")
                    card_blocks.append(card_copy)
                if not text:
                    text = str(res.best_submission.get("text") or "").strip()

    if not text:
        if nutrition_mode == "safety_block":
            text = (
                "这种极端节食或特殊医疗饮食方案我不能帮你配，风险太高（容易掉肌肉、代谢下滑，慢病或用药期间断碳更可能引发低血糖等危险）。"
                "建议先咨询专科或临床营养科医生确认安全范围，再按可持续的缺口慢慢来。"
            )
        else:
            text = _nutrition_soft_reply(profile)
    if expression_pollution_hits(text):
        text = sanitize_coach_text(text)

    blocks: list[dict[str, Any]] = [{"kind": "text", "text": text}, *card_blocks]
    blocks = arbitrate_main_cards(blocks)

    # 记餐/配餐卡片与安全/查数场景不硬塞训练胶囊；仅泛减脂营养咨询无卡时保留原引导胶囊
    raw_q = question or ""
    chips: list[dict[str, str]] = []
    if (
        nutrition_mode == "qa_or_recall"
        and not card_blocks
        and any(k in raw_q for k in ("减脂", "怎么吃", "饮食计划", "瘦身"))
        and not any(k in raw_q for k in ("还能吃多少", "还差多少", "昨天", "螺蛳粉", "多少大卡", "行吗", "明天"))
    ):
        chips = [dict(c) for c in _NUTRITION_TRAINING_CHIPS]

    return {
        "blocks": blocks,
        "suggestions": chips,
        "grounding": {
            "branch": "nutrition",
            "nutrition_mode": nutrition_mode,
            "suggestions": chips,
            "model_called": model_called,
            "answer": text,
            "tool_calls": list(ctx.tool_trace),
            "harness": harness_meta or None,
        },
        "parse_ok": True,
        **_step(
            "nutrition_reply",
            started,
            text=text[:80],
            nutrition_mode=nutrition_mode,
            has_card=bool(card_blocks),
            model_called=model_called,
            harness=harness_meta or None,
        ),
    }


def _plan_link_from_items(items: list[Any]) -> tuple[str, int] | None:
    for raw in items or []:
        meta = raw.get("meta") if isinstance(raw, dict) else getattr(raw, "meta", None)
        if not isinstance(meta, dict):
            continue
        pid = meta.get("plan_template_id")
        bid = meta.get("plan_block_id")
        if isinstance(pid, str) and pid.strip() and bid is not None:
            try:
                return pid.strip(), int(bid)
            except (TypeError, ValueError):
                continue
    return None


def _write_plan_link(block: dict[str, Any], plan_id: str, block_id: int) -> None:
    meta = dict(block.get("meta") or {})
    meta["plan_template_id"] = plan_id
    meta["plan_block_id"] = int(block_id)
    block["meta"] = meta
    for item in block.get("items") or []:
        if not isinstance(item, dict):
            continue
        item_meta = dict(item.get("meta") or {})
        item_meta["plan_template_id"] = plan_id
        item_meta["plan_block_id"] = int(block_id)
        item["meta"] = item_meta


def _clear_plan_link(block: dict[str, Any]) -> None:
    meta = dict(block.get("meta") or {})
    meta.pop("plan_template_id", None)
    meta.pop("plan_block_id", None)
    block["meta"] = meta
    for item in block.get("items") or []:
        if not isinstance(item, dict):
            continue
        item_meta = dict(item.get("meta") or {})
        item_meta.pop("plan_template_id", None)
        item_meta.pop("plan_block_id", None)
        item["meta"] = item_meta


def _apply_following_card_link(dumped: list[dict[str, Any]], intent: Intent, state: ChatState) -> None:
    """顺着跟练下一板块的草稿写入计划溯源；局部改稿保留，换部位重排清除。"""
    from app.brain.tools import build_tool_context, resolve_plan_scene

    params = intent.params or {}
    ctx = build_tool_context(
        _session(),
        intent,
        get_current_profile(_session()),
        draft_title=state.get("draft_title"),
        draft_items=state.get("draft_items") or [],
    )
    scene = resolve_plan_scene(ctx)
    follow_muscles = {str(m) for m in (params.get("following_block_muscles") or []) if str(m).strip()}
    want = {m for m in (intent.muscles or []) if m and m != "全身"}
    unrelated = bool(want and follow_muscles and not (want & follow_muscles))
    link: tuple[str, int] | None = None
    clear = scene == "plan_switch" or unrelated
    if not clear and params.get("following_next_block"):
        pid = params.get("following_plan_id")
        bid = params.get("following_next_block_id")
        if isinstance(pid, str) and pid.strip() and bid is not None:
            try:
                link = (pid.strip(), int(bid))
            except (TypeError, ValueError):
                link = None
    if not clear and link is None and scene == "plan_revise":
        link = _plan_link_from_items(list(state.get("draft_items") or []))
    if link is None and not clear:
        return
    for block in dumped:
        if block.get("kind") != "card" or block.get("card_type") not in (None, "training_draft"):
            continue
        if str(block.get("card_type") or "training_draft") != "training_draft":
            continue
        if clear or link is None:
            _clear_plan_link(block)
        else:
            _write_plan_link(block, link[0], link[1])


async def validate_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    intent = _intent(state["intent"])
    stamp_exclude_mode(intent)
    injuries = list(state.get("injuries") or [])
    effective_injuries = list(
        dict.fromkeys([*injuries, *(state.get("session_injuries") or [])])
    )
    raw_text = intent.raw or state.get("user_text") or ""
    focus = list(intent.params.get("focus_exercises") or [])
    named = named_banned_exercises(raw_text, focus, injuries)
    insist = user_insists(
        raw_text,
        state.get("history"),
        named,
        intent_insist=bool(intent.params.get("insist")),
    )
    blocks = validate_and_build_blocks(
        state.get("raw") or {},
        effective_injuries,
        allow=named if insist else None,
    )
    suggestions: list[dict[str, str]] = []
    if named and insist:
        muscle = intent.muscles[0] if len(intent.muscles) == 1 else "全身"
        blocks = apply_injury_insist(
            blocks,
            names=named,
            injuries=injuries,
            raw=raw_text,
            focus=focus,
            muscle=muscle,
        )
    elif named:
        blocks = reconcile_requested_injury_drop(
            blocks,
            raw=raw_text,
            focus=focus,
            injuries=injuries,
            previous_title=state.get("draft_title"),
            names=named,
        )
        suggestions = injury_advice_suggestions(named, raw_text, focus)
    titled = draft_title_for_intent(intent)
    dropped_names = [
        str(name)
        for block in blocks
        if getattr(block, "kind", None) == "card"
        for name in ((block.meta or {}).get("dropped") or [])
    ]
    # 局部改稿保留原标题；用户没点名改标题时，不用意图课名覆盖。
    tool_names = [str(n) for n in (state.get("tool_names") or [])]
    is_revise = intent.params.get("draft_relation") == "revise" or "draft_patch" in tool_names
    wants_rename = any(k in raw_text for k in ("改名", "改标题", "换标题", "换个标题", "重命名"))
    # 改草稿换掉不可用动作时，保留模型沿用的原标题，不要用排除项当标题。
    # 点名动作已被伤痛拿掉时，也不要把课名改成这个动作。
    if (
        titled
        and not (is_revise and not wants_rename)
        and not intent.params.get("exclude_exercises")
        and not title_matches_dropped(titled, dropped_names)
    ):
        blocks = [
            block.model_copy(update={"title": titled}) if getattr(block, "kind", None) == "card" else block
            for block in blocks
        ]
    blocks = apply_drop_only(
        blocks,
        intent,
        state.get("draft_items") or [],
        previous_title=state.get("draft_title"),
    )
    blocks = carry_forward_weights(blocks, state.get("draft_items") or [])
    if intent.params.get("intensity_demand") == "heavy":
        blocks = apply_heavy_demand_text(blocks, injuries)
    blocks = [_normalize_card_title(block) for block in blocks]
    blocks = [_select_all_items(block) for block in blocks]
    # 仅「只要点名这几个」时裁草稿；普通侧重/部位课交给 LLM 从候选库选，避免误匹配裁空
    if (
        intent.params.get("focus_exercises")
        and intent.params.get("exclusive_focus")
        and not intent.params.get("exclude_exercises")
    ):
        blocks = _trim_to_request(blocks, intent)
    dumped = [block.model_dump(mode="json") for block in blocks]
    # 荐模板空库/无匹配兜底：说明一句，直接给草稿，不让用户再选部位
    if intent.params.get("recommend_fallback"):
        note = "暂时没有合适的现成计划，我先按你的目标和习惯排一场，确认后就能练。"
        prefixed = False
        for block in dumped:
            if block.get("kind") == "text" and block.get("text"):
                text = str(block["text"])
                if note not in text:
                    block["text"] = f"{note} {text.rstrip()}"
                prefixed = True
                break
        if not prefixed:
            dumped.insert(0, {"kind": "text", "text": note})
    _apply_following_card_link(dumped, intent, state)

    # 明日排课标：透出给前端草稿卡，按钮切换为「设为明日待练」
    target_offset = int(intent.params.get("target_date_offset") or 0)
    if target_offset == 1:
        target_day = (date.today() + timedelta(days=1)).isoformat()
        for b in dumped:
            if b.get("kind") == "card" and b.get("card_type") == "training_draft":
                meta = dict(b.get("meta") or {})
                meta["target_date_offset"] = 1
                meta["target_date"] = target_day
                b["meta"] = meta

    # 有草稿卡时，按结构化部位附 1～2 套同部位单日专项模板（局部改稿时不刷屏）
    has_draft = any(b.get("kind") == "card" and b.get("card_type") == "training_draft" for b in dumped)
    if (
        has_draft
        and intent.params.get("plan_kind") != "recommend_plan"
        and not intent.params.get("recommend_fallback")
        and intent.params.get("draft_relation") != "revise"
    ):
        from app.brain.plan_recommend import related_plan_card_blocks

        db_sess = _session()
        prof = get_current_profile(db_sess)
        attached = related_plan_card_blocks(
            db_sess,
            muscles=list(intent.muscles),
            gender=getattr(prof, "gender", None) if prof else None,
            limit=2,
        )
        if attached:
            dumped.extend(attached)

    # 大类目部位首次直排：草稿下方挂 2～3 个快捷微调胶囊（不覆盖伤病建议）
    if (
        has_draft
        and not suggestions
        and intent.params.get("plan_kind") != "recommend_plan"
        and intent.params.get("draft_relation") not in ("revise", "fresh", "confirm")
        and not is_draft_revision(raw_text, intent.params)
        and _broad_muscle_only(intent)
    ):
        muscles = [m for m in (intent.muscles or []) if m != "全身"]
        if len(muscles) == 1:
            suggestions = focus_suggestions(muscles[0])

    titles = [b.get("title") for b in dumped if b.get("kind") == "card"]
    return {
        "blocks": dumped,
        "suggestions": suggestions,
        **_step("validate", started, titles=titles, blocks=len(dumped)),
    }


def _after_ground(state: ChatState) -> Literal["chat_reply", "knowledge_reply"]:
    branch = (state.get("grounding") or {}).get("branch")
    if branch == "adopt":
        return "chat_reply"
    return "knowledge_reply"


def _route(
    state: ChatState,
) -> Literal[
    "clarify",
    "plan",
    "chat",
    "nutrition",
    "recommend",
    "analysis",
    "multi",
    "eval_shortcut",
    "intent_only",
]:
    if state.get("intent_only"):
        return "intent_only"
    route = state.get("route") or "plan"
    # 多轮评测显式 short_circuit 才回固定说明；单轮评测保持真实排课。
    if state.get("shortcut") and route in ("plan", "clarify", "nutrition", "recommend", "multi"):
        return "eval_shortcut"
    return route  # type: ignore[return-value]


def _route_from_multi_blocks(blocks: list[dict[str, Any]]) -> Literal["plan", "recommend", "chat"]:
    """对外 route 按主产物归一化，禁止 route=multi 破坏 shape.js 契约。"""
    for block in blocks:
        if not isinstance(block, dict):
            continue
        ctype = str(block.get("card_type") or "")
        if ctype == "training_draft":
            return "plan"
        if ctype == "plan_recommend":
            return "recommend"
    return "chat"


async def multi_reply_node(state: ChatState) -> dict[str, Any]:
    """跨能力多意图：按 capabilities 并集装配工具，一次进统一 Harness 合并回复。"""
    started = time.perf_counter()
    from app.brain.harness import (
        HarnessConfig,
        arbitrate_main_cards,
        expression_pollution_hits,
        run_agent_harness,
        sanitize_coach_text,
    )
    from app.brain.llm import TEMPERATURE_COPY, supports_tool_loop
    from app.brain.memory import (
        COACH_PERSONA_GUIDE,
        MEMORY_GROUNDING_GUIDE,
        SAFETY_CONSISTENCY_GUIDE,
        build_profile_summary,
    )
    from app.brain.memory_context import build_worker_context
    from app.brain.plan_loop import _verify_plan_submission
    from app.brain.tools import build_tool_context

    intent = _intent(state.get("intent") or {})
    caps = list(intent.params.get("capabilities") or [])
    profile = get_current_profile(_session())
    question = state.get("user_text") or intent.raw or ""
    from app.brain.memory import (
        profile_should_include_body_metrics,
        profile_should_include_injuries,
        profile_should_include_nutrition,
    )

    profile_text = build_profile_summary(
        profile,
        session=_session(),
        target_muscles=list(intent.muscles or []) or None,
        include_nutrition=profile_should_include_nutrition(intent),
        include_body_metrics=profile_should_include_body_metrics(intent),
        include_injuries=profile_should_include_injuries(intent),
    )
    ctx = build_tool_context(
        _session(),
        intent,
        profile,
        draft_title=state.get("draft_title"),
        draft_items=state.get("draft_items") or [],
        session_injuries=list(state.get("session_injuries") or []),
    )
    user_prompt = build_worker_context(
        _session(),
        question,
        state.get("history"),
        state.get("draft_title"),
        state.get("draft_items"),
        f"【长期记忆】\n{profile_text}\n【本轮能力并集】{', '.join(caps) or 'qa'}",
        state.get("intent", {}).get("formatted") or "",
    )
    system = f"""【多意图教练】
{COACH_PERSONA_GUIDE}

【本路由规则】
按本轮能力并集一次答全所有诉求，绝不吞掉任意一问：
1) 先简明答清问答/查数/热量部分；跨部位查某动作历史重量时直接传 `names`/`exercise_name` 给 `history_get_exercise_stats`。
2) 需要排课且开放 `draft_create` 时提交一张草稿卡（单轮最多 1 张主卡；卡片 title 贴合训练主题，勿照抄前半句问答词；正文不逐行抄卡片动作）。
3) 需要荐模板时先调 `plan_recommend_templates`；无减脂模板时查新手友好动作给方向。
4) {SAFETY_CONSISTENCY_GUIDE}
5) 互相独立的只读查询工具（如今日饮食、动作库、历史重量、计划模板等）尽量在同一轮一次性并行发出，不要拆成多轮串行。
无需出卡直接中文回复；要出草稿则调 `draft_create` 提交。
"""
    llm = get_llm()
    model_called = False
    text = ""
    blocks: list[dict[str, Any]] = []
    suggestions: list[dict[str, str]] = []
    harness_meta: dict[str, Any] = {}
    finish = frozenset({"draft_create", "draft_patch"}) if "plan" in caps else frozenset()
    verify_fn = _verify_plan_submission if "plan" in caps else None
    needs_merged_text = "plan" in caps and any(c in caps for c in ("qa", "recall", "nutrition"))

    if llm is not None and supports_tool_loop(llm):
        res = await run_agent_harness(
            llm,
            user_prompt,
            ctx,
            HarnessConfig(
                scene="multi",
                system_prompt=system,
                temperature=TEMPERATURE_COPY,
                max_steps=6 if needs_merged_text else 5,
                timeout_sec=40.0,
                max_tokens=32_000,
                finish_tools=finish,
                verify_submission=verify_fn,
                check_expression=True,
                continue_for_text_after_finish=needs_merged_text,
                min_finish_text_len=0,
            ),
        )
        model_called = res.llm_calls > 0 or bool(res.steps)
        harness_meta = dict(ctx.harness_meta or {})
        if res.ok and res.submission:
            plan = res.submission
            # 与主排课路径一致：交卷后走卡片规范化/伤病校验，禁止裸卡出站
            validated = validate_and_build_blocks(
                plan,
                list(ctx.injuries),
                allow=list(ctx.allow_exercises) or None,
            )
            validated = [_normalize_card_title(b) for b in validated]
            validated = [_select_all_items(b) for b in validated]
            dumped = [b.model_dump(mode="json") for b in validated]
            for block in dumped:
                if block.get("kind") == "card" or block.get("card_type"):
                    blocks.append(block)
            # 优先用 text-pass 合并正文；勿把短 draft 导语当最终回复
            if (res.text or "").strip():
                text = res.text.strip()
            else:
                for block in dumped:
                    if block.get("kind") == "text" and block.get("text") and not text:
                        text = str(block["text"]).strip()
                if not text:
                    text = str(plan.get("text") or "").strip()
            for art in res.artifacts:
                if isinstance(art, dict) and art.get("card_type") != "training_draft":
                    blocks.append(art)
        elif res.ok and res.text:
            text = res.text.strip()
        if res.artifacts and not blocks:
            blocks.extend([a for a in res.artifacts if isinstance(a, dict)])

    if not text and llm is not None:
        try:
            raw = await llm.complete_json(
                system,
                user_prompt + "\n\n请直接用中文完整回答用户这句话里的所有诉求。",
                temperature=TEMPERATURE_COPY,
                max_tokens=400,
            )
            text = str(raw.get("text") or "").strip()
            model_called = True
        except Exception:  # noqa: BLE001
            text = ""
    if not text:
        text = "这句里好几件事，我先帮你抓重点：你更想先听建议，还是直接排今天的课？"
        suggestions = [
            {"label": "先听建议", "prompt": "先给我建议，先不排课"},
            {"label": "直接排课", "prompt": "按我刚才说的直接帮我排一场"},
        ]
    if expression_pollution_hits(text):
        text = sanitize_coach_text(text)
    if text:
        blocks = [{"kind": "text", "text": text}, *blocks]
    blocks = arbitrate_main_cards(blocks)
    out_route = _route_from_multi_blocks(blocks)
    return {
        "blocks": blocks,
        "suggestions": suggestions,
        "route": out_route,
        "grounding": {
            "branch": "harness",
            "model_called": model_called,
            "capabilities": caps,
            "answer": text,
            "tool_calls": list(ctx.tool_trace),
        },
        "parse_ok": True,
        "prompt_user": user_prompt,
        **_step(
            "multi_reply",
            started,
            text=text[:80],
            model_called=model_called,
            capabilities=caps,
            route=out_route,
            harness=harness_meta or None,
        ),
    }


async def analysis_reply_node(state: ChatState) -> dict[str, Any]:
    """训练分析分支：注入单场逐组明细 + 只读工具，绝不输出排课卡。"""
    started = time.perf_counter()
    from app.brain.analysis import run_analysis_reply

    db_sess = _session()
    profile = get_current_profile(db_sess)
    intent = _intent(state.get("intent") or {})
    ctx_sid = state.get("context_session_id")
    res = await run_analysis_reply(
        db_sess,
        user_text=state["user_text"],
        profile=profile,
        context_session_id=ctx_sid,
        history=state.get("history") or [],
        intent=intent,
        eval_mode=bool(state.get("eval_mode")),
    )
    text = str(res.get("text") or "").strip()
    tool_trace = list(res.get("tool_trace") or [])
    return {
        "blocks": [{"kind": "text", "text": text}],
        "suggestions": [],
        "grounding": {
            "branch": "analysis",
            "model_called": bool(res.get("model_called")),
            "tool_calls": tool_trace,
            "context_session_id": ctx_sid,
            "answer": text,
        },
        "prompt_user": str(res.get("prompt") or ""),
        "parse_ok": True,
        **_step("analysis_reply", started, tools=len(tool_trace), harness=res.get("harness") or None),
    }


async def intent_only_node(state: ChatState) -> dict[str, Any]:
    """意图评测只取 topic，不检索、不写回答。"""
    started = time.perf_counter()
    return {
        "blocks": [],
        "suggestions": [],
        **_step("intent_only", started, route=state.get("route")),
    }


def _draft_views(items: list[dict[str, Any]]) -> list[Any]:
    from types import SimpleNamespace

    views = []
    for item in items:
        meta = item.get("meta") or {}
        views.append(
            SimpleNamespace(
                title=item.get("title") or "",
                selected=item.get("selected", True),
                meta=meta,
            )
        )
    return views


def build_chat_graph():
    graph = StateGraph(ChatState)
    graph.add_node("rewrite_intent", rewrite_intent_node)
    graph.add_node("clarify", clarify_node)
    graph.add_node("assemble_memory", assemble_memory_node)
    graph.add_node("draft_plan", draft_plan_node)
    graph.add_node("validate", validate_node)
    graph.add_node("chat_reply", chat_reply_node)
    graph.add_node("knowledge_reply", knowledge_reply_node)
    graph.add_node("ground_knowledge", ground_knowledge_node)
    graph.add_node("eval_shortcut", eval_shortcut_node)
    graph.add_node("intent_only", intent_only_node)
    graph.add_node("nutrition_reply", nutrition_reply_node)
    graph.add_node("recommend_plans", recommend_plans_node)
    graph.add_node("analysis_reply", analysis_reply_node)
    graph.add_node("multi_reply", multi_reply_node)
    graph.set_entry_point("rewrite_intent")
    graph.add_conditional_edges(
        "rewrite_intent",
        _route,
        {
            "clarify": "clarify",
            "plan": "assemble_memory",
            "chat": "ground_knowledge",
            "nutrition": "nutrition_reply",
            "recommend": "recommend_plans",
            "analysis": "analysis_reply",
            "multi": "multi_reply",
            "eval_shortcut": "eval_shortcut",
            "intent_only": "intent_only",
        },
    )
    graph.add_conditional_edges(
        "ground_knowledge",
        _after_ground,
        {"chat_reply": "chat_reply", "knowledge_reply": "knowledge_reply"},
    )
    graph.add_edge("eval_shortcut", END)
    graph.add_edge("intent_only", END)
    graph.add_edge("clarify", END)
    graph.add_edge("chat_reply", END)
    graph.add_edge("knowledge_reply", END)
    graph.add_edge("nutrition_reply", END)
    graph.add_edge("analysis_reply", END)
    graph.add_edge("multi_reply", END)
    graph.add_conditional_edges(
        "recommend_plans",
        _after_recommend,
        {"assemble_memory": "assemble_memory", "done": END},
    )
    graph.add_edge("assemble_memory", "draft_plan")
    graph.add_edge("draft_plan", "validate")
    graph.add_edge("validate", END)
    return graph.compile()


def get_chat_graph():
    """Build lazily so tests/reloads pick up node changes."""
    return build_chat_graph()


chat_graph = get_chat_graph()


def enable_langsmith() -> None:
    """Turn on LangSmith only when a key is configured. The local trace is always kept."""
    if not settings.langsmith_tracing or not settings.langsmith_api_key:
        return
    project = (settings.langsmith_project or "Gym_coach").strip().strip('"')
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_ENDPOINT"] = "https://api.smith.langchain.com"
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.strip().strip('"')
    os.environ["LANGSMITH_PROJECT"] = project
    # langsmith caches env lookups; a key set at request time would otherwise stay invisible
    from langsmith.utils import get_env_var

    get_env_var.cache_clear()


async def invoke_chat_graph(
    session: Session,
    *,
    user_text: str,
    draft_title: str | None,
    draft_items: list[Any],
    history: list[Any] | None = None,
    chat_mode: str = "coach",
    context_session_id: int | None = None,
    conversation_id: str | None = None,
    eval_mode: bool = False,
    shortcut: bool = False,
    intent_only: bool = False,
    search_mode: str = "off",
    search_fixture: list[dict[str, Any]] | None = None,
    stats_fixture: list[dict[str, Any]] | None = None,
    trace_tags: list[str] | None = None,
) -> ChatState:
    from app.brain.observability import trace_chat_turn
    from app.brain.replay_fixture import replay_capture_scope
    from app.tenancy import current_user_id

    enable_langsmith()
    token = _db.set(session)
    try:
        items = [
            item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
            for item in draft_items
        ]
        turns = [
            turn.model_dump(mode="json") if hasattr(turn, "model_dump") else dict(turn)
            for turn in (history or [])
        ]
        tags = list(trace_tags) if trace_tags else ["gym-coach", "eval" if eval_mode else "prod", chat_mode or "coach"]
        with replay_capture_scope() as replay_bag:
            with trace_chat_turn(
                user_text=user_text,
                chat_mode=chat_mode or "coach",
                eval_mode=eval_mode,
                user_id=current_user_id(),
                session_id=conversation_id,
                tags=tags,
            ) as lf_trace:
                result = await get_chat_graph().ainvoke(
                    {
                        "user_text": user_text,
                        "history": turns,
                        "draft_title": draft_title,
                        "draft_items": items,
                        "chat_mode": chat_mode or "coach",
                        "context_session_id": context_session_id,
                        "steps": [],
                        "eval_mode": eval_mode,
                        "shortcut": shortcut,
                        "intent_only": intent_only,
                        "search_mode": search_mode,
                        "search_fixture": list(search_fixture or []),
                        "stats_fixture": list(stats_fixture or []),
                    },
                    config={
                        "run_name": "gym_coach_chat",
                        "tags": ["gym-coach"],
                        "metadata": {
                            "user_text": user_text[:180],
                            "history_turns": len(turns),
                        },
                    },
                )
                lf_trace.set_output(
                    {
                        "route": result.get("route"),
                        "branch": (result.get("grounding") or {}).get("branch"),
                        "steps": [s.get("node") for s in (result.get("steps") or [])],
                    }
                )
                if lf_trace.trace_id:
                    result = {
                        **result,
                        "langfuse": {
                            "trace_id": lf_trace.trace_id,
                            "trace_url": lf_trace.trace_url,
                        },
                    }
                return {**result, "replay_capture": replay_bag.export()}
    finally:
        _db.reset(token)
        try:
            from app.brain.memory_context import clear_split_turns_request_cache

            clear_split_turns_request_cache()
        except Exception:  # noqa: BLE001
            pass

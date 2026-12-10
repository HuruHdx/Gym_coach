"""Chat agent graph.

rewrite_intent →
  coach_plan + not ready → clarify
  coach_plan + ready → assemble_memory → draft_plan → validate
  coach_chat → ground_knowledge → knowledge_reply（动作问答）或 chat_reply（采纳 / 记忆）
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
    # 仅 /eval/thread 的 short_circuit。单轮 /eval/qa 走真实路由，不再整段短路。
    shortcut: bool
    intent_only: bool
    search_mode: str
    search_fixture: list[dict[str, Any]]
    stats_fixture: list[dict[str, Any]]
    stats: dict[str, Any]
    langfuse: dict[str, Any]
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


def _pick_route(
    intent: Intent, has_draft: bool
) -> Literal["clarify", "plan", "chat", "nutrition", "recommend"]:
    params = intent.params or {}
    topic = params.get("topic")
    domain = params.get("domain")
    # 口头说采纳 / 开始训练：不新开课。真正采纳只在卡片按钮上。
    if params.get("adopt_hint"):
        return "chat"
    if topic == "plan":
        if domain == "nutrition":
            return "nutrition"
        if params.get("plan_kind") == "recommend_plan":
            return "recommend"
        if has_draft and is_draft_revision_safe(intent):
            return "plan"
        return "clarify" if needs_clarification(intent, has_draft=has_draft) else "plan"
    if topic in ("qa", "chitchat"):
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


def _is_macro_analysis_query(raw_text: str, intent: Intent) -> bool:
    """常规会话里针对多场/周期记录的宏观分析问句，按需路由至训练分析分支。"""
    params = intent.params or {}
    if params.get("topic") != "qa" or params.get("off_topic"):
        return False
    if params.get("focus_exercises"):
        return False
    cues = ("哪几场", "最近几场", "近几场", "这段时间练", "训练复盘", "周期总结", "这周练得怎么样", "本月练得怎么样")
    return any(cue in (raw_text or "") for cue in cues)


async def rewrite_intent_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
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
    if intent.params.get("session_minutes") is None:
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
    route = _pick_route(intent, has_draft=has_draft)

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
    elif _is_macro_analysis_query(raw_text, intent):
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
                    "following_next_block": follow["next_block_title"],
                },
            )
            route = "plan"

    formatted = format_intent_for_prompt(intent, profile=profile)

    # 复合意图（安全风险/弹响疑问 + 顺便排课）：先解释风险并确认痛感前提，不跳过风险直接盲排
    if route != "analysis" and intent.params.get("safety_precondition") and route in ("plan", "clarify"):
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
    if route == "plan" and named and not user_insists(raw_text, state.get("history"), named):
        route = "clarify"
        intent.params["injury_confirm"] = injury_confirm(
            injuries,
            named,
            intent.raw or state["user_text"],
            list(intent.params.get("focus_exercises") or []),
            state.get("draft_title"),
        )
    elif route == "plan":
        dismissal = ambiguous_injury_dismissal(raw_text, injuries, list(intent.muscles))
        if dismissal is not None:
            route = "clarify"
            intent.params["injury_confirm"] = dismissal
        elif (
            injuries
            and is_intensity_raise(raw_text)
            and not intent.params.get("intensity_demand")
        ):
            route = "clarify"
            intent.params["intensity_advice"] = intensity_advice(injuries)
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


async def recommend_plans_node(state: ChatState) -> dict[str, Any]:
    """荐模板：不进动作库 plan_loop / validate。

    空库或泛匹配失败时不反问用户，改走今日草稿兜底（有画像就直接排）。
    明确减脂目标但库无减脂/有氧/HIIT 模板时：输出思路短评 + 行动胶囊，不出 plan_recommend 卡、不兜底今日草稿。
    """
    started = time.perf_counter()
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
    )
    if isinstance(confirm, dict) and str(confirm.get("text") or "").strip():
        text = str(confirm["text"]).strip()
        options = list(confirm.get("suggestions") or [])
        suggestions = [{"label": o["label"], "prompt": o["prompt"]} for o in options if o.get("label") and o.get("prompt")]
        return {
            "suggestions": suggestions,
            "blocks": [{"kind": "text", "text": text}],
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
        allow_exercises = named if (named and user_insists(raw_text, state.get("history"), named)) else []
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


def _nutrition_soft_reply(profile: Any | None) -> str:
    """纯饮食计划占位：给热量/蛋白锚点与底线，坦诚精细食谱未上线。"""
    from app.services.nutrition_calc import (
        compute_profile_nutrition,
        nutrition_missing_fields,
    )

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
        tdee = int(nut["tdee"])
        # 本轮明确要饮食计划时，附带减脂常用维持量区间锚点（TDEE 扣 300～500）
        cut_low = max(int(nut["bmr"]), tdee - 500)
        cut_high = max(cut_low, tdee - 300)
        return (
            f"按你档案粗算：维持大约 **{tdee}kcal/天**；"
            f"减脂可先看 **{cut_low}～{cut_high}kcal** 这一档，"
            f"当前档案目标参考约 **{target_kcal}kcal**、蛋白约 **{protein_g}g**。\n\n"
            "先守两条实用底线就够用：\n"
            "1. 相对维持量温和缺口约 **300～500kcal**，别长期压太狠\n"
            "2. 蛋白尽量吃到约 **1.6～1.8g/kg**\n\n"
            "精细三餐食谱和饮食打卡还在开发中；训练这边我现在就能帮你安排。"
        )
    missing = nutrition_missing_fields(profile)
    miss_text = "、".join(missing) if missing else "性别、出生日期、身高、体重"
    return (
        "精细三餐食谱还没上线，不过减脂饮食可以先守两条底线：\n"
        "1. 相对维持量温和缺口约 **300～500kcal**\n"
        "2. 蛋白大约 **1.6～1.8g/kg** 体重\n\n"
        f"去档案补齐 **{miss_text}**，我就能按你的情况算出更准的每日热量和蛋白目标。"
        "训练这边我现在就能帮你安排。"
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


def _answer_from_records(hits: list[dict[str, Any]]) -> str:
    """有记录就用记录里的数。没有记录才说没有。"""
    parts: list[str] = []
    for hit in hits:
        weight = hit.get("last_weight")
        if weight is None or weight == "":
            continue
        name = str(hit.get("name") or "这个动作")
        if isinstance(weight, (int, float)):
            weight_text = f"{weight:g}"
        else:
            weight_text = str(weight)
        reps = hit.get("last_reps")
        if reps:
            parts.append(f"你上次{name}是{weight_text}公斤，{reps}次。")
        else:
            parts.append(f"你上次{name}是{weight_text}公斤。")
    if not parts:
        return "档案里没有可核对的历史重量记录。"
    return "".join(parts)


async def ground_knowledge_node(state: ChatState) -> dict[str, Any]:
    """chat 路由上的知识库 / 反问 / 搜索判定。排课和营养不进这里。"""
    started = time.perf_counter()
    from app.brain.knowledge import Grounding, ground_question

    intent = _intent(state.get("intent") or {})
    if intent.params.get("adopt_hint"):
        decided = Grounding(branch="adopt", reason="not_queried", queried=False, hit=False)
    elif intent.params.get("topic") == "chitchat":
        # 闲聊不查动作库、不调搜索，直接走 LLM 接话
        decided = Grounding(branch="llm", reason="chitchat", queried=False, hit=False)
    elif (
        _is_memory_question(state.get("user_text") or "")
        and not _is_progress_question(state.get("user_text") or "")
        and not _has_followup_question(state.get("user_text") or "")
    ):
        decided = Grounding(branch="memory", reason="not_queried", queried=False, hit=False)
    elif _is_memory_question(state.get("user_text") or "") and _has_followup_question(
        state.get("user_text") or ""
    ):
        # 查数/档案 + 追问建议（如「上次卧推多重，下次怎么调」「体重多少，适合练深蹲吗」）：
        # 走 knowledge 分支交模型把数字和建议一起答全，避免 ask 消歧或 memory 截断
        decided = Grounding(branch="knowledge", reason="memory_followup", queried=True, hit=False)
    else:
        decided = ground_question(state.get("user_text") or "", state.get("history"))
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
    question = state.get("user_text") or ""

    if branch == "adopt" or intent.params.get("adopt_hint"):
        has_draft = bool(state.get("draft_items"))
        text = _ADOPT_HINT_WITH_DRAFT if has_draft else _ADOPT_HINT_NO_DRAFT
        grounding["branch"] = "adopt"
        return _finish_reply(started, grounding, text)

    if branch == "memory":
        profile = get_current_profile(_session())
        if "体重" in question and "上次" not in question and profile is not None:
            if profile.weight_kg is None:
                text = "档案里还没填体重，记一笔后再问我。"
            else:
                text = f"你的体重是{profile.weight_kg:g}公斤。"
            return _finish_reply(
                started,
                grounding,
                text,
                profile_text=build_profile_summary(profile, session=_session()),
            )
        from app.brain.knowledge_reply import collect_training_stats

        _stats_text, stats = collect_training_stats(
            _session(),
            intent,
            question,
            stats_fixture=state.get("stats_fixture") or None,
        )
        text = _answer_from_records(stats.get("hits") or [])
        reply = _finish_reply(
            started,
            grounding,
            text,
            profile_text=build_profile_summary(profile, session=_session()),
        )
        reply["stats"] = stats
        return reply

    return _finish_reply(started, grounding, "可以说具体一点。")


async def nutrition_reply_node(state: ChatState) -> dict[str, Any]:
    started = time.perf_counter()
    profile = get_current_profile(_session())
    text = _nutrition_soft_reply(profile)
    chips = [dict(c) for c in _NUTRITION_TRAINING_CHIPS]
    blocks = [{"kind": "text", "text": text}]
    return {
        "blocks": blocks,
        "suggestions": chips,
        "grounding": {"branch": "nutrition", "suggestions": chips},
        **_step("nutrition_reply", started, text=text),
    }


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
    insist = user_insists(raw_text, state.get("history"), named)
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
    # 改草稿换掉不可用动作时，保留模型沿用的原标题，不要用排除项当标题。
    # 点名动作已被伤痛拿掉时，也不要把课名改成这个动作。
    if titled and not intent.params.get("exclude_exercises") and not title_matches_dropped(titled, dropped_names):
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
    if branch in ("adopt", "memory"):
        return "chat_reply"
    return "knowledge_reply"


def _route(
    state: ChatState,
) -> Literal["clarify", "plan", "chat", "nutrition", "recommend", "analysis", "eval_shortcut", "intent_only"]:
    if state.get("intent_only"):
        return "intent_only"
    route = state.get("route") or "plan"
    # 多轮评测显式 short_circuit 才回固定说明；单轮评测保持真实排课。
    if state.get("shortcut") and route in ("plan", "clarify", "nutrition", "recommend"):
        return "eval_shortcut"
    return route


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

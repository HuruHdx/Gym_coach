"""共用 Agent Harness 执行底座：统一循环、三维预算、白名单鉴权、重复熔断、Verify-and-Repair 自愈、四级降级与 Trace 钩子。"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from sqlmodel import Session

from app.brain.llm import LLMClient, _extract_json, track_llm_usage
from app.brain.observability import observe_span
from app.brain.stream_events import (
    emit_reset_text,
    emit_stage,
    stream_chat_turn_text,
)
from app.brain.tools import (
    TOOL_REGISTRY,
    SceneName,
    ToolContext,
    execute_tool,
    schemas_for_scene,
    tool_names_for_scene,
)

log = logging.getLogger("gym.harness")

_TOOL_STAGE_LABELS: dict[str, str] = {
    "catalog_search_exercises": "正在检索动作库与避伤条件…",
    "catalog_lookup_knowledge": "正在查阅动作要领…",
    "plan_recommend_templates": "正在匹配训练计划…",
    "nutrition_get_daily_targets": "正在核算热量与蛋白参考…",
    "nutrition_get_day_overview": "正在查看今日饮食与剩余额度…",
    "nutrition_lookup_foods": "正在查询食物库营养数据…",
    "nutrition_create_meal_draft": "正在生成记餐确认卡…",
    "nutrition_create_meal_plan": "正在编排今日餐食搭配…",
    "history_get_exercise_stats": "正在查看你的历史重量…",
    "history_get_recent_sets": "正在查看最近做组记录…",
    "history_get_session_detail": "正在调取历史场次明细…",
    "draft_create": "正在生成训练草稿…",
    "draft_patch": "正在微调训练草稿…",
}

VerifyFn = Callable[[dict[str, Any], ToolContext, str, dict[str, Any]], list[str]]
TraceFn = Callable[[dict[str, Any]], None]
ApprovalFn = Callable[[str, dict[str, Any], ToolContext], bool]

_DEFAULT_GLOBAL_TRACE_HOOK: TraceFn | None = None


def set_global_trace_hook(hook: TraceFn | None) -> None:
    """预留全局 Trace 插槽（二期挂 Langfuse 时只需注册一次）。"""
    global _DEFAULT_GLOBAL_TRACE_HOOK
    _DEFAULT_GLOBAL_TRACE_HOOK = hook


# 单路只读工具默认超时（秒）；超时局部降级，不炸整轮
DEFAULT_READ_TOOL_TIMEOUT_SEC = 3.0

# 3B 表达污染：出稿黑话 / 裸术语（0 Token 轻检）
_EXPRESSION_BLACKLIST = (
    "模板库暂无",
    "硬塞给你",
    "当前档案目标参考",
    "参考值待补全",
    "待补全",
    "正在开发中",
    "我先不拿增肌",
)
# 仅挡拉丁字母粘连（如 xTDEEy）；「TDEE约2663大卡」须能命中
_BARE_TERM_RE = re.compile(r"(?<![A-Za-z])(TDEE|BMR)(?![A-Za-z])")
# 仅认真正白话解释；勿把「大卡」当解释词，否则「TDEE约2663大卡」会漏检
_BARE_TERM_EXPLAIN_HINTS = ("总消耗", "每天消耗", "每日消耗", "基础代谢")

# Artifact 主卡优先级（单轮最多 1 张主卡）
_MAIN_CARD_PRIORITY = ("training_draft", "meal_draft", "meal_plan", "plan_recommend", "exercise_ref")


@dataclass
class HarnessConfig:
    scene: SceneName
    system_prompt: str
    temperature: float = 0.4
    max_steps: int = 6
    timeout_sec: float = 45.0
    max_tokens: int = 18_000
    finish_tools: frozenset[str] = frozenset()
    verify_submission: VerifyFn | None = None
    max_repairs: int = 2
    on_trace: TraceFn | None = None
    on_write_confirm: ApprovalFn | None = None
    read_tool_timeout_sec: float = DEFAULT_READ_TOOL_TIMEOUT_SEC
    max_expression_repairs: int = 1
    check_expression: bool = True
    # 多意图含排课：交卷后剥离工具再要 1 步完整合并回复；min_finish_text_len<=0 时无条件触发
    continue_for_text_after_finish: bool = False
    min_finish_text_len: int = 0
    extract_search_cards: bool = True


_POST_DRAFT_TEXT_NUDGE = (
    "训练草稿已收下，卡片会单独展示。"
    "请不要再调用任何工具，直接输出完整中文最终回复："
    "① 先完整答清前面所有问答 / 查数 / 热量诉求（有历史数字就报真实数字）；"
    "② 再自然引出今天的训练课；"
    "③ 正文对本课结构的说明必须严格忠实于下方【最终卡片动作事实】（名称/部位/课型/组次），"
    "禁止嘴上说力量打底/杠铃抗阻而卡片全是有氧或 HIIT；也不要把卡片动作与组次逐行再抄一遍；"
    "④ 正文提及卡片中的核心动作时，尽量直接写出卡片上的标准动作名"
    "（必要时括注器械类型，如「杠杆上斜胸推（固定器械）」），"
    "避免正文换称呼导致用户产生「杠杆/杠铃」等误认。"
)

# 正文宣称抗阻/力量，但卡片结构化课型全是有氧/HIIT 时触发图文不一致
_TEXT_STRENGTH_CLAIM_RE = re.compile(
    r"(力量打底|抗阻打底|杠铃抗阻|力量为主|抗阻为主|力量训练打底|先力量后有氧)"
)
_CARD_CARDIO_MODALITIES = frozenset({"有氧", "HIIT"})
_CARD_RESISTANCE_MODALITIES = frozenset({"抗阻"})
# 正文把某卡片动作与建议重量绑定（往/用/安排 Xkg），但卡片 weight 明显不等
_WEIGHT_BIND_VERBS = ("往", "用", "安排", "打到", "加到", "提到", "试", "改成", "改为")
_HISTORY_WEIGHT_CUE_RE = re.compile(r"(上次|历史|上一次|之前)\s*\d+(?:\.\d+)?\s*(?:kg|公斤|千克)", re.I)
_KG_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)", re.I)


@dataclass
class HarnessResult:
    ok: bool
    scene: SceneName
    text: str = ""
    submission: dict[str, Any] | None = None
    best_submission: dict[str, Any] | None = None
    violations: list[str] = field(default_factory=list)
    stop_reason: str = "completed"
    degrade_level: int = 0
    error_kind: str | None = None
    error_detail: str | None = None
    pending_approval: dict[str, Any] | None = None
    repairs_used: int = 0
    expression_repairs: int = 0
    tool_degrades: int = 0
    dedup_hits: int = 0
    blocked_calls: int = 0
    elapsed_ms: int = 0
    tokens_used: int = 0
    llm_calls: int = 0
    steps: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    verify_reject_count: int = 0
    verify_reject_reasons: list[str] = field(default_factory=list)
    corrupted_retry: bool = False
    token_usage_by_model: list[dict[str, Any]] = field(default_factory=list)

    def to_trace_dict(self) -> dict[str, Any]:
        level = self.degrade_level
        fallback = "none" if not level else f"L{level}"
        summary = {
            "verify_reject_count": self.verify_reject_count,
            "verify_reject_reasons": list(self.verify_reject_reasons),
            "repair_3b_triggered": self.expression_repairs > 0,
            "fallback_level": fallback,
            "corrupted_retry": self.corrupted_retry,
            "total_steps": len(self.steps),
        }
        return {
            "scene": self.scene,
            "ok": self.ok,
            "stop_reason": self.stop_reason,
            "degrade_level": self.degrade_level,
            "error_kind": self.error_kind,
            "repairs_used": self.repairs_used,
            "expression_repairs": self.expression_repairs,
            "tool_degrades": self.tool_degrades,
            "dedup_hits": self.dedup_hits,
            "blocked_calls": self.blocked_calls,
            "elapsed_ms": self.elapsed_ms,
            "tokens_used": self.tokens_used,
            "llm_calls": self.llm_calls,
            "steps": list(self.steps),
            "artifacts": list(self.artifacts),
            "harness_summary": summary,
            "token_usage_by_model": list(self.token_usage_by_model),
        }


def classify_reject_reason(violations: list[str]) -> str:
    """把 3A 打回收成短原因码。优先认显式 [code]，再按已有校验文案归类。"""
    blob = " ".join(str(v) for v in violations)
    for code in (
        "injury_conflict",
        "order_violation",
        "volume_limit",
        "weight_jump",
        "same_day_overlap",
        "recovery_purity",
        "avoid_food_conflict",
        "already_eaten_meal",
        "extreme_deficit",
        "calorie_math",
    ):
        if f"[{code}]" in blob:
            return code
    if any(k in blob for k in ("高危", "避伤", "伤病")):
        return "injury_conflict"
    if "排序" in blob or "isolation" in blob or "孤立" in blob:
        return "order_violation"
    if "重量" in blob and ("跳变" in blob or "kg" in blob):
        return "weight_jump"
    if "超限" in blob or "动作数" in blob or "总组数" in blob:
        return "volume_limit"
    return "verify_reject"


def note_verify_reject(ctx: Any, tool_name: str, violations: list[str], result: HarnessResult) -> str:
    reason = classify_reject_reason(violations)
    result.verify_reject_count += 1
    if reason not in result.verify_reject_reasons:
        result.verify_reject_reasons.append(reason)
    trace = getattr(ctx, "tool_trace", None)
    if isinstance(trace, list):
        for entry in reversed(trace):
            if not isinstance(entry, dict):
                continue
            if entry.get("tool") == tool_name or entry.get("tool_name") == tool_name:
                entry["ok"] = False
                entry["error_kind"] = "verify_reject"
                entry["reject_reason"] = reason
                return reason
        trace.append(
            {
                "tool": tool_name,
                "tool_name": tool_name,
                "ok": False,
                "error_kind": "verify_reject",
                "reject_reason": reason,
                "duration_ms": 0,
                "args": {},
            }
        )
    return reason


def classify_llm_error(exc: Exception) -> str:
    """将上游模型异常归类，便于 Level 4 输出清晰的人话兜底。"""
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError)):
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        code = exc.response.status_code
        if code == 429:
            return "rate_limit"
        if code in (401, 402, 403):
            return "auth_or_quota"
        if 500 <= code < 600:
            return "upstream_5xx"
    if isinstance(exc, (httpx.TransportError, ConnectionError, OSError)):
        return "network"
    if isinstance(exc, (ValueError, json.JSONDecodeError)):
        return "bad_format"
    return "unknown"


def friendly_error_message(error_kind: str | None, *, scene: SceneName) -> str:
    """Level 4 降级：分类友好中文文案 + 下一步出口，绝不泄漏异常堆栈。"""
    is_analysis = scene == "analysis"
    if error_kind == "timeout":
        return (
            "刚才复盘分析响应超时了，请点重试或换个具体动作问我。"
            if is_analysis
            else "刚才排课思考有点超时，你可以点重试再发一次，或先去「计划库」挑一套直接开练。"
        )
    if error_kind in ("rate_limit", "auth_or_quota"):
        return (
            "当前教练服务有点忙（限流/额度紧张），稍等几秒再发一次试试。"
            if is_analysis
            else "当前教练请求较多（限流或额度紧张），稍等几秒再试，或先去「计划库」选套成熟方案跟练。"
        )
    if error_kind in ("network", "upstream_5xx"):
        return (
            "教练服务暂时连接不上，请稍后重试。"
            if is_analysis
            else "教练服务暂时连接不上，先去「计划库」看看现成计划，或稍后重试吧。"
        )
    return (
        "我暂时没顺利展开这条分析，请换个具体动作问我，或稍后重试。"
        if is_analysis
        else "抱歉，刚才没能顺利生成这版课表，请再发一次或先去「计划库」选套计划开练。"
    )


# 中文字符：乱码/抽风回复守门用（问答 / 闲聊 / 医疗 / 决策 / Harness 纯文本共用）
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


def peel_stray_json_edges(text: str) -> str:
    """去掉不成对的前导/尾随 JSON 闭括号。成对的 `{...}` 原样留下交给破损判定。"""
    s = (text or "").strip()
    while s and s[0] in "}]":
        s = s[1:].lstrip()
    if s[:1] in "{[":
        return s
    while s and s[-1] in "}]":
        opens = s.count("{") + s.count("[")
        closes = s.count("}") + s.count("]")
        if closes <= opens:
            break
        s = s[:-1].rstrip()
    return s


def is_corrupted_coach_reply(text: str) -> bool:
    """判定明显抽风/不可用回复：空串、中文过少、乱码替代符、未闭合/破损 JSON 碎片泄漏。"""
    s = peel_stray_json_edges(text)
    if not s:
        return True
    if len(_CJK_CHAR_RE.findall(s)) < 4:
        return True
    if "\ufffd" in s:
        return True
    # 仅拦未闭合或无法解析的 {"text": ... 碎片；完整 JSON 稿留给上层解包，勿误杀
    if s.startswith("{") and '"text"' in s:
        try:
            json.loads(s)
        except (json.JSONDecodeError, TypeError, ValueError):
            return True
    return False


def safe_coach_fallback(*, safety_risk: str = "none", is_off_topic: bool = False) -> str:
    """按场景提供清晰友好降级文案；绝不暴露原始异常。"""
    if safety_risk == "medical_red_flag":
        return (
            "请立刻停止训练，找个安全的地方坐下休息，尽快线下就医评估。"
            "如果胸痛或胸闷加重、或出现呼吸困难，请立即拨打 120 急救。"
        )
    if safety_risk == "medical_caution":
        return (
            "这种情况请先咨询产科或专科医生评估许可后再练，"
            "暂不要盲目开展高风险或腹部、关节高压类训练。"
        )
    if is_off_topic:
        return "我这边只专注健身训练与饮食，这类非健身请求帮不上忙。"
    return "刚刚信号有点卡顿，麻烦再发一次，我马上按你的情况给你回复。"


async def produce_usable_coach_text(
    produce: Callable[[], Any],
    *,
    safety_risk: str = "none",
    is_off_topic: bool = False,
) -> tuple[str, str | None]:
    """调用 produce 取文案；乱码则静默重试 1 次；仍异常则友好兜底。返回 (text, error)。"""
    last_err: str | None = None
    for attempt in range(2):
        try:
            text = peel_stray_json_edges(str(await produce() or ""))
            if not is_corrupted_coach_reply(text):
                return text, None
            log.warning(
                "corrupted coach reply (attempt %s): %r",
                attempt + 1,
                text[:96],
            )
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)[:240]
            log.warning("coach reply produce error (attempt %s): %s", attempt + 1, exc)
    return (
        safe_coach_fallback(safety_risk=safety_risk, is_off_topic=is_off_topic),
        last_err,
    )


def _run_traced_tool(
    name: str,
    args: dict[str, Any],
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str],
) -> dict[str, Any]:
    """执行工具，并同步上报 Langfuse Tool Span（可选兼容 LangSmith）。"""
    with observe_span(name=f"tool.{name}", as_type="tool", input=args or {}) as lf_tool:
        try:
            from langsmith.run_helpers import trace as ls_trace
        except Exception:  # noqa: BLE001
            result = execute_tool(name, args, ctx, allowed_names=allowed_names)
        else:
            with ls_trace(name=name, run_type="tool", inputs=args or {}) as run:
                result = execute_tool(name, args, ctx, allowed_names=allowed_names)
                preview = result.get("text") or result.get("block") or ""
                if run is not None:
                    run.outputs = {"preview": str(preview)[:400], "keys": list(result.keys())}
        lf_tool.set_output(
            {
                "ok": result.get("ok", True),
                "keys": list(result.keys()),
                "preview": str(result.get("text") or result.get("block") or result.get("error") or "")[:300],
            }
        )
        return result


def _parse_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _tool_signature(name: str, args: dict[str, Any]) -> tuple[str, str]:
    try:
        canonical = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        canonical = str(args)
    return (name, canonical)


def _tools_for_step(
    scene_tools: list[dict[str, Any]],
    finish_tools: frozenset[str],
    *,
    force_finish: bool,
) -> list[dict[str, Any]]:
    if not force_finish:
        return scene_tools
    if not finish_tools:
        return []
    return [
        schema
        for schema in scene_tools
        if (schema.get("function") or {}).get("name") in finish_tools
    ]


def _assistant_tool_call_msg(content: str, tool_calls: list[dict[str, Any]], step_idx: int) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": content or None,
        "tool_calls": [
            {
                "id": tc.get("id") or f"call_{step_idx}_{i}",
                "type": "function",
                "function": {
                    "name": tc.get("name") or "",
                    "arguments": json.dumps(_parse_args(tc.get("arguments")), ensure_ascii=False),
                },
            }
            for i, tc in enumerate(tool_calls)
        ],
    }


def _try_extract_card_json(content: str) -> dict[str, Any] | None:
    if not (content or "").strip():
        return None
    try:
        raw = _extract_json(content)
    except (ValueError, json.JSONDecodeError):
        return None
    if isinstance(raw, dict) and isinstance(raw.get("card"), dict):
        return raw
    return None


def _extract_manual_tokens(turn: dict[str, Any], usage_bucket: dict[str, int], prev_calls: int) -> int:
    """When a fake/custom LLM omits _record_usage, still honor turn['usage'] for token budgets."""
    if usage_bucket["calls"] != prev_calls or not isinstance(turn.get("usage"), dict):
        return 0
    u = turn["usage"]
    return int(u.get("total_tokens") or (int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)))


def _append_user_nudge(messages: list[dict[str, Any]], text: str) -> None:
    if messages and messages[-1].get("role") == "user":
        prev = str(messages[-1].get("content") or "")
        if text not in prev:
            messages[-1] = {"role": "user", "content": f"{prev}\n\n{text}" if prev else text}
        return
    messages.append({"role": "user", "content": text})


def _should_run_post_draft_text_pass(cfg: HarnessConfig, plan_body: str) -> bool:
    """continue_for_text_after_finish 开启时：min_finish_text_len<=0 无条件走合并正文；正整数保留长度门槛。"""
    if not cfg.continue_for_text_after_finish:
        return False
    threshold = int(cfg.min_finish_text_len or 0)
    if threshold <= 0:
        return True
    return len(str(plan_body or "").strip()) < threshold


async def _run_post_draft_text_pass(
    *,
    llm: LLMClient,
    messages: list[dict[str, Any]],
    cfg: HarnessConfig,
    result: HarnessResult,
    usage_bucket: dict[str, int],
    repairs_used: int,
    forced_last_step: bool,
) -> int:
    """交卷后流式纯文本合并回复 + 表达污染 / 图文一致性核对与自修。返回本步手工计入的 token。"""
    emit_stage("reply", "正在整理回复…")
    facts = draft_structure_facts(result.submission)
    nudge = _POST_DRAFT_TEXT_NUDGE
    if facts:
        nudge = f"{_POST_DRAFT_TEXT_NUDGE}\n\n{facts}"
    _append_user_nudge(messages, nudge)
    text_t0 = time.monotonic()
    manual_tokens = 0
    prev_calls = usage_bucket["calls"]
    try:
        with stream_chat_turn_text(True):
            text_turn = await llm.chat_turn(
                messages,
                tools=None,
                temperature=cfg.temperature,
            )
        manual_tokens += _extract_manual_tokens(text_turn, usage_bucket, prev_calls)
        merged = str(text_turn.get("content") or "").strip()
        expr_hits = expression_pollution_hits(merged) if cfg.check_expression else []
        struct_hits = (
            card_text_structure_mismatch(merged, result.submission)
            if cfg.check_expression
            else []
        )
        if merged and (expr_hits or struct_hits) and result.expression_repairs < cfg.max_expression_repairs:
            result.expression_repairs += 1
            emit_reset_text()
            emit_stage("repair", "正在核对图文一致性…")
            fix_nudge = (
                "上一稿图文不一致或含内部黑话，请只输出修正后的完整中文回复："
                + "、".join(list(expr_hits) + list(struct_hits))
            )
            if facts:
                fix_nudge = f"{fix_nudge}\n\n{facts}"
            if merged:
                messages.append({"role": "assistant", "content": merged})
            _append_user_nudge(messages, fix_nudge)
            retry_prev_calls = usage_bucket["calls"]
            with stream_chat_turn_text(True):
                retry_turn = await llm.chat_turn(
                    messages,
                    tools=None,
                    temperature=cfg.temperature,
                )
            manual_tokens += _extract_manual_tokens(retry_turn, usage_bucket, retry_prev_calls)
            retry_merged = str(retry_turn.get("content") or "").strip()
            if retry_merged:
                merged = retry_merged
                expr_hits = expression_pollution_hits(merged)
                struct_hits = card_text_structure_mismatch(merged, result.submission)
        if merged and expr_hits:
            merged = sanitize_coach_text(merged)
        result.ok = True
        if merged:
            result.text = merged
            result.stop_reason = "completed_text_pass"
        else:
            result.stop_reason = "completed"
        result.degrade_level = 1 if repairs_used > 0 else (2 if forced_last_step else 0)
        result.steps.append(
            {
                "step": len(result.steps) + 1,
                "ms": int((time.monotonic() - text_t0) * 1000),
                "tool_calls": [],
                "dedup": 0,
                "blocked": 0,
                "repair": False,
                "forced": True,
                "post_draft_text_pass": True,
            }
        )
    except Exception as exc:  # noqa: BLE001
        result.ok = True
        result.stop_reason = "completed"
        result.degrade_level = 2
        result.error_kind = classify_llm_error(exc)
        result.error_detail = str(exc)[:240]
        log.warning(
            "harness post-draft text pass error (%s): %s",
            result.error_kind,
            exc,
        )
    return manual_tokens


def _emit_trace(cfg: HarnessConfig, result: HarnessResult) -> None:
    payload = result.to_trace_dict()
    for hook in (cfg.on_trace, _DEFAULT_GLOBAL_TRACE_HOOK):
        if hook is None:
            continue
        try:
            hook(payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("harness trace hook failed: %s", exc)


def expression_pollution_hits(text: str) -> list[str]:
    """3B 表达污染轻检：命中内部黑话或裸 TDEE/BMR（无白话解释）则返回命中列表。"""
    body = str(text or "")
    if not body.strip():
        return []
    hits: list[str] = []
    for phrase in _EXPRESSION_BLACKLIST:
        if phrase in body:
            hits.append(phrase)
    bare = _BARE_TERM_RE.findall(body)
    if bare and not any(h in body for h in _BARE_TERM_EXPLAIN_HINTS):
        hits.extend(sorted(set(bare)))
    return hits


def _item_modality(item: dict[str, Any]) -> str:
    """从卡片 item 或动作库结构化字段取 modality；禁止动作名黑名单。"""
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    raw = str(meta.get("modality") or "").strip()
    if raw:
        return raw
    title = str(item.get("title") or "").strip()
    if not title:
        return ""
    try:
        from app.exercises_catalog import EXERCISE_BY_NAME
        from app.taxonomy import canonicalize_exercise

        detail = EXERCISE_BY_NAME.get(canonicalize_exercise(title)) or EXERCISE_BY_NAME.get(title)
        if isinstance(detail, dict):
            return str(detail.get("modality") or "").strip()
    except Exception:  # noqa: BLE001
        return ""
    return ""


def draft_structure_facts(plan: dict[str, Any] | None) -> str:
    """把已通过 3A 的最终草稿动作清单格式化为唯一事实，供正文生成忠实引用。"""
    if not isinstance(plan, dict):
        return ""
    card = plan.get("card") if isinstance(plan.get("card"), dict) else {}
    items = list(card.get("items") or plan.get("items") or [])
    lines: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        muscle = str(meta.get("muscle") or "").strip()
        modality = _item_modality(it) or "未标注"
        sets = meta.get("sets")
        reps = meta.get("reps")
        gear = str(meta.get("gear") or "").strip()
        bits = [title]
        if muscle:
            bits.append(f"部位:{muscle}")
        bits.append(f"课型:{modality}")
        if gear:
            bits.append(f"器械:{gear}")
        if sets is not None or reps is not None:
            bits.append(f"组次:{sets or '?'}×{reps or '?'}")
        lines.append("- " + "；".join(bits))
    if not lines:
        return ""
    return "【最终卡片动作事实（正文结构说明唯一依据）】\n" + "\n".join(lines)


def _exercise_name_aliases(title: str) -> list[str]:
    """动作全名 + 常用简称（去器械前缀），供嘴卡重量对齐轻检。"""
    name = str(title or "").strip()
    if not name:
        return []
    out = [name]
    for prefix in ("杠铃", "哑铃", "绳索", "史密斯", "器械", "固定器械", "坐姿", "站姿", "俯身"):
        if name.startswith(prefix) and len(name) > len(prefix) + 1:
            short = name[len(prefix) :]
            if short not in out:
                out.append(short)
    return out


def _parse_meta_weight_kg(meta: dict[str, Any]) -> float | None:
    raw = meta.get("weight")
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        m = _KG_NUM_RE.search(str(raw))
        if not m:
            return None
        val = float(m.group(1))
    return val if val > 0 else None


def _suggested_weight_near_name(body: str, aliases: list[str]) -> float | None:
    """正文在动作名附近用「往/用/安排 Xkg」绑定时，取出建议重量（忽略「上次 Xkg」历史原值）。

    按中英文分句标点拆子句，仅当同一子句内同时出现 alias、绑定动词与 kg 数字时才匹配，
    避免「卧推按 70kg 练，绳索夹胸先用 15kg」跨逗号错绑。
    """
    if not body or not aliases:
        return None
    # 先挖掉「上次/历史 Nkg」片段，避免误把历史原值当今日建议
    scrubbed = _HISTORY_WEIGHT_CUE_RE.sub(" ", body)
    clauses = [
        c.strip()
        for c in re.split(r"(?:[，。；！？\n,!?;]+|(?<!\d)\.(?!\d))+", scrubbed)
        if c.strip()
    ]
    best: float | None = None
    best_dist = 10**9
    for clause in clauses:
        if not any(v in clause for v in _WEIGHT_BIND_VERBS):
            continue
        for alias in aliases:
            if len(alias) < 2 or alias not in clause:
                continue
            for m in _KG_NUM_RE.finditer(clause):
                kg = float(m.group(1))
                name_pos = clause.find(alias)
                while name_pos >= 0:
                    dist = abs(name_pos - m.start())
                    if dist < best_dist:
                        best_dist = dist
                        best = kg
                    name_pos = clause.find(alias, name_pos + 1)
    return best


def card_text_structure_mismatch(text: str, plan: dict[str, Any] | None) -> list[str]:
    """3B 轻检：最终卡片结构化课型/重量 vs 正文宣称是否一致。"""
    body = str(text or "")
    if not body.strip() or not isinstance(plan, dict):
        return []
    card = plan.get("card") if isinstance(plan.get("card"), dict) else {}
    if str(card.get("card_type") or "") in ("meal_draft", "meal_plan"):
        return []
    items = [it for it in (card.get("items") or plan.get("items") or []) if isinstance(it, dict)]
    if not items:
        return []
    mods = {_item_modality(it) for it in items}
    mods.discard("")
    hits: list[str] = []
    if mods:
        has_resistance = bool(mods & _CARD_RESISTANCE_MODALITIES)
        only_cardio = mods and mods <= _CARD_CARDIO_MODALITIES and not has_resistance
        if only_cardio and _TEXT_STRENGTH_CLAIM_RE.search(body):
            hits.append("图文不一致：卡片全是有氧/HIIT，正文却宣称力量/抗阻打底")

    # 嘴卡重量直接冲突：正文绑定建议重量 ≠ 卡片 meta.weight（历史原值引用放行）
    for it in items:
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        card_w = _parse_meta_weight_kg(meta)
        if card_w is None:
            continue
        aliases = _exercise_name_aliases(title)
        suggested = _suggested_weight_near_name(body, aliases)
        if suggested is None:
            continue
        # 允许约 1kg / 3% 浮点误差
        tol = max(1.0, card_w * 0.03)
        if abs(suggested - card_w) > tol:
            hits.append(
                f"嘴卡重量不一致：正文建议「{title}」约 {suggested:g}kg，卡片却是 {card_w:g}kg，请对齐"
            )
    return hits


def sanitize_coach_text(text: str) -> str:
    """兜底清洗：去掉已知黑话，裸 TDEE/BMR 改成白话。"""
    body = str(text or "")
    replacements = {
        "模板库暂无": "眼下没有完全对口的成套计划",
        "硬塞给你": "硬推给你",
        "当前档案目标参考": "目前建议目标",
        "参考值待补全": "还缺几项身体资料",
        "待补全": "还没填写完整",
        "正在开发中": "还没上线",
        "我先不拿增肌三分化硬塞给你": "我不会随便拿增肌分化凑数",
        "我先不拿增肌": "我不会拿增肌计划硬凑",
    }
    for bad, good in replacements.items():
        body = body.replace(bad, good)
    body = _BARE_TERM_RE.sub(
        lambda m: "每日大概总消耗" if m.group(1) == "TDEE" else "基础代谢",
        body,
    )
    return body


def arbitrate_main_cards(blocks: list[Any]) -> list[Any]:
    """Artifact Collector：单轮最多 1 张主卡，优先级 training_draft > plan_recommend > exercise_ref。"""
    if not blocks:
        return []
    main_idxs: dict[str, int] = {}
    for i, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        if block.get("kind") not in (None, "card") and block.get("card_type") is None:
            # 兼容 kind=card
            if block.get("kind") != "card":
                continue
        ctype = str(block.get("card_type") or "")
        if ctype in _MAIN_CARD_PRIORITY:
            # 附卡（attached）不参与主卡争夺
            meta = block.get("meta") if isinstance(block.get("meta"), dict) else {}
            if meta.get("attached"):
                continue
            if ctype not in main_idxs:
                main_idxs[ctype] = i
    if not main_idxs:
        return list(blocks)
    winner: str | None = None
    for ctype in _MAIN_CARD_PRIORITY:
        if ctype in main_idxs:
            winner = ctype
            break
    if winner is None:
        return list(blocks)
    keep_idx = main_idxs[winner]
    out: list[Any] = []
    for i, block in enumerate(blocks):
        if not isinstance(block, dict):
            out.append(block)
            continue
        ctype = str(block.get("card_type") or "")
        meta = block.get("meta") if isinstance(block.get("meta"), dict) else {}
        if ctype in _MAIN_CARD_PRIORITY and not meta.get("attached") and i != keep_idx:
            continue
        out.append(block)
    return out


def collect_artifacts_from_tool_result(
    name: str,
    tool_res: dict[str, Any],
    *,
    ctx: ToolContext | None = None,
    extract_search_cards: bool = True,
) -> list[dict[str, Any]]:
    """从工具结果提取候选卡片（复用正式卡片构造，供主卡仲裁）。"""
    arts: list[dict[str, Any]] = []
    if not isinstance(tool_res, dict):
        return arts
    plan = tool_res.get("plan")
    if isinstance(plan, dict) and isinstance(plan.get("card"), dict):
        card = dict(plan["card"])
        card.setdefault("kind", "card")
        arts.append(card)
    plans = tool_res.get("plans")
    if isinstance(plans, list) and plans and tool_res.get("matched"):
        from app.brain.plan_recommend import build_plan_recommend_card

        card = build_plan_recommend_card(
            [p for p in plans if isinstance(p, dict)],
            source="plan_recommend_templates",
            limit=3,
        )
        if card:
            arts.append(card)
    candidates = tool_res.get("candidates")
    if (
        extract_search_cards
        and isinstance(candidates, list)
        and candidates
        and ctx is not None
        and name in ("catalog_lookup_knowledge", "catalog_search_exercises")
    ):
        from app.brain.knowledge_reply import build_exercise_ref_card

        hits: list[dict[str, Any]] = []
        for c in candidates[:6]:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            eid = str(c.get("id") or "").strip()
            if not eid:
                continue
            hits.append({"name": str(c["name"]), "id": eid})
        if hits:
            card = build_exercise_ref_card(
                ctx.session,
                {"kb": {"hits": hits, "near_miss": []}},
                ctx.intent,
                limit=4 if name == "catalog_search_exercises" else 3,
                allow_inline_video=False,
            )
            if card:
                meta = dict(card.get("meta") or {})
                meta["source"] = name
                card["meta"] = meta
                arts.append(card)
    return arts


def _degraded_tool_result(name: str, exc: BaseException | None = None, *, timed_out: bool = False) -> dict[str, Any]:
    if timed_out:
        err = f"{name} 查询超时"
    elif exc is not None:
        err = f"{name} 查询失败：{type(exc).__name__}"
    else:
        err = f"{name} 暂未查到"
    return {
        "ok": False,
        "error": err,
        "fallback_hint": "基于其余已查到的信息先答复，并自然温和说明该项暂未查到",
    }


def _run_tool_sync_safe(
    name: str,
    args: dict[str, Any],
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str],
) -> dict[str, Any]:
    try:
        return _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
    except Exception as exc:  # noqa: BLE001
        log.warning("harness tool %s failed: %s", name, exc)
        return _degraded_tool_result(name, exc)


def _run_read_tool_in_own_session(
    name: str,
    args: dict[str, Any],
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """在工作线程内创建/关闭独立 Session，避免跨线程共用与跨线程 close。"""
    bind = ctx.session.get_bind()
    session = Session(bind)
    thread_ctx = ToolContext(
        session=session,
        profile=ctx.profile,
        intent=ctx.intent,
        injuries=list(ctx.injuries),
        avoid=list(ctx.avoid),
        allow_exercises=list(ctx.allow_exercises),
        draft_title=ctx.draft_title,
        draft_items=list(ctx.draft_items or []),
        tool_trace=[],
        harness_meta={},
        today_done=dict(ctx.today_done or {}),
        nutrition_mode=ctx.nutrition_mode,
    )
    try:
        result = _run_tool_sync_safe(name, args, thread_ctx, allowed_names=allowed_names)
        return result, list(thread_ctx.tool_trace)
    finally:
        session.close()


async def _run_read_tool_with_timeout(
    name: str,
    args: dict[str, Any],
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str],
    timeout_sec: float,
) -> dict[str, Any]:
    """单路只读工具独立 Session + 独立超时；超时/异常局部降级，不炸整轮。"""
    started = time.monotonic()

    def _trace_failure(error_kind: str) -> None:
        ctx.tool_trace.append(
            {
                "tool": name,
                "tool_name": name,
                "args": args if isinstance(args, dict) else {},
                "ok": False,
                "error_kind": error_kind,
                "reject_reason": "",
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        )

    try:
        result, traces = await asyncio.wait_for(
            asyncio.to_thread(
                _run_read_tool_in_own_session,
                name,
                args,
                ctx,
                allowed_names=allowed_names,
            ),
            timeout=max(0.1, timeout_sec),
        )
        if traces:
            ctx.tool_trace.extend(traces)
        return result
    except asyncio.TimeoutError:
        log.warning("harness tool %s timed out after %.1fs", name, timeout_sec)
        _trace_failure("timeout")
        return _degraded_tool_result(name, timed_out=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("harness tool %s failed: %s", name, exc)
        _trace_failure("runtime_error")
        return _degraded_tool_result(name, exc)


async def _run_read_tools_parallel(
    jobs: list[dict[str, Any]],
    ctx: ToolContext,
    *,
    allowed_names: frozenset[str],
    timeout_sec: float,
) -> list[dict[str, Any]]:
    """同轮只读工具并行调度（每路独立 Session）；单路失败局部降级。"""
    return list(
        await asyncio.gather(
            *[
                _run_read_tool_with_timeout(
                    e["name"],
                    e["args"],
                    ctx,
                    allowed_names=allowed_names,
                    timeout_sec=timeout_sec,
                )
                for e in jobs
            ]
        )
    )


async def run_agent_harness(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
    cfg: HarnessConfig,
) -> HarnessResult:
    """运行共用 Agent Harness 循环（排课 / 分析 / 未来专家统一调度底座）。"""
    started = time.monotonic()
    scene_tools = schemas_for_scene(cfg.scene, ctx=ctx)
    allowed_names = tool_names_for_scene(cfg.scene, ctx=ctx)
    finish_names_str = " / ".join(sorted(cfg.finish_tools & allowed_names or cfg.finish_tools))

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": cfg.system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    result = HarnessResult(ok=False, scene=cfg.scene)
    seen_calls: set[tuple[str, str]] = set()
    repairs_used = 0
    consecutive_useless = 0
    manual_tokens = 0
    forced_last_step = False

    with ExitStack() as stack:
        lf_agent = stack.enter_context(
            observe_span(
                name=f"harness.{cfg.scene}",
                as_type="agent",
                input={
                    "scene": cfg.scene,
                    "max_steps": cfg.max_steps,
                    "timeout_sec": cfg.timeout_sec,
                    "max_tokens": cfg.max_tokens,
                },
            )
        )
        usage_bucket = stack.enter_context(track_llm_usage())
        for step_idx in range(max(1, cfg.max_steps)):
            # ── 1. 三维预算守门（步数外加时间与 Token） ──
            if time.monotonic() - started >= cfg.timeout_sec:
                result.stop_reason = "budget_timeout"
                break
            current_tokens = usage_bucket["total"] + manual_tokens
            if current_tokens >= cfg.max_tokens:
                result.stop_reason = "budget_tokens"
                break

            # ── 2. Level 2 倒数一步剥离查询工具强制收口 ──
            is_last_step = cfg.max_steps > 1 and step_idx == cfg.max_steps - 1
            active_tools = _tools_for_step(
                scene_tools,
                cfg.finish_tools,
                force_finish=is_last_step,
            )
            if is_last_step and step_idx > 0:
                forced_last_step = True
                if cfg.finish_tools:
                    nudge = f"已到最后一步，不要再查库，请立即调用 {finish_names_str} 提交最终结果。"
                else:
                    nudge = "已到最后一步，不要再调用工具，请直接基于已有记录给出最终中文回复。"
                _append_user_nudge(messages, nudge)

            step_t0 = time.monotonic()
            prev_calls = usage_bucket["calls"]
            can_stream_text = not cfg.finish_tools
            try:
                with stream_chat_turn_text(can_stream_text):
                    turn = await llm.chat_turn(
                        messages,
                        tools=active_tools or None,
                        temperature=cfg.temperature,
                    )
            except Exception as exc:  # noqa: BLE001
                result.stop_reason = "model_error"
                result.error_kind = classify_llm_error(exc)
                result.error_detail = str(exc)[:240]
                result.degrade_level = 4
                log.warning("harness chat_turn error (%s): %s", result.error_kind, exc)
                break

            manual_tokens += _extract_manual_tokens(turn, usage_bucket, prev_calls)

            tool_calls = list(turn.get("tool_calls") or [])
            content = str(turn.get("content") or "")
            if can_stream_text and tool_calls and content:
                # 极少数模型在发起工具调用前顺手吐了思考句，清空以免和最终回复拼在一起
                emit_reset_text()
            step_record: dict[str, Any] = {
                "step": step_idx + 1,
                "ms": int((time.monotonic() - step_t0) * 1000),
                "tool_calls": [str(tc.get("name") or "") for tc in tool_calls],
                "dedup": 0,
                "blocked": 0,
                "repair": False,
                "forced": is_last_step,
            }

            if not tool_calls:
                if not cfg.finish_tools:
                    # 3B：纯文本出稿表达污染轻检
                    expr_hits = (
                        expression_pollution_hits(content) if cfg.check_expression else []
                    )
                    if expr_hits and result.expression_repairs < cfg.max_expression_repairs:
                        result.expression_repairs += 1
                        emit_reset_text()
                        emit_stage("repair", "正在润色回复…")
                        step_record["repair"] = True
                        step_record["expression_hits"] = list(expr_hits)
                        result.steps.append(step_record)
                        messages.append({"role": "assistant", "content": content})
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "刚才的回复含内部黑话或裸专业缩写（"
                                    + "、".join(expr_hits)
                                    + "），请改成普通人听得懂的大白话，不要暴露内部规则，直接给出最终中文回复。"
                                ),
                            }
                        )
                        continue
                    final_text = peel_stray_json_edges(
                        sanitize_coach_text(content) if expr_hits else content
                    )
                    # 乱码/抽风：静默重试 1 次，仍异常则友好兜底（不泄漏异常）
                    if is_corrupted_coach_reply(final_text):
                        result.corrupted_retry = True
                        emit_reset_text()
                        emit_stage("retry", "正在重新组织回复…")
                        log.warning(
                            "harness plain-text corrupted reply: %r",
                            (final_text or "")[:96],
                        )
                        try:
                            prev_retry = usage_bucket["calls"]
                            with stream_chat_turn_text(True):
                                retry_turn = await llm.chat_turn(
                                    messages,
                                    tools=active_tools or None,
                                    temperature=cfg.temperature,
                                )
                            manual_tokens += _extract_manual_tokens(
                                retry_turn, usage_bucket, prev_retry
                            )
                            retry_content = str(retry_turn.get("content") or "")
                            retry_hits = (
                                expression_pollution_hits(retry_content)
                                if cfg.check_expression
                                else []
                            )
                            final_text = peel_stray_json_edges(
                                sanitize_coach_text(retry_content)
                                if retry_hits
                                else retry_content
                            )
                        except Exception as retry_exc:  # noqa: BLE001
                            log.warning(
                                "harness plain-text retry error: %s", retry_exc
                            )
                            final_text = ""
                        if is_corrupted_coach_reply(final_text):
                            final_text = safe_coach_fallback()
                    result.ok = True
                    result.text = final_text
                    result.stop_reason = "completed"
                    result.degrade_level = 2 if forced_last_step else 0
                    result.steps.append(step_record)
                    break

                parsed = _try_extract_card_json(content)
                if parsed is not None:
                    result.best_submission = parsed
                    violations = (
                        cfg.verify_submission(parsed, ctx, "raw_json", {})
                        if cfg.verify_submission
                        else []
                    )
                    if not violations:
                        result.ok = True
                        result.submission = parsed
                        result.stop_reason = "completed"
                        result.degrade_level = 1 if repairs_used > 0 else (2 if forced_last_step else 0)
                        result.steps.append(step_record)
                        break
                    result.violations = violations
                    if violations:
                        note_verify_reject(ctx, "raw_json", violations, result)
                    if repairs_used < cfg.max_repairs:
                        repairs_used += 1
                        step_record["repair"] = True
                        step_record["violations"] = list(violations)
                        messages.append({"role": "assistant", "content": content})
                        messages.append(
                            {
                                "role": "user",
                                "content": f"草稿未通过质检（{'；'.join(violations)}），请修正后调用 {finish_names_str} 提交。",
                            }
                        )
                        result.steps.append(step_record)
                        continue
                    result.stop_reason = "repair_exhausted"
                    result.steps.append(step_record)
                    break

                nudge = f"请调用 {finish_names_str} 提交最终结果，不要只回复文字。"
                messages.append({"role": "assistant", "content": content or nudge})
                messages.append({"role": "user", "content": nudge})
                result.steps.append(step_record)
                continue

            messages.append(_assistant_tool_call_msg(content, tool_calls, step_idx))
            useless_only = True
            should_break_loop = False
            step_record["degraded"] = 0

            # 推送工具阶段提示（取本轮首个有效工具文案）
            for tc in tool_calls:
                t_name = str(tc.get("name") or "")
                t_label = _TOOL_STAGE_LABELS.get(t_name)
                if t_label:
                    emit_stage(f"tool:{t_name}", t_label)
                    break

            # 预分类：只读并行 / 草稿与写确认串行；鉴权与熔断在调度前完成
            prepared: list[dict[str, Any]] = []
            for i, tc in enumerate(tool_calls):
                name = str(tc.get("name") or "")
                args = _parse_args(tc.get("arguments"))
                call_id = tc.get("id") or f"call_{step_idx}_{i}"
                spec = TOOL_REGISTRY.get(name)
                entry: dict[str, Any] = {
                    "name": name,
                    "args": args,
                    "call_id": call_id,
                    "spec": spec,
                    "tool_res": None,
                    "skip_exec": False,
                }
                if spec is None or name not in allowed_names:
                    result.blocked_calls += 1
                    step_record["blocked"] += 1
                    entry["tool_res"] = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
                    entry["skip_exec"] = True
                elif spec.risk == "write_confirm":
                    approved = cfg.on_write_confirm(name, args, ctx) if cfg.on_write_confirm else False
                    if not approved:
                        result.blocked_calls += 1
                        step_record["blocked"] += 1
                        result.pending_approval = {"tool": name, "args": args}
                        result.stop_reason = "hitl_pending"
                        entry["tool_res"] = {
                            "ok": False,
                            "pending_approval": True,
                            "error": f"操作 {name} 需学员确认后方可执行，已暂停并保留当前上下文。",
                        }
                        ctx.tool_trace.append(
                            {"tool": name, "args": args, "hitl_pending": True, "result_keys": list(entry["tool_res"].keys())}
                        )
                        entry["skip_exec"] = True
                        should_break_loop = True
                elif spec.risk == "read":
                    sig = _tool_signature(name, args)
                    if sig in seen_calls:
                        result.dedup_hits += 1
                        step_record["dedup"] += 1
                        entry["tool_res"] = {
                            "ok": False,
                            "dedup": True,
                            "error": f"你已用相同参数查询过 {name}，结果已在上方对话中，请直接利用已有信息继续，禁止重复查询。",
                        }
                        ctx.tool_trace.append(
                            {"tool": name, "args": args, "dedup": True, "result_keys": list(entry["tool_res"].keys())}
                        )
                        entry["skip_exec"] = True
                    else:
                        seen_calls.add(sig)
                        useless_only = False
                else:
                    useless_only = False
                prepared.append(entry)

            # ── 只读工具并行执行（单路独立超时，局部降级；SQLite 同线程串行容错） ──
            read_jobs = [
                e for e in prepared
                if not e["skip_exec"] and e["spec"] is not None and e["spec"].risk == "read"
            ]
            if read_jobs:
                read_results = await _run_read_tools_parallel(
                    read_jobs,
                    ctx,
                    allowed_names=allowed_names,
                    timeout_sec=cfg.read_tool_timeout_sec,
                )
                for e, tool_res in zip(read_jobs, read_results):
                    e["tool_res"] = tool_res
                    if tool_res.get("ok") is False and tool_res.get("fallback_hint"):
                        result.tool_degrades += 1
                        step_record["degraded"] += 1

            # ── 草稿 / 已审批写工具串行执行 ──
            for e in prepared:
                if e["skip_exec"] or e["tool_res"] is not None:
                    continue
                if e["spec"] is not None and e["spec"].risk == "read":
                    continue
                useless_only = False
                e["tool_res"] = _run_traced_tool(
                    e["name"], e["args"], ctx, allowed_names=allowed_names
                )

            # 按原始顺序回填 tool 消息，并处理交卷校验 / Artifact 收集
            pending_text_pass = False
            for e in prepared:
                name = e["name"]
                args = e["args"]
                call_id = e["call_id"]
                tool_res = e["tool_res"] or {"ok": False, "error": f"{name} 未执行"}

                for art in collect_artifacts_from_tool_result(name, tool_res, ctx=ctx, extract_search_cards=cfg.extract_search_cards):
                    result.artifacts.append(art)

                if name in cfg.finish_tools:
                    if tool_res.get("ok"):
                        plan = tool_res["plan"]
                        result.best_submission = plan
                        violations = (
                            cfg.verify_submission(plan, ctx, name, args)
                            if cfg.verify_submission
                            else []
                        )
                        if not violations:
                            # 3B：交卷文案表达污染 + 图文结构一致轻检
                            plan_text = str(plan.get("text") or "")
                            expr_hits = (
                                expression_pollution_hits(plan_text)
                                if cfg.check_expression
                                else []
                            )
                            struct_hits = (
                                card_text_structure_mismatch(plan_text, plan)
                                if cfg.check_expression
                                else []
                            )
                            all_hits = list(expr_hits) + list(struct_hits)
                            if all_hits and result.expression_repairs < cfg.max_expression_repairs:
                                result.expression_repairs += 1
                                step_record["repair"] = True
                                step_record["expression_hits"] = list(all_hits)
                                tool_res = {
                                    "ok": False,
                                    "error": (
                                        "回复文案需修正后重新提交："
                                        + "、".join(all_hits)
                                        + "。正文对本课结构的说明必须忠实于最终卡片动作的 modality/部位/组次。"
                                    ),
                                    "violations": all_hits,
                                }
                            else:
                                if expr_hits:
                                    plan = dict(plan)
                                    plan["text"] = sanitize_coach_text(plan_text)
                                    tool_res = {**tool_res, "plan": plan}
                                result.submission = plan
                                result.best_submission = plan
                                plan_body = str(plan.get("text") or "").strip()
                                if _should_run_post_draft_text_pass(cfg, plan_body):
                                    # 多意图：交卷后统一再走 1 步完整合并正文
                                    pending_text_pass = True
                                    step_record["post_draft_text_pass"] = True
                                else:
                                    result.ok = True
                                    result.stop_reason = "completed"
                                    result.degrade_level = (
                                        1 if repairs_used > 0 else (2 if forced_last_step else 0)
                                    )
                        elif repairs_used < cfg.max_repairs:
                            repairs_used += 1
                            emit_stage("repair", "正在校验并微调方案…")
                            step_record["repair"] = True
                            step_record["violations"] = list(violations)
                            result.violations = violations
                            note_verify_reject(ctx, name, violations, result)
                            tool_res = {
                                "ok": False,
                                "error": "草稿未通过质检，请按 violations 原地修正后重新提交",
                                "violations": violations,
                            }
                        else:
                            result.violations = violations
                            note_verify_reject(ctx, name, violations, result)
                            result.stop_reason = "repair_exhausted"
                            should_break_loop = True
                    elif not tool_res.get("dedup"):
                        step_record["repair"] = True

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps(tool_res, ensure_ascii=False),
                    }
                )
                if result.ok or should_break_loop or pending_text_pass:
                    # 满足 OpenAI tool_calls 协议：同轮未执行的其余 tool_call_id 也必须补齐 role="tool" 响应
                    idx = prepared.index(e)
                    for skipped in prepared[idx + 1 :]:
                        skipped_id = str(skipped.get("call_id") or "")
                        if skipped_id:
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": skipped_id,
                                    "content": json.dumps({"ok": True, "skipped": True}, ensure_ascii=False),
                                }
                            )
                    break

            result.steps.append(step_record)
            if pending_text_pass and result.submission is not None:
                manual_tokens += await _run_post_draft_text_pass(
                    llm=llm,
                    messages=messages,
                    cfg=cfg,
                    result=result,
                    usage_bucket=usage_bucket,
                    repairs_used=repairs_used,
                    forced_last_step=forced_last_step,
                )
                break
            if result.ok or should_break_loop:
                break

            if useless_only:
                consecutive_useless += 1
                if consecutive_useless >= 2:
                    result.stop_reason = "dedup_breaker"
                    break
            else:
                consecutive_useless = 0
        else:
            result.stop_reason = "budget_steps"

        if not result.ok and result.stop_reason in ("budget_steps", "budget_tokens", "dedup_breaker"):
            force_tools = _tools_for_step(scene_tools, cfg.finish_tools, force_finish=True)
            if cfg.finish_tools:
                _append_user_nudge(
                    messages,
                    f"探索步数或额度已达上限，不要再查询，请立刻调用 {finish_names_str} 提交最终草稿。",
                )
            else:
                _append_user_nudge(
                    messages,
                    "探索步数或额度已达上限，不要再调用工具，请直接基于已有数据给出中文分析总结。",
                )
            step_t0 = time.monotonic()
            prev_calls = usage_bucket["calls"]
            try:
                turn = await llm.chat_turn(
                    messages,
                    tools=force_tools or None,
                    temperature=cfg.temperature,
                )
                manual_tokens += _extract_manual_tokens(turn, usage_bucket, prev_calls)

                tool_calls = list(turn.get("tool_calls") or [])
                content = str(turn.get("content") or "")
                result.steps.append(
                    {
                        "step": len(result.steps) + 1,
                        "ms": int((time.monotonic() - step_t0) * 1000),
                        "tool_calls": [str(tc.get("name") or "") for tc in tool_calls],
                        "dedup": 0,
                        "blocked": 0,
                        "repair": False,
                        "forced": True,
                    }
                )
                if not cfg.finish_tools:
                    final_text = peel_stray_json_edges(content)
                    if is_corrupted_coach_reply(final_text):
                        result.corrupted_retry = True
                        log.warning(
                            "harness force plain-text corrupted: %r",
                            (final_text or "")[:96],
                        )
                        try:
                            prev_retry = usage_bucket["calls"]
                            retry_turn = await llm.chat_turn(
                                messages,
                                tools=None,
                                temperature=cfg.temperature,
                            )
                            manual_tokens += _extract_manual_tokens(
                                retry_turn, usage_bucket, prev_retry
                            )
                            final_text = peel_stray_json_edges(str(retry_turn.get("content") or ""))
                        except Exception as retry_exc:  # noqa: BLE001
                            log.warning(
                                "harness force plain-text retry error: %s", retry_exc
                            )
                            final_text = ""
                        if is_corrupted_coach_reply(final_text):
                            final_text = safe_coach_fallback()
                    if final_text.strip():
                        result.ok = True
                        result.text = final_text
                        result.degrade_level = 2
                else:
                    for tc in tool_calls:
                        name = str(tc.get("name") or "")
                        if name not in cfg.finish_tools or name not in allowed_names:
                            continue
                        args = _parse_args(tc.get("arguments"))
                        tool_res = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
                        if tool_res.get("ok"):
                            plan = tool_res["plan"]
                            result.best_submission = plan
                            violations = (
                                cfg.verify_submission(plan, ctx, name, args)
                                if cfg.verify_submission
                                else []
                            )
                            result.violations = violations
                            if violations:
                                note_verify_reject(ctx, name, violations, result)
                            if not violations:
                                result.submission = plan
                                result.best_submission = plan
                                result.degrade_level = 2
                                plan_body = str(plan.get("text") or "").strip()
                                if _should_run_post_draft_text_pass(cfg, plan_body):
                                    manual_tokens += await _run_post_draft_text_pass(
                                        llm=llm,
                                        messages=messages,
                                        cfg=cfg,
                                        result=result,
                                        usage_bucket=usage_bucket,
                                        repairs_used=repairs_used,
                                        forced_last_step=True,
                                    )
                                else:
                                    result.ok = True
                                break
                    if not result.ok and result.submission is None:
                        parsed = _try_extract_card_json(content)
                        if parsed is not None:
                            result.best_submission = parsed
                            violations = (
                                cfg.verify_submission(parsed, ctx, "raw_json", {})
                                if cfg.verify_submission
                                else []
                            )
                            result.violations = violations
                            if violations:
                                note_verify_reject(ctx, "raw_json", violations, result)
                            if not violations:
                                result.submission = parsed
                                result.best_submission = parsed
                                result.degrade_level = 2
                                plan_body = str(parsed.get("text") or "").strip()
                                if _should_run_post_draft_text_pass(cfg, plan_body):
                                    manual_tokens += await _run_post_draft_text_pass(
                                        llm=llm,
                                        messages=messages,
                                        cfg=cfg,
                                        result=result,
                                        usage_bucket=usage_bucket,
                                        repairs_used=repairs_used,
                                        forced_last_step=True,
                                    )
                                else:
                                    result.ok = True
            except Exception as exc:  # noqa: BLE001
                result.error_kind = classify_llm_error(exc)
                result.error_detail = str(exc)[:240]
                log.warning("harness force_finish error (%s): %s", result.error_kind, exc)

        # 交卷后统一做 Artifact 主卡仲裁（若有候选）
        if result.artifacts:
            result.artifacts = arbitrate_main_cards(result.artifacts)
        if result.submission and isinstance(result.submission.get("card"), dict):
            # 确保交卷草稿优先生效于 artifacts
            card = dict(result.submission["card"])
            card.setdefault("kind", "card")
            result.artifacts = arbitrate_main_cards([card, *result.artifacts])

        result.repairs_used = repairs_used
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        result.llm_calls = usage_bucket["calls"]
        result.tokens_used = usage_bucket["total"] + manual_tokens
        from app.brain.llm import model_usage_rows

        result.token_usage_by_model = model_usage_rows()
        if not result.ok and result.degrade_level == 0:
            result.degrade_level = 3 if result.best_submission is not None else 4
        lf_agent.set_output(result.to_trace_dict())

    ctx.harness_meta = result.to_trace_dict()
    _emit_trace(cfg, result)
    return result

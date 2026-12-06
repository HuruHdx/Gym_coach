"""共用 Agent Harness 执行底座：统一循环、三维预算、白名单鉴权、重复熔断、Verify-and-Repair 自愈、四级降级与 Trace 钩子。"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from app.brain.llm import LLMClient, _extract_json, track_llm_usage
from app.brain.observability import observe_span
from app.brain.tools import (
    TOOL_REGISTRY,
    SceneName,
    ToolContext,
    execute_tool,
    schemas_for_scene,
    tool_names_for_scene,
)

log = logging.getLogger("gym.harness")

VerifyFn = Callable[[dict[str, Any], ToolContext, str, dict[str, Any]], list[str]]
TraceFn = Callable[[dict[str, Any]], None]
ApprovalFn = Callable[[str, dict[str, Any], ToolContext], bool]

_DEFAULT_GLOBAL_TRACE_HOOK: TraceFn | None = None


def set_global_trace_hook(hook: TraceFn | None) -> None:
    """预留全局 Trace 插槽（二期挂 Langfuse 时只需注册一次）。"""
    global _DEFAULT_GLOBAL_TRACE_HOOK
    _DEFAULT_GLOBAL_TRACE_HOOK = hook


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
    dedup_hits: int = 0
    blocked_calls: int = 0
    elapsed_ms: int = 0
    tokens_used: int = 0
    llm_calls: int = 0
    steps: list[dict[str, Any]] = field(default_factory=list)

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "scene": self.scene,
            "ok": self.ok,
            "stop_reason": self.stop_reason,
            "degrade_level": self.degrade_level,
            "error_kind": self.error_kind,
            "repairs_used": self.repairs_used,
            "dedup_hits": self.dedup_hits,
            "blocked_calls": self.blocked_calls,
            "elapsed_ms": self.elapsed_ms,
            "tokens_used": self.tokens_used,
            "llm_calls": self.llm_calls,
            "steps": list(self.steps),
        }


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


def _emit_trace(cfg: HarnessConfig, result: HarnessResult) -> None:
    payload = result.to_trace_dict()
    for hook in (cfg.on_trace, _DEFAULT_GLOBAL_TRACE_HOOK):
        if hook is None:
            continue
        try:
            hook(payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("harness trace hook failed: %s", exc)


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
            try:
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
                    result.ok = True
                    result.text = content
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

            for i, tc in enumerate(tool_calls):
                name = str(tc.get("name") or "")
                args = _parse_args(tc.get("arguments"))
                call_id = tc.get("id") or f"call_{step_idx}_{i}"
                spec = TOOL_REGISTRY.get(name)

                # ── 护栏 1：物理白名单鉴权 + 风险分级（预留 Lv3 HITL） ──
                if spec is None or name not in allowed_names:
                    result.blocked_calls += 1
                    step_record["blocked"] += 1
                    tool_res = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
                elif spec.risk == "write_confirm":
                    approved = cfg.on_write_confirm(name, args, ctx) if cfg.on_write_confirm else False
                    if not approved:
                        result.blocked_calls += 1
                        step_record["blocked"] += 1
                        result.pending_approval = {"tool": name, "args": args}
                        result.stop_reason = "hitl_pending"
                        tool_res = {
                            "ok": False,
                            "pending_approval": True,
                            "error": f"操作 {name} 需学员确认后方可执行，已暂停并保留当前上下文。",
                        }
                        ctx.tool_trace.append({"tool": name, "args": args, "hitl_pending": True, "result_keys": list(tool_res.keys())})
                        should_break_loop = True
                    else:
                        useless_only = False
                        tool_res = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
                else:
                    # ── 护栏 2：重复调用熔断（仅对 read 工具生效） ──
                    sig = _tool_signature(name, args)
                    if spec.risk == "read" and sig in seen_calls:
                        result.dedup_hits += 1
                        step_record["dedup"] += 1
                        tool_res = {
                            "ok": False,
                            "dedup": True,
                            "error": f"你已用相同参数查询过 {name}，结果已在上方对话中，请直接利用已有信息继续，禁止重复查询。",
                        }
                        ctx.tool_trace.append({"tool": name, "args": args, "dedup": True, "result_keys": list(tool_res.keys())})
                    else:
                        if spec.risk == "read":
                            seen_calls.add(sig)
                        useless_only = False
                        tool_res = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)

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
                            result.ok = True
                            result.submission = plan
                            result.stop_reason = "completed"
                            result.degrade_level = 1 if repairs_used > 0 else (2 if forced_last_step else 0)
                        elif repairs_used < cfg.max_repairs:
                            repairs_used += 1
                            step_record["repair"] = True
                            step_record["violations"] = list(violations)
                            result.violations = violations
                            tool_res = {
                                "ok": False,
                                "error": "草稿未通过质检，请按 violations 原地修正后重新提交",
                                "violations": violations,
                            }
                        else:
                            result.violations = violations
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
                if result.ok or should_break_loop:
                    break

            result.steps.append(step_record)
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
                    if content.strip():
                        result.ok = True
                        result.text = content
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
                            if not violations:
                                result.ok = True
                                result.submission = plan
                                result.degrade_level = 2
                                break
                    if not result.ok:
                        parsed = _try_extract_card_json(content)
                        if parsed is not None:
                            result.best_submission = parsed
                            violations = (
                                cfg.verify_submission(parsed, ctx, "raw_json", {})
                                if cfg.verify_submission
                                else []
                            )
                            result.violations = violations
                            if not violations:
                                result.ok = True
                                result.submission = parsed
                                result.degrade_level = 2
            except Exception as exc:  # noqa: BLE001
                result.error_kind = classify_llm_error(exc)
                result.error_detail = str(exc)[:240]
                log.warning("harness force_finish error (%s): %s", result.error_kind, exc)

        result.repairs_used = repairs_used
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        result.llm_calls = usage_bucket["calls"]
        result.tokens_used = usage_bucket["total"] + manual_tokens
        if not result.ok and result.degrade_level == 0:
            result.degrade_level = 3 if result.best_submission is not None else 4
        lf_agent.set_output(result.to_trace_dict())

    ctx.harness_meta = result.to_trace_dict()
    _emit_trace(cfg, result)
    return result

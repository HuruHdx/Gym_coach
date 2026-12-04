"""Plan agent: model loops over tools then submits a training draft."""

from __future__ import annotations

import json
from typing import Any

from app.brain.llm import TEMPERATURE_PLAN, LLMClient, _extract_json, supports_tool_loop
from app.brain.tools import ToolContext, execute_tool, resolve_plan_scene, schemas_for_scene, tool_names_for_scene


def _run_traced_tool(name: str, args: dict[str, Any], ctx: ToolContext, *, allowed_names: frozenset[str] | None = None) -> dict[str, Any]:
    """执行工具，并在开了 LangSmith 时记成子 run，方便在 trace 里看到调用。"""
    try:
        from langsmith.run_helpers import trace as ls_trace
    except Exception:  # noqa: BLE001
        return execute_tool(name, args, ctx, allowed_names=allowed_names)

    with ls_trace(name=name, run_type="tool", inputs=args or {}) as run:
        result = execute_tool(name, args, ctx, allowed_names=allowed_names)
        preview = result.get("text") or result.get("block") or ""
        if run is not None:
            run.outputs = {"preview": str(preview)[:400], "keys": list(result.keys())}
        return result


PLAN_TOOL_SYSTEM = """【PLAN_TOOLS】
【角色】
你是 Gym Coach 的训练计划编排教练，通过工具按需取数，再提交草稿。

【工作方式】
1) 先看「结构化意图」「本场临时约束便签」与档案，自己决定调哪些工具。
2) **局部微调只走 `draft_patch`**：当系统开放 `draft_patch` 时，说明当前处于已有草稿微调模式（删项/改组数/换项/加项）：
   - 仅删项或改组数 → 直接调用 `draft_patch` 一步完成，不要重新查库，用户让删 1 项就只传 1 条 remove；
   - 局部替换/新增动作 → 先调一次 `catalog_search_exercises` 选标准中文名，再调 `draft_patch` 替换指定项，保留其余动作、原标题和已有重量！
3) 全新排课（或换部位整套重排）前至少调用 `catalog_search_exercises` 拿到候选；定重量前调用 `history_get_exercise_stats`（按本堂部位；行内含体感/表现/估1RM时优先参考，不要查无关肌群）。
4) 信息够了就调用当前开放的提交工具（`draft_create` 或 `draft_patch`）结束；不要空转，不要用纯文本代替提交。

【约束】
1) 对学员用「你」，不要把档案字段当称呼。
2) 动作名优先用 `catalog_search_exercises` 返回的标准中文名；meta 必含 sets、reps、muscle。subtitle 留空，不要写动作怎么做、发力要领或顶峰收缩。
3) 抗阻写 weight（kg），自重/有氧/HIIT/灵活性不写 weight。组数、次数、重量只放 meta。
4) 有标题=xxx 时 card.title 原样用。排除动作若注明「只删除」：删掉该项，不要补新动作，不要问是不是想少练，课可以变短。若注明「换成同类」：用同类替代，其余动作、标题、时长和 weight 保持。没换掉的动作沿用上一张的 weight；新换上的动作没写 weight 时，沿用被换掉那项的 weight。
5) `history_get_exercise_stats` / `history_get_recent_sets` 的 muscles 必须跟本堂部位一致（如练背就传 ["背"]）。
6) **严格遵守单次时长与本场便签**：若结构化意图或【本场临时约束便签】写了时长 ≤35 分钟（如 30 分钟），**必须精简为 3~4 个动作**，绝不能排 5~6 个动作！若写了临时紧绷/不适（如「右肩前侧有点紧」），主动避开高风险刺激动作并在 text 提醒护肩/热身。
7) 【长期记忆】里若有「当前跟练：《...》（下一板块：...）」且用户没点别的部位，顺着下一板块安排训练并在 text 提一句。
8) 伤痛要避开的动作，用户第一次点名时不要放进卡片，text 说明原因并给一个更省的方向，不要写已经加进去。用户明确坚持（就要、还是要、坚持、照样、必须，或上一轮已说这版不加后又点名）才放进卡片，text 只提醒不适就停。
9) 若写「用户坚持加重」：按更低次数、更大重量改当前课，不要改成有氧。text 只留不适就停。
10) 定负荷参考 `history_get_exercise_stats`：上次体感=轻松且表现=达标 → 可小幅加重或加次数；体感=力竭或表现=没做完 → 保持或略降；有估1RM 时新重量勿盲目远超。无记录不要编数字。
11) 对话事实优先：用户近期对话口头提到的近期训练、酸痛、伤病或时间约束优先于旧档案或空打卡记录；绝不用空记录反驳用户。
"""


async def draft_plan_with_tools(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
    *,
    max_rounds: int = 6,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Returns (plan_json, tool_trace)."""
    if not supports_tool_loop(llm):
        return await _prefetch_then_json(llm, user_prompt, ctx)

    scene = resolve_plan_scene(ctx)
    scene_tools = schemas_for_scene(scene, ctx=ctx)
    allowed_names = tool_names_for_scene(scene, ctx=ctx)
    finish_tool = "draft_patch" if "draft_patch" in allowed_names else "draft_create"

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": PLAN_TOOL_SYSTEM},
        {"role": "user", "content": user_prompt},
    ]

    for _ in range(max_rounds):
        turn = await llm.chat_turn(messages, tools=scene_tools, temperature=TEMPERATURE_PLAN)
        tool_calls = turn.get("tool_calls") or []
        content = turn.get("content") or ""

        if not tool_calls:
            # 模型直接吐 JSON 时兜底
            if content.strip():
                try:
                    raw = _extract_json(content)
                    if isinstance(raw.get("card"), dict):
                        return raw, ctx.tool_trace
                except ValueError:
                    pass
            nudge = f"请调用 {finish_tool} 提交最终结果，不要只回复文字。"
            messages.append({"role": "assistant", "content": content or nudge})
            messages.append({"role": "user", "content": nudge})
            continue

        messages.append(
            {
                "role": "assistant",
                "content": content or None,
                "tool_calls": [
                    {
                        "id": tc.get("id") or f"call_{i}",
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                        },
                    }
                    for i, tc in enumerate(tool_calls)
                ],
            }
        )

        submitted: dict[str, Any] | None = None
        for tc in tool_calls:
            name = tc["name"]
            args = tc.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            result = _run_traced_tool(name, args, ctx, allowed_names=allowed_names)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id") or "call",
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
            if name in ("draft_create", "draft_patch") and result.get("ok"):
                submitted = result["plan"]

        if submitted is not None:
            return submitted, ctx.tool_trace

    # 超时兜底：强制检索一次再走旧 complete_json
    retrieve = _run_traced_tool(
        "catalog_search_exercises",
        {"muscles": list(ctx.intent.muscles or []), "limit": 20},
        ctx,
    )
    stats = _run_traced_tool(
        "history_get_exercise_stats",
        {"muscles": list(ctx.intent.muscles or []), "limit": 6},
        ctx,
    )
    fallback_user = (
        f"{user_prompt}\n\n"
        f"{retrieve.get('block') or ''}\n"
        f"相关训练：\n{stats.get('text') or ''}\n"
    )
    raw = await llm.complete_json(
        "【PLAN】只输出 training_draft JSON：{\"text\":\"...\",\"card\":{...}}",
        fallback_user,
        temperature=TEMPERATURE_PLAN,
    )
    return raw, ctx.tool_trace


async def _prefetch_then_json(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """无 tool-calling 时：按本堂意图拉候选+相关统计，再 complete_json。"""
    muscles = [m for m in (ctx.intent.muscles or []) if m != "全身"]
    retrieve = _run_traced_tool("catalog_search_exercises", {"muscles": muscles, "limit": 20}, ctx)
    stats = _run_traced_tool("history_get_exercise_stats", {"muscles": muscles, "limit": 6}, ctx)
    recent = _run_traced_tool("history_get_recent_sets", {"muscles": muscles, "limit": 5}, ctx)
    enriched = (
        f"{user_prompt}\n\n"
        f"{retrieve.get('block') or ''}\n"
        f"相关训练：\n{stats.get('text') or ''}\n"
        f"最近组记录：\n{recent.get('text') or ''}\n"
    )
    from app.brain.pipeline import SYSTEM_PROMPT

    raw = await llm.complete_json(SYSTEM_PROMPT, enriched, temperature=TEMPERATURE_PLAN)
    execute_tool(
        "draft_create",
        {
            "text": raw.get("text") or "",
            "title": (raw.get("card") or {}).get("title") or "训练",
            "items": (raw.get("card") or {}).get("items") or [],
        },
        ctx,
    )
    return raw, ctx.tool_trace

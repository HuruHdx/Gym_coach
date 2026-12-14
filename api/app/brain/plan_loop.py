"""Plan agent: runs via unified Agent Harness with Verify-and-Repair + 4-level fallback."""

from __future__ import annotations

import copy
import re
from typing import Any

from app.brain.harness import HarnessConfig, HarnessResult, friendly_error_message, run_agent_harness
from app.brain.llm import TEMPERATURE_PLAN, LLMClient, supports_tool_loop
from app.brain.memory import COACH_PERSONA_GUIDE
from app.brain.tools import (
    ToolContext,
    _is_pure_draft_tweak,
    execute_tool,
    resolve_plan_scene,
)
from app.brain.validate import _injury_allowed
from app.exercises_catalog import (
    EXERCISE_BY_NAME,
    alternatives_rich,
    ensure_loaded,
    is_banned_for_injuries,
    looks_like_exercise_name,
    retrieve_candidates,
)
from app.taxonomy import canonicalize_exercise

PLAN_TOOL_SYSTEM = f"""【PLAN_TOOLS】
{COACH_PERSONA_GUIDE}

【工作方式】
1) 先看「结构化意图」「本场临时约束便签」与档案，自己决定调哪些工具。
2) **局部微调只走 `draft_patch`**：当系统开放 `draft_patch` 时，说明当前处于已有草稿微调模式（删项/改组数/换项/加项）：
   - 仅删项或改组数 → 直接调用 `draft_patch` 一步完成，不要重新查库，用户让删 1 项就只传 1 条 remove；
   - 局部替换/新增动作 → 先调一次 `catalog_search_exercises` 选标准中文名，再调 `draft_patch` 替换指定项，保留其余动作、原标题和已有重量！
3) 全新排课（或换部位整套重排）前至少调用 `catalog_search_exercises` 拿到候选；定重量前调用 `history_get_exercise_stats`（按本堂部位；行内含体感/表现/估1RM时优先参考，不要查无关肌群）。
4) 信息够了就调用当前开放的提交工具（`draft_create` 或 `draft_patch`）结束；不要空转，不要用纯文本代替提交。

【四大目标排课原则】（结合本场临时焦点与长期档案；本场便签优先）
- **增肌 / 力量**：以对应强度的抗阻力量为主。
- **塑形**：中等重量、偏高次数（约 12～15 次）抗阻塑形为主，可搭少量核心/轻量有氧。
- **减脂**：饮食控缺口与蛋白是大头；排课时若画像有抗阻器械且用户未明说只要纯有氧/HIIT，优先「大肌群力量保肌 + 练后有氧收尾」；仅自重/居家或明确要求纯有氧/HIIT 时，再排库内燃脂有氧/HIIT 循环。正文对本课结构的说明必须忠实于最终卡片动作（勿嘴上力量打底、卡片却全是有氧）。

【约束】
1) 动作名优先用 `catalog_search_exercises` 返回的标准中文名；meta 必含 sets、reps、muscle。subtitle 留空，不要写动作怎么做、发力要领或顶峰收缩。
2) 抗阻写 weight（kg），自重/有氧/HIIT/灵活性不写 weight。组数、次数、重量只放 meta。
3) 有标题=xxx 时 card.title 原样用。排除动作若注明「只删除」：删掉该项，不要补新动作，不要问是不是想少练，课可以变短。若注明「换成同类」：用同类替代，其余动作、标题、时长和 weight 保持。没换掉的动作沿用上一张的 weight；新换上的动作没写 weight 时，沿用被换掉那项的 weight。
4) `history_get_exercise_stats` / `history_get_recent_sets` 的 muscles 必须跟本堂部位一致（如练背就传 ["背"]）。
5) **严格遵守单次时长与本场便签**：若结构化意图或【本场临时约束便签】写了时长 ≤35 分钟（如 30 分钟），**必须精简为 3~4 个动作**，绝不能排 5~6 个动作！若写了临时紧绷/不适（如「右肩前侧有点紧」），主动避开高风险刺激动作并在 text 提醒护肩/热身。本场临时训练焦点优先于长期档案默认目标。
6) 【长期记忆】里若有「当前跟练：《...》（下一板块：...）」且用户没点别的部位，顺着下一板块安排训练并在 text 提一句。
7) 伤痛要避开的动作，用户第一次点名时不要放进卡片，text 说明原因并给一个更省的方向，不要写已经加进去。用户明确坚持（就要、还是要、坚持、照样、必须，或上一轮已说这版不加后又点名）才放进卡片，text 只提醒不适就停。
8) 若写「用户坚持加重」：按更低次数、更大重量改当前课，不要改成有氧。text 只留不适就停。
9) 定负荷参考 `history_get_exercise_stats`：有记录时直接参考调整（体感轻松且达标可小幅加、力竭则保持或略降）；无记录时卡片给保守起点即可，不要编数字，正文最多半句轻带过，无需每次长篇复述试重说明。
10) 对话事实优先：用户近期对话口头提到的近期训练、酸痛、伤病或时间约束优先于旧档案或空打卡记录；绝不用空记录反驳用户。
11) 若用户要求明显过量的动作数或时长（如单次 10 个以上动作或 2~3 小时），卡片控制在合理容量（单部位 ≤6 个），并在正文第一句温和说明单次过量训练反而降低后半程质量且恢复吃不消，再介绍精简后的安排。
12) **动作排序铁律**：按「自由重量与高神经需求复合主项（main）→ 辅助复合（assist）→ 单关节孤立与小肌群收尾（isolation）」排课；自由重量多关节大主项必须排在精力最充沛的最前面，严禁排在腿举/箭步蹲等辅助或孤立动作之后。
"""

_RENAME_CUES = ("改名", "改标题", "换标题", "换个标题", "重命名")
_MULTI_DROP_RE = re.compile(r"(?:和|、|以及|(?<!第)[两三四五六几多]\s*个|都删|全删|都去掉)")
_DROP_CUES = ("去掉", "删掉", "删除", "拿掉")
_SWAP_OR_ADD_CUES = ("换", "改动作", "加", "补", "新增", "替换", "替代")
_ADD_CUES = ("加一个", "加个", "再加", "新增", "补充", "加进")
_GEAR_WORDS = ("哑铃", "杠铃", "壶铃", "绳索", "史密斯")
_SETS_ALL_RE = re.compile(r"(?:都|全|全部|统统)(?:改成|改为|调成|设为|改到)?\s*(\d{1,2})\s*组")
# 动作数 / 总组数豁免拆开：单动作「做 5 组」不豁免整场动作数上限
_EXPLICIT_ACTION_COUNT_RE = re.compile(r"\d{1,2}\s*个(?:动作|项目)")
_EXPLICIT_TOTAL_SETS_RE = re.compile(
    r"(?:(?:一共|总共|合计|总计)\s*\d{1,3}\s*组"
    r"|(?:都|全|全部|统统)(?:改成|改为|调成|设为|改到)?\s*\d{1,2}\s*组)"
)


def _canon_title(name: str) -> str:
    clean = str(name or "").strip()
    return canonicalize_exercise(clean) or clean


def _is_known_exercise(raw_name: str, canon: str, exempt_catalog: set[str]) -> bool:
    if not raw_name or not looks_like_exercise_name(canon):
        return False
    if canon in EXERCISE_BY_NAME or raw_name in exempt_catalog or canon in exempt_catalog:
        return True
    return len(canon) >= 3 and any(canon in k for k in EXERCISE_BY_NAME)


def _exempt_catalog(ctx: ToolContext) -> set[str]:
    params = ctx.intent.params or {}
    existing = {
        _canon_title(str(it.get("title") or ""))
        for it in (ctx.draft_items or [])
        if isinstance(it, dict) and str(it.get("title") or "").strip()
    }
    focus = {
        _canon_title(str(f))
        for f in (params.get("focus_exercises") or [])
        if str(f or "").strip()
    }
    return existing | focus


def _sum_item_sets(items: list[Any]) -> int:
    """汇总卡片总组数；缺省或非法 sets 跳过。"""
    total = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        raw = meta.get("sets")
        try:
            n = int(raw)
        except (TypeError, ValueError):
            continue
        if n > 0:
            total += n
    return total


def _capacity_limits(ctx: ToolContext) -> tuple[int, int]:
    """单部位力量课更紧；多部位/全身或带核心/有氧/HIIT 放宽一档。"""
    muscles = [str(m).strip() for m in (ctx.intent.muscles or []) if str(m or "").strip()]
    modality = [str(m).strip() for m in ((ctx.intent.params or {}).get("modality") or []) if str(m or "").strip()]
    is_expanded = (
        len(muscles) >= 2
        or "全身" in muscles
        or "核心" in muscles
        or any(m in ("有氧", "HIIT") for m in modality)
    )
    if is_expanded:
        return 8, 28
    return 6, 22


def _verify_plan_submission(
    plan: dict[str, Any],
    ctx: ToolContext,
    tool_name: str,
    args: dict[str, Any],
) -> list[str]:
    """交卷硬校验（Verify-and-Repair）：拦截伤病红线、短时长超项、库外编造与改稿误操作。"""
    ensure_loaded()
    card = plan.get("card") or {}
    items = list(card.get("items") or [])
    if not items:
        return ["训练卡片动作列表不能为空，请至少安排 1 个有效动作。"]

    scene = resolve_plan_scene(ctx)
    params = ctx.intent.params or {}
    raw_text = (ctx.intent.raw or "").strip()
    card_title = str(card.get("title") or "").strip()

    existing_titles = {
        _canon_title(str(it.get("title") or ""))
        for it in (ctx.draft_items or [])
        if isinstance(it, dict) and str(it.get("title") or "").strip()
    }
    exempt_catalog = _exempt_catalog(ctx)

    violations: list[str] = []
    unknown_names: list[str] = []
    banned_names: list[str] = []

    for it in items:
        if not isinstance(it, dict):
            continue
        raw_name = str(it.get("title") or "").strip()
        if not raw_name:
            unknown_names.append("(空动作名)")
            continue
        canon = _canon_title(raw_name)
        if not _is_known_exercise(raw_name, canon, exempt_catalog):
            unknown_names.append(raw_name)
        if (
            ctx.injuries
            and is_banned_for_injuries(canon, ctx.injuries)
            and not _injury_allowed(canon, ctx.allow_exercises, ctx.injuries)
        ):
            banned_names.append(canon)

    if unknown_names:
        violations.append(
            f"动作「{'、'.join(unknown_names)}」不在动作库中，请先调用 catalog_search_exercises 并使用返回的标准中文名替换。"
        )
    if banned_names:
        inj_str = "、".join(ctx.injuries)
        violations.append(
            f"动作「{'、'.join(banned_names)}」命中「{inj_str}」高危避伤/本场不适红线，请立即替换为对{inj_str}负担更低的动作（保持完整课表，勿直接删除）。"
        )

    # 30~35 分钟短课表 / 疲劳降阶容量控制
    wants_add = any(cue in raw_text for cue in _ADD_CUES)
    raw_minutes = params.get("session_minutes")
    if raw_minutes is not None:
        try:
            mins = int(raw_minutes)
        except (TypeError, ValueError):
            mins = None
        if mins is not None and mins <= 35 and len(items) > 4 and not (scene == "plan_revise" and wants_add):
            violations.append(
                f"本场限时 {mins} 分钟，动作数不能超过 4 个（当前 {len(items)} 个），请精简为 3~4 个动作。"
            )

    if params.get("fatigue") and scene in ("plan_fresh", "plan_switch") and len(items) > 4:
        violations.append(
            f"当前处于疲劳降阶状态，动作数不能超过 4 个（当前 {len(items)} 个），请精简动作数。"
        )

    # 动作数 / 总组数防疯护栏（Verify-and-Repair；动作数与总组数豁免拆开，避免「做5组」误放行整场动作数）
    max_actions, max_sets = _capacity_limits(ctx)
    action_count = len(items)
    total_sets = _sum_item_sets(items)
    focus_n = len([
        f for f in (params.get("focus_exercises") or []) if str(f or "").strip()
    ])
    revise_add = scene == "plan_revise" and wants_add
    actions_exempt = (
        focus_n > max_actions
        or bool(_EXPLICIT_ACTION_COUNT_RE.search(raw_text))
        or revise_add
    )
    sets_exempt = bool(_EXPLICIT_TOTAL_SETS_RE.search(raw_text)) or revise_add
    if not actions_exempt and action_count > max_actions:
        violations.append(
            f"动作数超限：当前 {action_count} 个，上限 {max_actions} 个，请精简后重新交卷。"
        )
    if not sets_exempt and total_sets > max_sets:
        violations.append(
            f"总组数超限：当前 {total_sets} 组，上限 {max_sets} 组，请精简组数或动作后重新交卷。"
        )

    # 局部改稿完整性校验（防止保留标题丢掉、误删多项、或换器械名不对）
    if scene == "plan_revise" and ctx.draft_items:
        if ctx.draft_title and card_title != ctx.draft_title and not any(k in raw_text for k in _RENAME_CUES):
            violations.append(
                f"局部微调必须保留原标题「{ctx.draft_title}」，不得改为「{card_title}」。"
            )

        is_pure_drop = params.get("exclude_mode") == "drop" or (
            any(k in raw_text for k in _DROP_CUES)
            and not any(k in raw_text for k in _SWAP_OR_ADD_CUES)
        )
        if is_pure_drop:
            added = [
                str(it.get("title") or "")
                for it in items
                if _canon_title(str(it.get("title") or "")) not in existing_titles
            ]
            if added:
                violations.append(f"用户仅要求删除动作，禁止补入新动作（{ '、'.join(added) }）。")
            if len(items) >= len(ctx.draft_items):
                violations.append("删除未生效，动作总数未减少。")
            elif (
                len(ctx.draft_items) > 1
                and not _MULTI_DROP_RE.search(raw_text)
                and len(items) != len(ctx.draft_items) - 1
            ):
                violations.append(
                    f"用户仅要求去掉 1 个动作，当前从 {len(ctx.draft_items)} 项变成了 {len(items)} 项，请只删除指定的那 1 项。"
                )

        ops = args.get("ops") if tool_name == "draft_patch" and isinstance(args.get("ops"), list) else []
        op_actions = {str(op.get("action") or "") for op in ops if isinstance(op, dict)}
        if op_actions == {"replace"} and len(items) != len(ctx.draft_items):
            violations.append(
                f"替换动作不应改变总项数（原 {len(ctx.draft_items)} 项，现 {len(items)} 项）。"
            )
        if ("replace" in op_actions or ("换" in raw_text and not wants_add)) and not is_pure_drop:
            replaced_titles = [
                str(op.get("new_title") or "")
                for op in ops
                if isinstance(op, dict) and op.get("action") == "replace" and str(op.get("new_title") or "").strip()
            ]
            check_targets = replaced_titles or [
                str(it.get("title") or "")
                for it in items
                if _canon_title(str(it.get("title") or "")) not in existing_titles
            ]
            for gear in _GEAR_WORDS:
                if gear in raw_text and check_targets and not any(gear in t for t in check_targets):
                    violations.append(f"用户要求换成「{gear}」类动作，请从候选库中选含「{gear}」的动作。")
                    break

        is_sets_only = (
            op_actions == {"update_sets"}
            or (
                any(k in raw_text for k in ("组数", "都改", "全改"))
                and not any(k in raw_text for k in (*_DROP_CUES, *_SWAP_OR_ADD_CUES))
            )
        )
        if is_sets_only:
            if len(items) != len(ctx.draft_items):
                violations.append("修改组数不应增删动作。")
            m_sets = _SETS_ALL_RE.search(raw_text)
            if m_sets:
                want_sets = int(m_sets.group(1))
                bad = [
                    str(it.get("title") or "")
                    for it in items
                    if (it.get("meta") or {}).get("sets") != want_sets
                ]
                if bad:
                    violations.append(f"用户要求全部改为 {want_sets} 组，仍有动作未更新：{'、'.join(bad)}。")

    # 动作排序：纯 isolation 不得排在含 main 的复合主项之前（跳过热身与显式指定顺序的改稿）
    user_ordered = bool(params.get("exclusive_focus") and params.get("focus_exercises"))
    if scene != "plan_revise" and not user_ordered:
        order_roles: list[tuple[str, list[str]]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            raw_name = str(it.get("title") or "").strip()
            if not raw_name:
                continue
            canon = _canon_title(raw_name)
            detail = EXERCISE_BY_NAME.get(canon) or {}
            roles = [str(r) for r in (detail.get("slot_roles") or []) if r]
            if not roles or roles == ["warmup"] or "warmup" in roles:
                continue
            order_roles.append((canon or raw_name, roles))
        seen_iso: list[str] = []
        bad_mains: list[str] = []
        for name, roles in order_roles:
            if roles == ["isolation"]:
                seen_iso.append(name)
            elif "main" in roles and seen_iso:
                bad_mains.append(name)
        if bad_mains:
            violations.append(
                f"动作排序不当：孤立项「{'、'.join(dict.fromkeys(seen_iso))}」排在复合主项"
                f"（{'、'.join(dict.fromkeys(bad_mains))}）之前或夹在主项之间，"
                "请按 main → assist → isolation 重排（热身除外）。"
            )

    return violations


def _deterministic_sanitize_plan(
    plan: dict[str, Any],
    ctx: ToolContext,
    *,
    replace_unknown: bool = False,
) -> dict[str, Any]:
    """Level 3 确定性兜底：若自愈额度用尽仍残留高危/库外项，自动找同部位安全动作原地补齐，不出残缺卡。"""
    ensure_loaded()
    out = copy.deepcopy(plan)
    card = out.get("card")
    if not isinstance(card, dict):
        return out
    items = list(card.get("items") or [])
    used_names = {_canon_title(str(it.get("title") or "")) for it in items}
    default_muscle = next((m for m in (ctx.intent.muscles or []) if m != "全身"), "胸")
    exempt_catalog = _exempt_catalog(ctx)

    cleaned: list[dict[str, Any]] = []
    replaced_notes: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        raw_name = str(it.get("title") or "").strip()
        canon = _canon_title(raw_name)
        meta = dict(it.get("meta") or {})
        banned = bool(
            ctx.injuries
            and is_banned_for_injuries(canon, ctx.injuries)
            and not _injury_allowed(canon, ctx.allow_exercises, ctx.injuries)
        )
        unknown = replace_unknown and not _is_known_exercise(raw_name, canon, exempt_catalog)
        if not banned and not unknown:
            cleaned.append(it)
            continue

        # 原地替换为同部位低风险安全动作，避免直接删掉造成残缺卡
        item_muscle = str(meta.get("muscle") or default_muscle)
        pool = alternatives_rich(item_muscle, exclude=canon, injuries=ctx.injuries)
        if not pool:
            pool = retrieve_candidates(muscles=[item_muscle], injuries=ctx.injuries, limit=12)
        replacement = next(
            (cand for cand in pool if _canon_title(cand["name"]) not in used_names),
            pool[0] if pool else None,
        )
        if replacement is not None:
            new_name = replacement["name"]
            used_names.add(_canon_title(new_name))
            new_meta = dict(meta)
            new_meta["muscle"] = replacement.get("muscle") or item_muscle
            if replacement.get("category") == "自重":
                new_meta.pop("weight", None)
            cleaned.append(
                {
                    "id": it.get("id") or f"c{len(cleaned)+1}",
                    "title": new_name,
                    "subtitle": "",
                    "selected": True,
                    "meta": new_meta,
                }
            )
            replaced_notes.append(f"{raw_name}→{new_name}")

    raw_minutes = (ctx.intent.params or {}).get("session_minutes")
    if raw_minutes is not None:
        try:
            if int(raw_minutes) <= 35 and len(cleaned) > 4:
                cleaned = cleaned[:4]
        except (TypeError, ValueError):
            pass

    if cleaned:
        card["items"] = cleaned
    if replaced_notes and out.get("text"):
        out["text"] = f"{out['text']}（已自动替换为更稳妥的标准动作：{'、'.join(replaced_notes)}）"
    return out


async def _prefetch_then_json(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """无 tool-calling 或 Level 3 兜底：按本堂意图拉候选+相关统计，再 complete_json。"""
    muscles = [m for m in (ctx.intent.muscles or []) if m != "全身"]
    retrieve = execute_tool("catalog_search_exercises", {"muscles": muscles, "limit": 20}, ctx)
    stats = execute_tool("history_get_exercise_stats", {"muscles": muscles, "limit": 6}, ctx)
    recent = execute_tool("history_get_recent_sets", {"muscles": muscles, "limit": 5}, ctx)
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
    return _deterministic_sanitize_plan(raw, ctx), ctx.tool_trace


def _budget_for_scene(scene: str, ctx: ToolContext) -> tuple[int, float, int]:
    if scene == "plan_revise":
        if _is_pure_draft_tweak(ctx):
            return 3, 30.0, 12_000
        return 4, 35.0, 15_000
    return 6, 45.0, 18_000


async def _salvage_or_fallback(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
    res: HarnessResult,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if res.ok and res.submission is not None:
        return res.submission, ctx.tool_trace

    if res.best_submission is not None:
        ctx.harness_meta["degrade_level"] = 3
        ctx.harness_meta["salvaged"] = True
        return _deterministic_sanitize_plan(res.best_submission, ctx, replace_unknown=True), ctx.tool_trace

    if res.stop_reason in ("budget_steps", "budget_tokens", "dedup_breaker"):
        try:
            ctx.harness_meta["degrade_level"] = 3
            return await _prefetch_then_json(llm, user_prompt, ctx)
        except Exception:  # noqa: BLE001
            pass

    ctx.harness_meta["degrade_level"] = 4
    return {
        "text": friendly_error_message(
            res.error_kind or ("timeout" if res.stop_reason == "budget_timeout" else "unknown"),
            scene=res.scene,
        )
    }, ctx.tool_trace


async def draft_plan_with_tools(
    llm: LLMClient,
    user_prompt: str,
    ctx: ToolContext,
    *,
    max_rounds: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """统一接入 Agent Harness 底座执行排课/改稿循环（含自愈与四级降级）。"""
    if not supports_tool_loop(llm):
        return await _prefetch_then_json(llm, user_prompt, ctx)

    scene = resolve_plan_scene(ctx)
    default_steps, timeout_sec, max_tokens = _budget_for_scene(scene, ctx)
    cfg = HarnessConfig(
        scene=scene,
        system_prompt=PLAN_TOOL_SYSTEM,
        temperature=TEMPERATURE_PLAN,
        max_steps=max_rounds if max_rounds is not None else default_steps,
        timeout_sec=timeout_sec,
        max_tokens=max_tokens,
        finish_tools=frozenset({"draft_create", "draft_patch"}),
        verify_submission=_verify_plan_submission,
        max_repairs=2,
    )
    res = await run_agent_harness(llm, user_prompt, ctx, cfg)
    return await _salvage_or_fallback(llm, user_prompt, ctx, res)

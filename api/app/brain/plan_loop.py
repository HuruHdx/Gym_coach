"""Plan agent: runs via unified Agent Harness with Verify-and-Repair + 4-level fallback."""

from __future__ import annotations

import copy
import re
from typing import Any

from app.brain.harness import HarnessConfig, HarnessResult, friendly_error_message, run_agent_harness
from app.brain.llm import TEMPERATURE_PLAN, LLMClient, supports_tool_loop
from app.brain.memory import COACH_CORE, PLAN_REP_RANGE_GUIDE, SAFETY_CONSISTENCY_GUIDE
from app.brain.tools import (
    ToolContext,
    _is_pure_draft_tweak,
    arm_sub_conflicts_bias,
    execute_tool,
    following_arm_bias,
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
{COACH_CORE}

{PLAN_REP_RANGE_GUIDE}

【排课工具与结构】
1) 局部微调开放 `draft_patch` 时只走它：仅删项或改组数直接调 `draft_patch`（删 1 项只传 1 条 remove）；替换/新增先调 `catalog_search_exercises` 选标准中文名再调 `draft_patch`，保留原标题、其余动作与既有重量。
2) 全新排课或换部位重排：`catalog_search_exercises` 与 `history_get_exercise_stats` 互相独立，应在同一轮一次性并行调用（muscles 须与本堂部位一致）；信息齐了立刻调用开放的提交工具（`draft_create` 或 `draft_patch`）交卷，不要空转。
3) 卡片结构：动作名用工具返回的标准中文名；meta 必含 sets、reps、muscle，抗阻写 weight（kg），自重/有氧/HIIT/灵活性不写 weight，subtitle 留空。有 `标题=xxx` 时原样用。
4) 排序与容量：按 `main`（自由重量复合主项）→ `assist`（辅助复合）→ `isolation`（孤立收尾）排序；常规单部位 ≤6 个动作，限时 ≤35 分钟或疲劳降阶时精简为 3～4 个动作。本场临时焦点优先于长期档案目标。
5) 定负荷（重要）：有历史记录时直接参考调整（体感轻松且达标可小幅加、力竭则保持或略降）；无记录时卡片直接给保守起步重量即可，**正文绝不提「没查到历史重量 / 暂无记录」**，也无需长篇复述试重说明。
6) 伤病与跟练：只处理与本场部位直接相关的伤病，无关旧伤绝不提；首次点名高危动作不放入卡片并在正文说明原因与替代方向；当结构化意图 `insist=true` 或用户明确坚持加重时，按要求排入并仅提醒不适就停。若有当前跟练且未点其他部位，顺着下一板块排。
7) 图文一致：正文对本课结构的说明必须严格忠实于最终卡片动作与课型（勿嘴上说力量打底、卡片却全是有氧）。
8) 看到【今日已练】时，按已完成场次的部位、组数和时长自行判断：已完成 1 场且用户没指定内容，大肌群高负荷后优先考虑拉伸放松、不冲突的小肌群/核心，或留到明天；前序很轻则可以补不冲突部位。已完成 2 场及以上且负荷已经不低时，除非用户明确要轻度拉伸放松或明确坚持，否则先肯定今日投入，把下一练排到明天或只排轻度拉伸，不要再默认上高强度。减脂不等于练核心。
9) {SAFETY_CONSISTENCY_GUIDE}"""

_RENAME_CUES = ("改名", "改标题", "换标题", "换个标题", "重命名")
_MULTI_DROP_RE = re.compile(r"(?:和|、|以及|(?<!第)[两三四五六几多]\s*个|都删|全删|都去掉)")
_DROP_CUES = ("去掉", "删掉", "删除", "拿掉")
_SWAP_OR_ADD_CUES = ("换", "改动作", "加", "补", "新增", "替换", "替代")
_ADD_CUES = ("加一个", "加个", "再加", "新增", "补充", "加进")
_GEAR_WORDS = ("哑铃", "杠铃", "壶铃", "绳索", "史密斯")
_SETS_ALL_RE = re.compile(r"(?:都|全|全部|统统)(?:改成|改为|调成|设为|改到)?\s*(\d{1,2})\s*组")
# 用户原话明确指定目标重量或主动要求冲大重量时，豁免历史重量幻觉跳变校验
_EXPLICIT_WEIGHT_SPEC_RE = re.compile(
    r"(?:用|安排|往|打到|加到|提到|改成|改为|调成|设为|上到|冲到|试)\s*\d+(?:\.\d+)?\s*(?:kg|公斤|千克)",
    re.I,
)
_BREAKTHROUGH_WEIGHT_CUES = ("突破", "冲大重量", "上大重量", "试大重量", "个人最好", "破纪录", "PR")
_WEIGHT_JUMP_RATIO = 0.40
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

    bias = following_arm_bias(params)
    if bias:
        bad_arms: list[str] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            raw_name = str(it.get("title") or "").strip()
            if not raw_name:
                continue
            canon = _canon_title(raw_name)
            detail = EXERCISE_BY_NAME.get(canon) or {}
            meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
            muscle = str((meta or {}).get("muscle") or detail.get("muscle") or "")
            if arm_sub_conflicts_bias(muscle, detail.get("sub_region"), bias):
                bad_arms.append(raw_name)
        if bad_arms:
            want = "肱二头肌" if bias == "pull" else "肱三头肌"
            violations.append(
                f"本板块臂部槽位应使用细分含「{want}」的动作，"
                f"「{'、'.join(bad_arms)}」的细分不匹配，请从候选里换一个。"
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

    # 动作排序：同部位内，纯 isolation 不得排在主角色为 main 的复合主项之前
    # （按 muscle 分组，避免胸孤立收尾后接肩面拉等跨部位辅助被误杀；跳过热身与显式指定顺序的改稿）
    user_ordered = bool(params.get("exclusive_focus") and params.get("focus_exercises"))
    if scene != "plan_revise" and not user_ordered:
        order_roles: list[tuple[str, list[str], str]] = []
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
            meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
            muscle = str(meta.get("muscle") or detail.get("muscle") or "").strip()
            order_roles.append((canon or raw_name, roles, muscle))
        seen_iso: list[str] = []
        bad_mains: list[str] = []
        by_muscle: dict[str, list[tuple[str, list[str]]]] = {}
        for name, roles, muscle in order_roles:
            by_muscle.setdefault(muscle or "_", []).append((name, roles))
        for _muscle, group in by_muscle.items():
            group_iso: list[str] = []
            for name, roles in group:
                if roles == ["isolation"]:
                    group_iso.append(name)
                elif roles and roles[0] == "main" and group_iso:
                    # 自重收尾主项（如飞鸟后俯卧撑）不误拦；读库字段，不写动作名白名单
                    detail = EXERCISE_BY_NAME.get(name) or {}
                    gear = str(detail.get("gear") or detail.get("category") or "").strip()
                    equipment = str(detail.get("equipment") or "").strip().lower()
                    if gear == "自重" or equipment == "body weight":
                        continue
                    bad_mains.append(name)
                    seen_iso.extend(group_iso)
        if bad_mains:
            violations.append(
                f"动作排序不当：孤立项「{'、'.join(dict.fromkeys(seen_iso))}」排在复合主项"
                f"（{'、'.join(dict.fromkeys(bad_mains))}）之前或夹在主项之间，"
                "请按 main → assist → isolation 重排（热身除外）。"
            )

    # 未成年人（档案 <18 岁）日常排课保护：禁止安排 ≤8 次中高负荷抗阻动作，须以 ≥10 次轻负荷技术练习为主
    from app.brain.memory import profile_age

    minor_age = profile_age(ctx.profile)
    if minor_age is not None and minor_age < 18:
        heavy_minor: list[str] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            raw_name = str(it.get("title") or "").strip()
            meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
            reps_raw = str(meta.get("reps") or "").strip()
            if not reps_raw or re.search(r"秒|分|min|s", reps_raw, re.I):
                continue
            nums = [int(n) for n in re.findall(r"\d+", reps_raw)]
            if nums and max(nums) < 10:
                heavy_minor.append(f"{raw_name}({reps_raw}次)")
        if heavy_minor:
            violations.append(
                f"学员年龄 {minor_age} 岁（未成年发育期），严禁安排低次数大负荷动作（{'、'.join(heavy_minor)}），"
                "请将所有抗阻动作调整为轻负荷、10～15 次的技术练习。"
            )

    # 抗阻重量 vs 历史：仅拦幻觉级 ±40% 跳变（同重加次数合法；疲劳/伤病/用户点名重量豁免）
    weight_jump_hits = _weight_hallucination_jumps(items, ctx, raw_text)
    if weight_jump_hits:
        violations.append(
            "[weight_jump] 卡片重量相对历史记录出现幻觉级跳变（"
            + "；".join(weight_jump_hits)
            + "），请按上次重量附近小幅调整或同重加次数，勿大幅跳变。"
        )

    violations.extend(_today_load_guard(items, ctx))
    return violations


def _item_modality_and_roles(it: dict[str, Any]) -> tuple[str, list[str], str]:
    raw_name = str(it.get("title") or "").strip()
    canon = _canon_title(raw_name)
    detail = EXERCISE_BY_NAME.get(canon) or {}
    meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
    modality = str(meta.get("modality") or detail.get("modality") or "").strip()
    roles = [str(r) for r in (detail.get("slot_roles") or meta.get("slot_roles") or []) if r]
    muscle = str(meta.get("muscle") or detail.get("muscle") or "").strip()
    return modality, roles, muscle


def _today_load_guard(items: list[Any], ctx: ToolContext) -> list[str]:
    """3A 柔性兜底：拉伸纯净度、当日多练保守容量、同日大肌群防复炸。只信库字段与今日汇总。"""
    params = ctx.intent.params or {}
    today = ctx.today_done if isinstance(getattr(ctx, "today_done", None), dict) else {}
    count = int(today.get("count") or 0)
    resist = int(today.get("resistance_sets") or 0)
    offset = int(params.get("target_date_offset") or 0)
    planning_today = offset != 1
    out: list[str] = []

    if params.get("recovery_request") is True:
        bad: list[str] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            modality, roles, _muscle = _item_modality_and_roles(it)
            if modality == "灵活性" or "warmup" in roles:
                continue
            title = str(it.get("title") or "").strip() or "未命名"
            bad.append(title)
        if bad:
            out.append(
                "[recovery_purity] 这次要的是拉伸放松，"
                f"「{'、'.join(bad)}」不是灵活性或热身拉伸，请换成低冲击灵活类动作后重新交卷。"
            )

    named = {str(m).strip() for m in (ctx.intent.muscles or []) if str(m).strip()}
    if count >= 2 and resist >= 12 and planning_today and params.get("recovery_request") is not True:
        action_count = len([it for it in items if isinstance(it, dict)])
        total_sets = _sum_item_sets(items)
        if action_count > 4 or total_sets > 12:
            out.append(
                "[volume_limit] 今日已完成多场且抗阻组数已经不低，这张今日加练超过保守上限"
                f"（当前 {action_count} 个动作 / {total_sets} 组，上限 4 个动作 / 12 组）。"
                "请压成轻容量后再交卷。"
            )

    big = today.get("big_muscles") if isinstance(today.get("big_muscles"), dict) else {}
    hot = {str(k) for k, v in big.items() if int(v or 0) >= 8}
    if count >= 1 and planning_today and hot and params.get("recovery_request") is not True:
        muscle_counts: dict[str, int] = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            _mod, _roles, muscle = _item_modality_and_roles(it)
            if muscle:
                muscle_counts[muscle] = muscle_counts.get(muscle, 0) + 1
        if muscle_counts:
            primary = max(muscle_counts.items(), key=lambda kv: kv[1])[0]
            if primary in hot and primary not in named:
                out.append(
                    f"[same_day_overlap] 今日已对「{primary}」做过高组数训练，这张今日加练又以{primary}为主。"
                    "请换成互补部位，或改成轻恢复。"
                )
    return out


def _user_explicit_weight_or_breakthrough(raw_text: str) -> bool:
    text = str(raw_text or "").strip()
    if not text:
        return False
    if _EXPLICIT_WEIGHT_SPEC_RE.search(text):
        return True
    return any(cue in text for cue in _BREAKTHROUGH_WEIGHT_CUES)


def _parse_item_weight_kg(meta: dict[str, Any]) -> float | None:
    raw = meta.get("weight")
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        m = re.search(r"(\d+(?:\.\d+)?)", str(raw))
        if not m:
            return None
        val = float(m.group(1))
    return val if val > 0 else None


def _lookup_last_weight_kg(exercise_name: str, ctx: ToolContext) -> float | None:
    """按 canonicalize / resolve_catalog_detail 对齐 ExerciseStats.last_weight。"""
    from app.exercises_catalog import resolve_catalog_detail
    from app.models import ExerciseStats
    from app.tenancy import current_user_id
    from sqlmodel import select

    detail = resolve_catalog_detail(exercise_name)
    canon = canonicalize_exercise(exercise_name) or str(exercise_name or "").strip()
    aliases = {canon}
    if detail and detail.get("name"):
        aliases.add(canonicalize_exercise(str(detail["name"])) or str(detail["name"]))
        aliases.add(str(detail["name"]).strip())
    aliases.discard("")
    if not aliases:
        return None

    uid = current_user_id()
    stmt = select(ExerciseStats)
    if uid is not None:
        stmt = stmt.where(ExerciseStats.user_id == uid)
    for row in ctx.session.exec(stmt.order_by(ExerciseStats.updated_at.desc()).limit(80)).all():
        row_name = str(row.exercise_name or "").strip()
        row_canon = canonicalize_exercise(row_name) or row_name
        if row_name in aliases or row_canon in aliases:
            if row.last_weight is not None and float(row.last_weight) > 0:
                return float(row.last_weight)
        # 简称 ↔ 全称：任一侧包含另一侧且长度足够
        for alias in aliases:
            if len(alias) >= 2 and len(row_canon) >= 2 and (alias in row_canon or row_canon in alias):
                if row.last_weight is not None and float(row.last_weight) > 0:
                    return float(row.last_weight)
    return None


def _weight_hallucination_jumps(
    items: list[Any],
    ctx: ToolContext,
    raw_text: str,
) -> list[str]:
    """无疲劳、无伤病、用户未点名重量时，拦卡片 weight 相对 last_weight 超 ±40% 的跳变。"""
    params = ctx.intent.params or {}
    if params.get("fatigue"):
        return []
    if ctx.injuries:
        return []
    if _user_explicit_weight_or_breakthrough(raw_text):
        return []

    from app.exercises_catalog import modalities_of

    hits: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        card_w = _parse_item_weight_kg(meta)
        if card_w is None:
            continue
        mods = set(modalities_of(title) or [])
        modality = str(meta.get("modality") or "").strip()
        non_resistance = {"有氧", "HIIT", "灵活性"}
        if modality in non_resistance or (mods and mods <= non_resistance):
            continue
        last_w = _lookup_last_weight_kg(title, ctx)
        if last_w is None or last_w <= 0:
            continue
        ratio = abs(card_w - last_w) / last_w
        if ratio > _WEIGHT_JUMP_RATIO:
            hits.append(f"{title} 卡片{card_w:g}kg vs 上次{last_w:g}kg")
    return hits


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

from __future__ import annotations

import asyncio
import json
import re
from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator
from weakref import WeakKeyDictionary

import httpx

from app.config import settings

_USAGE_STACK: ContextVar[tuple[dict[str, int], ...]] = ContextVar("llm_usage_stack", default=())
_MODEL_ROWS: ContextVar[tuple[list[dict[str, Any]], ...]] = ContextVar("llm_model_rows", default=())

# 按事件循环隔离共享 AsyncClient：pytest 会反复创建/销毁 loop，跨 loop 复用会
# 触发 RuntimeError: Event loop is closed。
_SHARED_ASYNC_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    WeakKeyDictionary()
)
_SHARED_CLIENT_TIMEOUT = httpx.Timeout(90.0)
_SHARED_CLIENT_LIMITS = httpx.Limits(max_connections=48, max_keepalive_connections=20)


def _get_shared_async_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _SHARED_ASYNC_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=_SHARED_CLIENT_TIMEOUT, limits=_SHARED_CLIENT_LIMITS)
        _SHARED_ASYNC_CLIENTS[loop] = client
    return client


async def close_shared_async_client() -> None:
    """关闭当前事件循环绑定的共享客户端（lifespan shutdown 调用）。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    client = _SHARED_ASYNC_CLIENTS.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


@contextmanager
def track_llm_usage() -> Iterator[dict[str, int]]:
    """评测/观测用：在当前协程内累计所有 LLM 调用的真实 Token 与次数（支持嵌套）。"""
    bucket = {"prompt": 0, "completion": 0, "total": 0, "calls": 0}
    rows: list[dict[str, Any]] = []
    token = _USAGE_STACK.set((*_USAGE_STACK.get(), bucket))
    rows_token = _MODEL_ROWS.set((*_MODEL_ROWS.get(), rows))
    try:
        yield bucket
    finally:
        _MODEL_ROWS.reset(rows_token)
        _USAGE_STACK.reset(token)


def model_usage_rows() -> list[dict[str, Any]]:
    """把当前观测栈顶作用域的逐调用 token 按模型+角色合并。栈为空时返回空列表。

    `_record_usage` 会向栈内每一层追加同一笔记录；此处只读栈顶，避免嵌套
    `track_llm_usage()`（如 pipeline→harness / eval_runner→pipeline）重复累加。
    """
    stack = _MODEL_ROWS.get()
    top = stack[-1] if stack else ()
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in top:
        key = (str(row.get("model") or ""), str(row.get("role") or "default"))
        cur = grouped.get(key)
        if cur is None:
            grouped[key] = {
                "model": key[0],
                "role": key[1],
                "input_tokens": int(row.get("input_tokens") or 0),
                "output_tokens": int(row.get("output_tokens") or 0),
            }
        else:
            cur["input_tokens"] += int(row.get("input_tokens") or 0)
            cur["output_tokens"] += int(row.get("output_tokens") or 0)
    return list(grouped.values())


def _record_usage(data: dict[str, Any], *, model: str = "", role: str = "default") -> None:
    stack = _USAGE_STACK.get()
    usage = data.get("usage")
    p = int(usage.get("prompt_tokens") or 0) if isinstance(usage, dict) else 0
    c = int(usage.get("completion_tokens") or 0) if isinstance(usage, dict) else 0
    t = int(usage.get("total_tokens") or (p + c)) if isinstance(usage, dict) else 0
    if stack:
        for bucket in stack:
            bucket["calls"] += 1
            if isinstance(usage, dict):
                bucket["prompt"] += p
                bucket["completion"] += c
                bucket["total"] += t
    resolved_model = str(data.get("model") or model or "")
    row = {
        "model": resolved_model,
        "role": role or "default",
        "input_tokens": p,
        "output_tokens": c,
    }
    for rows in _MODEL_ROWS.get():
        rows.append(row)

# 按用途分档。同一个数字喂给所有调用点是不对的：
# - 意图提取是槽位/分类任务，要可复现，温度高会让同一句话两次给出不同 topic；
# - 文案要像人说的话，温度太低会每次写出几乎一样的句子；
# - 排课介于两者之间：动作选择需要多样性，但组次和负荷不能跳。
TEMPERATURE_STRUCTURED = 0.0  # 意图改写：同一句输入应得到同一份槽位
TEMPERATURE_PLAN = 0.4  # 排课：稳定为主，保留换动作的余地
TEMPERATURE_COPY = 0.7  # 文案：问答、训练总结、澄清话术


class LLMClient(ABC):
    @abstractmethod
    async def complete_json(
        self,
        system: str,
        user: str | list[dict[str, Any]],
        *,
        temperature: float = TEMPERATURE_COPY,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    async def chat_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = TEMPERATURE_PLAN,
    ) -> dict[str, Any]:
        """One chat completion turn. Returns {content, tool_calls:[{id,name,arguments}]}."""
        raise NotImplementedError(f"{type(self).__name__} does not support chat_turn")


def _extract_json(content: str) -> dict[str, Any]:
    content = content.strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
    if fence:
        return json.loads(fence.group(1).strip())
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        return json.loads(content[start : end + 1])
    raise ValueError(f"Model did not return JSON: {content[:200]}")


def _mock_dialogue_reply(system: str, user: str) -> dict[str, Any]:
    """知识问答 / 个人决策的确定性替身：只复述提示词里已有的数字，没有记录就不编重量。"""
    del system
    question = ""
    if "用户本句：" in user:
        question = user.split("用户本句：", 1)[1].split("\n", 1)[0].strip()

    stats = ""
    if "【训练统计】" in user:
        stats = user.split("【训练统计】", 1)[1]
        for stop in ("【部位热力", "【当前输入】", "【问题范围】", "【这一条动作】", "学员伤痛"):
            if stop in stats:
                stats = stats.split(stop, 1)[0]
    stats = stats.strip()
    if stats.startswith("（暂无") or stats.startswith("(暂无"):
        stats = ""

    recorded = re.findall(
        r"([^\n：:]{1,30})[：:]\s*上次[= ]+\s*([0-9]+(?:\.[0-9]+)?)\s*kg",
        stats,
    )
    if recorded:
        bits = [f"{name.strip()}上次是 {kg} 公斤" for name, kg in recorded[:2]]
        text = "，".join(bits) + "。"
    else:
        profile_weight = re.search(r"体重：\s*([0-9]+(?:\.[0-9]+)?)\s*kg", user)
        asks_weight = "体重" in question and "上次" not in question
        asks_record = any(cue in question for cue in ("上次", "上一次", "我的记录", "最近重量", "涨了"))
        if asks_weight and profile_weight:
            text = f"你现在是 {profile_weight.group(1)} 公斤。"
        elif asks_record:
            text = "我这边暂时没查到这个动作的历史记录。下次练完打个卡我就能对上数；你记得大概多重的话也可以直接告诉我。"
        else:
            text = "按你这句问的，先把核心结论说清楚。"

    return {"text": text}


class MockLLM(LLMClient):
    """Deterministic mock for local Phase 0/1 without API key."""

    async def complete_json(
        self,
        system: str,
        user: str | list[dict[str, Any]],
        *,
        temperature: float = TEMPERATURE_COPY,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        del max_tokens
        if isinstance(user, list):
            user = "\n".join(
                str(part.get("text") or "")
                for part in user
                if isinstance(part, dict) and str(part.get("type") or "") == "text"
            )
        # 单次原生多模态直出：确定性占位，字段顺序保证 text 在前
        if "【DIRECT_VISION】" in system:
            return {
                "text": "我看到了你上传的照片，先按画面给你几句实用建议。",
                "category": "posture",
                "summary": "用户上传了训练相关照片",
                "exercise_name": "",
                "attach_exercise_card": False,
                "attach_meal_draft": False,
                "food_items": [],
            }
        # 意图改写槽：与规则解析对齐，便于本地 hybrid 稳定可测；接真模型后走真实语义
        if "【AI_OPS_MISS_DIAGNOSE】" in system:
            return {
                "verdict": "has_match",
                "reason": "mock：候选里有相近动作，优先绑别名。",
                "suggested_candidates": [],
                "suggested_alias": None,
            }

        if "【AI_OPS_FEEDBACK_DIAGNOSE】" in system:
            return {
                "root_cause": "bad_answer",
                "fix_hint": "mock：导出 inbox 后补断言。",
                "assert_draft": "type: javascript\nvalue: file://assertions/shape.js",
            }

        if "【ADMIN_EXERCISE_DRAFT】" in system:
            fields: dict[str, str] = {}
            for line in user.splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    fields[key.strip()] = value.strip()
            name = fields.get("name_zh") or "该动作"
            blob = f"{name} {fields.get('name_en') or ''}".lower()
            muscle = fields.get("muscle") or ""
            sub = fields.get("sub_region") or ""
            pattern = fields.get("movement_pattern") or ""
            gear = fields.get("gear") or ""
            modality = fields.get("modality") or "抗阻"
            note = None
            if any(k in blob for k in ("侧平举", "lateral raise", "y字", "y-raise", "y raise")):
                muscle = muscle or "肩"
                if not sub:
                    sub = "肩中束、肩后束" if ("y" in blob or "y字" in blob) else "肩中束"
                    note = "侧平举类主练中束；Y 字轨迹通常兼后束，已建议多选"
                pattern = pattern or "肩孤立(平举)"
                gear = gear or ("绳索" if "绳" in blob or "cable" in blob else gear or "自由重量")
            elif not muscle:
                muscle = "肩" if "肩" in blob else "全身"
            if not sub:
                sub = "肩部整体" if muscle == "肩" else sub
                note = note or "靶区不确定，先给整体建议，请人工确认"
            if not pattern:
                pattern = "肩孤立(平举)" if muscle == "肩" else "全身心肺/综合"
            if not gear:
                gear = "自由重量"
            return {
                "aliases": [name, f"{name}标准做法"],
                "instructions_zh": [
                    f"准备起始姿势，稳定站位，核心收紧，准备做{name}。",
                    "按动作模式进入离心或向心阶段，保持关节轨迹干净。",
                    "到目标幅度后短暂停顿，感受目标肌群发力。",
                    "控制回到起始位，不要借力晃动，再进入下一次重复。",
                ],
                "cues_zh": ["核心绷住，肋骨下压", "末端不要甩惯性"],
                "common_mistakes_zh": ["借力甩动导致轨迹跑偏", "关节超伸或塌陷代偿"],
                "joint_stress": {
                    "waist": "low",
                    "knee": "low",
                    "shoulder": "medium" if muscle == "肩" else "low",
                    "wrist": "low",
                    "elbow": "low",
                },
                "muscle": muscle,
                "sub_region": sub,
                "movement_pattern": pattern,
                "gear": gear,
                "modality": modality,
                "needs_review": True,
                "confidence_note": note,
            }

        if "【FORM_CHECK_DIAGNOSIS】" in system:
            return {
                "headline": "这组节奏可控",
                "summary": "按整组走势看，动作还能稳住，速度掉得不算凶。先把离心下放控住别砸底，向心照常主动推起，动作稳了再谈加重。",
                "load_decision": "下组先保持当前重量，把下放做完整。",
                "highlights": ["次数识别完整", "节奏可以继续打磨"],
                "cautions": [],
            }

        if "【SESSION_SUMMARY】" in system:
            return {"text": "按你写下的备注和这次的重量来看，下次同一动作先用这次的最高重量。"}

        if "不要输出 card" in system or "不要新开训练计划" in system:
            return {"text": "按你的情况，先把动作做稳，别急着加重量。"}

        if "【CLARIFY】" in system:
            said = user
            for marker in ("用户本句：", "用户说："):
                if marker in user:
                    said = user.split(marker, 1)[1].split("\n", 1)[0].strip()
                    break
            return {
                "text": f"你说「{said}」，我还不知道今天具体练什么。想练哪个部位，还是有氧、全身？",
                "suggestions": [
                    {"label": "练胸", "prompt": "今天练胸"},
                    {"label": "练背", "prompt": "今天练背"},
                    {"label": "做有氧", "prompt": "今天做有氧"},
                    {"label": "全身循环", "prompt": "全身循环30分钟"},
                ],
            }

        if "【知识问答】" in system or "【个人决策】" in system:
            return _mock_dialogue_reply(system, user)

        if "【INTENT_REWRITE】" in system:
            from app.brain.memory import parse_intent

            text = user
            for marker in ("用户本句：", "用户说："):
                if marker in user:
                    text = user.split(marker, 1)[1].split("\n", 1)[0].strip()
                    break
            i = parse_intent(text)
            agent = i.params.get("agent") or (
                "coach_plan"
                if i.expert == "training"
                else "nutrition"
                if i.expert == "nutrition"
                else "coach_chat"
            )
            from app.brain.intent_rewrite import has_focus_detail

            return {
                "agent": agent,
                "goal": i.params.get("goal"),
                "modality": i.params.get("modality"),
                "muscles": i.muscles,
                "split": i.params.get("split"),
                "session_style": i.params.get("session_style"),
                "equipment": i.params.get("equipment"),
                "fatigue": bool(i.params.get("fatigue")),
                "minutes": i.params.get("session_minutes"),
                "intensity": i.params.get("intensity"),
                "has_focus_detail": has_focus_detail(text),
                "rewrite": text.strip()[:80],
            }

        from app.exercises_catalog import EXERCISE_BY_NAME, is_banned_for_injuries, roles_of
        from app.taxonomy import canonicalize_exercise

        text = user
        if "用户说：" in user:
            text = user.split("用户说：", 1)[1].split("\n", 1)[0].strip()

        # 从结构化意图行解析部位 / 课型 / 器械 / 疲劳 / 时长（pipeline 写入）
        intent_muscles: list[str] = []
        equipment_allow: list[str] | None = None
        fatigued = False
        session_minutes: int | None = None
        modalities: list[str] = []
        if "结构化意图：" in user:
            intent_line = user.split("结构化意图：", 1)[1].split("\n", 1)[0]
            if "部位=" in intent_line:
                frag = intent_line.split("部位=", 1)[1].split("；", 1)[0]
                intent_muscles = [x for x in frag.split("+") if x]
            if "用户点名部位=" in intent_line:
                frag = intent_line.split("用户点名部位=", 1)[1].split("；", 1)[0]
                intent_muscles = [x for x in frag.split("+") if x]
            if "课型=" in intent_line:
                frag = intent_line.split("课型=", 1)[1].split("；", 1)[0]
                modalities = [x for x in frag.split("+") if x]
            if "器械限制=" in intent_line:
                frag = intent_line.split("器械限制=", 1)[1].split("（", 1)[0].split("；", 1)[0]
                equipment_allow = [x for x in frag.split(",") if x]
            if "单次时长≈" in intent_line:
                frag = intent_line.split("单次时长≈", 1)[1].split("分钟", 1)[0].strip()
                try:
                    session_minutes = int(float(frag))
                except ValueError:
                    session_minutes = None
            if "疲劳" in intent_line or "降阶" in intent_line:
                fatigued = True
        if "课型=有氧" in user or ("有氧" in modalities and "抗阻" not in modalities):
            modalities = modalities or ["有氧"]
        if "HIIT" in modalities and "抗阻" not in modalities:
            modalities = modalities or ["HIIT"]

        focus: list[str] = []
        exclusive = False
        if "结构化意图：" in user:
            if "点名动作=" in intent_line:
                frag = intent_line.split("点名动作=", 1)[1].split("；", 1)[0]
                focus = [x for x in frag.split("+") if x]
            exclusive = "只排点名动作" in intent_line

        muscle = intent_muscles[0] if intent_muscles else "胸"
        if not intent_muscles:
            for m in ("胸", "背", "肩", "腿", "臂", "核心"):
                if m in text:
                    muscle = m
                    break
            if "随便" in text:
                muscle = "全身"
        label = "+".join(focus) if focus else ("+".join(intent_muscles) if len(intent_muscles) > 1 else muscle)
        if "随便" in text and not intent_muscles:
            label = "全身"

        fatigued = fatigued or any(k in text for k in ("累", "疲劳", "没劲", "没力气"))
        non_strength = bool(modalities) and "抗阻" not in modalities and not focus

        # Parse last weights and feelings from memory block
        last_w: dict[str, float] = {}
        last_feel: dict[str, str] = {}
        last_outcome: dict[str, str] = {}
        for m in re.finditer(
            r"([^\s:：]+):\s*上次=([0-9.]+)kg(?:\s*体感=([^\s]+))?(?:\s*表现=([^\s]+))?",
            user,
        ):
            last_w[m.group(1)] = float(m.group(2))
            if m.group(3):
                last_feel[m.group(1)] = m.group(3)
            if m.group(4):
                last_outcome[m.group(1)] = m.group(4)

        injuries: list[str] = []
        if "伤痛=" in user:
            frag = user.split("伤痛=", 1)[1].split("；", 1)[0].split("\n", 1)[0].strip()
            if frag and frag != "无":
                injuries = [x for x in frag.replace("、", ",").split(",") if x]

        def item(
            eid: str,
            title: str,
            sets: int,
            reps: str,
            weight: float | None,
            selected: bool = True,
            muscle_tag: str | None = None,
        ) -> dict[str, Any]:
            tag = muscle_tag or muscle
            w = last_w.get(title, weight)
            if w is not None and title in last_w:
                feel = last_feel.get(title)
                outcome = last_outcome.get(title)
                hold = outcome in ("没做完", "次数未达标", "降重完成", "达标", "加重完成")
                if feel == "力竭" or outcome in ("没做完", "次数未达标") or fatigued:
                    w = round(last_w[title], 1)
                elif (feel == "轻松" or outcome == "超额完成") and not fatigued:
                    w = round(last_w[title] + 2.5, 1)
                elif feel == "合适" or hold:
                    w = round(last_w[title], 1)
                else:
                    w = round(last_w[title], 1)
            elif w is not None and fatigued:
                w = round(w * 0.9, 1)
            meta: dict[str, Any] = {"sets": sets, "reps": reps, "muscle": tag}
            if w is not None:
                meta["weight"] = w
            sub = f"{sets}×{reps}" + (f" · 建议 {w}kg" if w is not None else "")
            return {"id": eid, "title": title, "subtitle": sub, "meta": meta, "selected": selected}

        # 非抗阻主课：从检索候选出草稿
        if non_strength:
            from app.exercises_catalog import retrieve_candidates

            primary = "有氧" if "有氧" in modalities else ("HIIT" if "HIIT" in modalities else "灵活性")
            mins = session_minutes or 20
            pool_mod = retrieve_candidates(
                modalities=[primary],
                equipment=equipment_allow,
                injuries=injuries,
                limit=12,
            )
            take = 1 if primary == "有氧" else (3 if primary == "HIIT" else 4)
            chosen = pool_mod[:take] or pool_mod[:1]
            candidates = []
            for i, it in enumerate(chosen):
                if primary == "有氧":
                    reps = f"{mins}分钟"
                    sets = 1
                elif primary == "HIIT":
                    reps = "40s/20s×8"
                    sets = 1
                else:
                    reps = "30s/侧"
                    sets = 2
                candidates.append(
                    item(f"m{i+1}", it["name"], sets, reps, None, True, it["muscle"])
                )
            plan_title = {"有氧": "有氧", "HIIT": "HIIT", "灵活性": "拉伸"}.get(primary, primary)
            return {
                "text": f"按「{text[:40]}」排好了「{plan_title}」。不需要的动作取消勾选后再采纳。",
                "card": {
                    "card_type": "training_draft",
                    "title": plan_title,
                    "items": candidates,
                },
            }

        from app.exercises_catalog import retrieve_candidates

        targets = intent_muscles or ([muscle] if muscle != "全身" else ["胸", "背", "腿"])
        pool: list[dict[str, Any]] = []
        for mi, mname in enumerate(targets):
            rich = retrieve_candidates(
                muscles=[mname],
                modalities=["抗阻"],
                equipment=equipment_allow,
                injuries=injuries,
                limit=6,
            )
            take = 2 if len(targets) > 1 else min(4, len(rich))
            for j, it in enumerate(rich[:take]):
                weight = None if it["category"] == "自重" else (30.0 if mname == "胸" else 40.0)
                pool.append(
                    item(
                        f"{mname}{j+1}_{mi}",
                        it["name"],
                        4 if j == 0 else 3,
                        "8-10",
                        weight,
                        True,
                        mname,
                    )
                )
        if not pool:
            rich = retrieve_candidates(modalities=["抗阻"], injuries=injuries, limit=2)
            for j, it in enumerate(rich[:2] or []):
                pool.append(item(f"g{j+1}", it["name"], 4, "8", 60))

        def allowed_equipment(title: str) -> bool:
            if not equipment_allow:
                return True
            detail = EXERCISE_BY_NAME.get(canonicalize_exercise(title))
            if not detail:
                # 未知动作：出差/居家场景 Fail-Closed，宁缺毋滥
                return False
            return detail["category"] in equipment_allow

        if focus:
            named: list[dict[str, Any]] = []
            for i, name in enumerate(focus):
                detail = EXERCISE_BY_NAME.get(canonicalize_exercise(name))
                roles = roles_of(name, detail)
                tag = detail["muscle"] if detail else muscle
                for wanted in intent_muscles:
                    if wanted in roles:
                        tag = wanted
                        break
                # 用户没点部位时：主动作硬拉默认后链展示用腿，避免整课看起来像背日
                if not intent_muscles and "硬拉" in name and "腿" in roles:
                    tag = "腿"
                category = detail["category"] if detail else "自由重量"
                weight = None if category == "自重" else (80.0 if "硬拉" in name else 60.0)
                named.append(item(f"f{i + 1}", name, 4 if i == 0 else 3, "6-8", weight, True, tag))
            pool = named

        candidates = [
            c
            for c in pool
            if not is_banned_for_injuries(c["title"], injuries) and allowed_equipment(c["title"])
        ]
        if exclusive and focus:
            # 用户说只要这几个时，不再用别的动作把草稿填满
            pass
        elif not candidates:
            # 器械受限时兜底自重
            fallback_title = "俯卧撑" if "胸" in targets or muscle == "胸" else "侧平板支撑"
            candidates = [item("safe1", fallback_title, 3, "12", None)]

        # 疲劳 / 短课时：少排动作（全部仍默认勾选）
        item_cap = 5
        if fatigued:
            item_cap = 2
        elif session_minutes is not None and session_minutes <= 35:
            item_cap = 3
        candidates = candidates[:item_cap]
        for c in candidates:
            c["selected"] = True

        def _mock_plan_title(lab: str) -> str:
            if "、" in lab or any(k in lab for k in ("深蹲", "硬拉", "卧推", "引体")):
                return lab.replace("+", "、")
            if lab == "全身":
                return "全身训"
            if "+" in lab:
                return lab
            return f"{lab}训"

        note = ""
        if fatigued:
            note = "检测到疲劳状态，已降阶不加重。"
        elif any(title in last_w for title in (c["title"] for c in candidates)):
            note = "已参考上次重量与体感做自适应。"
        if equipment_allow:
            note += f" 器械限制：{'/'.join(equipment_allow)}。"
        plan_title = _mock_plan_title(label)
        return {
            "text": f"按你的情况和「{text[:40]}」排好了「{plan_title}」。{note}不需要的动作取消勾选后再采纳。",
            "card": {
                "card_type": "training_draft",
                "title": plan_title,
                "items": candidates,
            },
        }


class OpenAICompatibleLLM(LLMClient):
    _RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.llm_api_key
        self._base_url = base_url if base_url is not None else settings.llm_base_url
        self._model = model if model is not None else settings.llm_model

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _disable_thinking_params(self) -> dict[str, Any]:
        if (self._model or "").lower().startswith("qwen"):
            return {"enable_thinking": False}
        return {"thinking": {"type": "disabled"}}

    def _completions_url(self) -> str:
        return f"{(self._base_url or '').rstrip('/')}/chat/completions"

    async def _post_with_retry(
        self,
        body: dict[str, Any],
        *,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """POST /chat/completions with bounded backoff on transient errors."""
        last_exc: Exception | None = None
        client = _get_shared_async_client()
        url = self._completions_url()
        for attempt in range(max_retries + 1):
            payload = dict(body)
            try:
                resp = await client.post(url, headers=self._headers(), json=payload)
                if resp.status_code == 400 and (
                    "thinking" in payload or "enable_thinking" in payload or "response_format" in payload
                ):
                    payload.pop("thinking", None)
                    payload.pop("enable_thinking", None)
                    payload.pop("response_format", None)
                    resp = await client.post(url, headers=self._headers(), json=payload)
                if resp.status_code in self._RETRYABLE_STATUS and attempt < max_retries:
                    await asyncio.sleep(0.6 * (2**attempt))
                    continue
                resp.raise_for_status()
                data = resp.json()
                _record_usage(
                    data,
                    model=self._model or "",
                    role=getattr(self, "_obs_role", "default"),
                )
                return data
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < max_retries:
                    await asyncio.sleep(0.6 * (2**attempt))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("LLM request failed unexpectedly")

    async def _post_stream_collect(
        self,
        body: dict[str, Any],
        *,
        on_content_delta: Any | None = None,
    ) -> dict[str, Any]:
        """POST /chat/completions with stream=True; emits content deltas and returns aggregated choice + usage."""
        client = _get_shared_async_client()
        url = self._completions_url()
        payload = {
            **body,
            "stream": True,
            "stream_options": {"include_usage": True},
        }

        async def _consume(req_payload: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
            from app.brain.stream_events import current_stream_emitter

            emitter = current_stream_emitter()
            content_parts: list[str] = []
            tool_calls_acc: dict[int, dict[str, Any]] = {}
            usage: dict[str, Any] | None = None
            resolved_model = str(self._model or "")
            if emitter is not None and emitter.is_cancelled():
                raise asyncio.CancelledError("stream cancelled before upstream request")
            async with client.stream("POST", url, headers=self._headers(), json=req_payload) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                    return resp.status_code, None
                async for raw_line in resp.aiter_lines():
                    if emitter is not None and emitter.is_cancelled():
                        raise asyncio.CancelledError("stream cancelled by client disconnect")
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk.get("model"), str) and chunk["model"]:
                        resolved_model = chunk["model"]
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        content_parts.append(piece)
                        if on_content_delta is not None:
                            on_content_delta(piece)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index") or 0)
                        acc = tool_calls_acc.setdefault(
                            idx,
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            acc["id"] = str(tc["id"])
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            acc["function"]["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            acc["function"]["arguments"] += str(fn["arguments"])
            ordered_tcs = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]
            agg: dict[str, Any] = {
                "model": resolved_model,
                "choices": [
                    {
                        "message": {
                            "content": "".join(content_parts),
                            "tool_calls": ordered_tcs,
                        }
                    }
                ],
            }
            if usage is not None:
                agg["usage"] = usage
            return 200, agg

        status, data = await _consume(payload)
        if status == 400 and (
            "stream_options" in payload
            or "thinking" in payload
            or "enable_thinking" in payload
            or "response_format" in payload
        ):
            fallback_payload = dict(payload)
            fallback_payload.pop("stream_options", None)
            fallback_payload.pop("thinking", None)
            fallback_payload.pop("enable_thinking", None)
            fallback_payload.pop("response_format", None)
            status, data = await _consume(fallback_payload)
        if status != 200 or data is None:
            # 流式网关不兼容时回退到非流式重试通道，保证请求不挂
            return await self._post_with_retry(body)
        _record_usage(
            data,
            model=self._model or "",
            role=getattr(self, "_obs_role", "default"),
        )
        return data

    async def complete_json(
        self,
        system: str,
        user: str | list[dict[str, Any]],
        *,
        temperature: float = TEMPERATURE_COPY,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        from app.brain.observability import observe_generation
        from app.brain.stream_events import (
            JsonStringFieldStreamer,
            emit_delta,
            emit_reset_text,
            should_stream_json_text,
        )

        user_preview = (
            user
            if isinstance(user, str)
            else "\n".join(
                str(part.get("text") or "")[:200]
                for part in user
                if isinstance(part, dict) and str(part.get("type") or "") == "text"
            )
            + f"\n[+{sum(1 for p in user if isinstance(p, dict) and p.get('type') == 'image_url')} images]"
        )
        body: dict[str, Any] = {
            "model": self._model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            **self._disable_thinking_params(),
        }
        if max_tokens is not None and max_tokens > 0:
            body["max_tokens"] = int(max_tokens)
        use_stream = should_stream_json_text()
        with observe_generation(
            name="llm.complete_json",
            model=self._model,
            input={"system": system[:2000], "user": user_preview[:4000]},
            model_parameters={"temperature": temperature, "max_tokens": max_tokens},
        ) as gen:
            if use_stream:
                streamer = JsonStringFieldStreamer("text")
                data = await self._post_stream_collect(
                    body,
                    on_content_delta=lambda piece: emit_delta(streamer.feed(piece)),
                )
            else:
                data = await self._post_with_retry(body)
            content = data["choices"][0]["message"]["content"] or ""
            usage = dict(data.get("usage") or {}) if isinstance(data.get("usage"), dict) else None
            try:
                parsed = _extract_json(content)
            except (ValueError, json.JSONDecodeError):
                if use_stream:
                    emit_reset_text()
                retry_body = {**body, "temperature": 0.0}
                data = await self._post_with_retry(retry_body, max_retries=1)
                content = data["choices"][0]["message"]["content"] or ""
                if isinstance(data.get("usage"), dict):
                    u2 = data["usage"]
                    if usage is None:
                        usage = dict(u2)
                    else:
                        usage = {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0) + int(u2.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0) + int(u2.get("completion_tokens") or 0),
                            "total_tokens": int(usage.get("total_tokens") or 0) + int(u2.get("total_tokens") or 0),
                        }
                parsed = _extract_json(content)
            gen.set_usage(usage)
            gen.set_output(parsed)
            return parsed

    async def chat_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = TEMPERATURE_PLAN,
    ) -> dict[str, Any]:
        from app.brain.observability import observe_generation
        from app.brain.stream_events import ChatTextStreamer, emit_delta, should_stream_chat_text

        body: dict[str, Any] = {
            "model": self._model,
            "temperature": temperature,
            "messages": messages,
            **self._disable_thinking_params(),
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        tool_names = [
            (t.get("function") or {}).get("name")
            for t in (tools or [])
            if isinstance(t, dict)
        ]
        use_stream = should_stream_chat_text()
        with observe_generation(
            name="llm.chat_turn",
            model=self._model,
            input={"messages": messages[-8:], "tools": tool_names},
            model_parameters={"temperature": temperature},
        ) as gen:
            streamer: ChatTextStreamer | None = None
            if use_stream:
                streamer = ChatTextStreamer()
                data = await self._post_stream_collect(
                    body,
                    on_content_delta=lambda piece, s=streamer: emit_delta(s.feed(piece)),
                )
            else:
                data = await self._post_with_retry(body)
            msg = data["choices"][0]["message"] or {}
            # 完整原始 content 原样返回，供调用方非流式解析 / 收口兜底；流式净化只影响 SSE delta
            content = msg.get("content") or ""
            tool_calls_out: list[dict[str, Any]] = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    arguments = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                except json.JSONDecodeError:
                    arguments = {}
                tool_calls_out.append(
                    {
                        "id": tc.get("id") or "",
                        "name": fn.get("name") or "",
                        "arguments": arguments,
                    }
                )
            if streamer is not None and not tool_calls_out:
                leftover = streamer.flush()
                if leftover:
                    emit_delta(leftover)
            out = {"content": content, "tool_calls": tool_calls_out}
            gen.set_usage(data.get("usage") if isinstance(data.get("usage"), dict) else None)
            gen.set_output(out)
            return out


def supports_tool_loop(llm: LLMClient | None) -> bool:
    """True when llm implements native tool-calling via chat_turn (not MockLLM)."""
    if llm is None or isinstance(llm, MockLLM):
        return False
    meth = getattr(type(llm), "chat_turn", None)
    return callable(meth) and meth is not LLMClient.chat_turn


def get_llm(role: str = "default") -> LLMClient:
    """按场景返回模型客户端：default/plan 走主模型；chat 可走豆包等表达模型；vlm 走视觉模型；judge 走异构裁判。"""
    client: LLMClient
    if settings.llm_provider != "openai_compatible":
        client = MockLLM()
    elif role == "vlm":
        key = (settings.vlm_api_key or "").strip()
        base_url = (settings.vlm_base_url or "").strip()
        model = (settings.vlm_model or "").strip()
        if key and base_url and model:
            client = OpenAICompatibleLLM(api_key=key, base_url=base_url, model=model)
        else:
            client = MockLLM()
    elif role == "chat" and settings.llm_chat_model:
        key = settings.llm_chat_api_key or settings.llm_api_key
        base_url = settings.llm_chat_base_url or settings.llm_base_url
        if key:
            client = OpenAICompatibleLLM(api_key=key, base_url=base_url, model=settings.llm_chat_model)
        elif settings.llm_api_key:
            client = OpenAICompatibleLLM()
        else:
            client = MockLLM()
    elif role == "judge" and settings.eval_judge_model and settings.eval_judge_api_key:
        client = OpenAICompatibleLLM(
            api_key=settings.eval_judge_api_key,
            base_url=settings.eval_judge_base_url or settings.llm_base_url,
            model=settings.eval_judge_model,
        )
    elif settings.llm_api_key:
        client = OpenAICompatibleLLM()
    else:
        client = MockLLM()
    setattr(client, "_obs_role", role)
    return client

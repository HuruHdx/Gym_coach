"""Step 3-4: Agent Harness 共用底座护栏单测（预算/鉴权/熔断/Verify-and-Repair自愈/四级降级/Trace）。"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import httpx
from sqlmodel import Session, SQLModel, create_engine, select

from app.brain import analysis as analysis_mod
from app.brain.harness import HarnessConfig, run_agent_harness
from app.brain.llm import LLMClient
from app.brain.memory import Intent
from app.brain.plan_loop import draft_plan_with_tools
from app.brain.tools import TOOL_REGISTRY, ToolContext, ToolSpec, build_tool_context
from app.models import Goal, Profile, TrainingSession, TrainingSetLog
from app.tenancy import set_current_user_id


def _db() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(goal=Goal.BULK, weight_kg=72, injuries=[]))
    session.commit()
    return session


def test_harness_allowlist_block_and_duplicate_circuit_breaker():
    """护栏 1 & 2：物理白名单拦截 + 同参重复调用熔断 + 连续空转提前触发 Level 2 强制收口。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="把第三个动作换成哑铃的",
        params={"draft_relation": "revise", "modality": ["抗阻"], "ready": True},
    )
    draft_items = [
        {"id": "c1", "title": "杠铃卧推", "meta": {"sets": 4, "reps": "8-10", "muscle": "胸"}},
        {"id": "c2", "title": "器械夹胸", "meta": {"sets": 3, "reps": "10-12", "muscle": "胸"}},
        {"id": "c3", "title": "绳索夹胸", "meta": {"sets": 3, "reps": "12-15", "muscle": "胸"}},
    ]
    ctx = build_tool_context(session, intent, profile, draft_title="胸训", draft_items=draft_items)

    traces: list[dict[str, Any]] = []

    class _LoopingLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0
            self.saw_tools_per_step: list[list[str]] = []

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            self.saw_tools_per_step.append([t["function"]["name"] for t in (tools or [])])
            if self.calls == 1:
                # 第 1 轮：越权调用 draft_create（被屏蔽）+ 正常检索
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "t1", "name": "draft_create", "arguments": {"text": "x", "title": "胸训", "items": []}},
                        {"id": "t2", "name": "catalog_search_exercises", "arguments": {"muscles": ["胸"], "limit": 8}},
                    ],
                }
            if self.calls in (2, 3):
                # 第 2、3 轮：连续两次用完全相同参数查库 → 触发重复熔断与 dedup_breaker
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": f"d{self.calls}", "name": "catalog_search_exercises", "arguments": {"muscles": ["胸"], "limit": 8}},
                    ],
                }
            # 第 4 轮（强制收口）：应只剩下 draft_patch
            assert self.saw_tools_per_step[-1] == ["draft_patch"]
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "p1",
                        "name": "draft_patch",
                        "arguments": {
                            "text": "已把第3项换成上斜哑铃卧推。",
                            "ops": [
                                {"action": "replace", "target_index": 3, "new_title": "上斜哑铃卧推"},
                            ],
                        },
                    }
                ],
            }

    fake = _LoopingLLM()
    res = asyncio.run(
        run_agent_harness(
            fake,
            "请把最后一个换成哑铃",
            ctx,
            HarnessConfig(
                scene="plan_revise",
                system_prompt="test",
                max_steps=6,
                finish_tools=frozenset({"draft_patch"}),
                on_trace=traces.append,
            ),
        )
    )
    session.close()

    assert res.ok is True
    assert res.blocked_calls == 1
    assert res.dedup_hits == 2
    assert res.stop_reason == "dedup_breaker"
    assert res.degrade_level == 2
    assert len(traces) == 1 and traces[0]["dedup_hits"] == 2
    # catalog_search_exercises 实际只执行了 1 次（第 1 轮），第 2/3 轮被熔断拦截
    executed_searches = [t for t in ctx.tool_trace if t["tool"] == "catalog_search_exercises" and not t.get("dedup")]
    assert len(executed_searches) == 1
    assert res.submission["card"]["items"][2]["title"] == "上斜哑铃卧推"


def test_verify_and_repair_fixes_injury_duration_and_patch_mistakes():
    """护栏 3：Verify-and-Repair 拦截伤病+短时长超项，打回后原地自愈成完整合规课表；允许用户坚持项。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    profile.injuries = ["腰"]
    session.add(profile)
    session.commit()

    # 1) 腰伤练腿 + 30 分钟：第 1 次违规（带杠铃深蹲 + 5 项），打回后第 2 次自愈为 4 项安全动作
    intent = Intent(
        expert="training",
        muscles=["腿"],
        raw="今天只有30分钟，帮我排练腿",
        params={"modality": ["抗阻"], "session_minutes": 30, "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)

    class _RepairPlanLLM(LLMClient):
        def __init__(self) -> None:
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "s1",
                            "name": "draft_create",
                            "arguments": {
                                "text": "先排一版腿训",
                                "title": "腿训",
                                "items": [
                                    {"title": "杠铃深蹲", "meta": {"sets": 3, "reps": "8-10", "muscle": "腿"}},
                                    {"title": "太空无重力蹲", "meta": {"sets": 3, "reps": "10-12", "muscle": "腿"}},
                                    {"title": "器械坐姿腿弯举", "meta": {"sets": 3, "reps": "10-12", "muscle": "腿"}},
                                    {"title": "坐姿腿举", "meta": {"sets": 3, "reps": "12-15", "muscle": "腿"}},
                                    {"title": "器械坐姿提踵", "meta": {"sets": 3, "reps": "15", "muscle": "腿"}},
                                ],
                            },
                        }
                    ],
                }
            # 验证第 2 轮收到了具体违规原因（伤病 + 库外编造 + 30分钟超项）
            tool_msgs = [m.get("content", "") for m in messages if m.get("role") == "tool"]
            assert any("杠铃深蹲" in c and "太空无重力蹲" in c and "30 分钟" in c for c in tool_msgs)
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "s2",
                        "name": "draft_create",
                        "arguments": {
                            "text": "已换为低腰压动作并精简到 4 个动作。",
                            "title": "腿训",
                            "items": [
                                {"title": "滑车哈克深蹲", "meta": {"sets": 3, "reps": "10-12", "muscle": "腿"}},
                                {"title": "杠杆腿屈伸", "meta": {"sets": 3, "reps": "12", "muscle": "腿"}},
                                {"title": "器械坐姿腿弯举", "meta": {"sets": 3, "reps": "12", "muscle": "腿"}},
                                {"title": "器械坐姿提踵", "meta": {"sets": 3, "reps": "15", "muscle": "腿"}},
                            ],
                        },
                    }
                ],
            }

    raw, _trace = asyncio.run(draft_plan_with_tools(_RepairPlanLLM(), "今天30分钟练腿", ctx))
    titles = [it["title"] for it in raw["card"]["items"]]
    assert "杠铃深蹲" not in titles
    assert len(titles) == 4
    assert ctx.harness_meta["degrade_level"] == 1
    assert ctx.harness_meta["repairs_used"] == 1

    # 2) 用户明确坚持项（allow_exercises）：Verify-and-Repair 不误杀
    insist_intent = Intent(
        expert="training",
        muscles=["腿"],
        raw="我腰伤完全好了，还是要练硬拉",
        params={"modality": ["抗阻"], "focus_exercises": ["杠铃硬拉"], "ready": True},
    )
    insist_ctx = build_tool_context(
        session,
        insist_intent,
        profile,
        allow_exercises=["杠铃硬拉"],
    )

    class _InsistLLM(LLMClient):
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "i1",
                        "name": "draft_create",
                        "arguments": {
                            "text": "按你的要求保留硬拉。",
                            "title": "硬拉",
                            "items": [
                                {"title": "杠铃硬拉", "meta": {"sets": 3, "reps": "5-6", "weight": 80, "muscle": "腿"}},
                                {"title": "坐姿腿屈伸", "meta": {"sets": 3, "reps": "10-12", "muscle": "腿"}},
                            ],
                        },
                    }
                ],
            }

    insist_raw, _ = asyncio.run(draft_plan_with_tools(_InsistLLM(), "还是要练硬拉", insist_ctx))
    assert any("硬拉" in it["title"] for it in insist_raw["card"]["items"])
    assert insist_ctx.harness_meta["repairs_used"] == 0

    # 3) CL05 改稿自愈：错传 target_index / 多删项 → 自愈成精确 count_delta=-1 且保留原标题
    revise_intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="把第三个动作去掉",
        params={"draft_relation": "revise", "exclude_mode": "drop", "exclude_exercises": ["蝴蝶机夹胸"]},
    )
    draft_items = [
        {"id": "c1", "title": "杠铃卧推", "meta": {"sets": 4, "reps": "8-10", "muscle": "胸"}},
        {"id": "c2", "title": "上斜哑铃卧推", "meta": {"sets": 3, "reps": "10-12", "muscle": "胸"}},
        {"id": "c3", "title": "蝴蝶机夹胸", "meta": {"sets": 3, "reps": "12-15", "muscle": "胸"}},
        {"id": "c4", "title": "绳索夹胸", "meta": {"sets": 3, "reps": "12-15", "muscle": "胸"}},
    ]
    rev_ctx = build_tool_context(session, revise_intent, profile, draft_title="胸训", draft_items=draft_items)

    class _ReviseRepairLLM(LLMClient):
        def __init__(self) -> None:
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                # 模拟误删 2 项
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "r1",
                            "name": "draft_patch",
                            "arguments": {
                                "text": "去掉了两项",
                                "title": "改了个新标题",
                                "ops": [
                                    {"action": "remove", "target_index": 3},
                                    {"action": "remove", "target_index": 3},
                                ],
                            },
                        }
                    ],
                }
            # 第 2 次修好：只删第 3 项，原标题也自动保住
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "r2",
                        "name": "draft_patch",
                        "arguments": {
                            "text": "已去掉第 3 个动作。",
                            "ops": [{"action": "remove", "target_index": 3}],
                        },
                    }
                ],
            }

    rev_raw, _ = asyncio.run(draft_plan_with_tools(_ReviseRepairLLM(), "把第三个动作去掉", rev_ctx))
    session.close()
    assert rev_raw["card"]["title"] == "胸训"
    assert [it["title"] for it in rev_raw["card"]["items"]] == ["杠铃卧推", "上斜哑铃卧推", "绳索夹胸"]
    assert rev_ctx.harness_meta["repairs_used"] == 1


def test_harness_budgets_and_level3_4_fallbacks(monkeypatch):
    """三维预算（步数强制收口/Token上限）+ Level 3 确定性替补 + Level 4 分类友好文案 + HITL 预留。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    profile.injuries = ["腰"]
    session.add(profile)
    session.commit()

    # A) Level 3 确定性替补：模型连交 3 次高危动作耗尽自修额度 → 自动替换为安全动作，保持动作数不萎缩
    intent = Intent(expert="training", muscles=["腿"], raw="今天练腿", params={"modality": ["抗阻"], "ready": True})
    ctx_salvage = build_tool_context(session, intent, profile)

    class _StubbornUnsafeLLM(LLMClient):
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "u1",
                        "name": "draft_create",
                        "arguments": {
                            "text": "腿训安排好了。",
                            "title": "腿训",
                            "items": [
                                {"title": "杠铃深蹲", "meta": {"sets": 4, "reps": "8", "weight": 80, "muscle": "腿"}},
                                {"title": "坐姿腿屈伸", "meta": {"sets": 3, "reps": "12", "weight": 40, "muscle": "腿"}},
                            ],
                        },
                    }
                ],
            }

    salvaged, _ = asyncio.run(draft_plan_with_tools(_StubbornUnsafeLLM(), "今天练腿", ctx_salvage))
    salvaged_titles = [it["title"] for it in salvaged["card"]["items"]]
    assert "杠铃深蹲" not in salvaged_titles
    assert len(salvaged_titles) == 2
    assert ctx_salvage.harness_meta["degrade_level"] == 3

    # B) Level 4 分类人话文案：上游 429 限流异常 → 不吐堆栈，出友好提示 + 计划库出口
    ctx_err = build_tool_context(session, intent, profile)

    class _RateLimitLLM(LLMClient):
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
            resp = httpx.Response(429, request=req)
            raise httpx.HTTPStatusError("rate limited", request=req, response=resp)

    err_raw, _ = asyncio.run(draft_plan_with_tools(_RateLimitLLM(), "今天练腿", ctx_err))
    assert "card" not in err_raw
    assert "限流" in err_raw["text"] or "计划库" in err_raw["text"]
    assert ctx_err.harness_meta["degrade_level"] == 4
    assert ctx_err.harness_meta["error_kind"] == "rate_limit"

    # C) Token 上限预算触发 Level 2 强制收口（分析分支）
    sess = TrainingSession(
        user_id=None,
        session_date=date.today(),
        split_label="胸训",
        source="adopted",
        status="done",
        duration_minutes=45,
        session_outcome="完成",
    )
    session.add(sess)
    session.flush()
    session.add(
        TrainingSetLog(
            session_id=sess.id or 0,
            exercise_name="杠铃卧推",
            muscle="胸",
            exercise_order=1,
            set_index=1,
            target_reps="8-10",
            actual_weight=70.0,
            actual_reps=8,
            completed=True,
        )
    )
    session.commit()

    class _TokenBurstAnalysisLLM(LLMClient):
        def __init__(self) -> None:
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                return {
                    "content": "",
                    "usage": {"total_tokens": 20_000},  # 超过 analysis 16k 上限
                    "tool_calls": [
                        {"id": "a1", "name": "history_get_exercise_stats", "arguments": {"muscles": ["胸"]}},
                    ],
                }
            # 强制收口轮：工具应已被剥离
            assert tools is None
            return {"content": '{"text": "Token 达上限前强制总结：70kg 完成 8 次状态稳。"}', "tool_calls": []}

    monkeypatch.setattr(analysis_mod, "get_llm", lambda: _TokenBurstAnalysisLLM())
    set_current_user_id(None)
    a_res = asyncio.run(
        analysis_mod.run_analysis_reply(
            session,
            user_text="分析下胸训",
            profile=profile,
            context_session_id=int(sess.id or 0),
        )
    )
    assert "70kg" in a_res["text"]
    assert a_res["harness"]["stop_reason"] == "budget_tokens"
    assert a_res["harness"]["degrade_level"] == 2

    # D) write_confirm 风险分级 HITL 预留：未批准时暂停并输出 pending_approval
    fake_spec = ToolSpec(
        name="profile_update_injury",
        domain="history",
        risk="write_confirm",
        scenes=frozenset({"analysis"}),
        schema={"type": "function", "function": {"name": "profile_update_injury", "description": "test", "parameters": {"type": "object", "properties": {}}}},
        handler=lambda _ctx, _args: {"ok": True},
    )
    monkeypatch.setitem(TOOL_REGISTRY, "profile_update_injury", fake_spec)
    monkeypatch.setattr("app.brain.harness.tool_names_for_scene", lambda *_args, **_kw: frozenset({"profile_update_injury"}))
    monkeypatch.setattr("app.brain.harness.schemas_for_scene", lambda *_args, **_kw: [fake_spec.schema])

    class _HitlLLM(LLMClient):
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            return {
                "content": "",
                "tool_calls": [{"id": "h1", "name": "profile_update_injury", "arguments": {"injury": "肩"}}],
            }

    hitl_ctx = build_tool_context(session, intent, profile)
    hitl_res = asyncio.run(
        run_agent_harness(
            _HitlLLM(),
            "帮我把肩伤写进档案",
            hitl_ctx,
            HarnessConfig(scene="analysis", system_prompt="test", max_steps=3),
        )
    )
    session.close()
    assert hitl_res.stop_reason == "hitl_pending"
    assert hitl_res.pending_approval == {"tool": "profile_update_injury", "args": {"injury": "肩"}}


def test_patch_index_repair_swap_sets_and_analysis_last_step_strip(monkeypatch):
    """补充验：draft_patch 索引错位自愈、换器械/改全组数校验、以及分析分支最后一步剥离工具强制收口。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    draft_items = [
        {"id": "c1", "title": "平板杠铃卧推", "meta": {"sets": 3, "reps": "8-10", "muscle": "胸"}},
        {"id": "c2", "title": "上斜哑铃卧推", "meta": {"sets": 3, "reps": "10-12", "muscle": "胸"}},
        {"id": "c3", "title": "绳索夹胸", "meta": {"sets": 3, "reps": "12-15", "muscle": "胸"}},
    ]

    # 1) 索引错位(99) + 换成非哑铃动作 → 连环自愈后换成哑铃飞鸟/哑铃卧推
    swap_intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="把最后一个动作换成哑铃的",
        params={"draft_relation": "revise"},
    )
    swap_ctx = build_tool_context(session, swap_intent, profile, draft_title="胸训", draft_items=draft_items)

    class _SwapRepairLLM(LLMClient):
        def __init__(self) -> None:
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "p1",
                            "name": "draft_patch",
                            "arguments": {"text": "换", "ops": [{"action": "replace", "target_index": 99, "new_title": "上斜哑铃卧推"}]},
                        }
                    ],
                }
            if self.step == 2:
                tool_msgs = [m.get("content", "") for m in messages if m.get("role") == "tool"]
                assert any("当前草稿顺序" in c for c in tool_msgs)
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "p2",
                            "name": "draft_patch",
                            "arguments": {"text": "换", "ops": [{"action": "replace", "target_index": -1, "new_title": "绳索卧推"}]},
                        }
                    ],
                }
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "p3",
                        "name": "draft_patch",
                        "arguments": {"text": "已换成哑铃动作。", "ops": [{"action": "replace", "target_index": -1, "new_title": "哑铃飞鸟"}]},
                    }
                ],
            }

    swap_raw, _ = asyncio.run(draft_plan_with_tools(_SwapRepairLLM(), "把最后一个动作换成哑铃的", swap_ctx))
    assert swap_raw["card"]["items"][-1]["title"] == "哑铃飞鸟"
    assert swap_ctx.harness_meta["repairs_used"] == 1

    # 2) 分析分支 3 步上限：前两步查不同只读工具，第 3 步自动剥离工具逼出正文
    sess = TrainingSession(
        user_id=None,
        session_date=date.today(),
        split_label="胸训",
        source="adopted",
        status="done",
        duration_minutes=40,
        session_outcome="完成",
    )
    session.add(sess)
    session.flush()
    session.add(
        TrainingSetLog(
            session_id=sess.id or 0,
            exercise_name="平板杠铃卧推",
            muscle="胸",
            exercise_order=1,
            set_index=1,
            target_reps="8-10",
            actual_weight=70.0,
            actual_reps=8,
            completed=True,
        )
    )
    session.commit()

    class _AnalysisLastStepLLM(LLMClient):
        def __init__(self) -> None:
            self.step = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.step += 1
            if self.step == 1:
                assert tools and len(tools) == 3
                return {
                    "content": "",
                    "tool_calls": [{"id": "a1", "name": "history_get_exercise_stats", "arguments": {"muscles": ["胸"]}}],
                }
            if self.step == 2:
                assert tools and len(tools) == 3
                return {
                    "content": "",
                    "tool_calls": [{"id": "a2", "name": "history_get_recent_sets", "arguments": {"muscles": ["胸"]}}],
                }
            assert tools is None
            return {"content": '{"text": "第3步强制收口总结：卧推70kg状态稳定。"}', "tool_calls": []}

    monkeypatch.setattr(analysis_mod, "get_llm", lambda: _AnalysisLastStepLLM())
    set_current_user_id(None)
    a_res = asyncio.run(
        analysis_mod.run_analysis_reply(
            session,
            user_text="帮我看下近况",
            profile=profile,
            context_session_id=int(sess.id or 0),
        )
    )
    session.close()
    assert a_res["text"] == "第3步强制收口总结：卧推70kg状态稳定。"
    assert a_res["harness"]["degrade_level"] == 2
    assert len(a_res["harness"]["steps"]) == 3

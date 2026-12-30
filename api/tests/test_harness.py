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
    from sqlalchemy.pool import StaticPool

    # StaticPool + check_same_thread=False：并行只读各自开 Session 仍共享同一内存库
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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


def test_harness_parallel_read_partial_degrade(monkeypatch):
    """同轮多只读并行：单路超时/报错局部降级，其余结果正常合并返回。"""
    import json as _json

    from app.brain.harness import HarnessConfig, run_agent_harness
    from app.brain import tools as tools_mod
    from app.brain.tools import TOOL_REGISTRY, ToolSpec

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="chat",
        muscles=["胸"],
        raw="热量多少，上次卧推多重",
        params={"capabilities": ["nutrition", "recall"], "topic": "qa"},
    )
    ctx = build_tool_context(session, intent, profile)

    def _ok_handler(_ctx, _args):
        return {"ok": True, "value": 42, "text": "ok-tool"}

    def _boom_handler(_ctx, _args):
        raise RuntimeError("injected failure")

    fake_ok = ToolSpec(
        name="__test_read_ok",
        domain="history",
        risk="read",
        scenes=frozenset({"chat", "multi"}),
        handler=_ok_handler,
        schema={
            "type": "function",
            "function": {
                "name": "__test_read_ok",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    )
    fake_boom = ToolSpec(
        name="__test_read_boom",
        domain="nutrition",
        risk="read",
        scenes=frozenset({"chat", "multi"}),
        handler=_boom_handler,
        schema={
            "type": "function",
            "function": {
                "name": "__test_read_boom",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    )
    TOOL_REGISTRY["__test_read_ok"] = fake_ok
    TOOL_REGISTRY["__test_read_boom"] = fake_boom
    real_specs = tools_mod.specs_for_scene

    def _patched_specs(scene, *, ctx=None):
        base = real_specs(scene, ctx=ctx)
        if scene == "chat":
            return [*base, fake_ok, fake_boom]
        return base

    monkeypatch.setattr(tools_mod, "specs_for_scene", _patched_specs)

    class _ParallelLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0
            self.tool_payloads: list[dict] = []

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "r1", "name": "__test_read_ok", "arguments": {}},
                        {"id": "r2", "name": "__test_read_boom", "arguments": {}},
                    ],
                }
            for m in messages:
                if m.get("role") == "tool":
                    self.tool_payloads.append(_json.loads(m["content"]))
            return {
                "content": "按已查到的信息：热量先按档案，卧推那边这项暂未查到。",
                "tool_calls": [],
            }

    llm = _ParallelLLM()
    try:
        res = asyncio.run(
            run_agent_harness(
                llm,
                "请查热量和卧推",
                ctx,
                HarnessConfig(
                    scene="chat",
                    system_prompt="test",
                    max_steps=3,
                    finish_tools=frozenset(),
                    read_tool_timeout_sec=3.0,
                    check_expression=False,
                ),
            )
        )
    finally:
        TOOL_REGISTRY.pop("__test_read_ok", None)
        TOOL_REGISTRY.pop("__test_read_boom", None)
        session.close()

    assert res.ok is True
    assert res.tool_degrades >= 1
    assert any(p.get("ok") is True and p.get("value") == 42 for p in llm.tool_payloads)
    assert any(p.get("ok") is False and p.get("fallback_hint") for p in llm.tool_payloads)
    assert "暂未查到" in res.text or "热量" in res.text


def test_harness_read_tool_real_timeout_degrades(monkeypatch):
    """单路只读真超时（TimeoutError）局部降级，不炸整轮。"""
    import json as _json
    import time as _time

    from app.brain.harness import HarnessConfig, run_agent_harness
    from app.brain import tools as tools_mod
    from app.brain.tools import TOOL_REGISTRY, ToolSpec

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="chat", muscles=[], raw="查一下", params={"topic": "qa"})
    ctx = build_tool_context(session, intent, profile)

    def _slow_handler(_ctx, _args):
        _time.sleep(1.5)
        return {"ok": True, "value": "too-late"}

    def _ok_handler(_ctx, _args):
        return {"ok": True, "value": 7}

    fake_slow = ToolSpec(
        name="__test_read_slow",
        domain="history",
        risk="read",
        scenes=frozenset({"chat", "multi"}),
        handler=_slow_handler,
        schema={
            "type": "function",
            "function": {
                "name": "__test_read_slow",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    )
    fake_ok = ToolSpec(
        name="__test_read_fast",
        domain="nutrition",
        risk="read",
        scenes=frozenset({"chat", "multi"}),
        handler=_ok_handler,
        schema={
            "type": "function",
            "function": {
                "name": "__test_read_fast",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    )
    TOOL_REGISTRY["__test_read_slow"] = fake_slow
    TOOL_REGISTRY["__test_read_fast"] = fake_ok
    real_specs = tools_mod.specs_for_scene

    def _patched_specs(scene, *, ctx=None):
        base = real_specs(scene, ctx=ctx)
        if scene == "chat":
            return [*base, fake_slow, fake_ok]
        return base

    monkeypatch.setattr(tools_mod, "specs_for_scene", _patched_specs)

    class _TimeoutLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0
            self.tool_payloads: list[dict] = []

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "s1", "name": "__test_read_slow", "arguments": {}},
                        {"id": "f1", "name": "__test_read_fast", "arguments": {}},
                    ],
                }
            for m in messages:
                if m.get("role") == "tool":
                    self.tool_payloads.append(_json.loads(m["content"]))
            return {"content": "快的那路查到了，慢的那项先跳过。", "tool_calls": []}

    llm = _TimeoutLLM()
    try:
        res = asyncio.run(
            run_agent_harness(
                llm,
                "请并行查询",
                ctx,
                HarnessConfig(
                    scene="chat",
                    system_prompt="test",
                    max_steps=3,
                    finish_tools=frozenset(),
                    read_tool_timeout_sec=0.2,
                    check_expression=False,
                ),
            )
        )
    finally:
        TOOL_REGISTRY.pop("__test_read_slow", None)
        TOOL_REGISTRY.pop("__test_read_fast", None)
        session.close()

    assert res.ok is True
    assert res.tool_degrades >= 1
    assert any(p.get("ok") is True and p.get("value") == 7 for p in llm.tool_payloads)
    assert any(
        p.get("ok") is False and "超时" in str(p.get("error") or "") for p in llm.tool_payloads
    )


def test_harness_expression_pollution_triggers_repair():
    """3B：出稿含黑话/裸 TDEE 时触发有限自修，最终稿被清洗。"""
    from app.brain.harness import (
        HarnessConfig,
        expression_pollution_hits,
        run_agent_harness,
        sanitize_coach_text,
    )

    dirty = "当前档案目标参考 TDEE 约 2000，模板库暂无专门计划。"
    assert "TDEE" in expression_pollution_hits(dirty)
    assert "当前档案目标参考" in expression_pollution_hits(dirty)
    # 「大卡」不能当解释词，否则「TDEE约2663大卡」会漏检
    assert "TDEE" in expression_pollution_hits("TDEE约2663大卡")
    assert not expression_pollution_hits("每天大概总消耗约2663大卡")
    cleaned = sanitize_coach_text(dirty)
    assert "TDEE" not in cleaned
    assert "当前档案目标参考" not in cleaned
    assert "模板库暂无" not in cleaned

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="chat", muscles=[], raw="减脂吃多少", params={"topic": "qa"})
    ctx = build_tool_context(session, intent, profile)

    class _DirtyThenCleanLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "当前档案目标参考：TDEE约2663，模板库暂无成套。",
                    "tool_calls": [],
                }
            # 自修打回后应给出干净稿
            return {
                "content": "按你的身体情况，每天大概总消耗约 **2663 大卡**，先盯温和缺口就行。",
                "tool_calls": [],
            }

    res = asyncio.run(
        run_agent_harness(
            _DirtyThenCleanLLM(),
            "减脂吃多少",
            ctx,
            HarnessConfig(
                scene="chat",
                system_prompt="test",
                max_steps=3,
                finish_tools=frozenset(),
                max_expression_repairs=1,
                check_expression=True,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert res.expression_repairs == 1
    assert "TDEE" not in res.text
    assert "模板库暂无" not in res.text
    assert "大概总消耗" in res.text


def test_harness_post_draft_text_pass_when_short_intro():
    """多意图：短 draft_create 导语通过校验后，再走 1 步无工具合并正文（对齐 M02）。"""

    class _ShortDraftThenMergeLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "unused"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "d1",
                            "name": "draft_create",
                            "arguments": {
                                "title": "25分钟居家燃脂",
                                "text": "今天帮你排好了燃脂课。",
                                "items": [
                                    {
                                        "id": "c1",
                                        "title": "开合跳",
                                        "meta": {"sets": 3, "reps": "40秒", "muscle": "全身"},
                                    }
                                ],
                            },
                        }
                    ],
                }
            assert tools is None or tools == []
            return {
                "content": (
                    "卷腹不能局部瘦肚子，全身减脂才管用。"
                    "下面这场燃脂课一起安排上，动作明细看卡片就行。"
                ),
                "tool_calls": [],
            }

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["全身"],
        raw="卷腹有用吗，顺便排25分钟燃脂",
        params={"capabilities": ["qa", "plan"], "modality": ["HIIT"], "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)
    res = asyncio.run(
        run_agent_harness(
            _ShortDraftThenMergeLLM(),
            "卷腹有用吗，顺便排25分钟燃脂",
            ctx,
            HarnessConfig(
                scene="multi",
                system_prompt="test",
                max_steps=4,
                finish_tools=frozenset({"draft_create"}),
                continue_for_text_after_finish=True,
                min_finish_text_len=80,
                check_expression=False,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert res.submission is not None
    assert res.stop_reason == "completed_text_pass"
    assert "局部瘦肚子" in res.text or "卷腹" in res.text
    assert len(res.text) >= 80 or "燃脂课" in res.text
    assert any(s.get("post_draft_text_pass") for s in res.steps)


def test_pending_text_pass_repair_second_chat_ends_with_user():
    """pending_text_pass 的 3B 自修：无工具第二次 chat_turn 必须以 user 结尾。"""

    class _DirtyMergeLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0
            self.freeform: list[list[dict[str, Any]]] = []

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "unused"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if tools is None:
                self.freeform.append([dict(m) for m in messages])
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "d1",
                            "name": "draft_create",
                            "arguments": {
                                "title": "25分钟居家燃脂",
                                "text": "今天帮你排好了燃脂课。",
                                "items": [
                                    {
                                        "id": "c1",
                                        "title": "开合跳",
                                        "meta": {
                                            "sets": 3,
                                            "reps": "40秒",
                                            "muscle": "全身",
                                            "modality": "HIIT",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                }
            if self.calls == 2:
                return {
                    "content": "今天先力量打底，当前档案目标参考 TDEE约2000。",
                    "tool_calls": [],
                }
            return {
                "content": "这场以 HIIT 为主，开合跳做 3 组，跟着卡片练就行。",
                "tool_calls": [],
            }

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["全身"],
        raw="卷腹有用吗，顺便排25分钟燃脂",
        params={"capabilities": ["qa", "plan"], "modality": ["HIIT"], "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)
    llm = _DirtyMergeLLM()
    res = asyncio.run(
        run_agent_harness(
            llm,
            "卷腹有用吗，顺便排25分钟燃脂",
            ctx,
            HarnessConfig(
                scene="multi",
                system_prompt="test",
                max_steps=4,
                finish_tools=frozenset({"draft_create"}),
                continue_for_text_after_finish=True,
                min_finish_text_len=80,
                check_expression=True,
                max_expression_repairs=1,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert len(llm.freeform) == 2
    repair_messages = llm.freeform[1]
    assert repair_messages[-2]["role"] == "assistant"
    assert repair_messages[-1]["role"] == "user"
    assert "力量打底" in str(repair_messages[-2]["content"])
    assert "修正" in str(repair_messages[-1]["content"])


def test_harness_budget_tokens_force_finish_still_runs_post_draft_text_pass():
    """budget_tokens 兜底交卷通过后，仍应走 _run_post_draft_text_pass 输出合并正文。"""

    class _BudgetThenDraftThenMergeLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "unused"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "usage": {"total_tokens": 500},
                    "tool_calls": [
                        {
                            "id": "q1",
                            "name": "history_get_exercise_stats",
                            "arguments": {"muscles": ["胸"]},
                        }
                    ],
                }
            if self.calls == 2:
                # force_finish 轮：提交草稿（导语偏短）
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "d1",
                            "name": "draft_create",
                            "arguments": {
                                "title": "胸训",
                                "text": "今天帮你排好了胸课。",
                                "items": [
                                    {
                                        "id": "c1",
                                        "title": "杠铃卧推",
                                        "meta": {"sets": 3, "reps": "8-10", "muscle": "胸"},
                                    }
                                ],
                            },
                        }
                    ],
                }
            assert tools is None or tools == []
            return {
                "content": (
                    "上次卧推大约 70kg 完成 8 次，状态稳。"
                    "今天这堂胸课按卡片练就行，注意肩胛收稳。"
                ),
                "tool_calls": [],
            }

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="上次卧推多少，顺便排胸",
        params={"capabilities": ["recall", "plan"], "modality": ["抗阻"], "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)
    res = asyncio.run(
        run_agent_harness(
            _BudgetThenDraftThenMergeLLM(),
            "上次卧推多少，顺便排胸",
            ctx,
            HarnessConfig(
                scene="multi",
                system_prompt="test",
                max_steps=4,
                max_tokens=400,
                finish_tools=frozenset({"draft_create"}),
                continue_for_text_after_finish=True,
                min_finish_text_len=0,
                check_expression=False,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert res.submission is not None
    assert res.stop_reason == "completed_text_pass"
    assert "70kg" in res.text or "卧推" in res.text
    assert any(s.get("post_draft_text_pass") for s in res.steps)


def test_harness_min_finish_text_len_zero_unconditional_text_pass():
    """min_finish_text_len=0 时，即使交卷导语超过 80 字也无条件触发合并正文 Pass。"""

    long_intro = (
        "先说结论：卷腹本身不能局部瘦肚子，全身热量缺口加上规律抗阻和有氧才会真正掉脂，"
        "所以别指望每天两百个卷腹就能把小腹练没；今天先把燃脂课排上，动作看卡片跟着做就行。"
    )
    assert len(long_intro) >= 80

    class _LongIntroThenMergeLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "unused"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "d1",
                            "name": "draft_create",
                            "arguments": {
                                "title": "25分钟居家燃脂",
                                "text": long_intro,
                                "items": [
                                    {
                                        "id": "c1",
                                        "title": "开合跳",
                                        "meta": {"sets": 3, "reps": "40秒", "muscle": "全身"},
                                    }
                                ],
                            },
                        }
                    ],
                }
            assert tools is None or tools == []
            return {
                "content": (
                    "卷腹不能局部瘦肚子，全身减脂才管用。"
                    "下面这场燃脂课一起安排上，动作明细看卡片就行。"
                ),
                "tool_calls": [],
            }

    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["全身"],
        raw="卷腹有用吗，顺便排25分钟燃脂",
        params={"capabilities": ["qa", "plan"], "modality": ["HIIT"], "ready": True},
    )
    ctx = build_tool_context(session, intent, profile)
    res = asyncio.run(
        run_agent_harness(
            _LongIntroThenMergeLLM(),
            "卷腹有用吗，顺便排25分钟燃脂",
            ctx,
            HarnessConfig(
                scene="multi",
                system_prompt="test",
                max_steps=4,
                finish_tools=frozenset({"draft_create"}),
                continue_for_text_after_finish=True,
                min_finish_text_len=0,
                check_expression=False,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert res.stop_reason == "completed_text_pass"
    assert "局部瘦肚子" in res.text or "燃脂课" in res.text
    assert any(s.get("post_draft_text_pass") for s in res.steps)


def test_arbitrate_main_cards_prefers_training_draft():
    """Artifact 主卡仲裁：同时有 training_draft 与 exercise_ref 时只留草稿主卡。"""
    from app.brain.harness import arbitrate_main_cards

    blocks = [
        {"kind": "text", "text": "先答疑再出课"},
        {
            "kind": "card",
            "card_type": "exercise_ref",
            "title": "开合跳",
            "items": [{"id": "ex-1", "title": "开合跳"}],
            "meta": {"source": "knowledge"},
        },
        {
            "kind": "card",
            "card_type": "training_draft",
            "title": "减脂课",
            "items": [{"id": "c1", "title": "开合跳", "meta": {"sets": 3, "reps": "30秒", "muscle": "全身"}}],
        },
        {
            "kind": "card",
            "card_type": "plan_recommend",
            "title": "附卡",
            "items": [],
            "meta": {"attached": True},
        },
        {
            "kind": "card",
            "card_type": "profile_confirm",
            "title": "同步更新训练档案？",
            "status": "pending",
            "items": [],
        },
    ]
    out = arbitrate_main_cards(blocks)
    types = [b.get("card_type") for b in out if isinstance(b, dict) and b.get("card_type")]
    assert "training_draft" in types
    assert "exercise_ref" not in types
    # attached 附卡保留
    assert any(b.get("card_type") == "plan_recommend" for b in out if isinstance(b, dict))
    # profile_confirm 不参与主卡互斥，始终放行共存
    assert "profile_confirm" in types


def test_card_text_structure_mismatch_flags_strength_claim_on_cardio_card():
    """3B：卡片 modality 全是有氧/HIIT 而正文宣称力量打底 → 图文不一致命中。"""
    from app.brain.harness import card_text_structure_mismatch, draft_structure_facts

    plan = {
        "card": {
            "card_type": "training_draft",
            "items": [
                {
                    "title": "跑步机慢跑",
                    "meta": {"sets": 1, "reps": "20分钟", "muscle": "全身", "modality": "有氧"},
                },
                {
                    "title": "开合跳",
                    "meta": {"sets": 3, "reps": "40秒", "muscle": "全身", "modality": "HIIT"},
                },
            ],
        }
    }
    hits = card_text_structure_mismatch("今天先力量打底，再练后有氧收尾。", plan)
    assert hits and "图文不一致" in hits[0]
    assert not card_text_structure_mismatch("今天以有氧和 HIIT 循环为主，练后拉伸。", plan)

    facts = draft_structure_facts(plan)
    assert "最终卡片动作事实" in facts
    assert "跑步机慢跑" in facts
    assert "课型:有氧" in facts


def test_card_text_structure_mismatch_weight_bind_conflict_and_history_cite():
    """嘴卡重量：正文绑 60kg 但卡片 40kg 打回；引用上次 55 今天往 60 且卡片 60 放行。"""
    from app.brain.harness import card_text_structure_mismatch

    plan = {
        "card": {
            "card_type": "training_draft",
            "items": [
                {
                    "title": "杠铃卧推",
                    "meta": {
                        "sets": 4,
                        "reps": "8-10",
                        "muscle": "胸",
                        "modality": "抗阻",
                        "weight": 40,
                    },
                }
            ],
        }
    }
    bad = card_text_structure_mismatch("卧推今天往 60kg 试，感受一下胸的发力。", plan)
    assert bad and "嘴卡重量不一致" in bad[0]

    plan["card"]["items"][0]["meta"]["weight"] = 60
    ok = card_text_structure_mismatch(
        "卧推上次 55kg，今天往 60kg 试，稳一点。",
        plan,
    )
    assert ok == []


def test_card_text_structure_mismatch_weight_bind_no_cross_clause_false_positive():
    """跨逗号多动作各自绑重量：不得把后半句 kg 错绑到前半句动作上误杀。"""
    from app.brain.harness import card_text_structure_mismatch

    plan = {
        "card": {
            "card_type": "training_draft",
            "items": [
                {
                    "title": "杠铃卧推",
                    "meta": {
                        "sets": 4,
                        "reps": "8-10",
                        "muscle": "胸",
                        "modality": "抗阻",
                        "weight": 70,
                    },
                },
                {
                    "title": "绳索夹胸",
                    "meta": {
                        "sets": 3,
                        "reps": "12",
                        "muscle": "胸",
                        "modality": "抗阻",
                        "weight": 15,
                    },
                },
            ],
        }
    }
    assert (
        card_text_structure_mismatch(
            "杠铃卧推按 70kg 练，绳索夹胸先用 15kg。",
            plan,
        )
        == []
    )


def test_card_text_structure_mismatch_weight_bind_keeps_decimal_kg():
    """分句不得劈断 57.5kg；小数建议重量 vs 卡片应对齐判定。"""
    from app.brain.harness import card_text_structure_mismatch

    plan = {
        "card": {
            "card_type": "training_draft",
            "items": [
                {
                    "title": "高位下拉",
                    "meta": {
                        "sets": 4,
                        "reps": "10",
                        "muscle": "背",
                        "modality": "抗阻",
                        "weight": 55,
                    },
                }
            ],
        }
    }
    bad = card_text_structure_mismatch("高位下拉往 57.5kg 试，肩胛收稳。", plan)
    assert bad and "嘴卡重量不一致" in bad[0]

    plan["card"]["items"][0]["meta"]["weight"] = 57.5
    assert card_text_structure_mismatch("高位下拉往 57.5kg 试，肩胛收稳。", plan) == []


def test_verify_plan_submission_blocks_weight_hallucination_jump():
    """无疲劳无伤病且用户未点名重量时，卡片相对历史 ±40% 跳变应打回。"""
    from sqlmodel import Session, SQLModel, create_engine, select

    from app.brain.memory import Intent
    from app.brain.plan_loop import _verify_plan_submission
    from app.brain.tools import build_tool_context
    from app.models import ExerciseStats, Goal, Profile, utcnow

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    db = Session(engine)
    db.add(Profile(goal=Goal.BULK, weight_kg=75, injuries=[]))
    db.add(
        ExerciseStats(
            exercise_name="杠铃卧推",
            last_weight=50.0,
            last_reps=8,
            trend="→",
            updated_at=utcnow(),
        )
    )
    db.commit()
    profile = db.exec(select(Profile).limit(1)).first()
    intent = Intent(
        expert="training",
        muscles=["胸"],
        raw="帮我排个胸",
        params={"modality": ["抗阻"], "ready": True},
    )
    ctx = build_tool_context(db, intent, profile)
    plan = {
        "text": "ok",
        "card": {
            "title": "胸训",
            "items": [
                {
                    "title": "杠铃卧推",
                    "meta": {
                        "sets": 4,
                        "reps": "8-10",
                        "muscle": "胸",
                        "modality": "抗阻",
                        "weight": 80,
                    },
                },
                {
                    "title": "绳索夹胸",
                    "meta": {"sets": 3, "reps": "12", "muscle": "胸", "modality": "抗阻", "weight": 15},
                },
            ],
        },
    }
    bad = _verify_plan_submission(plan, ctx, "draft_create", {})
    assert any("幻觉级跳变" in v for v in bad)

    # 同重不拦；用户点名重量豁免
    plan["card"]["items"][0]["meta"]["weight"] = 50
    assert not any("幻觉级跳变" in v for v in _verify_plan_submission(plan, ctx, "draft_create", {}))

    plan["card"]["items"][0]["meta"]["weight"] = 80
    intent_spec = Intent(
        expert="training",
        muscles=["胸"],
        raw="帮我排胸，卧推往 80kg 试",
        params={"modality": ["抗阻"], "ready": True},
    )
    ctx_spec = build_tool_context(db, intent_spec, profile)
    assert not any(
        "幻觉级跳变" in v for v in _verify_plan_submission(plan, ctx_spec, "draft_create", {})
    )
    db.close()


def test_is_corrupted_coach_reply_and_safe_fallback():
    """公共守门：拦截纯数字/空串/JSON 碎片，放行正常简短中文；兜底按场景分流。"""
    from app.brain.harness import is_corrupted_coach_reply, safe_coach_fallback

    assert is_corrupted_coach_reply("20250802")
    assert is_corrupted_coach_reply("4")
    assert is_corrupted_coach_reply("")
    assert is_corrupted_coach_reply('{"text":')
    assert is_corrupted_coach_reply("ok")
    assert not is_corrupted_coach_reply("先坐下休息，别硬撑。")
    assert not is_corrupted_coach_reply("动作不错，继续保持节奏。")
    assert not is_corrupted_coach_reply("组次可以落在 {8-12} 这个区间里练。")

    red = safe_coach_fallback(safety_risk="medical_red_flag")
    assert "停止训练" in red or "停" in red
    assert "120" in red
    assert "就医" in red

    caution = safe_coach_fallback(safety_risk="medical_caution")
    assert "医生" in caution
    assert "高风险" in caution or "腹部" in caution

    off = safe_coach_fallback(is_off_topic=True)
    assert "健身" in off

    soft = safe_coach_fallback()
    assert "再发一次" in soft or "卡顿" in soft


def test_produce_usable_coach_text_strips_leading_json_residue():
    """孤立前导闭括号洗掉；成对括号和正常中文/Markdown 保留。"""
    import asyncio

    from app.brain.harness import peel_stray_json_edges, produce_usable_coach_text

    assert peel_stray_json_edges("} 你现在马上停下，坐下休息。") == "你现在马上停下，坐下休息。"
    assert peel_stray_json_edges("]] 先停下来，别硬撑着继续。") == "先停下来，别硬撑着继续。"
    kept = peel_stray_json_edges("下次可以 **小幅** 多推 1～2 次，动作别变形。")
    assert kept.startswith("下次可以")
    assert "{8-12}" in peel_stray_json_edges("组次参考 {8-12} 就可以。")

    async def _ok() -> str:
        return "} 你现在马上停下，坐下休息。"

    text, err = asyncio.run(produce_usable_coach_text(_ok))
    assert err is None
    assert text.startswith("你现在马上停下")
    assert not text.startswith("}")


def test_harness_plain_text_corrupted_retries_then_fallback():
    """无 finish_tools 纯文本出口：首轮乱码静默重试，仍乱码走友好兜底。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="chat", muscles=[], raw="今天怎么样", params={"topic": "qa"})
    ctx = build_tool_context(session, intent, profile)

    class _CorruptLLM(LLMClient):
        def __init__(self) -> None:
            self.calls = 0

        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            return {"text": "fallback"}

        async def chat_turn(self, messages, tools=None, *, temperature=0.4):
            self.calls += 1
            return {"content": "20250802", "tool_calls": []}

    llm = _CorruptLLM()
    res = asyncio.run(
        run_agent_harness(
            llm,
            "今天怎么样",
            ctx,
            HarnessConfig(
                scene="chat",
                system_prompt="test",
                finish_tools=frozenset(),
                max_steps=2,
                check_expression=False,
            ),
        )
    )
    session.close()
    assert res.ok is True
    assert llm.calls >= 2
    assert "120" not in res.text  # 普通场景不走医疗兜底
    assert "再发一次" in res.text or "卡顿" in res.text
    assert "20250802" not in res.text

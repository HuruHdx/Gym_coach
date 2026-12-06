"""Langfuse Cloud 可观测封装测试：无 Key 静默降级、SDK 异常兜底、全链路 Span/Generation/DebugTrace 串联。"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import Any

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain import observability as obs_mod
from app.brain.harness import HarnessConfig, run_agent_harness
from app.brain.llm import OpenAICompatibleLLM
from app.brain.memory import Intent
from app.brain.pipeline import run_chat_pipeline
from app.brain.tools import build_tool_context
from app.config import settings
from app.models import DebugTrace, Goal, Profile


def _db() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(goal=Goal.BULK, weight_kg=72, injuries=[]))
    session.commit()
    return session


def test_langfuse_disabled_without_keys_is_noop(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_tracing", True)
    monkeypatch.setattr(settings, "langfuse_public_key", "")
    monkeypatch.setattr(settings, "langfuse_secret_key", "")
    obs_mod.reset_langfuse_client()

    assert obs_mod.is_langfuse_enabled() is False
    assert obs_mod.get_langfuse_client() is None

    with obs_mod.trace_chat_turn(user_text="今天练胸") as tr:
        assert tr.trace_id is None
        with obs_mod.observe_span(name="harness.plan_fresh", as_type="agent") as sp:
            sp.set_output({"ok": True})
        with obs_mod.observe_generation(name="llm.chat_turn", model="deepseek-v4-flash") as gen:
            gen.set_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})


def test_langfuse_auto_disabled_under_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_dummy.py::test_x")
    monkeypatch.setattr(settings, "langfuse_tracing", True)
    monkeypatch.setattr(settings, "langfuse_public_key", "pk-lf-test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sk-lf-test")
    obs_mod.reset_langfuse_client()

    assert obs_mod.is_langfuse_enabled() is False
    assert obs_mod.get_langfuse_client() is None


def test_langfuse_init_failure_degrades_gracefully(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(settings, "langfuse_tracing", True)
    monkeypatch.setattr(settings, "langfuse_public_key", "pk-lf-test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sk-lf-test")
    obs_mod.reset_langfuse_client()

    import langfuse

    def _boom(**_kwargs):
        raise RuntimeError("network blocked")

    monkeypatch.setattr(langfuse, "Langfuse", _boom)
    assert obs_mod.get_langfuse_client() is None
    obs_mod.reset_langfuse_client()


def test_langfuse_waterfall_spans_generations_and_debug_trace(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    records: list[dict[str, Any]] = []
    propagated: list[dict[str, Any]] = []

    class _FakeObs:
        def __init__(self, rec: dict[str, Any]) -> None:
            self.rec = rec

        def update(self, **kwargs: Any) -> None:
            self.rec["updates"].append(kwargs)

    class _FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            self.init_kwargs = kwargs

        @contextmanager
        def start_as_current_observation(self, *, name: str, as_type: str = "span", **kwargs: Any):
            rec = {"name": name, "as_type": as_type, "kwargs": kwargs, "updates": []}
            records.append(rec)
            yield _FakeObs(rec)

        def get_current_trace_id(self) -> str:
            return "lf-trace-001"

        def get_trace_url(self, *, trace_id: str | None = None) -> str:
            return f"https://cloud.langfuse.com/trace/{trace_id}"

        def flush(self) -> None:
            pass

        def shutdown(self) -> None:
            pass

    @contextmanager
    def _fake_propagate(**kwargs: Any):
        propagated.append(kwargs)
        yield

    import langfuse

    monkeypatch.setattr(langfuse, "Langfuse", _FakeLangfuse)
    monkeypatch.setattr(langfuse, "propagate_attributes", _fake_propagate)
    monkeypatch.setattr(settings, "langfuse_tracing", True)
    monkeypatch.setattr(settings, "langfuse_public_key", "pk-lf-demo")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sk-lf-demo")
    monkeypatch.setattr(settings, "langfuse_host", "https://cloud.langfuse.com")
    obs_mod.reset_langfuse_client()

    # 1) 验证 OpenAICompatibleLLM.chat_turn + Harness + Tool Span 全部接入同一条瀑布流
    session = _db()
    profile = session.exec(select(Profile).limit(1)).first()
    intent = Intent(expert="training", muscles=["胸"], raw="今天练胸", params={"modality": ["抗阻"], "ready": True})
    ctx = build_tool_context(session, intent, profile)

    llm = OpenAICompatibleLLM()
    calls = {"n": 0}

    async def _fake_post(body: dict[str, Any], *, max_retries: int = 2) -> dict[str, Any]:
        del body, max_retries
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {"name": "catalog_search_exercises", "arguments": '{"muscles":["胸"]}'},
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_2",
                                "function": {
                                    "name": "draft_create",
                                    "arguments": '{"text":"胸训排好了","title":"胸训","items":[{"title":"哑铃卧推","meta":{"sets":4,"reps":"8-10","muscle":"胸"}}]}',
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 160, "completion_tokens": 40, "total_tokens": 200},
        }

    monkeypatch.setattr(llm, "_post_with_retry", _fake_post)

    with obs_mod.trace_chat_turn(user_text="今天练胸", session_id="conv-1", tags=["gym-coach"]):
        res = asyncio.run(
            run_agent_harness(
                llm,
                "今天练胸",
                ctx,
                HarnessConfig(scene="plan_fresh", system_prompt="sys", finish_tools=frozenset({"draft_create"})),
            )
        )

    assert res.ok is True
    names = [(r["name"], r["as_type"]) for r in records]
    assert ("gym_coach_chat", "chain") in names
    assert ("harness.plan_fresh", "agent") in names
    assert ("tool.catalog_search_exercises", "tool") in names
    assert ("tool.draft_create", "tool") in names
    gens = [r for r in records if r["name"] == "llm.chat_turn" and r["as_type"] == "generation"]
    assert len(gens) == 2
    assert gens[0]["updates"][0]["usage_details"] == {"input": 120, "output": 25, "total": 145}
    assert propagated[0]["session_id"] == "conv-1"

    # 2) 验证 run_chat_pipeline 把 langfuse trace_id / trace_url 持久化进 DebugTrace
    records.clear()

    async def _fake_rewrite(text: str, **_kwargs):
        return Intent(expert="chat", muscles=[], raw=text, params={"topic": "chitchat", "agent": "coach_chat"})

    monkeypatch.setattr("app.brain.graph.rewrite_intent", _fake_rewrite)
    monkeypatch.setattr("app.brain.graph.get_llm", lambda: None)

    reply = asyncio.run(run_chat_pipeline(session, "嗨，今天休息"))
    trace = session.get(DebugTrace, reply.trace_id)
    assert trace is not None
    assert trace.payload["langfuse"] == {
        "trace_id": "lf-trace-001",
        "trace_url": "https://cloud.langfuse.com/trace/lf-trace-001",
    }

    # 3) 验证多轮评测显式传入 conversation_id 与 trace_tags 时能穿透到 propagate_attributes
    propagated.clear()
    from app.brain.graph import invoke_chat_graph

    asyncio.run(
        invoke_chat_graph(
            session,
            user_text="嗨，今天休息",
            draft_title=None,
            draft_items=[],
            conversation_id="eval-CL01-deadbeef",
            eval_mode=False,
            trace_tags=["gym-coach", "eval", "eval-thread", "coach"],
        )
    )
    session.close()
    obs_mod.reset_langfuse_client()

    assert propagated[-1]["session_id"] == "eval-CL01-deadbeef"
    assert propagated[-1]["tags"] == ["gym-coach", "eval", "eval-thread", "coach"]

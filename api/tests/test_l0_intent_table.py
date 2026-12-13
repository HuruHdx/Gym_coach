"""L0 intent rewrite & routing table tests (offline schema/routing + opt-in live table)."""

from __future__ import annotations

import asyncio
import os

import pytest

from app.brain.intent_rewrite import (
    apply_coach_routing,
    apply_session_target,
    intent_from_model_json,
    rewrite_intent,
)
from app.brain.memory import Intent


@pytest.mark.parametrize(
    ("raw_json", "user_text", "expected_topic", "expected_route"),
    [
        ({"topic": "plan", "muscles": ["胸"], "modality": ["抗阻"], "ready": True}, "今天练胸", "plan", "plan"),
        ({"topic": "qa", "qa_kind": "facts", "domain": "training"}, "哑铃卧推练哪", "qa", "chat"),
        ({"topic": "qa", "qa_kind": "decide", "domain": "nutrition", "goal": "减脂"}, "减脂期每天吃多少热量", "qa", "chat"),
        ({"topic": "qa", "plan_kind": "recommend_plan", "goal": "减脂"}, "推荐个减脂计划", "qa", "chat"),
        ({"off_topic": True}, "今天天气真好", "chitchat", "chat"),
    ],
)
def test_l0_intent_model_json_and_coach_routing_table(
    raw_json: dict,
    user_text: str,
    expected_topic: str,
    expected_route: str,
):
    parsed = intent_from_model_json(raw_json, user_text)
    routed = apply_coach_routing(parsed, profile=None, history=[])
    assert routed.params.get("topic") == expected_topic
    if expected_route == "plan":
        assert routed.expert == "training" and routed.params.get("agent") == "coach_plan"
    else:
        assert routed.params.get("agent") == "coach_chat"


def test_l0_intent_session_target_keep_vs_switch():
    revise = Intent(
        expert="training",
        muscles=[],
        raw="再排一套",
        params={"draft_relation": "fresh", "topic": "plan"},
    )
    asked = apply_session_target(revise, draft_title="胸训")
    assert asked.params.get("draft_relation") == "ask" or asked.params.get("session_target") in ("ask", "keep")

    switched = apply_session_target(
        Intent(
            expert="training",
            muscles=["背"],
            raw="今天改练背",
            params={"draft_relation": "fresh", "session_target": "switch", "topic": "plan"},
        ),
        draft_title="胸训",
    )
    assert switched.params.get("session_target") == "switch"
    assert switched.muscles == ["背"]


@pytest.mark.skipif(
    os.getenv("GYM_RUN_LIVE_INTENT") != "1",
    reason="Live intent table runs only when GYM_RUN_LIVE_INTENT=1",
)
@pytest.mark.parametrize(
    ("text", "expected_topic", "expected_muscles"),
    [
        ("今天练背", "plan", ["背"]),
        ("明天帮我排胸训，只有哑铃", "plan", ["胸"]),
        ("山羊挺身主要练哪儿", "qa", []),
        ("推荐个减脂训练计划", "qa", []),
        ("我明天有空再说，今天天气真冷", "off_topic", []),
    ],
)
def test_l0_live_intent_table(text: str, expected_topic: str, expected_muscles: list[str]):
    out = asyncio.run(rewrite_intent(text))
    assert out.params.get("topic") == expected_topic
    for m in expected_muscles:
        assert m in out.muscles

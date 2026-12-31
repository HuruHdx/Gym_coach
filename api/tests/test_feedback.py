from datetime import date

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.feedback import submit_feedback
from app.models import (
    ActiveChat,
    ChatTurn,
    DebugTrace,
    Experience,
    FeedbackEvent,
    Goal,
    Profile,
)
from app.schemas import FeedbackRequest


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_downvote_captures_snapshot_from_trace():
    session = _session()
    session.add(Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70))
    session.add(ActiveChat(conversation_id="c1"))
    session.add(
        ChatTurn(
            conversation_id="c1",
            session_day=date.today(),
            role="user",
            text="深蹲怎么做",
        )
    )
    session.add(
        ChatTurn(
            conversation_id="c1",
            session_day=date.today(),
            role="assistant",
            text="深蹲要保持膝盖朝脚尖方向。",
        )
    )
    session.add(
        DebugTrace(
            user_text="深蹲怎么做",
            payload={
                "graph": {"route": "chat", "steps": []},
                "intent": {
                    "muscles": ["腿"],
                    "params": {
                        "agent": "coach_chat",
                        "topic": "qa",
                        "domain": "training",
                        "rewrite": "问深蹲做法",
                    },
                },
                "grounding": {
                    "branch": "knowledge",
                    "kb": {"queried": True, "hit": False, "reason": "class"},
                    "citations": [],
                },
                "blocks": [{"kind": "text", "text": "深蹲要保持膝盖朝脚尖方向。"}],
            },
        )
    )
    session.commit()
    trace = session.exec(select(DebugTrace)).first()
    assert trace is not None and trace.id is not None

    event = submit_feedback(
        session,
        FeedbackRequest(
            rating="down",
            tags=["bad_answer"],
            note="答非所问",
            trace_id=trace.id,
        ),
    )
    assert event.id is not None
    assert event.rating == "down"
    assert event.tags == ["bad_answer"]
    assert event.note == "答非所问"
    assert event.question == "深蹲怎么做"
    assert "膝盖" in event.answer
    assert event.export_status == "pending"
    snap = event.snapshot or {}
    assert snap.get("route") == "chat"
    assert snap.get("branch") == "knowledge"
    assert snap.get("intent", {}).get("topic") == "qa"
    assert snap.get("profile", {}).get("goal") == "增肌"

    again = submit_feedback(
        session,
        FeedbackRequest(rating="up", tags=[], note="", trace_id=trace.id),
    )
    assert again.id == event.id
    assert again.rating == "up"
    assert again.export_status == "discarded"
    assert len(session.exec(select(FeedbackEvent)).all()) == 1
    session.close()


def test_downvote_allows_empty_tags_then_inplace_update():
    """一键点踩可 tags=[] 落库；后续补选标签/备注原地覆盖，不新建重复行。"""
    session = _session()
    session.add(DebugTrace(user_text="你好", payload={"blocks": [{"kind": "text", "text": "你好"}]}))
    session.commit()
    trace = session.exec(select(DebugTrace)).first()
    assert trace is not None and trace.id is not None

    first = submit_feedback(
        session, FeedbackRequest(rating="down", tags=[], trace_id=trace.id)
    )
    assert first.id is not None
    assert first.rating == "down"
    assert first.tags == []
    assert first.export_status == "pending"
    assert len(session.exec(select(FeedbackEvent)).all()) == 1

    again = submit_feedback(
        session,
        FeedbackRequest(
            rating="down",
            tags=["slow"],
            note="回复偏慢",
            trace_id=trace.id,
        ),
    )
    assert again.id == first.id
    assert again.tags == ["slow"]
    assert again.note == "回复偏慢"
    assert again.export_status == "pending"
    assert len(session.exec(select(FeedbackEvent)).all()) == 1
    session.close()


def test_chat_turn_persists_trace_id_for_reload():
    from app.brain.memory_context import load_conversation_messages, save_exchange

    session = _session()
    session.add(ActiveChat(conversation_id="c-trace"))
    session.add(DebugTrace(user_text="深蹲怎么做", payload={}))
    session.commit()
    trace = session.exec(select(DebugTrace)).first()
    assert trace is not None and trace.id is not None

    turn_id = save_exchange(
        session,
        "深蹲怎么做",
        [{"kind": "text", "text": "膝盖朝脚尖。"}],
        trace_id=trace.id,
    )
    assert turn_id is not None
    stored = session.get(ChatTurn, turn_id)
    assert stored is not None
    assert stored.trace_id == trace.id

    payload = load_conversation_messages(session, "c-trace")
    assistant = [m for m in payload["messages"] if m["role"] == "assistant"]
    assert len(assistant) == 1
    assert assistant[0]["trace_id"] == trace.id
    assert assistant[0]["turn_id"] == turn_id
    session.close()

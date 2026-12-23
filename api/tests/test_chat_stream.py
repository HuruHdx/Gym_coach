from __future__ import annotations

import asyncio
import json
from fastapi.testclient import TestClient

from app.brain.stream_events import (
    JsonStringFieldStreamer,
    StreamEmitter,
    emit_delta,
    emit_reset_text,
    emit_stage,
    format_sse,
    stream_scope,
)
from app.main import app


def test_json_string_field_streamer_basic_and_chunked():
    raw = '```json\n{"meta":"ignore \\"text\\":\\"bad\\"","text":"你好\\n世界\\"！\\u0041"}\n```'
    streamer = JsonStringFieldStreamer("text")
    out = []
    for i in range(0, len(raw), 3):
        out.append(streamer.feed(raw[i : i + 3]))
    assert "".join(out) == '你好\n世界"！A'
    assert streamer.done is True


def test_json_string_field_streamer_ignores_other_fields():
    raw = '{"basis":["增肌","新手"],"text":"直接开练。","extra":"尾部"}'
    streamer = JsonStringFieldStreamer("text")
    out = "".join(streamer.feed(ch) for ch in raw)
    assert out == "直接开练。"


def test_stream_emitter_noop_outside_scope():
    # 未挂载 emitter 时静默 no-op，不影响非流式链路
    emit_stage("intent", "正在理解")
    emit_delta("你好")
    emit_reset_text()


def test_format_sse_roundtrip():
    chunk = format_sse("stage", {"stage": "intent", "label": "正在理解你的需求…"})
    assert chunk.startswith("event: stage\ndata: ")
    assert chunk.endswith("\n\n")
    data = json.loads(chunk.split("data: ", 1)[1].strip())
    assert data["stage"] == "intent"
    assert data["label"] == "正在理解你的需求…"


def test_stream_emitter_queue_order():
    async def _run():
        emitter = StreamEmitter()
        with stream_scope(emitter):
            emit_stage("intent", "理解中")
            emit_delta("你")
            emit_delta("好")
            emit_reset_text()
            emitter.close()
        return [ev async for ev in emitter.iter_events()]

    got = asyncio.run(_run())
    assert [e["event"] for e in got] == ["stage", "delta", "delta", "reset_text"]
    assert got[0]["data"]["label"] == "理解中"
    assert got[1]["data"]["text"] == "你"
    assert got[2]["data"]["text"] == "好"


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_chat_stream_endpoint_emits_stage_and_done(monkeypatch):
    from app.auth import AuthContext, bind_auth
    from app.routers import brain as brain_router
    from app.schemas import AgentReply, TextBlock

    async def _fake_pipeline(session, user_text, **kwargs):
        emit_stage("intent", "正在理解你的需求…")
        emit_delta("今天")
        emit_delta("练胸。")
        return AgentReply(
            blocks=[TextBlock(text="今天练胸。")],
            suggestions=[],
            trace_id=123,
            turn_id=456,
        )

    monkeypatch.setattr(brain_router, "run_chat_pipeline", _fake_pipeline)
    monkeypatch.setattr(brain_router, "get_or_create_active_conversation_id", lambda s: "conv-test")

    def _override_auth():
        return AuthContext(token="test-token", user_id=1)

    app.dependency_overrides[bind_auth] = _override_auth
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/chat/stream",
            json={"text": "今天练什么"},
        )
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        events = _parse_sse(resp.text)
        names = [n for n, _ in events]
        assert "stage" in names
        assert "delta" in names
        assert names[-1] == "done"
        done_payload = events[-1][1]
        assert done_payload["trace_id"] == 123
        assert done_payload["turn_id"] == 456
        assert done_payload["blocks"][0]["text"] == "今天练胸。"
    finally:
        app.dependency_overrides.pop(bind_auth, None)

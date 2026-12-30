from __future__ import annotations

import asyncio
import json
from fastapi.testclient import TestClient

from app.brain.stream_events import (
    ChatTextStreamer,
    JsonStringFieldStreamer,
    StreamEmitter,
    emit_delta,
    emit_reset_text,
    emit_stage,
    format_sse,
    stream_scope,
)
from app.main import app


def _feed_chunks(streamer: ChatTextStreamer, raw: str, size: int = 1) -> str:
    parts: list[str] = []
    for i in range(0, len(raw), size):
        parts.append(streamer.feed(raw[i : i + size]))
    leftover = streamer.flush()
    if leftover:
        parts.append(leftover)
    return "".join(parts)


def test_chat_text_streamer_passthrough_chinese_and_short_flush():
    """普通中文多 chunk 零延迟透传；极短回复经 flush 完整吐出。"""
    streamer = ChatTextStreamer()
    assert streamer.feed("先") == "先"
    assert streamer.state == "PASSTHROUGH"
    assert streamer.feed("说实话") == "说实话"
    assert streamer.flush() == ""

    # 前导空白后极短回复：DETECT 缓冲空白，见字后立即透传；flush 兜底不丢字
    s2 = ChatTextStreamer()
    assert s2.feed("  ") == ""
    assert s2.state == "DETECT"
    assert s2.feed("好") == "  好"
    assert s2.state == "PASSTHROUGH"
    assert s2.flush() == ""

    # 仅空白后结束：flush 吐出短缓冲，避免空吞
    s3 = ChatTextStreamer()
    assert s3.feed("\n") == ""
    assert s3.flush() == "\n"


def test_chat_text_streamer_unwraps_json_and_fenced_json():
    """跨 chunk 的 {"text":...} 与 ```json 围栏 → 只吐纯中文，绝不吐外壳。"""
    raw = '{"text":"先说实话：\\n1. **蛋白够**"}'
    out = _feed_chunks(ChatTextStreamer(), raw, size=3)
    assert out == "先说实话：\n1. **蛋白够**"
    assert "{" not in out
    assert '"text"' not in out
    assert "`" not in out

    fenced = '```json\n{"text":"先说实话：\\n1. **蛋白够**"}\n```'
    out2 = _feed_chunks(ChatTextStreamer(), fenced, size=2)
    assert out2 == "先说实话：\n1. **蛋白够**"
    assert "{" not in out2
    assert "```" not in out2
    assert "text" not in out2


def test_chat_text_streamer_structural_json_without_text_is_silent():
    """不含 text 键的纯结构 JSON → 静默不泄露任何 JSON 字符。"""
    raw = '{"action":"foo","ok":true}'
    out = _feed_chunks(ChatTextStreamer(), raw, size=1)
    assert out == ""
    assert "{" not in out
    assert "action" not in out

    s = ChatTextStreamer()
    assert s.feed("{") == ""
    assert s.state == "JSON_UNWRAP"
    assert s.flush() == ""


def test_chat_text_streamer_plain_markdown_code_block_passthrough():
    """普通 Markdown 代码块（非 JSON 对象）不被误吞。"""
    raw = "```\n深蹲 3x8\n```"
    out = _feed_chunks(ChatTextStreamer(), raw, size=1)
    assert out == raw

    # 行内反引号 / 非围栏：首字符 ` 后不是 ``` → 透传
    inline = "`RPE` 到 8 即可"
    assert _feed_chunks(ChatTextStreamer(), inline, size=2) == inline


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

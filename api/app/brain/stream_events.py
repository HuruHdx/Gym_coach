"""轻量 SSE 流式事件总线（ContextVar 作用域）与增量 JSON 文本提取器。

设计目标：
- 非流式调用（POST /api/chat、/api/eval/*、后台评测）不挂 emitter，所有 emit_* 均为 O(1) no-op；
- 流式调用（POST /api/chat/stream）挂上 StreamEmitter 后，图节点、Harness 工具、LLM 客户端可直接推送
  stage / delta / reset_text 事件，不污染既有函数签名与评测契约。
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, AsyncIterator, Iterator


class StreamEmitter:
    """单次聊天请求的协程内事件队列。"""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._closed = False

    def put(self, event: str, data: dict[str, Any]) -> None:
        if self._closed:
            return
        self._queue.put_nowait({"event": event, "data": data})

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put_nowait(None)

    async def iter_events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item


_STREAM_EMITTER: ContextVar[StreamEmitter | None] = ContextVar("chat_stream_emitter", default=None)
_STREAM_JSON_TEXT: ContextVar[bool] = ContextVar("chat_stream_json_text", default=False)
_STREAM_CHAT_TEXT: ContextVar[bool] = ContextVar("chat_stream_chat_text", default=False)


@contextmanager
def stream_scope(emitter: StreamEmitter) -> Iterator[StreamEmitter]:
    token = _STREAM_EMITTER.set(emitter)
    try:
        yield emitter
    finally:
        _STREAM_EMITTER.reset(token)


@contextmanager
def stream_json_text(enabled: bool = True) -> Iterator[None]:
    """标记当前 complete_json 调用用于输出用户可见的 {"text":"..."}，允许增量吐字。"""
    token = _STREAM_JSON_TEXT.set(bool(enabled))
    try:
        yield
    finally:
        _STREAM_JSON_TEXT.reset(token)


@contextmanager
def stream_chat_turn_text(enabled: bool = True) -> Iterator[None]:
    """标记当前 chat_turn 调用的纯文本 content 可实时推送给用户。"""
    token = _STREAM_CHAT_TEXT.set(bool(enabled))
    try:
        yield
    finally:
        _STREAM_CHAT_TEXT.reset(token)


def should_stream_json_text() -> bool:
    return _STREAM_EMITTER.get() is not None and _STREAM_JSON_TEXT.get()


def should_stream_chat_text() -> bool:
    return _STREAM_EMITTER.get() is not None and _STREAM_CHAT_TEXT.get()


def current_stream_emitter() -> StreamEmitter | None:
    return _STREAM_EMITTER.get()


def is_streaming() -> bool:
    return _STREAM_EMITTER.get() is not None


def emit_stage(stage: str, label: str) -> None:
    emitter = _STREAM_EMITTER.get()
    if emitter is None or not label:
        return
    emitter.put("stage", {"stage": stage, "label": label})


def emit_delta(text: str) -> None:
    emitter = _STREAM_EMITTER.get()
    if emitter is None or not text:
        return
    emitter.put("delta", {"text": text})


def emit_reset_text() -> None:
    """触发 3B 黑话自修或乱码重试时，通知前端清空此前流出的半成品正文。"""
    emitter = _STREAM_EMITTER.get()
    if emitter is None:
        return
    emitter.put("reset_text", {})


def format_sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


class JsonStringFieldStreamer:
    """从流式 JSON 片段中增量提取指定顶层字符串字段（默认 `text`）的解码内容。

    兼容：
    - 前导空白或 ```json 代码围栏
    - 字段前出现其他键（只匹配 `\"<field>\"` 后紧跟 `:` 再跟 `\"` 的字符串值）
    - 跨 chunk 拆分的转义字符（`\\n`、`\\\"`、`\\uXXXX` 等）
    """

    _SIMPLE_ESCAPES = {
        '"': '"',
        "\\": "\\",
        "/": "/",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
    }

    def __init__(self, field_name: str = "text") -> None:
        self._target_key = f'"{field_name}"'
        self._state: str = "SEEK_KEY"  # SEEK_KEY | SEEK_COLON | SEEK_QUOTE | IN_VALUE | DONE
        self._buf: str = ""
        self._escaping: bool = False
        self._unicode_buf: str | None = None

    @property
    def done(self) -> bool:
        return self._state == "DONE"

    def feed(self, chunk: str) -> str:
        if not chunk or self._state == "DONE":
            return ""
        out: list[str] = []
        i = 0
        n = len(chunk)

        if self._state != "IN_VALUE":
            self._buf += chunk
            while self._state not in ("IN_VALUE", "DONE"):
                if self._state == "SEEK_KEY":
                    idx = self._buf.find(self._target_key)
                    if idx < 0:
                        # 保留尾部防跨 chunk 截断 key
                        keep = max(len(self._target_key) - 1, 0)
                        if len(self._buf) > keep:
                            self._buf = self._buf[-keep:]
                        return ""
                    self._buf = self._buf[idx + len(self._target_key) :]
                    self._state = "SEEK_COLON"
                elif self._state == "SEEK_COLON":
                    stripped = self._buf.lstrip(" \t\r\n")
                    if not stripped:
                        self._buf = ""
                        return ""
                    if stripped[0] == ":":
                        self._buf = stripped[1:]
                        self._state = "SEEK_QUOTE"
                    else:
                        # 不是真正的键（例如出现在前面字符串值里），继续向后找
                        self._buf = stripped[1:]
                        self._state = "SEEK_KEY"
                elif self._state == "SEEK_QUOTE":
                    stripped = self._buf.lstrip(" \t\r\n")
                    if not stripped:
                        self._buf = ""
                        return ""
                    if stripped[0] == '"':
                        chunk = stripped[1:]
                        self._buf = ""
                        self._state = "IN_VALUE"
                        i = 0
                        n = len(chunk)
                    else:
                        # 该键的值不是字符串，放弃继续找
                        self._buf = stripped[1:]
                        self._state = "SEEK_KEY"

        while i < n and self._state == "IN_VALUE":
            ch = chunk[i]
            i += 1
            if self._unicode_buf is not None:
                self._unicode_buf += ch
                if len(self._unicode_buf) == 4:
                    try:
                        out.append(chr(int(self._unicode_buf, 16)))
                    except ValueError:
                        out.append("\\u" + self._unicode_buf)
                    self._unicode_buf = None
                continue
            if self._escaping:
                self._escaping = False
                if ch == "u":
                    self._unicode_buf = ""
                elif ch in self._SIMPLE_ESCAPES:
                    out.append(self._SIMPLE_ESCAPES[ch])
                else:
                    out.append(ch)
                continue
            if ch == "\\":
                self._escaping = True
                continue
            if ch == '"':
                self._state = "DONE"
                break
            out.append(ch)

        return "".join(out)

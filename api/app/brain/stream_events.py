"""轻量 SSE 流式事件总线（ContextVar 作用域）与增量 JSON 文本提取器。

设计目标：
- 非流式调用（POST /api/chat、/api/eval/*、后台评测）不挂 emitter，所有 emit_* 均为 O(1) no-op；
- 流式调用（POST /api/chat/stream）挂上 StreamEmitter 后，图节点、Harness 工具、LLM 客户端可直接推送
  stage / delta / reset_text 事件，不污染既有函数签名与评测契约。
"""

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, AsyncIterator, Iterator

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


class StreamEmitter:
    """单次聊天请求的事件队列（支持跨线程安全投递与断连取消信号）。"""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._closed = False
        self._lock = threading.Lock()
        self.cancelled = threading.Event()
        try:
            self._loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            self._loop_thread_id: int | None = threading.get_ident()
        except RuntimeError:
            self._loop = None
            self._loop_thread_id = None

    def _safe_put_nowait(self, item: dict[str, Any] | None) -> None:
        try:
            self._queue.put_nowait(item)
        except Exception:  # noqa: BLE001
            pass

    def _enqueue(self, item: dict[str, Any] | None) -> None:
        loop = self._loop
        if loop is not None and threading.get_ident() != self._loop_thread_id:
            if loop.is_closed():
                return
            try:
                loop.call_soon_threadsafe(self._safe_put_nowait, item)
            except RuntimeError:
                pass
            return
        self._safe_put_nowait(item)

    def put(self, event: str, data: dict[str, Any]) -> None:
        with self._lock:
            if self._closed:
                return
        self._enqueue({"event": event, "data": data})

    def cancel(self) -> None:
        """置位断连取消标志，通知上游流式 LLM 立即中止止损。"""
        self.cancelled.set()

    def is_cancelled(self) -> bool:
        return self.cancelled.is_set()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.cancelled.set()
        self._enqueue(None)

    async def iter_events(self, *, heartbeat_sec: float | None = None) -> AsyncIterator[dict[str, Any]]:
        while True:
            if heartbeat_sec is not None and heartbeat_sec > 0:
                try:
                    item = await asyncio.wait_for(self._queue.get(), timeout=heartbeat_sec)
                except asyncio.TimeoutError:
                    yield {"event": "__ping__", "data": {}}
                    continue
            else:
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
    - 严格只在顶层对象（brace_depth == 1 且不在数组/字符串内）的键位置匹配目标字段
    - 跨 chunk 拆分的转义字符（`\\n`、`\\\"`、`\\uXXXX` 及 UTF-16 代理对合成 Emoji）
    - 非法 `\\u` 序列回退字面量并重新处理当前字符，绝不吞闭合引号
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
        self._field_name = field_name
        # SCAN | SEEK_COLON | SEEK_QUOTE | IN_VALUE | DONE
        self._state: str = "SCAN"
        # 顶层 JSON 语法追踪（用于 SCAN 阶段精准定位顶层键）
        self._brace_depth: int = 0
        self._bracket_depth: int = 0
        self._in_string: bool = False
        self._str_escape: bool = False
        self._expect_top_key: bool = False
        self._capturing_key: bool = False
        self._key_chars: list[str] = []
        # IN_VALUE 阶段转义与 UTF-16 代理对状态
        self._escaping: bool = False
        self._unicode_buf: str | None = None
        self._high_surrogate: int | None = None

    @property
    def done(self) -> bool:
        return self._state == "DONE"

    def _flush_high_surrogate(self, out: list[str]) -> None:
        if self._high_surrogate is not None:
            out.append("\ufffd")
            self._high_surrogate = None

    def _handle_code_unit(self, code: int, out: list[str]) -> None:
        if self._high_surrogate is not None:
            if 0xDC00 <= code <= 0xDFFF:
                cp = 0x10000 + ((self._high_surrogate - 0xD800) << 10) + (code - 0xDC00)
                self._high_surrogate = None
                out.append(chr(cp))
                return
            # 前一个高代理项没有紧跟低代理项，替换成 U+FFFD 后再处理当前码元
            out.append("\ufffd")
            self._high_surrogate = None

        if 0xD800 <= code <= 0xDBFF:
            self._high_surrogate = code
        elif 0xDC00 <= code <= 0xDFFF:
            out.append("\ufffd")
        else:
            out.append(chr(code))

    def feed(self, chunk: str) -> str:
        if not chunk or self._state == "DONE":
            return ""
        out: list[str] = []
        i = 0
        n = len(chunk)

        while i < n and self._state != "DONE":
            ch = chunk[i]
            i += 1

            if self._state == "SCAN":
                if self._brace_depth == 0:
                    # 忽略前导空白、```json 代码围栏等，直到遇到顶层对象的 '{'
                    if ch == "{":
                        self._brace_depth = 1
                        self._expect_top_key = True
                    continue

                if self._in_string:
                    if self._str_escape:
                        self._str_escape = False
                        if self._capturing_key:
                            self._key_chars.append(self._SIMPLE_ESCAPES.get(ch, ch))
                        continue
                    if ch == "\\":
                        self._str_escape = True
                        continue
                    if ch == '"':
                        self._in_string = False
                        if self._capturing_key:
                            key_name = "".join(self._key_chars)
                            self._key_chars.clear()
                            self._capturing_key = False
                            if key_name == self._field_name:
                                self._state = "SEEK_COLON"
                        continue
                    if self._capturing_key:
                        self._key_chars.append(ch)
                    continue

                # 不在字符串内
                if ch in " \t\r\n":
                    continue
                if ch == '"':
                    self._in_string = True
                    self._str_escape = False
                    if self._brace_depth == 1 and self._bracket_depth == 0 and self._expect_top_key:
                        self._capturing_key = True
                        self._key_chars.clear()
                        self._expect_top_key = False
                    else:
                        self._capturing_key = False
                    continue
                if ch == "{":
                    self._brace_depth += 1
                    self._expect_top_key = False
                    continue
                if ch == "}":
                    self._brace_depth = max(0, self._brace_depth - 1)
                    if self._brace_depth == 0:
                        self._expect_top_key = False
                    continue
                if ch == "[":
                    self._bracket_depth += 1
                    self._expect_top_key = False
                    continue
                if ch == "]":
                    self._bracket_depth = max(0, self._bracket_depth - 1)
                    continue
                if ch == "," and self._brace_depth == 1 and self._bracket_depth == 0:
                    self._expect_top_key = True
                    continue
                if ch == ":" and self._brace_depth == 1 and self._bracket_depth == 0:
                    self._expect_top_key = False
                    continue
                continue

            if self._state == "SEEK_COLON":
                if ch in " \t\r\n":
                    continue
                if ch == ":":
                    self._state = "SEEK_QUOTE"
                else:
                    # 失配：切回 SCAN 并重新处理当前字符（不吞字符/左引号）
                    self._state = "SCAN"
                    i -= 1
                continue

            if self._state == "SEEK_QUOTE":
                if ch in " \t\r\n":
                    continue
                if ch == '"':
                    self._state = "IN_VALUE"
                else:
                    # 该顶层键的值不是字符串（如数字/数组/对象/null），回退 SCAN 并重新处理当前字符
                    self._state = "SCAN"
                    i -= 1
                continue

            # self._state == "IN_VALUE"
            if self._unicode_buf is not None:
                if ch in _HEX_DIGITS:
                    self._unicode_buf += ch
                    if len(self._unicode_buf) == 4:
                        code = int(self._unicode_buf, 16)
                        self._unicode_buf = None
                        self._handle_code_unit(code, out)
                    continue
                # 非法十六进制字符：回退字面量并重新处理当前字符（防止吞掉闭合引号等）
                self._flush_high_surrogate(out)
                out.append("\\u" + self._unicode_buf)
                self._unicode_buf = None
                i -= 1
                continue

            if self._escaping:
                self._escaping = False
                if ch == "u":
                    self._unicode_buf = ""
                    continue
                self._flush_high_surrogate(out)
                if ch in self._SIMPLE_ESCAPES:
                    out.append(self._SIMPLE_ESCAPES[ch])
                else:
                    out.append(ch)
                continue

            if ch == "\\":
                self._escaping = True
                continue

            if ch == '"':
                self._flush_high_surrogate(out)
                self._state = "DONE"
                break

            self._flush_high_surrogate(out)
            out.append(ch)

        return "".join(out)


class ChatTextStreamer:
    """chat_turn 流式正文自适应净化器：拦截 JSON 外壳 / ```json 围栏，透传纯文本。

    状态机：
    - DETECT：短缓冲观察首个非空字符，决定切入 PASSTHROUGH 或 JSON_UNWRAP；
    - PASSTHROUGH：零延迟直传（普通中文 / 非 JSON 的 Markdown 代码块）；
    - JSON_UNWRAP：委托 JsonStringFieldStreamer("text") 只吐解码后的纯文本；
      若整段无合法顶层 "text" 字段，绝不向前端泄露原始 JSON 字符。
    """

    _WS = frozenset(" \t\r\n")

    def __init__(self) -> None:
        # DETECT | PASSTHROUGH | JSON_UNWRAP
        self._state: str = "DETECT"
        self._buf: str = ""
        self._unwrapper: JsonStringFieldStreamer | None = None

    @property
    def state(self) -> str:
        return self._state

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        if self._state == "PASSTHROUGH":
            return chunk
        if self._state == "JSON_UNWRAP":
            assert self._unwrapper is not None
            return self._unwrapper.feed(chunk)
        # DETECT
        self._buf += chunk
        return self._resolve_detect()

    def flush(self) -> str:
        """流结束收口：DETECT 态下吐出安全的短缓冲；JSON/围栏前缀静默丢弃不泄露。"""
        if self._state == "PASSTHROUGH":
            return ""
        if self._state == "JSON_UNWRAP":
            # 未闭合的 JSON 字符串值不强制吐尾——避免泄露半截转义序列；
            # 无 "text" 字段的结构 JSON 也保持静默。
            return ""
        if not self._buf:
            return ""
        stripped = self._buf.lstrip()
        if stripped.startswith("{") or stripped.startswith("`"):
            self._buf = ""
            return ""
        out = self._buf
        self._buf = ""
        self._state = "PASSTHROUGH"
        return out

    def _enter_json_unwrap(self) -> str:
        self._state = "JSON_UNWRAP"
        self._unwrapper = JsonStringFieldStreamer("text")
        buf = self._buf
        self._buf = ""
        return self._unwrapper.feed(buf)

    def _enter_passthrough(self) -> str:
        self._state = "PASSTHROUGH"
        out = self._buf
        self._buf = ""
        return out

    def _resolve_detect(self) -> str:
        buf = self._buf
        i = 0
        n = len(buf)
        while i < n and buf[i] in self._WS:
            i += 1
        if i >= n:
            return ""

        first = buf[i]
        if first != "{" and first != "`":
            return self._enter_passthrough()
        if first == "{":
            return self._enter_json_unwrap()
        return self._resolve_fence(i)

    def _resolve_fence(self, start: int) -> str:
        """首非空为 `：确认是否为 ``` 围栏，且围栏内是否为 JSON 对象。"""
        rest = self._buf[start:]

        # 尽快否定：第二个/第三个非空字符已出现但构不成 ```
        if len(rest) >= 2 and rest[1] != "`":
            return self._enter_passthrough()
        if len(rest) >= 3 and rest[2] != "`":
            return self._enter_passthrough()

        non_empty = 0
        hit_newline = False
        hit_limit = False
        for ch in rest:
            if ch == "\n":
                hit_newline = True
                break
            if ch not in self._WS:
                non_empty += 1
                if non_empty >= 16:
                    hit_limit = True
                    break

        if not rest.startswith("```"):
            # 仍可能补全为 ```，继续等；触及换行或 16 非空上限则按普通文本放行
            if hit_newline or hit_limit:
                return self._enter_passthrough()
            return ""

        # 已确认 ``` 围栏：跳过可选语言标签与空白，观察内容首非空字符
        after = rest[3:]
        k = 0
        while k < len(after) and (after[k].isalnum() or after[k] in "-_"):
            k += 1
        while k < len(after) and after[k] in self._WS:
            k += 1

        if k >= len(after):
            # 围栏已开但正文未到：继续等；flush 时会因 ` 前缀静默丢弃
            if hit_limit:
                # 16 非空全耗在围栏头/语言标签上仍无正文——按普通 Markdown 放行，避免误吞
                return self._enter_passthrough()
            return ""

        if after[k] == "{":
            return self._enter_json_unwrap()
        # 普通 Markdown 代码块（非 JSON 对象）→ 零伤害透传
        return self._enter_passthrough()

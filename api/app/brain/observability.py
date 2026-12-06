"""Langfuse Cloud 可观测封装：零侵入埋点 + 缺 Key/异常静默降级，绝不阻塞主对话链路。"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from app.config import settings

log = logging.getLogger("gym.observability")

_LOCK = threading.Lock()
_CLIENT: Any = None
_CLIENT_KEY: tuple[str, str, str] | None = None
_TRACE_INFO: ContextVar[dict[str, str] | None] = ContextVar("langfuse_trace_info", default=None)


def is_langfuse_enabled() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return bool(
        settings.langfuse_tracing
        and (settings.langfuse_public_key or "").strip()
        and (settings.langfuse_secret_key or "").strip()
    )


def reset_langfuse_client() -> None:
    """测试或热更新配置时重置客户端缓存。"""
    global _CLIENT, _CLIENT_KEY
    with _LOCK:
        _CLIENT = None
        _CLIENT_KEY = None


def get_langfuse_client() -> Any | None:
    """返回单例 Langfuse 客户端；未配置 Key 或初始化异常时返回 None。"""
    global _CLIENT, _CLIENT_KEY
    if not is_langfuse_enabled():
        return None
    pub = settings.langfuse_public_key.strip()
    sec = settings.langfuse_secret_key.strip()
    host = (settings.langfuse_host or "https://cloud.langfuse.com").strip()
    key = (pub, sec, host)
    with _LOCK:
        if _CLIENT is not None and _CLIENT_KEY == key:
            return _CLIENT
        try:
            from langfuse import Langfuse

            _CLIENT = Langfuse(public_key=pub, secret_key=sec, base_url=host)
            _CLIENT_KEY = key
        except Exception as exc:  # noqa: BLE001
            log.warning("Langfuse init failed (degraded to no-op): %s", exc)
            _CLIENT = None
            _CLIENT_KEY = None
        return _CLIENT


def get_current_langfuse_info() -> dict[str, str] | None:
    info = _TRACE_INFO.get()
    return dict(info) if info else None


def flush_langfuse() -> None:
    client = get_langfuse_client()
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:  # noqa: BLE001
        log.warning("Langfuse flush failed: %s", exc)


def shutdown_langfuse() -> None:
    global _CLIENT, _CLIENT_KEY
    with _LOCK:
        client = _CLIENT
        _CLIENT = None
        _CLIENT_KEY = None
    if client is None:
        return
    try:
        client.flush()
        client.shutdown()
    except Exception as exc:  # noqa: BLE001
        log.warning("Langfuse shutdown failed: %s", exc)


class _ObsHandle:
    """统一观测句柄（无 Langfuse 时为安全 no-op）。"""

    def __init__(self, obs: Any = None, *, trace_id: str | None = None, trace_url: str | None = None) -> None:
        self._obs = obs
        self.trace_id = trace_id
        self.trace_url = trace_url

    def set_output(self, output: Any, *, metadata: dict[str, Any] | None = None) -> None:
        if self._obs is None:
            return
        try:
            kwargs: dict[str, Any] = {"output": output}
            if metadata is not None:
                kwargs["metadata"] = metadata
            self._obs.update(**kwargs)
        except Exception as exc:  # noqa: BLE001
            log.debug("Langfuse update output skipped: %s", exc)

    def set_usage(self, usage: dict[str, Any] | None) -> None:
        if self._obs is None or not isinstance(usage, dict):
            return
        try:
            p = int(usage.get("prompt_tokens") or 0)
            c = int(usage.get("completion_tokens") or 0)
            t = int(usage.get("total_tokens") or (p + c))
            self._obs.update(usage_details={"input": p, "output": c, "total": t})
        except Exception as exc:  # noqa: BLE001
            log.debug("Langfuse update usage skipped: %s", exc)

    def set_error(self, exc: Exception) -> None:
        if self._obs is None:
            return
        try:
            self._obs.update(level="ERROR", status_message=str(exc)[:300])
        except Exception as err:  # noqa: BLE001
            log.debug("Langfuse update error skipped: %s", err)


@contextmanager
def trace_chat_turn(
    *,
    user_text: str,
    chat_mode: str = "coach",
    eval_mode: bool = False,
    user_id: int | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
) -> Iterator[_ObsHandle]:
    """包住一次完整对话图执行，产出根 Trace 与外链 trace_url。"""
    client = get_langfuse_client()
    if client is None:
        yield _ObsHandle()
        return

    try:
        from langfuse import propagate_attributes

        cm_obs = client.start_as_current_observation(
            name="gym_coach_chat",
            as_type="chain",
            input={"user_text": user_text, "chat_mode": chat_mode, "eval_mode": eval_mode},
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Langfuse root trace start failed: %s", exc)
        yield _ObsHandle()
        return

    obs = None
    token = None
    entered_prop = None
    handle = _ObsHandle()
    try:
        obs = cm_obs.__enter__()
        entered_prop = propagate_attributes(
            user_id=str(user_id) if user_id is not None else None,
            session_id=session_id or None,
            tags=tags or ["gym-coach"],
            trace_name="gym_coach_chat",
        )
        entered_prop.__enter__()
        tid = client.get_current_trace_id()
        turl = client.get_trace_url(trace_id=tid) if tid else None
        handle = _ObsHandle(obs, trace_id=tid, trace_url=turl)
        if tid:
            token = _TRACE_INFO.set({"trace_id": tid, "trace_url": turl or ""})
    except Exception as exc:  # noqa: BLE001
        log.warning("Langfuse trace setup failed: %s", exc)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(exc)
        raise
    finally:
        if token is not None:
            _TRACE_INFO.reset(token)
        if entered_prop is not None:
            try:
                entered_prop.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        if obs is not None:
            try:
                cm_obs.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass


@contextmanager
def observe_span(
    *,
    name: str,
    as_type: str = "span",
    input: Any = None,  # noqa: A002
    metadata: dict[str, Any] | None = None,
) -> Iterator[_ObsHandle]:
    """在当前 Trace 下开启子 Span（Harness / Tool / Guardrail）。"""
    client = get_langfuse_client()
    if client is None:
        yield _ObsHandle()
        return
    try:
        cm = client.start_as_current_observation(
            name=name,
            as_type=as_type,
            input=input,
            metadata=metadata,
        )
        obs = cm.__enter__()
    except Exception as exc:  # noqa: BLE001
        log.debug("Langfuse span start skipped (%s): %s", name, exc)
        yield _ObsHandle()
        return

    handle = _ObsHandle(obs)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(exc)
        raise
    finally:
        try:
            cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


@contextmanager
def observe_generation(
    *,
    name: str,
    model: str,
    input: Any = None,  # noqa: A002
    model_parameters: dict[str, Any] | None = None,
) -> Iterator[_ObsHandle]:
    """在当前 Trace 下记录一次真实 LLM 调用（含模型参数与 Token 用量）。"""
    client = get_langfuse_client()
    if client is None:
        yield _ObsHandle()
        return
    clean_params = {
        k: v
        for k, v in (model_parameters or {}).items()
        if v is not None and isinstance(v, (str, int, float, bool))
    }
    try:
        cm = client.start_as_current_observation(
            name=name,
            as_type="generation",
            model=model,
            model_parameters=clean_params or None,
            input=input,
        )
        obs = cm.__enter__()
    except Exception as exc:  # noqa: BLE001
        log.debug("Langfuse generation start skipped (%s): %s", name, exc)
        yield _ObsHandle()
        return

    handle = _ObsHandle(obs)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(exc)
        raise
    finally:
        try:
            cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass

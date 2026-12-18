"""H5 对话主链运行监控与成本观测聚合（不含 Admin / 离线评测 / 复盘洞察）。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from sqlmodel import Session, col, select

from app.models import DebugTrace, utcnow

DaysWindow = Literal[1, 7, 30]
AnomalyKind = Literal["all", "tool_error", "verify_reject", "fallback", "slow"]

_UTC = timezone.utc
_CST = timezone(timedelta(hours=8))

# 每百万 token 人民币单价（估算用；精确对账仍以官方账单为准）
MODEL_PRICING_CNY_PER_1M: dict[str, dict[str, float]] = {
    "deepseek-chat": {"input": 2.0, "output": 8.0},
    "deepseek-reasoner": {"input": 4.0, "output": 16.0},
    "qwen-plus": {"input": 0.8, "output": 2.0},
    "qwen-turbo": {"input": 0.3, "output": 0.6},
    "qwen-max": {"input": 2.4, "output": 9.6},
    "default": {"input": 2.0, "output": 8.0},
}

_TOOL_ERROR_KINDS = frozenset({"runtime_error", "timeout", "invalid_args"})
_REJECT_LABELS: dict[str, str] = {
    "injury_conflict": "3A 伤病打回",
    "order_violation": "3A 排序打回",
    "volume_limit": "3A 容量打回",
    "weight_jump": "3A 重量跳变打回",
    "same_day_overlap": "3A 同日重叠打回",
    "recovery_purity": "3A 恢复纯度打回",
    "verify_reject": "3A 校验打回",
}
_TOOL_ERROR_LABELS: dict[str, str] = {
    "timeout": "工具超时",
    "runtime_error": "工具运行错误",
    "invalid_args": "工具参数错误",
}


def _clamp_days(days: int) -> DaysWindow:
    if days in (1, 7, 30):
        return days  # type: ignore[return-value]
    return 7


def _as_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def _to_cst(dt: datetime) -> datetime:
    return _as_utc_aware(dt).astimezone(_CST)


def _naive_utc(dt: datetime) -> datetime:
    return _as_utc_aware(dt).replace(tzinfo=None)


def _pricing_for_model(model: str) -> dict[str, float]:
    key = (model or "").strip().lower()
    if not key:
        return MODEL_PRICING_CNY_PER_1M["default"]
    if key in MODEL_PRICING_CNY_PER_1M:
        return MODEL_PRICING_CNY_PER_1M[key]
    # 前缀匹配：优先更长前缀（如 deepseek-reasoner 先于 deepseek）
    best: str | None = None
    for name in MODEL_PRICING_CNY_PER_1M:
        if name == "default":
            continue
        if key.startswith(name) and (best is None or len(name) > len(best)):
            best = name
    if best is not None:
        return MODEL_PRICING_CNY_PER_1M[best]
    return MODEL_PRICING_CNY_PER_1M["default"]


def _raw_cost_cny(token_usage_by_model: list[dict[str, Any]] | None) -> float:
    """按分模型 input/output 单价估算费用（元），过程不做四舍五入。"""
    total = 0.0
    for row in token_usage_by_model or []:
        if not isinstance(row, dict):
            continue
        price = _pricing_for_model(str(row.get("model") or ""))
        inp = int(row.get("input_tokens") or 0)
        out = int(row.get("output_tokens") or 0)
        total += (inp / 1_000_000.0) * float(price["input"])
        total += (out / 1_000_000.0) * float(price["output"])
    return total


def estimate_cost_cny(token_usage_by_model: list[dict[str, Any]] | None) -> float:
    """按分模型 input/output 单价估算费用（元），保留 4 位小数。"""
    return round(_raw_cost_cny(token_usage_by_model), 4)


def _is_h5_chat_trace(payload: dict[str, Any] | None) -> bool:
    """仅统计 H5 对话主链；过滤复盘洞察等非对话 trace。"""
    if not isinstance(payload, dict):
        return True
    return payload.get("kind") != "session_insight"


def _percentile(sorted_vals: list[int], pct: float) -> int | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = min(len(sorted_vals) - 1, int(len(sorted_vals) * pct))
    return sorted_vals[idx]


def _parse_tool_call(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = raw.get("tool_name") or raw.get("name") or raw.get("tool") or ""
    name = str(name).strip() or "unknown"
    duration = raw.get("duration_ms")
    if duration is None:
        duration = raw.get("ms")
    try:
        duration_ms = int(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_ms = None
    ok = raw.get("ok")
    if ok is None:
        ok = True
    error_kind = str(raw.get("error_kind") or "none")
    reject_reason = str(raw.get("reject_reason") or "").strip()
    return {
        "tool_name": name,
        "duration_ms": duration_ms,
        "ok": bool(ok),
        "error_kind": error_kind,
        "reject_reason": reject_reason,
    }


def _iter_tool_calls(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("tool_calls")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        parsed = _parse_tool_call(item)
        if parsed is not None:
            out.append(parsed)
    return out


def _harness_summary(payload: dict[str, Any]) -> dict[str, Any]:
    summary = payload.get("harness_summary")
    return summary if isinstance(summary, dict) else {}


def _elapsed_ms(payload: dict[str, Any]) -> int | None:
    raw = payload.get("elapsed_ms")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _route(payload: dict[str, Any]) -> str | None:
    graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else {}
    route = graph.get("route") or payload.get("route")
    return str(route) if route else None


def _langfuse_url(payload: dict[str, Any]) -> str | None:
    lf = payload.get("langfuse") if isinstance(payload.get("langfuse"), dict) else {}
    url = lf.get("trace_url") or lf.get("url")
    return str(url) if url else None


def _load_h5_traces(
    session: Session,
    *,
    start: datetime,
    end: datetime,
) -> list[DebugTrace]:
    rows = session.exec(
        select(DebugTrace)
        .where(DebugTrace.created_at >= start)
        .where(DebugTrace.created_at < end)
        .order_by(col(DebugTrace.created_at).desc())
    ).all()
    return [r for r in rows if _is_h5_chat_trace(r.payload)]


def _delta_pct(current: int, previous: int) -> float | None:
    if previous <= 0:
        return None if current == 0 else 100.0
    return round((current - previous) / previous * 100.0, 1)


def _query_window(
    days: DaysWindow,
    *,
    now_utc: datetime,
) -> tuple[datetime, datetime, datetime]:
    """返回 naive UTC 查询窗：(cur_start, end, prev_start)。

    - days=7/30：东八区完整自然日 today-(n-1) … today，cur_start=首日 00:00 CST→UTC
    - days=1：近 24 个东八区整点小时，cur_start=最早整点 CST→UTC
    """
    now_cst = _to_cst(now_utc)
    end = _naive_utc(now_utc)

    if days == 1:
        end_hour_cst = now_cst.replace(minute=0, second=0, microsecond=0)
        first_hour_cst = end_hour_cst - timedelta(hours=23)
        cur_start = _naive_utc(first_hour_cst)
        prev_start = _naive_utc(first_hour_cst - timedelta(hours=24))
        return cur_start, end, prev_start

    today: date = now_cst.date()
    first_day = today - timedelta(days=days - 1)
    first_cst = datetime(first_day.year, first_day.month, first_day.day, tzinfo=_CST)
    cur_start = _naive_utc(first_cst)
    prev_first = first_day - timedelta(days=days)
    prev_cst = datetime(prev_first.year, prev_first.month, prev_first.day, tzinfo=_CST)
    prev_start = _naive_utc(prev_cst)
    return cur_start, end, prev_start


def _series_buckets(days: DaysWindow, *, now_utc: datetime) -> list[dict[str, Any]]:
    """东八区分桶模板：days=7→7 日、days=30→30 日、days=1→24 小时。"""
    now_cst = _to_cst(now_utc)
    out: list[dict[str, Any]] = []
    if days == 1:
        end_hour = now_cst.replace(minute=0, second=0, microsecond=0)
        for i in range(23, -1, -1):
            cursor = end_hour - timedelta(hours=i)
            out.append(
                {
                    "label": cursor.strftime("%H:00"),
                    "date": cursor.strftime("%Y-%m-%d %H:00"),
                    "requests": 0,
                    "cost_cny": 0.0,
                }
            )
        return out

    today = now_cst.date()
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        out.append(
            {
                "label": d.strftime("%m-%d"),
                "date": d.isoformat(),
                "requests": 0,
                "cost_cny": 0.0,
            }
        )
    return out


def _bucket_key(created_at: datetime, *, days: DaysWindow) -> str:
    cst = _to_cst(created_at)
    if days == 1:
        return cst.strftime("%Y-%m-%d %H:00")
    return cst.strftime("%Y-%m-%d")


def get_runtime_overview(session: Session, days: int = 7) -> dict[str, Any]:
    days_n = _clamp_days(days)
    now = utcnow()
    cur_start, end, prev_start = _query_window(days_n, now_utc=now)

    current = _load_h5_traces(session, start=cur_start, end=end)
    previous = _load_h5_traces(session, start=prev_start, end=cur_start)

    latencies: list[int] = []
    total_tokens = 0
    total_cost = 0.0
    tool_calls_total = 0
    tool_error_count = 0
    verify_reject_count = 0
    fallback_count = 0

    model_agg: dict[str, dict[str, Any]] = {}
    tool_agg: dict[str, dict[str, Any]] = {}
    series_map: dict[str, dict[str, Any]] = {}

    series_template = _series_buckets(days_n, now_utc=now)
    for row in series_template:
        series_map[row["date"]] = {
            "label": row["label"],
            "date": row["date"],
            "requests": 0,
            "cost_cny": 0.0,
        }

    for trace in current:
        payload = trace.payload if isinstance(trace.payload, dict) else {}
        elapsed = _elapsed_ms(payload)
        if elapsed is not None:
            latencies.append(elapsed)

        tokens_rows = payload.get("token_usage_by_model")
        if not isinstance(tokens_rows, list):
            tokens_rows = []
        cost = _raw_cost_cny(tokens_rows)
        total_cost += cost
        for row in tokens_rows:
            if not isinstance(row, dict):
                continue
            model = str(row.get("model") or "unknown").strip() or "unknown"
            inp = int(row.get("input_tokens") or 0)
            out = int(row.get("output_tokens") or 0)
            bucket = model_agg.get(model)
            if bucket is None:
                bucket = {
                    "model": model,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost_cny": 0.0,
                }
                model_agg[model] = bucket
            bucket["input_tokens"] += inp
            bucket["output_tokens"] += out
            bucket["total_tokens"] += inp + out
            bucket["cost_cny"] += _raw_cost_cny(
                [{"model": model, "input_tokens": inp, "output_tokens": out}]
            )
            total_tokens += inp + out

        tools = _iter_tool_calls(payload)
        for tool in tools:
            tool_calls_total += 1
            name = tool["tool_name"]
            tbucket = tool_agg.get(name)
            if tbucket is None:
                tbucket = {
                    "tool_name": name,
                    "calls": 0,
                    "error_count": 0,
                    "reject_count": 0,
                    "reject_reasons": defaultdict(int),
                    "duration_sum": 0,
                    "duration_n": 0,
                }
                tool_agg[name] = tbucket
            tbucket["calls"] += 1
            if tool["duration_ms"] is not None:
                tbucket["duration_sum"] += tool["duration_ms"]
                tbucket["duration_n"] += 1
            if tool["ok"] is False and tool["error_kind"] in _TOOL_ERROR_KINDS:
                tool_error_count += 1
                tbucket["error_count"] += 1
            if tool["error_kind"] == "verify_reject":
                tbucket["reject_count"] += 1
                reason = tool["reject_reason"] or "verify_reject"
                tbucket["reject_reasons"][reason] += 1

        summary = _harness_summary(payload)
        vr = int(summary.get("verify_reject_count") or 0)
        if vr >= 1 or any(t["error_kind"] == "verify_reject" for t in tools):
            verify_reject_count += 1
        level = str(summary.get("fallback_level") or "none").strip().lower()
        if (level and level != "none") or bool(summary.get("corrupted_retry")):
            fallback_count += 1

        if trace.created_at is not None:
            key = _bucket_key(trace.created_at, days=days_n)
            slot = series_map.get(key)
            if slot is not None:
                slot["requests"] += 1
                slot["cost_cny"] += cost

    latencies.sort()
    total_requests = len(current)
    avg_tokens = round(total_tokens / total_requests, 1) if total_requests else 0.0

    model_breakdown = sorted(
        (
            {
                "model": v["model"],
                "input_tokens": v["input_tokens"],
                "output_tokens": v["output_tokens"],
                "total_tokens": v["total_tokens"],
                "cost_cny": round(float(v["cost_cny"]), 4),
                "share_pct": 0.0,
            }
            for v in model_agg.values()
        ),
        key=lambda x: x["cost_cny"],
        reverse=True,
    )
    cost_sum = sum(m["cost_cny"] for m in model_breakdown) or 0.0
    for m in model_breakdown:
        m["share_pct"] = round((m["cost_cny"] / cost_sum) * 100.0, 1) if cost_sum else 0.0

    tool_health: list[dict[str, Any]] = []
    for v in tool_agg.values():
        reasons: dict[str, int] = dict(v["reject_reasons"])
        top_reason = max(reasons.items(), key=lambda kv: kv[1])[0] if reasons else None
        avg_ms = round(v["duration_sum"] / v["duration_n"]) if v["duration_n"] else None
        tool_health.append(
            {
                "tool_name": v["tool_name"],
                "calls": v["calls"],
                "error_count": v["error_count"],
                "reject_count": v["reject_count"],
                "top_reject_reason": top_reason,
                "avg_ms": avg_ms,
            }
        )
    tool_health.sort(key=lambda x: x["calls"], reverse=True)

    # 严格按模板顺序输出，最终再 round 费用
    daily_series = [
        {
            "label": series_map[row["date"]]["label"],
            "date": row["date"],
            "requests": series_map[row["date"]]["requests"],
            "cost_cny": round(float(series_map[row["date"]]["cost_cny"]), 4),
        }
        for row in series_template
    ]
    tool_error_rate = (
        round(tool_error_count / tool_calls_total, 4) if tool_calls_total else 0.0
    )

    return {
        "days": days_n,
        "kpi": {
            "total_requests": total_requests,
            "requests_delta_pct": _delta_pct(total_requests, len(previous)),
            "estimated_cost_cny": round(total_cost, 4),
            "total_tokens": total_tokens,
            "avg_tokens_per_request": avg_tokens,
            "p50_ms": _percentile(latencies, 0.50),
            "p95_ms": _percentile(latencies, 0.95),
            "tool_calls_total": tool_calls_total,
            "tool_error_rate": tool_error_rate,
            "tool_error_count": tool_error_count,
            "verify_reject_count": verify_reject_count,
            "fallback_count": fallback_count,
        },
        "daily_series": daily_series,
        "model_breakdown": model_breakdown,
        "tool_health": tool_health,
    }


def _anomaly_tags(
    payload: dict[str, Any],
    tools: list[dict[str, Any]],
) -> list[dict[str, str]]:
    tags: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(kind: str, label: str, tone: str) -> None:
        key = f"{kind}:{label}"
        if key in seen:
            return
        seen.add(key)
        tags.append({"kind": kind, "label": label, "tone": tone})

    for tool in tools:
        if tool["ok"] is False and tool["error_kind"] in _TOOL_ERROR_KINDS:
            label = _TOOL_ERROR_LABELS.get(tool["error_kind"], "工具异常")
            add("tool_error", label, "danger")

    summary = _harness_summary(payload)
    reasons = summary.get("verify_reject_reasons")
    reason_list = [str(r) for r in reasons] if isinstance(reasons, list) else []
    for tool in tools:
        if tool["error_kind"] == "verify_reject" and tool["reject_reason"]:
            reason_list.append(tool["reject_reason"])
    vr = int(summary.get("verify_reject_count") or 0)
    if vr >= 1 or any(t["error_kind"] == "verify_reject" for t in tools):
        primary = reason_list[0] if reason_list else "verify_reject"
        label = _REJECT_LABELS.get(primary, "3A 校验打回")
        add("verify_reject", label, "warn")

    level = str(summary.get("fallback_level") or "none").strip()
    if level and level.lower() != "none":
        add("fallback", f"触发降级 {level}", "warn")
    elif bool(summary.get("corrupted_retry")):
        add("fallback", "触发降级（损坏重试）", "warn")

    elapsed = _elapsed_ms(payload)
    if elapsed is not None and elapsed >= 10_000:
        sec = round(elapsed / 1000.0, 1)
        add("slow", f"慢请求 {sec}s", "warn")

    return tags


def _match_kind(tags: list[dict[str, str]], kind: AnomalyKind) -> bool:
    if kind == "all":
        return bool(tags)
    return any(t.get("kind") == kind for t in tags)


def _tool_issue_bits(tools: list[dict[str, Any]]) -> list[str]:
    """出错/打回工具摘要，如 draft_create(timeout)、draft_create(injury_conflict)。"""
    bits: list[str] = []
    seen: set[str] = set()
    for tool in tools:
        name = tool["tool_name"]
        if tool["ok"] is False and tool["error_kind"] in _TOOL_ERROR_KINDS:
            bit = f"{name}({tool['error_kind']})"
        elif tool["error_kind"] == "verify_reject":
            reason = tool["reject_reason"] or "verify_reject"
            bit = f"{name}({reason})"
        else:
            continue
        if bit not in seen:
            seen.add(bit)
            bits.append(bit)
    return bits


def _anomaly_detail(
    tags: list[dict[str, str]],
    payload: dict[str, Any],
    tools: list[dict[str, Any]] | None = None,
) -> str:
    parts: list[str] = []
    route = _route(payload) or ""
    if route:
        parts.append(f"路由 {route}")
    parts.extend(t["label"] for t in tags)

    tool_bits = _tool_issue_bits(tools if tools is not None else _iter_tool_calls(payload))
    if tool_bits:
        parts.append("、".join(tool_bits))

    err = payload.get("error")
    if err is not None:
        err_text = str(err).strip()
        if err_text:
            parts.append(err_text[:120])

    return " · ".join(parts)


def get_runtime_anomalies(
    session: Session,
    days: int = 7,
    kind: str = "all",
    limit: int = 50,
) -> dict[str, Any]:
    days_n = _clamp_days(days)
    kind_n: AnomalyKind = kind if kind in {"all", "tool_error", "verify_reject", "fallback", "slow"} else "all"
    limit_n = max(1, min(int(limit or 50), 200))

    now = utcnow()
    cur_start, end, _prev = _query_window(days_n, now_utc=now)
    traces = _load_h5_traces(session, start=cur_start, end=end)

    counts = {
        "all": 0,
        "tool_error": 0,
        "verify_reject": 0,
        "fallback": 0,
        "slow": 0,
    }
    items: list[dict[str, Any]] = []

    for trace in traces:
        payload = trace.payload if isinstance(trace.payload, dict) else {}
        tools = _iter_tool_calls(payload)
        tags = _anomaly_tags(payload, tools)
        if not tags:
            continue
        counts["all"] += 1
        kinds_hit = {t["kind"] for t in tags}
        for k in ("tool_error", "verify_reject", "fallback", "slow"):
            if k in kinds_hit:
                counts[k] += 1
        if not _match_kind(tags, kind_n):
            continue
        uid = payload.get("user_id")
        items.append(
            {
                "trace_id": trace.id,
                "user_id": uid,
                "created_at": trace.created_at.isoformat() if trace.created_at else None,
                "user_text": (trace.user_text or "")[:200],
                "elapsed_ms": _elapsed_ms(payload),
                "route": _route(payload),
                "tags": tags,
                "detail": _anomaly_detail(tags, payload, tools),
                "langfuse_url": _langfuse_url(payload),
            }
        )

    items = items[:limit_n]
    return {"items": items, "counts": counts}

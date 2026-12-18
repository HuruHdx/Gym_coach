"""H5 运行监控与成本观测：聚合服务与 Admin 接口。"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.auth import issue_admin_token
from app.db import get_session
from app.main import app
from app.models import DebugTrace, utcnow
from app.services.runtime_monitor_service import (
    estimate_cost_cny,
    get_runtime_anomalies,
    get_runtime_overview,
)


def _engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _client(engine):
    def _override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


def _admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_admin_token('admin')}"}


def _add_trace(
    session: Session,
    *,
    user_text: str = "练胸",
    created_at=None,
    payload: dict | None = None,
) -> DebugTrace:
    row = DebugTrace(user_text=user_text, payload=payload or {})
    if created_at is not None:
        row.created_at = created_at
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_estimate_cost_separates_input_output_and_prefix_match():
    # deepseek-chat: 2/8 per 1M → 1000 in + 500 out = 0.002 + 0.004 = 0.006
    cost = estimate_cost_cny(
        [
            {"model": "deepseek-chat", "input_tokens": 1000, "output_tokens": 500},
            {"model": "qwen-plus-2025", "input_tokens": 1_000_000, "output_tokens": 0},
        ]
    )
    assert cost == 0.806  # 0.006 + 0.8
    assert estimate_cost_cny([]) == 0.0
    assert estimate_cost_cny([{"model": "unknown-xyz", "input_tokens": 1_000_000, "output_tokens": 0}]) == 2.0


def test_empty_db_safe_overview_and_anomalies():
    engine = _engine()
    with Session(engine) as session:
        overview = get_runtime_overview(session, days=7)
        assert overview["days"] == 7
        assert overview["kpi"]["total_requests"] == 0
        assert overview["kpi"]["estimated_cost_cny"] == 0.0
        assert overview["kpi"]["p50_ms"] is None
        assert overview["kpi"]["p95_ms"] is None
        assert overview["kpi"]["tool_error_rate"] == 0.0
        assert overview["model_breakdown"] == []
        assert overview["tool_health"] == []
        assert len(overview["daily_series"]) == 7
        assert all(row["requests"] == 0 for row in overview["daily_series"])
        assert all(len(row["label"]) == 5 and row["label"][2] == "-" for row in overview["daily_series"])

        anomalies = get_runtime_anomalies(session, days=7)
        assert anomalies["items"] == []
        assert anomalies["counts"] == {
            "all": 0,
            "tool_error": 0,
            "verify_reject": 0,
            "fallback": 0,
            "slow": 0,
        }


def test_filters_session_insight_and_missing_elapsed_excluded_from_percentile():
    engine = _engine()
    now = utcnow()
    with Session(engine) as session:
        _add_trace(
            session,
            user_text="复盘洞察 #1",
            created_at=now - timedelta(hours=2),
            payload={
                "kind": "session_insight",
                "elapsed_ms": 99999,
                "token_usage_by_model": [
                    {"model": "deepseek-chat", "input_tokens": 1_000_000, "output_tokens": 0}
                ],
            },
        )
        _add_trace(
            session,
            user_text="老 trace 无耗时",
            created_at=now - timedelta(hours=1),
            payload={
                "token_usage_by_model": [
                    {"model": "deepseek-chat", "input_tokens": 1000, "output_tokens": 0}
                ],
                "tool_calls": [],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
            },
        )
        _add_trace(
            session,
            user_text="有耗时",
            created_at=now - timedelta(minutes=30),
            payload={
                "elapsed_ms": 2000,
                "user_id": 7,
                "token_usage_by_model": [],
                "tool_calls": [],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
                "graph": {"route": "plan"},
            },
        )

        overview = get_runtime_overview(session, days=7)
        assert overview["kpi"]["total_requests"] == 2
        assert overview["kpi"]["p50_ms"] == 2000
        assert overview["kpi"]["p95_ms"] == 2000
        # session_insight 的百万 token 不计费
        assert overview["kpi"]["estimated_cost_cny"] == 0.002


def test_daily_series_fills_zeros_and_tool_health_aggregate():
    engine = _engine()
    now = utcnow()
    with Session(engine) as session:
        _add_trace(
            session,
            user_text="今天",
            created_at=now - timedelta(hours=1),
            payload={
                "elapsed_ms": 1200,
                "token_usage_by_model": [
                    {"model": "qwen-turbo", "input_tokens": 1_000_000, "output_tokens": 0}
                ],
                "tool_calls": [
                    {
                        "tool_name": "draft_create",
                        "ok": False,
                        "error_kind": "timeout",
                        "duration_ms": 800,
                    },
                    {
                        "name": "draft_create",
                        "ok": False,
                        "error_kind": "verify_reject",
                        "reject_reason": "injury_conflict",
                        "ms": 100,
                    },
                    {"tool_name": "catalog_lookup_knowledge", "ok": True, "duration_ms": 50},
                ],
                "harness_summary": {
                    "verify_reject_count": 1,
                    "verify_reject_reasons": ["injury_conflict"],
                    "fallback_level": "none",
                },
            },
        )

        overview = get_runtime_overview(session, days=7)
        assert overview["kpi"]["total_requests"] == 1
        assert overview["kpi"]["tool_calls_total"] == 3
        assert overview["kpi"]["tool_error_count"] == 1
        assert overview["kpi"]["verify_reject_count"] == 1
        assert len(overview["daily_series"]) == 7
        assert overview["daily_series"] == sorted(overview["daily_series"], key=lambda r: r["date"])
        assert sum(r["requests"] for r in overview["daily_series"]) == 1
        assert any(r["requests"] == 0 for r in overview["daily_series"])

        by_name = {t["tool_name"]: t for t in overview["tool_health"]}
        assert by_name["draft_create"]["calls"] == 2
        assert by_name["draft_create"]["error_count"] == 1
        assert by_name["draft_create"]["reject_count"] == 1
        assert by_name["draft_create"]["top_reject_reason"] == "injury_conflict"
        assert by_name["catalog_lookup_knowledge"]["calls"] == 1
        assert overview["tool_health"][0]["calls"] >= overview["tool_health"][-1]["calls"]


def test_anomaly_filters_four_kinds_and_counts():
    engine = _engine()
    now = utcnow()
    with Session(engine) as session:
        _add_trace(
            session,
            user_text="工具超时了",
            created_at=now - timedelta(hours=4),
            payload={
                "elapsed_ms": 3000,
                "user_id": 1,
                "tool_calls": [
                    {"tool_name": "history_get_recent", "ok": False, "error_kind": "timeout", "duration_ms": 3000}
                ],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
                "langfuse": {"trace_url": "https://cloud.langfuse.com/trace/abc"},
                "graph": {"route": "ask"},
            },
        )
        _add_trace(
            session,
            user_text="伤病打回",
            created_at=now - timedelta(hours=3),
            payload={
                "elapsed_ms": 4000,
                "tool_calls": [
                    {
                        "tool_name": "draft_create",
                        "ok": False,
                        "error_kind": "verify_reject",
                        "reject_reason": "injury_conflict",
                    }
                ],
                "harness_summary": {
                    "verify_reject_count": 2,
                    "verify_reject_reasons": ["injury_conflict"],
                    "fallback_level": "none",
                },
            },
        )
        _add_trace(
            session,
            user_text="降级了",
            created_at=now - timedelta(hours=2),
            payload={
                "elapsed_ms": 5000,
                "tool_calls": [],
                "harness_summary": {"fallback_level": "L3", "corrupted_retry": False, "verify_reject_count": 0},
            },
        )
        _add_trace(
            session,
            user_text="很慢",
            created_at=now - timedelta(hours=1),
            payload={
                "elapsed_ms": 11400,
                "tool_calls": [],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
            },
        )
        _add_trace(
            session,
            user_text="正常",
            created_at=now - timedelta(minutes=10),
            payload={
                "elapsed_ms": 800,
                "tool_calls": [{"tool_name": "catalog_lookup_knowledge", "ok": True, "duration_ms": 20}],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
            },
        )

        all_rows = get_runtime_anomalies(session, days=7, kind="all")
        assert all_rows["counts"]["all"] == 4
        assert all_rows["counts"]["tool_error"] == 1
        assert all_rows["counts"]["verify_reject"] == 1
        assert all_rows["counts"]["fallback"] == 1
        assert all_rows["counts"]["slow"] == 1
        assert len(all_rows["items"]) == 4

        slow = get_runtime_anomalies(session, days=7, kind="slow")
        assert len(slow["items"]) == 1
        assert slow["items"][0]["tags"][0]["kind"] == "slow"
        assert "11.4s" in slow["items"][0]["tags"][0]["label"]
        assert slow["counts"]["all"] == 4  # counts 始终全量

        tool_err = get_runtime_anomalies(session, days=7, kind="tool_error")
        assert len(tool_err["items"]) == 1
        assert tool_err["items"][0]["langfuse_url"]
        assert any(t["label"] == "工具超时" for t in tool_err["items"][0]["tags"])
        assert "history_get_recent(timeout)" in tool_err["items"][0]["detail"]

        vr = get_runtime_anomalies(session, days=7, kind="verify_reject")
        assert any(t["label"] == "3A 伤病打回" for t in vr["items"][0]["tags"])
        assert "draft_create(injury_conflict)" in vr["items"][0]["detail"]

        fb = get_runtime_anomalies(session, days=7, kind="fallback")
        assert any("降级" in t["label"] for t in fb["items"][0]["tags"])


def test_series_bucket_counts_and_cst_labels():
    engine = _engine()
    with Session(engine) as session:
        d7 = get_runtime_overview(session, days=7)
        assert len(d7["daily_series"]) == 7
        assert [r["date"] for r in d7["daily_series"]] == sorted(r["date"] for r in d7["daily_series"])
        for row in d7["daily_series"]:
            assert len(row["date"]) == 10  # YYYY-MM-DD
            assert row["label"] == row["date"][5:]  # MM-DD

        d1 = get_runtime_overview(session, days=1)
        assert len(d1["daily_series"]) == 24
        for row in d1["daily_series"]:
            assert row["label"].endswith(":00")
            assert len(row["label"]) == 5

        d30 = get_runtime_overview(session, days=30)
        assert len(d30["daily_series"]) == 30


def test_tiny_costs_accumulate_without_per_trace_rounding_loss():
    """单条 <0.00005 元若先 round(4) 会变 0；100 条累计应保留。"""
    engine = _engine()
    now = utcnow()
    # deepseek-chat input 单价 2 元/百万 → 20 tokens = 0.00004 元
    tiny = {"model": "deepseek-chat", "input_tokens": 20, "output_tokens": 0}
    assert estimate_cost_cny([tiny]) == 0.0

    with Session(engine) as session:
        for i in range(100):
            _add_trace(
                session,
                user_text=f"tiny-{i}",
                created_at=now - timedelta(minutes=i + 1),
                payload={
                    "elapsed_ms": 100,
                    "token_usage_by_model": [tiny],
                    "tool_calls": [],
                    "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
                },
            )
        overview = get_runtime_overview(session, days=7)
        assert overview["kpi"]["total_requests"] == 100
        assert overview["kpi"]["estimated_cost_cny"] == 0.004
        assert overview["model_breakdown"][0]["cost_cny"] == 0.004
        assert sum(r["cost_cny"] for r in overview["daily_series"]) == 0.004


def test_anomaly_detail_includes_tool_name_and_error_snippet():
    engine = _engine()
    now = utcnow()
    with Session(engine) as session:
        _add_trace(
            session,
            user_text="出错了",
            created_at=now - timedelta(minutes=5),
            payload={
                "elapsed_ms": 2000,
                "error": "ValueError: draft exploded " + ("x" * 200),
                "tool_calls": [
                    {
                        "tool_name": "draft_create",
                        "ok": False,
                        "error_kind": "timeout",
                        "duration_ms": 1500,
                    }
                ],
                "harness_summary": {"fallback_level": "none", "verify_reject_count": 0},
                "graph": {"route": "plan"},
            },
        )
        rows = get_runtime_anomalies(session, days=7, kind="tool_error")
        assert len(rows["items"]) == 1
        detail = rows["items"][0]["detail"]
        assert "draft_create(timeout)" in detail
        assert "ValueError: draft exploded" in detail
        assert len([p for p in detail.split(" · ") if p.startswith("ValueError")]) == 1
        # error 截断至 120 字
        err_part = next(p for p in detail.split(" · ") if p.startswith("ValueError"))
        assert len(err_part) <= 120


def test_admin_runtime_endpoints_require_auth_and_return_payload():
    engine = _engine()
    client = _client(engine)
    try:
        bare = client.get("/api/admin/ai-ops/runtime-overview?days=7")
        assert bare.status_code in (401, 403)

        headers = _admin_headers()
        overview = client.get("/api/admin/ai-ops/runtime-overview?days=7", headers=headers)
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["days"] == 7
        assert "kpi" in body
        assert "daily_series" in body

        anomalies = client.get(
            "/api/admin/ai-ops/anomalies?days=7&kind=all&limit=50",
            headers=headers,
        )
        assert anomalies.status_code == 200, anomalies.text
        assert "items" in anomalies.json()
        assert "counts" in anomalies.json()

        # 非法 days 回落默认 7
        clamped = client.get("/api/admin/ai-ops/runtime-overview?days=3", headers=headers)
        assert clamped.status_code == 200
        assert clamped.json()["days"] == 7
    finally:
        app.dependency_overrides.pop(get_session, None)

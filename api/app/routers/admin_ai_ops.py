"""Admin AI Ops：未命中池 + 差评收件箱。"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.auth import require_admin
from app.db import engine, get_session
from app.models import EvalRun
from app.services import ai_ops_service, eval_case_service, eval_run_service, runtime_monitor_service

router = APIRouter(prefix="/api/admin/ai-ops", tags=["admin-ai-ops"])


class MissDiagnoseIn(BaseModel):
    norm_query: str = Field(min_length=1, max_length=120)
    display_query: str | None = Field(default=None, max_length=200)
    examples: list[str] = Field(default_factory=list, max_length=5)


class MissBindIn(BaseModel):
    norm_query: str = Field(min_length=1, max_length=120)
    exercise_id: str = Field(min_length=1, max_length=32)
    alias: str | None = Field(default=None, max_length=120)


class MissResolveIn(BaseModel):
    norm_query: str = Field(min_length=1, max_length=120)
    status: Literal["created_sku", "ignored"]
    bound_exercise_id: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=500)


class FeedbackExportIn(BaseModel):
    write_file: bool = True
    format: Literal["auto", "single", "thread"] = "auto"


class CandidateFromFeedbackIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class CandidatePatchIn(BaseModel):
    case_payload: dict[str, Any] | None = None
    assertions: list[Any] | None = None
    dims: list[str] | None = None
    expected_standard: str | None = Field(default=None, max_length=2000)


class CandidateTrialIn(BaseModel):
    runs: int | None = Field(default=None, ge=1, le=5)


class CandidateForceIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class CandidatePromoteIn(BaseModel):
    replace_file: str | None = Field(default=None, max_length=240)
    direct: bool = False


class AliasIn(BaseModel):
    exercise_id: str = Field(min_length=1, max_length=32)
    alias: str = Field(min_length=1, max_length=120)


@router.get("/runtime-overview")
def get_runtime_overview(
    days: int = Query(default=7, ge=1, le=30),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    """H5 对话主链运行监控概览（KPI / 趋势 / 模型费用 / 工具健康）。"""
    return runtime_monitor_service.get_runtime_overview(session, days=days)


@router.get("/anomalies")
def get_runtime_anomalies(
    days: int = Query(default=7, ge=1, le=30),
    kind: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    """H5 对话主链工程异常雷达（工具错误 / 3A 打回 / 降级 / 慢请求）。"""
    return runtime_monitor_service.get_runtime_anomalies(
        session, days=days, kind=kind, limit=limit
    )


@router.get("/misses")
def get_misses(
    status: str = Query(default="pending"),
    limit_traces: int = Query(default=300, ge=50, le=1000),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    items = ai_ops_service.list_missed_queries(session, status=status, limit_traces=limit_traces)
    return {"items": items, "total": len(items)}


@router.post("/misses/diagnose")
async def post_miss_diagnose(
    body: MissDiagnoseIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return await ai_ops_service.diagnose_missed_query(
        session,
        norm_query=body.norm_query,
        display_query=body.display_query,
        examples=body.examples,
    )


@router.post("/misses/bind-alias")
def post_miss_bind(
    body: MissBindIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return ai_ops_service.bind_miss_to_alias(
        session,
        norm_query=body.norm_query,
        exercise_id=body.exercise_id,
        alias=body.alias,
    )


@router.post("/misses/resolve")
def post_miss_resolve(
    body: MissResolveIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return ai_ops_service.resolve_miss(
        session,
        norm_query=body.norm_query,
        status=body.status,
        bound_exercise_id=body.bound_exercise_id,
        note=body.note,
    )


@router.get("/plan-gaps")
def get_plan_gaps(
    limit_traces: int = Query(default=400, ge=50, le=1000),
    top_n: int = Query(default=8, ge=1, le=20),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    items = ai_ops_service.list_plan_recommend_gaps(
        session, limit_traces=limit_traces, top_n=top_n
    )
    return {"items": items, "total": len(items)}


@router.post("/aliases")
def post_alias(
    body: AliasIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    """工坊口播词 / 手动补别名：落库并热重载。"""
    return ai_ops_service.ensure_exercise_alias(
        session, exercise_id=body.exercise_id, alias=body.alias
    )


@router.get("/feedbacks")
def get_feedbacks(
    status: str | None = Query(default="pending"),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    items = ai_ops_service.list_feedbacks(session, status=status, limit=limit)
    return {"items": items, "total": len(items)}


@router.post("/feedbacks/{feedback_id}/diagnose")
async def post_feedback_diagnose(
    feedback_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return await ai_ops_service.diagnose_feedback(session, feedback_id)


@router.post("/feedbacks/{feedback_id}/export")
def post_feedback_export(
    feedback_id: int,
    body: FeedbackExportIn | None = None,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    payload = body or FeedbackExportIn()
    return ai_ops_service.export_feedback_case(
        session,
        feedback_id,
        write_file=payload.write_file,
        format=payload.format,
    )


@router.post("/feedbacks/{feedback_id}/discard")
def post_feedback_discard(
    feedback_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return ai_ops_service.discard_feedback(session, feedback_id)


@router.get("/candidates")
def get_candidates(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    items = eval_case_service.list_candidates(session, status=status, limit=limit)
    return {"items": items, "total": len(items)}


@router.post("/candidates/from-feedback/{feedback_id}")
async def post_candidate_from_feedback(
    feedback_id: int,
    body: CandidateFromFeedbackIn | None = None,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    note = body.note if body else None
    return await eval_case_service.generate_from_feedback(session, feedback_id, note=note)


@router.patch("/candidates/{candidate_id}")
def patch_candidate(
    candidate_id: int,
    body: CandidatePatchIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_case_service.patch_candidate(
        session,
        candidate_id,
        case_payload=body.case_payload,
        assertions=body.assertions,
        dims=body.dims,
        expected_standard=body.expected_standard,
    )


@router.post("/candidates/{candidate_id}/trial")
async def post_candidate_trial(
    candidate_id: int,
    body: CandidateTrialIn | None = None,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    runs = body.runs if body else None
    return await eval_case_service.run_candidate_trial(session, candidate_id, runs=runs)


@router.post("/candidates/{candidate_id}/force-fixed")
def post_candidate_force_fixed(
    candidate_id: int,
    body: CandidateForceIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_case_service.force_fixed(session, candidate_id, reason=body.reason)


@router.post("/candidates/{candidate_id}/promote")
def post_candidate_promote(
    candidate_id: int,
    body: CandidatePromoteIn | None = None,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    replace_file = body.replace_file if body else None
    direct = bool(body.direct) if body else False
    return eval_case_service.promote_candidate(
        session,
        candidate_id,
        replace_file=replace_file,
        direct=direct,
    )


@router.post("/candidates/{candidate_id}/reject")
def post_candidate_reject(
    candidate_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_case_service.reject_candidate(session, candidate_id)


@router.delete("/eval-suites/badcase")
def delete_badcase_suite_case(
    file: str = Query(..., min_length=1, max_length=240),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_case_service.delete_badcase_suite_case(file)


class SuiteRunIn(BaseModel):
    suite: Literal["l1_single", "l1_thread", "l2_badcase"]
    code: str = Field(min_length=1, max_length=120)
    file: str | None = Field(default=None, max_length=240)


class EvalRunStartIn(BaseModel):
    suite: Literal[
        "full_release",
        "v2_single",
        "smoke",
        "core_single",
        "core_long",
        "fat_loss",
        "multi_intent",
        "nutrition_v2",
    ] = "full_release"
    tier_filter: str | None = Field(default=None, max_length=32)
    domain_filter: str | None = Field(default=None, max_length=40)
    repeat_count: int = Field(default=1, ge=1, le=5)
    concurrency: int = Field(default=4, ge=1, le=8)


class RejudgeIn(BaseModel):
    model: str = Field(default="qwen4-max", min_length=1, max_length=80)


@router.get("/eval-overview")
def get_eval_overview(
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    counts = eval_case_service.get_eval_counts(session)
    counts["pending_misses"] = len(ai_ops_service.list_missed_queries(session, status="pending"))
    counts["plan_gaps"] = len(ai_ops_service.list_plan_recommend_gaps(session))
    suites = eval_case_service.list_eval_suites()
    eval_case_service.overlay_admin_last_runs(session, suites)
    counts["l1_single"] = len(suites["l1_single"])
    counts["l1_thread"] = len(suites["l1_thread"])
    counts["l2_badcase"] = len(suites["l2_badcase"])
    recent_runs = eval_run_service.list_eval_runs(session, limit=10)
    return {
        "counts": counts,
        "suites": {
            "l1_single": suites["l1_single"],
            "l1_thread": suites["l1_thread"],
            "l2_badcase": suites["l2_badcase"],
        },
        "dimensions": suites["dimensions"],
        "latest_runs": suites.get("latest_runs") or {},
        "recent_eval_runs": recent_runs,
        "latest_eval_run": recent_runs[0] if recent_runs else None,
        "prompt_hash": eval_run_service.compute_prompt_hash(),
    }


@router.post("/eval-suites/run-case")
async def post_run_suite_case(
    body: SuiteRunIn,
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return await eval_case_service.run_suite_case(body.suite, body.code, file_name=body.file)


@router.get("/eval-runs")
def get_eval_runs(
    limit: int = Query(default=30, ge=1, le=100),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    items = eval_run_service.list_eval_runs(session, limit=limit)
    return {"items": items, "total": len(items)}


@router.post("/eval-runs")
async def post_start_eval_run(
    body: EvalRunStartIn,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_run_service.start_eval_run(
        session,
        suite=body.suite,
        tier_filter=body.tier_filter,
        domain_filter=body.domain_filter,
        repeat_count=body.repeat_count,
        concurrency=body.concurrency,
    )


@router.post("/eval-runs/{run_id}/cancel")
def post_cancel_eval_run(
    run_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_run_service.cancel_eval_run(session, run_id)


@router.get("/eval-runs/compare")
def get_compare_eval_runs(
    base_id: int = Query(ge=1),
    target_id: int = Query(ge=1),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_run_service.compare_eval_runs(session, base_id, target_id)


@router.get("/eval-runs/{run_id}")
def get_eval_run_detail(
    run_id: int,
    domain: str | None = Query(default=None),
    passed: bool | None = Query(default=None),
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_run_service.get_eval_run_detail(session, run_id, domain=domain, passed=passed)


@router.get("/eval-runs/{run_id}/stream")
async def stream_eval_run(
    run_id: int,
    _: object = Depends(require_admin),
) -> StreamingResponse:
    async def _gen():
        while True:
            with Session(engine) as s:
                row = s.get(EvalRun, run_id)
                if row is None:
                    yield f"data: {json.dumps({'error': 'not_found'})}\n\n"
                    return
                payload = eval_run_service.serialize_run(row)
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if payload["status"] in ("completed", "failed", "canceled"):
                return
            await asyncio.sleep(0.8)

    return StreamingResponse(_gen(), media_type="text/event-stream")


@router.post("/eval-runs/items/{item_id}/rejudge")
async def post_rejudge_eval_item(
    item_id: int,
    body: RejudgeIn | None = None,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    model = body.model if body else "qwen4-max"
    return await eval_run_service.rejudge_run_item(session, item_id, model=model)

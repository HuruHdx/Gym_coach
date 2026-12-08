"""Admin AI Ops：未命中池 + 差评收件箱。"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.auth import require_admin
from app.db import get_session
from app.services import ai_ops_service, eval_case_service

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


class CandidateTrialIn(BaseModel):
    runs: int | None = Field(default=None, ge=1, le=5)


class CandidateForceIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class CandidatePromoteIn(BaseModel):
    replace_file: str | None = Field(default=None, max_length=240)


class AliasIn(BaseModel):
    exercise_id: str = Field(min_length=1, max_length=32)
    alias: str = Field(min_length=1, max_length=120)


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
    return eval_case_service.promote_candidate(session, candidate_id, replace_file=replace_file)


@router.post("/candidates/{candidate_id}/reject")
def post_candidate_reject(
    candidate_id: int,
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return eval_case_service.reject_candidate(session, candidate_id)


class SuiteRunIn(BaseModel):
    suite: Literal["l1_single", "l1_thread", "l2_badcase"]
    code: str = Field(min_length=1, max_length=120)
    file: str | None = Field(default=None, max_length=240)


@router.get("/eval-overview")
def get_eval_overview(
    session: Session = Depends(get_session),
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    counts = eval_case_service.get_eval_counts(session)
    counts["pending_misses"] = len(ai_ops_service.list_missed_queries(session, status="pending"))
    counts["plan_gaps"] = len(ai_ops_service.list_plan_recommend_gaps(session))
    suites = eval_case_service.list_eval_suites()
    counts["l1_single"] = len(suites["l1_single"])
    counts["l1_thread"] = len(suites["l1_thread"])
    counts["l2_badcase"] = len(suites["l2_badcase"])
    return {
        "counts": counts,
        "suites": {
            "l1_single": suites["l1_single"],
            "l1_thread": suites["l1_thread"],
            "l2_badcase": suites["l2_badcase"],
        },
        "dimensions": suites["dimensions"],
        "latest_runs": suites.get("latest_runs") or {},
    }


@router.post("/eval-suites/run-case")
async def post_run_suite_case(
    body: SuiteRunIn,
    _: object = Depends(require_admin),
) -> dict[str, Any]:
    return await eval_case_service.run_suite_case(body.suite, body.code, file_name=body.file)

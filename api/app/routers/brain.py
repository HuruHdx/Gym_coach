from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from app.auth import AuthContext, bind_auth
from app.brain.memory_context import (
    get_or_create_active_conversation_id,
    load_conversation_messages,
    mark_card_adopted,
    start_new_conversation,
)
from app.brain.eval_runner import (
    _eval_body,
    _thread_turn,
    _to_draft_items,
    _turn_cards,
    payload_to_eval_body,
    run_eval_qa_inprocess,
    run_eval_thread_inprocess,
)
from app.brain.pipeline import run_chat_pipeline
from app.db import get_session
from app.brain.feedback import list_feedback, submit_feedback
from app.models import DebugTrace, TrainingSession
from app.schemas import (
    AgentReply,
    MarkCardAdopted,
    ChatRequest,
    EvalQaRequest,
    EvalThreadOut,
    EvalThreadRequest,
    FeedbackOut,
    FeedbackRequest,
    NewConversationRequest,
)
from app.tenancy import set_current_user_id

router = APIRouter(prefix="/api", tags=["brain"])

# 评测组装与试跑实现在 eval_runner；这些名字留给既有测试从本模块导入。
__all__ = [
    "router",
    "_eval_body",
    "_thread_turn",
    "_to_draft_items",
    "_turn_cards",
    "payload_to_eval_body",
]


def _bind_chat_user(auth: AuthContext) -> int:
    """在接口函数体内再绑一次 user_id。

    FastAPI 会在 async 事件循环里解析 Depends，再把 sync 接口丢进线程池；
    async 接口本身也不在依赖那个线程。Depends(bind_auth) 设的 ContextVar
    到函数体时常已丢，聊天就会写成 user_id=NULL，换账号还能看见旧对话。
    """
    if auth.user_id is None:
        raise HTTPException(status_code=401, detail="需要用户登录")
    set_current_user_id(auth.user_id)
    return auth.user_id


@router.post("/chat", response_model=AgentReply)
async def chat(
    body: ChatRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind_chat_user(auth)
    # 确保有活跃段；短期记忆以库为准，history 仅作评测回落
    get_or_create_active_conversation_id(session)
    return await run_chat_pipeline(
        session,
        body.text,
        draft_items=body.draft_items,
        draft_title=body.draft_title,
        history=body.history,
    )


@router.get("/chat/conversation")
def get_conversation(
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """当前活跃对话段（今天）的气泡，供前端进页渲染。"""
    _bind_chat_user(auth)
    return load_conversation_messages(session)


@router.post("/chat/conversation")
def new_conversation(
    body: NewConversationRequest | None = None,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """新对话：开新 conversation_id，旧流水保留；支持 mode=review_session 绑定某场深聊。"""
    uid = _bind_chat_user(auth)
    mode = body.mode if body else "coach"
    ctx_sid = body.session_id if body else None
    if mode == "review_session":
        if ctx_sid is None:
            raise HTTPException(status_code=400, detail="review_session 模式必须提供 session_id")
        sess = session.get(TrainingSession, ctx_sid)
        if not sess or (sess.user_id is not None and sess.user_id != uid):
            raise HTTPException(status_code=404, detail="训练场次不存在")
        start_new_conversation(session, mode="review_session", context_session_id=ctx_sid)
        return load_conversation_messages(session)
    cid = start_new_conversation(session, mode="coach", context_session_id=None)
    return {
        "conversation_id": cid,
        "mode": "coach",
        "context_session_id": None,
        "context_session": None,
        "suggested_prompts": [],
        "messages": [],
    }


@router.post("/chat/turns/{turn_id}/adopted")
def mark_adopted_card(
    turn_id: int,
    body: MarkCardAdopted,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """把已采纳的卡片写回会话，刷新后不再显示采纳按钮。"""
    _bind_chat_user(auth)
    if not mark_card_adopted(
        session,
        turn_id,
        body.session_id,
        adopted_for_tomorrow=bool(body.adopted_for_tomorrow),
    ):
        raise HTTPException(status_code=404, detail="卡片不存在")
    return {"ok": True}


async def _read_raw_json(raw_request: Any) -> dict[str, Any]:
    if raw_request is None or not hasattr(raw_request, "json"):
        return {}
    try:
        parsed = await raw_request.json()
    except Exception:  # noqa: BLE001
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _merge_eval_payload(body: Any, raw: dict[str, Any]) -> dict[str, Any]:
    data = body.model_dump(mode="json")
    for key, value in raw.items():
        data[key] = value
    return data


@router.post("/eval/qa")
async def eval_qa(body: EvalQaRequest, raw_request: Request, _: AuthContext = Depends(bind_auth)):
    """评测专用。不写对话、不改记忆、不写 DebugTrace。"""
    raw = await _read_raw_json(raw_request)
    return await run_eval_qa_inprocess(_merge_eval_payload(body, raw))


@router.post("/eval/thread", response_model=EvalThreadOut)
async def eval_thread(body: EvalThreadRequest, raw_request: Request, _: AuthContext = Depends(bind_auth)):
    """长对话评测：整条对话在同一台内存库里顺序跑。"""
    raw = await _read_raw_json(raw_request)
    return await run_eval_thread_inprocess(_merge_eval_payload(body, raw))



@router.post("/feedback", response_model=FeedbackOut)
def post_feedback(
    body: FeedbackRequest,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    """聊天气泡点赞/点踩。差评写入快照，供导出 eval/inbox。"""
    row = submit_feedback(session, body)
    return FeedbackOut(
        id=row.id or 0,
        rating=row.rating,  # type: ignore[arg-type]
        tags=list(row.tags or []),
        note=row.note or "",
        conversation_id=row.conversation_id or "",
        assistant_turn_id=row.assistant_turn_id,
        trace_id=row.trace_id,
        question=row.question or "",
        answer=row.answer or "",
        export_status=row.export_status or "pending",
        created_at=row.created_at,
    )


@router.get("/feedback", response_model=list[FeedbackOut])
def get_feedback(
    status: str | None = None,
    limit: int = 50,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    rows = list_feedback(session, status=status, limit=limit)
    return [
        FeedbackOut(
            id=row.id or 0,
            rating=row.rating,  # type: ignore[arg-type]
            tags=list(row.tags or []),
            note=row.note or "",
            conversation_id=row.conversation_id or "",
            assistant_turn_id=row.assistant_turn_id,
            trace_id=row.trace_id,
            question=row.question or "",
            answer=row.answer or "",
            export_status=row.export_status or "pending",
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.get("/debug/traces")
def list_traces(
    limit: int = 20,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    rows = session.exec(select(DebugTrace).order_by(DebugTrace.id.desc()).limit(limit)).all()
    return [
        {"id": r.id, "created_at": r.created_at, "user_text": r.user_text, "payload": r.payload}
        for r in rows
    ]


@router.get("/debug/traces/{trace_id}")
def get_trace(
    trace_id: int,
    session: Session = Depends(get_session),
    _: AuthContext = Depends(bind_auth),
):
    row = session.get(DebugTrace, trace_id)
    if not row:
        return {"error": "not found"}
    return {"id": row.id, "created_at": row.created_at, "user_text": row.user_text, "payload": row.payload}

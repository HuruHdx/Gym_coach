from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Path, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from app.auth import AuthContext, bind_auth, require_admin
from app.brain.stream_events import StreamEmitter, format_sse, stream_scope
from app.brain.asr_service import recognize_chat_audio
from app.brain.vision_intake import VisionContentBlockedError, upload_chat_images
from app.brain.memory_context import (
    get_or_create_active_conversation_id,
    get_or_create_review_conversation,
    load_conversation_messages,
    mark_card_adopted,
    mark_meal_card_confirmed,
    start_new_conversation,
    update_profile_confirm_status,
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
    ChatAsrOut,
    ChatImageUploadOut,
    MarkCardAdopted,
    MarkMealCardConfirmed,
    MemoryConfirmOut,
    MemoryConfirmRequest,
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


@router.post("/chat/images", response_model=ChatImageUploadOut)
async def upload_images(
    files: list[UploadFile] = File(...),
    auth: AuthContext = Depends(bind_auth),
):
    """模块 A：/coach 对话区预上传 1～3 张照片（防刷、魔数拒视频、剥离 EXIF）。"""
    uid = _bind_chat_user(auth)
    items = await upload_chat_images(uid, files)
    return ChatImageUploadOut(items=items)


@router.post("/chat/asr", response_model=ChatAsrOut)
async def chat_asr(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(bind_auth),
):
    """/coach 语音转文字：16kHz/16bit/mono WAV → 火山豆包 Seed-ASR 2.0（小时版）。"""
    uid = _bind_chat_user(auth)
    result = await recognize_chat_audio(uid, file)
    return ChatAsrOut(text=result.text, duration_sec=result.duration_sec, mock=result.mock)


@router.post("/chat", response_model=AgentReply)
async def chat(
    body: ChatRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    _bind_chat_user(auth)
    # 日常主会话始终在；深聊只在请求显式带 conversation_id 时写入那一条
    get_or_create_active_conversation_id(session)
    cid = (body.conversation_id or "").strip() or None
    try:
        return await run_chat_pipeline(
            session,
            body.text,
            draft_items=body.draft_items,
            draft_title=body.draft_title,
            history=body.history,
            conversation_id=cid,
            image_keys=body.image_keys or None,
        )
    except VisionContentBlockedError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "content_blocked", "message": exc.message},
        ) from None


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """SSE 流式对话：实时推送 stage / delta / reset_text，终态以 done 下发完整 AgentReply。"""
    uid = _bind_chat_user(auth)
    raw_bind = session.get_bind()
    bind = getattr(raw_bind, "engine", raw_bind)
    cid = (body.conversation_id or "").strip() or None
    emitter = StreamEmitter()
    log = logging.getLogger("gym.chat_stream")

    async def _worker() -> None:
        set_current_user_id(uid)
        with stream_scope(emitter):
            with Session(bind) as worker_session:
                try:
                    get_or_create_active_conversation_id(worker_session)
                    reply = await run_chat_pipeline(
                        worker_session,
                        body.text,
                        draft_items=body.draft_items,
                        draft_title=body.draft_title,
                        history=body.history,
                        conversation_id=cid,
                        image_keys=body.image_keys or None,
                    )
                    emitter.put("done", reply.model_dump(mode="json"))
                except VisionContentBlockedError as exc:
                    worker_session.rollback()
                    emitter.put("error", {"code": "content_blocked", "message": exc.message})
                except HTTPException as exc:
                    worker_session.rollback()
                    msg = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                    emitter.put("error", {"status": exc.status_code, "message": msg})
                except asyncio.CancelledError:
                    worker_session.rollback()
                    raise
                except Exception as exc:  # noqa: BLE001
                    worker_session.rollback()
                    log.warning("chat_stream pipeline error: %s", exc)
                    emitter.put("error", {"message": "教练暂时开小差了，请稍后重试"})
                finally:
                    emitter.close()

    async def _event_gen():
        task = asyncio.create_task(_worker())
        try:
            async for item in emitter.iter_events(heartbeat_sec=15.0):
                if item["event"] == "__ping__":
                    yield ": ping\n\n"
                    continue
                yield format_sse(item["event"], item["data"])
        finally:
            emitter.cancel()
            if not task.done():
                task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/conversation")
def get_conversation(
    mode: str = "coach",
    conversation_id: str | None = None,
    session_id: int | None = None,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """默认只拉日常 coach。深聊须显式传 conversation_id 或 session_id。"""
    _bind_chat_user(auth)
    if conversation_id:
        return load_conversation_messages(session, conversation_id=conversation_id)
    if mode == "review_session":
        if session_id is None:
            raise HTTPException(status_code=400, detail="review_session 模式必须提供 session_id")
        return load_conversation_messages(session, session_id=session_id)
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
        if not sess or sess.user_id != uid:
            raise HTTPException(status_code=404, detail="训练场次不存在")
        cid = get_or_create_review_conversation(session, ctx_sid)
        return load_conversation_messages(session, conversation_id=cid)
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
    body: MarkCardAdopted,
    turn_id: int = Path(..., ge=1, le=2_147_483_647),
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


@router.post("/chat/turns/{turn_id}/meal-confirmed")
def mark_meal_confirmed(
    body: MarkMealCardConfirmed,
    turn_id: int = Path(..., ge=1, le=2_147_483_647),
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """饮食确认卡 / 搭配卡入账或存食谱后幂等回写 ChatTurn 卡状态，防止刷新双记。"""
    _bind_chat_user(auth)
    if not mark_meal_card_confirmed(
        session,
        turn_id,
        action=body.action,
        batch_id=body.batch_id,
        log_date=body.log_date,
        entry_count=body.entry_count,
        preset_id=body.preset_id,
        meal_type=body.meal_type,
        total_kcal=body.total_kcal,
        total_protein_g=body.total_protein_g,
    ):
        raise HTTPException(status_code=404, detail="饮食卡片不存在")
    return {"ok": True}


@router.post("/chat/memory-confirm", response_model=MemoryConfirmOut)
def confirm_pending_memory(
    body: MemoryConfirmRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """档案确认卡确定性落库：confirm 写 Profile；dismiss 只改状态。幂等且校验 user_id。"""
    from app.brain.memory_write import _apply_pending_rows, _dismiss_pending_rows
    from app.models import PendingMemory
    from app.routers.profile import _out
    from app.tenancy import get_current_profile

    uid = _bind_chat_user(auth)
    ids = list(body.pending_ids or [])
    if body.pending_id is not None and body.pending_id not in ids:
        ids.append(body.pending_id)
    if not ids:
        raise HTTPException(status_code=400, detail="pending_ids 不能为空")

    rows: list[PendingMemory] = []
    for pid in ids:
        row = session.get(PendingMemory, pid)
        if row is None:
            continue
        if row.user_id != uid:
            raise HTTPException(status_code=403, detail="无权操作该待确认项")
        if row.status != "pending":
            # 幂等：已处理过的跳过
            continue
        rows.append(row)

    profile = get_current_profile(session)
    if body.action == "dismiss":
        if rows:
            _dismiss_pending_rows(session, rows)
            update_profile_confirm_status(
                session,
                status="dismissed",
                pending_ids=[int(r.id) for r in rows if r.id is not None],
                turn_id=body.turn_id,
            )
        return MemoryConfirmOut(
            ok=True,
            action="dismiss",
            updated_fields=[],
            profile=_out(profile) if profile else None,
        )

    if profile is None:
        raise HTTPException(status_code=404, detail="画像不存在")
    if not rows:
        return MemoryConfirmOut(
            ok=True,
            action="confirm",
            updated_fields=[],
            profile=_out(profile),
        )

    effect = _apply_pending_rows(session, profile, rows)
    update_profile_confirm_status(
        session,
        status="confirmed",
        pending_ids=list(effect.confirmed_pending_ids),
        turn_id=body.turn_id,
    )
    session.refresh(profile)
    return MemoryConfirmOut(
        ok=True,
        action="confirm",
        updated_fields=list(effect.applied),
        profile=_out(profile),
    )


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
async def eval_qa(body: EvalQaRequest, raw_request: Request, _: AuthContext = Depends(require_admin)):
    """评测专用。不写对话、不改记忆、不写 DebugTrace。"""
    raw = await _read_raw_json(raw_request)
    return await run_eval_qa_inprocess(_merge_eval_payload(body, raw))


@router.post("/eval/thread", response_model=EvalThreadOut)
async def eval_thread(body: EvalThreadRequest, raw_request: Request, _: AuthContext = Depends(require_admin)):
    """长对话评测：整条对话在同一台内存库里顺序跑。"""
    raw = await _read_raw_json(raw_request)
    return await run_eval_thread_inprocess(_merge_eval_payload(body, raw))



@router.post("/feedback", response_model=FeedbackOut)
def post_feedback(
    body: FeedbackRequest,
    session: Session = Depends(get_session),
    auth: AuthContext = Depends(bind_auth),
):
    """聊天气泡点赞/点踩。差评写入快照，供候选生题。"""
    _bind_chat_user(auth)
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
    _: AuthContext = Depends(require_admin),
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
    _: AuthContext = Depends(require_admin),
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
    _: AuthContext = Depends(require_admin),
):
    row = session.get(DebugTrace, trace_id)
    if not row:
        return {"error": "not found"}
    return {"id": row.id, "created_at": row.created_at, "user_text": row.user_text, "payload": row.payload}

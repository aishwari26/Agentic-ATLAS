from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.config import Settings, get_settings
from app.db.models import Message, User
from app.schemas.chat import (
    ChatQueryRequest,
    ConversationDetailResponse,
    ConversationSummary,
    FeedbackRequest,
    FeedbackResponse,
    MessageResponse,
)
from app.services.chat_service import (
    ensure_or_create_conversation,
    get_owned_conversation,
    list_conversation_messages,
    list_user_conversations,
    save_message_feedback,
    stream_chat_query,
)

router = APIRouter(prefix="/chat", tags=["chat"])


def _to_message_response(msg: Message, *, cache_hit: bool = False) -> MessageResponse:
    return MessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        role=msg.role,
        content=msg.content,
        citations=msg.citations or [],
        trace_id=msg.trace_id,
        cache_hit=cache_hit,
        status=msg.status,
        feedback=msg.feedback,
        feedback_comment=msg.feedback_comment,
        # Approval info & ticket number are populated once Approvals/Tickets phase is wired.
        approval=None,
        ticket_number=None,
        created_at=msg.created_at,
    )


@router.post("/query")
def chat_query(
    request: Request,
    payload: ChatQueryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    # Validate ownership or create conversation BEFORE starting the SSE stream.
    conversation, history = ensure_or_create_conversation(
        db,
        user_id=current_user.id,
        conversation_id=payload.conversation_id,
        message=payload.message,
    )

    from app.core.rate_limit import extract_client_ip, is_bypass_valid

    generator = stream_chat_query(
        settings=settings,
        user_id=current_user.id,
        conversation_id=conversation.id,
        message=payload.message,
        history=history,
        user_role=current_user.role.value,
        client_ip=extract_client_ip(request),
        bypass_rate_limit=is_bypass_valid(request, settings),
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Conversation-Id": str(conversation.id),
        },
    )


@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConversationSummary]:
    conversations = list_user_conversations(db, current_user.id)
    return [ConversationSummary.model_validate(c) for c in conversations]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    conv = get_owned_conversation(db, conversation_id, current_user.id)
    messages = list_conversation_messages(db, conv.id)
    trace_ids = [m.trace_id for m in messages if m.trace_id is not None]
    cache_hit_by_trace = {}
    if trace_ids:
        from sqlalchemy import select
        from app.db.models import Trace
        cache_hit_by_trace = {
            tid: bool(chit)
            for tid, chit in db.execute(
                select(Trace.id, Trace.cache_hit).where(Trace.id.in_(trace_ids))
            ).all()
        }
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        updated_at=conv.updated_at,
        messages=[_to_message_response(m, cache_hit=cache_hit_by_trace.get(m.trace_id, False)) for m in messages],
    )


@router.post("/feedback", response_model=FeedbackResponse)
def post_feedback(
    payload: FeedbackRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    msg = save_message_feedback(
        db,
        user_id=current_user.id,
        message_id=payload.message_id,
        feedback=payload.feedback,
        comment=payload.comment,
    )
    return FeedbackResponse(
        message_id=msg.id,
        feedback=payload.feedback,
        comment=msg.feedback_comment,
    )

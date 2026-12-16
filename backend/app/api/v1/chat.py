from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.deps import get_current_user, require_repository_access
from app.core.rate_limit import enforce_user_rate_limit
from app.db.session import get_db
from app.llm.sanitizer import sanitize_untrusted_text
from app.models.auth import User
from app.models.chat import ChatConversation, ChatMessage
from app.models.repository import Repository, Snapshot
from app.schemas.chat import (
    ChatActionConfirmRequest,
    ChatConversationCreateRequest,
    ChatConversationDetailDTO,
    ChatConversationSummaryDTO,
    ChatConversationUpdateRequest,
    ChatMessageCreateRequest,
    ChatMessageDTO,
    ChatMessageFeedbackRequest,
)
from app.services.chat_service import build_context_suggestions, run_assistant_turn
from app.services.report_service import (
    generate_portfolio_risk_report,
    generate_repository_risk_report,
)
from app.services.scenario_service import create_upgrade_scenario

router = APIRouter()
logger = logging.getLogger(__name__)


def _require_conversation(
    db: Session,
    conversation_id: UUID,
    current_user: User,
) -> ChatConversation:
    conv = db.get(ChatConversation, conversation_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    if conv.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this conversation.",
        )
    return conv


@router.get("/chat/suggestions")
def get_chat_suggestions(
    repository_id: UUID | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return context-aware suggested questions grounded in real user repositories."""
    suggestions = build_context_suggestions(
        db, current_user=current_user, repository_id=repository_id
    )
    return {"suggestions": suggestions}


@router.get("/chat/conversations", response_model=list[ChatConversationSummaryDTO])
def list_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ChatConversationSummaryDTO]:
    convs = db.scalars(
        select(ChatConversation)
        .where(ChatConversation.user_id == current_user.id)
        .order_by(ChatConversation.updated_at.desc())
        .limit(50)
    ).all()
    if not convs:
        return []
    counts = {
        cid: int(cnt)
        for cid, cnt in db.execute(
            select(ChatMessage.conversation_id, func.count())
            .where(ChatMessage.conversation_id.in_([c.id for c in convs]))
            .group_by(ChatMessage.conversation_id)
        ).all()
    }
    return [
        ChatConversationSummaryDTO(
            id=c.id,
            repository_id=c.repository_id,
            title=c.title,
            beginner_mode=c.beginner_mode,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=counts.get(c.id, 0),
        )
        for c in convs
    ]


@router.post(
    "/chat/conversations",
    response_model=ChatConversationDetailDTO,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    payload: ChatConversationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatConversationDetailDTO:
    if payload.repository_id is not None:
        require_repository_access(db, payload.repository_id, current_user)
    title = sanitize_untrusted_text(
        (payload.title or "Dependency Intelligence Session").strip(), max_chars=255
    )
    conv = ChatConversation(
        user_id=current_user.id,
        repository_id=payload.repository_id,
        title=title or "Dependency Intelligence Session",
        beginner_mode=payload.beginner_mode,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ChatConversationDetailDTO(
        id=conv.id,
        repository_id=conv.repository_id,
        title=conv.title,
        beginner_mode=conv.beginner_mode,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=0,
        messages=[],
    )


@router.get("/chat/conversations/{conversation_id}", response_model=ChatConversationDetailDTO)
def get_conversation(
    conversation_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatConversationDetailDTO:
    conv = _require_conversation(db, conversation_id, current_user)
    msgs = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conv.id)
        .order_by(ChatMessage.created_at.asc())
    ).all()
    return ChatConversationDetailDTO(
        id=conv.id,
        repository_id=conv.repository_id,
        title=conv.title,
        beginner_mode=conv.beginner_mode,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=len(msgs),
        messages=[ChatMessageDTO.model_validate(m) for m in msgs],
    )


@router.patch("/chat/conversations/{conversation_id}", response_model=ChatConversationSummaryDTO)
def update_conversation(
    conversation_id: UUID,
    payload: ChatConversationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatConversationSummaryDTO:
    conv = _require_conversation(db, conversation_id, current_user)
    if payload.clear_repository:
        conv.repository_id = None
    elif payload.repository_id is not None:
        require_repository_access(db, payload.repository_id, current_user)
        conv.repository_id = payload.repository_id
    if payload.title is not None:
        cleaned = sanitize_untrusted_text(payload.title.strip(), max_chars=255)
        if cleaned:
            conv.title = cleaned
    if payload.beginner_mode is not None:
        conv.beginner_mode = payload.beginner_mode
    db.add(conv)
    db.commit()
    db.refresh(conv)
    msg_count = (
        db.scalar(
            select(func.count()).select_from(ChatMessage).where(ChatMessage.conversation_id == conv.id)
        )
        or 0
    )
    return ChatConversationSummaryDTO(
        id=conv.id,
        repository_id=conv.repository_id,
        title=conv.title,
        beginner_mode=conv.beginner_mode,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=int(msg_count),
    )


@router.delete("/chat/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    conv = _require_conversation(db, conversation_id, current_user)
    db.delete(conv)
    db.commit()


@router.post(
    "/chat/conversations/{conversation_id}/messages",
    response_model=ChatMessageDTO,
    status_code=status.HTTP_201_CREATED,
)
def send_chat_message(
    conversation_id: UUID,
    payload: ChatMessageCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatMessageDTO:
    settings = get_settings()
    enforce_user_rate_limit(
        str(current_user.id),
        scope="chat_message",
        limit_per_minute=settings.chatbot_rate_limit_per_minute,
    )

    conv = _require_conversation(db, conversation_id, current_user)
    if payload.repository_id is not None:
        require_repository_access(db, payload.repository_id, current_user)
        conv.repository_id = payload.repository_id
    if payload.beginner_mode is not None:
        conv.beginner_mode = payload.beginner_mode

    cleaned_content = sanitize_untrusted_text(payload.content.strip(), max_chars=4000)
    if not cleaned_content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message cannot be empty.",
        )

    user_msg = ChatMessage(
        conversation_id=conv.id,
        user_id=current_user.id,
        repository_id=conv.repository_id,
        role="user",
        content=cleaned_content,
    )
    db.add(user_msg)
    if conv.title == "Dependency Intelligence Session":
        conv.title = cleaned_content[:72] + ("..." if len(cleaned_content) > 72 else "")
    db.flush()

    answer_text, tools_used, suggested_actions, provider_meta = run_assistant_turn(
        db,
        current_user=current_user,
        conversation=conv,
        user_text=cleaned_content,
    )

    assistant_msg = ChatMessage(
        conversation_id=conv.id,
        user_id=current_user.id,
        repository_id=conv.repository_id,
        role="assistant",
        content=answer_text,
        tool_calls_used=tools_used,
        suggested_actions=suggested_actions,
        provider_metadata=provider_meta,
    )
    db.add(assistant_msg)
    db.add(conv)
    db.commit()
    db.refresh(assistant_msg)
    return ChatMessageDTO.model_validate(assistant_msg)


@router.post("/chat/messages/{message_id}/feedback", response_model=ChatMessageDTO)
def submit_message_feedback(
    message_id: UUID,
    payload: ChatMessageFeedbackRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatMessageDTO:
    msg = db.get(ChatMessage, message_id)
    if msg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    if msg.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this message.",
        )
    msg.feedback = payload.feedback
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return ChatMessageDTO.model_validate(msg)



@router.post("/chat/actions/confirm")
def confirm_chat_action(
    payload: ChatActionConfirmRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Execute an exact, unconsumed assistant proposal after explicit confirmation."""
    conv = _require_conversation(db, payload.conversation_id, current_user)

    # Lock the original assistant message while validating and consuming its proposal.
    proposal_msg = db.scalar(
        select(ChatMessage)
        .where(
            ChatMessage.id == payload.message_id,
            ChatMessage.conversation_id == conv.id,
            ChatMessage.user_id == current_user.id,
        )
        .with_for_update()
    )

    if proposal_msg is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proposed assistant message not found.",
        )

    if proposal_msg.role != "assistant":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Actions can only be confirmed from assistant messages.",
        )

    proposals = proposal_msg.suggested_actions or []
    matching_index = None

    for index, proposal in enumerate(proposals):
        if not isinstance(proposal, dict):
            continue

        if proposal.get("_consumed") is True:
            continue

        if (
            proposal.get("action_type") == payload.action_type
            and proposal.get("params") == payload.params
        ):
            matching_index = index
            break

    if matching_index is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This action was not proposed, was modified, or has already been executed.",
        )

    params = payload.params

    # Validate the proposal's required fields, access, and preconditions BEFORE consuming it.
    target_repo: Repository | None = None
    base_snap_id: UUID | None = None
    if payload.action_type == "create_scenario":
        required = ("repository_id", "package_name", "target_specifier")
        if any(
            not isinstance(params.get(key), str) or not params[key].strip()
            for key in required
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The scenario proposal contains invalid parameters.",
            )

        try:
            repo_uuid = UUID(params["repository_id"])
            if params.get("base_snapshot_id"):
                base_snap_id = UUID(str(params["base_snapshot_id"]))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The scenario proposal contains an invalid identifier.",
            ) from None

        target_repo = require_repository_access(db, repo_uuid, current_user)
        if base_snap_id is None:
            snap = db.scalar(
                select(Snapshot)
                .where(Snapshot.repository_id == target_repo.id)
                .order_by(Snapshot.created_at.desc())
                .limit(1)
            )
            if snap is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Repository has no snapshots yet.",
                )
            base_snap_id = snap.id
    else:
        report_type = params.get("report_type", "portfolio")
        if report_type not in ("portfolio", "repository"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unsupported report type.",
            )

        if report_type == "repository":
            raw_repo = params.get("repository_id")
            if not isinstance(raw_repo, str):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="repository_id is required for a repository report.",
                )
            try:
                repo_uuid = UUID(raw_repo)
            except (ValueError, TypeError, AttributeError):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid repository identifier.",
                ) from None
            target_repo = require_repository_access(db, repo_uuid, current_user)

    # Atomically claim consumption before executing services that commit internally.
    updated_proposals = [dict(item) for item in proposals]
    updated_proposals[matching_index]["_consumed"] = True
    proposal_msg.suggested_actions = updated_proposals
    db.add(proposal_msg)
    db.commit()

    def _release_consumed_claim() -> None:
        try:
            db.rollback()
            locked_msg = db.scalar(
                select(ChatMessage)
                .where(
                    ChatMessage.id == payload.message_id,
                    ChatMessage.conversation_id == conv.id,
                    ChatMessage.user_id == current_user.id,
                )
                .with_for_update()
            )
            if locked_msg is not None and isinstance(locked_msg.suggested_actions, list):
                restored = [dict(item) if isinstance(item, dict) else item for item in locked_msg.suggested_actions]
                if matching_index < len(restored) and isinstance(restored[matching_index], dict):
                    claimed_action = restored[matching_index]
                    if (
                        claimed_action.get("action_type") == payload.action_type
                        and claimed_action.get("params") == payload.params
                         and claimed_action.get("_consumed") is True
                        ):
                        claimed_action.pop("_consumed", None)
                        locked_msg.suggested_actions = restored
                        db.add(locked_msg)
                        db.commit()
        except Exception as cleanup_exc:
            logger.warning(
                "Failed to release unexecuted proposal claim (%s).",
                type(cleanup_exc).__name__,
            )
            db.rollback()

    action_committed = False
    if payload.action_type == "create_scenario":
        assert target_repo is not None and base_snap_id is not None
        pkg = params["package_name"]
        spec = params["target_specifier"]
        sc_name = str(params.get("scenario_name") or f"Upgrade {pkg} {spec}")

        try:
            sc = create_upgrade_scenario(
                db,
                repo=target_repo,
                base_snapshot_id=base_snap_id,
                name=sc_name,
                target_packages={pkg: spec},
                allow_network=get_settings().app_env != "test",
            )
            action_committed = True
        except HTTPException:
            if not action_committed:
                _release_consumed_claim()
            raise
        except Exception as exc:
            logger.warning("Confirmed scenario creation failed (%s).", type(exc).__name__)
            if not action_committed:
                _release_consumed_claim()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create upgrade scenario. No permanent change was recorded.",
            ) from None

        try:
            msg = ChatMessage(
                conversation_id=conv.id,
                user_id=current_user.id,
                repository_id=target_repo.id,
                role="assistant",
                content=(
                    f"Created Upgrade Scenario **{sc.name}** "
                    f"(`static_risk={sc.static_risk_level.value if sc.static_risk_level else 'unknown'}`).\n\n"
                    f"Open the scenario workbench at "
                    f"`/repos/{target_repo.id}/scenarios/{sc.id}` to run isolated Docker sandbox tests."
                ),
                provider_metadata={"provider": "action-executor", "fallback": False},
            )
            db.add(msg)
            db.commit()
        except Exception as log_exc:
            logger.warning("Failed to append scenario confirmation message (%s).", type(log_exc).__name__)
            db.rollback()

        return {
            "status": "executed",
            "action_type": "create_scenario",
            "scenario_id": str(sc.id),
            "repository_id": str(target_repo.id),
            "url": f"/repos/{target_repo.id}/scenarios/{sc.id}",
        }

    # action_type == "generate_report"
    report_type = params.get("report_type", "portfolio")
    try:
        if report_type == "repository":
            assert target_repo is not None
            rep = generate_repository_risk_report(
                db, owner=current_user, repo=target_repo
            )
        else:
            rep = generate_portfolio_risk_report(db, owner=current_user)
        action_committed = True
    except HTTPException:
        if not action_committed:
            _release_consumed_claim()
        raise
    except Exception as exc:
        logger.warning("Confirmed report generation failed (%s).", type(exc).__name__)
        if not action_committed:
            _release_consumed_claim()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate risk report. No permanent change was recorded.",
        ) from None

    try:
        msg = ChatMessage(
            conversation_id=conv.id,
            user_id=current_user.id,
            repository_id=rep.repository_id,
            role="assistant",
            content=(
                f"Generated **{rep.title}** (SHA-256: `{rep.payload_hash[:16]}...`).\n\n"
                f"View or download PDF/Markdown/JSON from `/reports` "
                f"(download ID `{rep.id}`)."
            ),
            provider_metadata={"provider": "action-executor", "fallback": False},
        )
        db.add(msg)
        db.commit()
    except Exception as log_exc:
        logger.warning("Failed to append report confirmation message (%s).", type(log_exc).__name__)
        db.rollback()

    return {
        "status": "executed",
        "action_type": "generate_report",
        "report_id": str(rep.id),
        "title": rep.title,
        "download_pdf_url": f"/api/v1/reports/{rep.id}/download?format=pdf",
        "url": "/reports",
    }

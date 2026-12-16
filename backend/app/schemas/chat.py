from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ChatConversationCreateRequest(BaseModel):
    repository_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=255)
    beginner_mode: bool = False


class ChatConversationUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    repository_id: UUID | None = None
    clear_repository: bool = False
    beginner_mode: bool | None = None


class ChatMessageCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    repository_id: UUID | None = None
    beginner_mode: bool | None = None


class ChatMessageFeedbackRequest(BaseModel):
    feedback: Literal["helpful", "not_helpful"]


class ChatActionConfirmRequest(BaseModel):
    conversation_id: UUID
    message_id: UUID
    action_type: Literal["create_scenario", "generate_report"]
    params: dict[str, Any] = Field(default_factory=dict)


class ChatMessageDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    repository_id: UUID | None = None
    role: str
    content: str
    tool_calls_used: list[str] = Field(default_factory=list)
    suggested_actions: list[dict[str, Any]] = Field(default_factory=list)
    feedback: str | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ChatConversationSummaryDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID | None = None
    title: str
    beginner_mode: bool
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class ChatConversationDetailDTO(ChatConversationSummaryDTO):
    messages: list[ChatMessageDTO] = Field(default_factory=list)

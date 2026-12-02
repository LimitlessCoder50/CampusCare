"""Ticketing, duplicate awareness, status history, and reporter feedback schemas."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import (
    clean_optional_text,
    clean_required_text,
    normalize_room_name,
    normalize_title_text,
)

TicketStatus = Literal[
    "pending",
    "in_progress",
    "on_hold",
    "resolved",
    "closed",
    "rejected",
]


def _clean_opt(value: str | None) -> str | None:
    return clean_optional_text(value)


class TicketCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category_id: int = Field(ge=1)
    building: str = Field(min_length=3, max_length=150)
    room: str = Field(min_length=3, max_length=150)
    asset: str = Field(min_length=3, max_length=150)
    description: str = Field(min_length=3, max_length=1000)

    @field_validator("building", "asset")
    @classmethod
    def _clean_location_field(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=3, label="Location/Asset"))

    @field_validator("room")
    @classmethod
    def _clean_room_field(cls, value: str) -> str:
        cleaned = normalize_room_name(clean_required_text(value, min_length=3, label="Room"))
        if len(cleaned) > 150:
            raise ValueError("Room must be 150 characters or fewer.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        return clean_required_text(value, min_length=3, label="Description", multiline=True)


class TicketUpdateItem(BaseModel):
    id: int
    actor_id: str
    actor_role: str
    old_status: str | None = None
    new_status: str
    remarks: str | None = None
    created_at: str


class TicketSummaryResponse(BaseModel):
    id: str
    ticket_code: str
    category_id: int
    category_name: str
    building: str
    room: str
    asset: str
    description: str
    status: TicketStatus
    photo_url: str | None = None
    resolution_photo_url: str | None = None
    resolution_notes: str | None = None
    reporter_rating: int | None = None
    assigned_to: str | None = None
    assigned_to_name: str | None = None
    created_at: str
    updated_at: str
    resolved_at: str | None = None


class TicketDetailResponse(TicketSummaryResponse):
    updates: list[TicketUpdateItem] = Field(default_factory=list)


class DuplicateTicketAlertItem(BaseModel):
    id: str
    ticket_code: str
    category_name: str
    building: str
    room: str
    asset: str
    status: TicketStatus
    created_at: str


class DuplicateCheckResponse(BaseModel):
    has_duplicates: bool
    matches: list[DuplicateTicketAlertItem] = Field(default_factory=list)


class UserDashboardStats(BaseModel):
    total: int = 0
    pending: int = 0
    in_progress: int = 0
    on_hold: int = 0
    resolved: int = 0
    closed: int = 0
    rejected: int = 0


class UserDashboardFeedResponse(BaseModel):
    stats: UserDashboardStats
    recent_tickets: list[TicketSummaryResponse] = Field(default_factory=list)


class TicketFeedbackRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    rating: int = Field(ge=1, le=5)
    confirm_close: bool = True
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("remarks")
    @classmethod
    def _strip_remarks(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


class TicketReopenRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Reopen reason", multiline=True)


class TicketCancelRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_cancel_reason(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


class UserAlertItem(BaseModel):
    id: int
    ticket_id: str
    ticket_code: str
    asset: str
    building: str
    room: str
    actor_role: str
    old_status: str | None = None
    new_status: str
    current_ticket_status: TicketStatus
    title: str
    message: str
    action_required: bool = False
    created_at: str

"""Ticketing, duplicate awareness, status history, and reporter feedback schemas."""

from typing import Literal
from pydantic import BaseModel, Field, field_validator

TicketStatus = Literal[
    "pending",
    "in_progress",
    "on_hold",
    "resolved",
    "closed",
    "rejected",
]


def _clean_opt(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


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
    rating: int = Field(ge=1, le=5)
    confirm_close: bool = True
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("remarks")
    @classmethod
    def _strip_remarks(cls, value: str | None) -> str | None:
        return _clean_opt(value)


class TicketReopenRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("Please provide a brief reason (at least 5 characters).")
        return cleaned


class TicketCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_cancel_reason(cls, value: str | None) -> str | None:
        return _clean_opt(value)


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


"""Maintenance personnel queue, claim, status transition, availability, and profile schemas."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import CategoryBadge
from app.schemas.common import clean_optional_text, normalize_title_text, validate_optional_ph_phone
from app.schemas.supply import PartsRequestSummary
from app.schemas.ticket import TicketSummaryResponse, TicketUpdateItem

MaintenanceScope = Literal["all", "available", "mine", "reopened"]
MaintenanceTargetStatus = Literal["in_progress", "on_hold", "resolved"]


class MaintenanceTicketSummary(TicketSummaryResponse):
    """Ticket list item enriched with reporter info and claim flags for technicians."""

    reporter_name: str
    reporter_school_id: str | None = None
    is_claimed_by_me: bool = False
    can_claim: bool = False
    is_reopened: bool = False
    reopen_reason: str | None = None
    reopened_at: str | None = None
    procurement_status: str | None = None
    procurement_label: str | None = None


class MaintenanceTicketDetail(MaintenanceTicketSummary):
    """Full ticket view with chronological update timeline for maintenance staff."""

    updates: list[TicketUpdateItem] = Field(default_factory=list)
    parts_requests: list[PartsRequestSummary] = Field(default_factory=list)


class ReadyToClaimItem(BaseModel):
    """Issued spare part or replacement asset awaiting technician pickup confirmation."""

    id: str
    request_code: str
    ticket_id: str
    ticket_code: str
    ticket_asset: str
    item_name: str
    quantity: int
    request_type: str
    supply_remarks: str | None = None
    issued_at: str | None = None


class MaintenanceDashboardStats(BaseModel):
    available_queue: int = 0
    my_in_progress: int = 0
    my_on_hold: int = 0
    my_resolved: int = 0
    reopened_count: int = 0
    ready_to_claim_count: int = 0
    total_visible: int = 0


class MaintenanceQueueResponse(BaseModel):
    stats: MaintenanceDashboardStats
    is_available: bool
    specialties: list[CategoryBadge] = Field(default_factory=list)
    tickets: list[MaintenanceTicketSummary] = Field(default_factory=list)
    ready_to_claim: list[ReadyToClaimItem] = Field(default_factory=list)
    declined_requests: list[ReadyToClaimItem] = Field(default_factory=list)


class MaintenanceAlertItem(BaseModel):
    """In-app notification item for maintenance personnel."""

    id: str
    ticket_id: str
    ticket_code: str
    asset: str
    building: str
    room: str
    category: Literal["ticket", "reopened", "supply", "admin"]
    title: str
    message: str
    action_required: bool = False
    action_label: str | None = None
    created_at: str


class MaintenanceStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    status: MaintenanceTargetStatus
    remarks: str | None = Field(default=None, max_length=500)
    resolution_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("remarks", "resolution_notes")
    @classmethod
    def _clean_notes(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


class MaintenanceAvailabilityRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    is_available: bool


class MaintenanceAvailabilityResponse(BaseModel):
    is_available: bool
    message: str


class MaintenanceProfileUpdateRequest(BaseModel):
    """Editable maintenance contact fields only; specialties remain strictly Admin-managed."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    phone_number: str | None = Field(default=None, max_length=25)
    department: str | None = Field(default=None, max_length=120)

    @field_validator("phone_number")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)

    @field_validator("department")
    @classmethod
    def _strip_department(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None

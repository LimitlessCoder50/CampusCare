"""Maintenance personnel queue, claim, status transition, availability, and profile schemas."""

from typing import Literal
from pydantic import BaseModel, Field, field_validator

from app.core.exceptions import ValidationError
from app.core.security import normalize_ph_phone
from app.schemas.auth import CategoryBadge
from app.schemas.ticket import TicketSummaryResponse, TicketUpdateItem, _clean_opt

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


class MaintenanceTicketDetail(MaintenanceTicketSummary):
    """Full ticket view with chronological update timeline for maintenance staff."""

    updates: list[TicketUpdateItem] = Field(default_factory=list)


class MaintenanceDashboardStats(BaseModel):
    available_queue: int = 0
    my_in_progress: int = 0
    my_on_hold: int = 0
    my_resolved: int = 0
    reopened_count: int = 0
    total_visible: int = 0


class MaintenanceQueueResponse(BaseModel):
    stats: MaintenanceDashboardStats
    is_available: bool
    specialties: list[CategoryBadge] = Field(default_factory=list)
    tickets: list[MaintenanceTicketSummary] = Field(default_factory=list)


class MaintenanceAvailabilityRequest(BaseModel):
    is_available: bool


class MaintenanceAvailabilityResponse(BaseModel):
    is_available: bool
    message: str


class MaintenanceProfileUpdateRequest(BaseModel):
    """Editable maintenance contact fields only; specialties remain strictly Admin-managed."""

    phone_number: str | None = Field(default=None, max_length=25)
    department: str | None = Field(default=None, max_length=120)

    @field_validator("phone_number")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        cleaned = _clean_opt(value)
        if cleaned is None:
            return None
        try:
            return normalize_ph_phone(cleaned)
        except ValidationError as exc:
            raise ValueError(exc.message) from exc

    @field_validator("department")
    @classmethod
    def _strip_department(cls, value: str | None) -> str | None:
        return _clean_opt(value)


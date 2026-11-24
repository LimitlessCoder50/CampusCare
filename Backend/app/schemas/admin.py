"""Administrator portal schemas: analytics, invites, accounts & categories."""

from typing import Literal
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.exceptions import ValidationError
from app.core.security import normalize_ph_phone
from app.schemas.auth import CategoryBadge
from app.schemas.ticket import TicketSummaryResponse, TicketUpdateItem, _clean_opt


class ChartSeriesItem(BaseModel):
    label: str
    count: int = 0


class AdminKPIStats(BaseModel):
    total_tickets: int = 0
    open_tickets: int = 0
    pending: int = 0
    in_progress: int = 0
    on_hold: int = 0
    resolved: int = 0
    closed: int = 0
    rejected: int = 0
    avg_resolution_hours: float | None = None
    total_users: int = 0
    total_maintenance: int = 0
    available_maintenance: int = 0
    sms_sent_count: int = 0
    email_fallback_count: int = 0
    failed_notifications_count: int = 0


class AdminAnalyticsResponse(BaseModel):
    kpis: AdminKPIStats
    by_status: list[ChartSeriesItem] = Field(default_factory=list)
    by_category: list[ChartSeriesItem] = Field(default_factory=list)
    by_building: list[ChartSeriesItem] = Field(default_factory=list)
    monthly_trend: list[ChartSeriesItem] = Field(default_factory=list)


class MaintenanceInviteCreateRequest(BaseModel):
    email: EmailStr
    category_ids: list[int] = Field(min_length=1)
    department: str | None = Field(default=None, max_length=120)

    @field_validator("department")
    @classmethod
    def _strip_dept(cls, value: str | None) -> str | None:
        return _clean_opt(value)


class MaintenanceInvitationResponse(BaseModel):
    id: str
    email: str
    department: str | None = None
    categories: list[CategoryBadge] = Field(default_factory=list)
    status: str
    expires_at: str
    used_at: str | None = None
    created_at: str


class AdminMaintenanceItem(BaseModel):
    id: str
    email: str
    first_name: str
    middle_name: str | None = None
    last_name: str
    display_name: str
    department: str | None = None
    phone_number: str | None = None
    is_available: bool = True
    is_active: bool = True
    specialties: list[CategoryBadge] = Field(default_factory=list)
    created_at: str


class AdminMaintenanceUpdateRequest(BaseModel):
    category_ids: list[int] | None = Field(default=None, min_length=1)
    department: str | None = Field(default=None, max_length=120)
    phone_number: str | None = Field(default=None, max_length=25)
    is_active: bool | None = None
    is_available: bool | None = None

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
    def _strip_dept(cls, value: str | None) -> str | None:
        return _clean_opt(value)


class AdminUserItem(BaseModel):
    id: str
    school_id: str | None = None
    email: str
    first_name: str
    middle_name: str | None = None
    last_name: str
    display_name: str
    profile_completed: bool = False
    is_active: bool = True
    created_at: str


class AdminToggleActiveRequest(BaseModel):
    is_active: bool


class AdminCategoryCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _strip_desc(cls, value: str | None) -> str | None:
        return _clean_opt(value)


class AdminCategoryUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip_opt_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _strip_opt_desc(cls, value: str | None) -> str | None:
        return _clean_opt(value)


class AdminTicketSummary(TicketSummaryResponse):
    reporter_name: str
    reporter_school_id: str | None = None
    reporter_email: str | None = None


class AdminTicketDetail(AdminTicketSummary):
    updates: list[TicketUpdateItem] = Field(default_factory=list)


"""Administrator portal schemas: analytics, invites, accounts & categories."""

from typing import Annotated
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.auth import CategoryBadge, OfficeRole
from app.schemas.common import (
    clean_optional_text,
    clean_required_text,
    validate_optional_ph_phone,
)
from app.schemas.ticket import TicketSummaryResponse, TicketUpdateItem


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
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    category_ids: list[Annotated[int, Field(ge=1)]] = Field(min_length=1)
    department: str | None = Field(default=None, max_length=120)

    @field_validator("department")
    @classmethod
    def _strip_dept(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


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
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category_ids: list[Annotated[int, Field(ge=1)]] | None = Field(default=None, min_length=1)
    department: str | None = Field(default=None, max_length=120)
    phone_number: str | None = Field(default=None, max_length=25)
    is_active: bool | None = None
    is_available: bool | None = None

    @field_validator("phone_number")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)

    @field_validator("department")
    @classmethod
    def _strip_dept(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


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
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    is_active: bool


class AdminCategoryCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return clean_required_text(value, min_length=2, label="Category name")

    @field_validator("description")
    @classmethod
    def _strip_desc(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class AdminCategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip_opt_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return clean_required_text(value, min_length=2, label="Category name")

    @field_validator("description")
    @classmethod
    def _strip_opt_desc(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class AdminTicketSummary(TicketSummaryResponse):
    reporter_name: str
    reporter_school_id: str | None = None
    reporter_email: str | None = None


class AdminTicketDetail(AdminTicketSummary):
    updates: list[TicketUpdateItem] = Field(default_factory=list)


class OfficeInviteCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    role: OfficeRole


class OfficeInvitationResponse(BaseModel):
    id: str
    role: OfficeRole
    email: str
    status: str
    expires_at: str
    used_at: str | None = None
    created_at: str


class AdminOfficePersonnelItem(BaseModel):
    id: str
    role: OfficeRole
    email: str
    first_name: str
    middle_name: str | None = None
    last_name: str
    display_name: str
    phone_number: str | None = None
    is_active: bool = True
    created_at: str


class AdminOfficePersonnelUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    phone_number: str | None = Field(default=None, max_length=25)
    is_active: bool | None = None

    @field_validator("phone_number")
    @classmethod
    def _validate_office_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)


class DepartmentCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    code: str = Field(min_length=2, max_length=20)
    name: str = Field(min_length=2, max_length=120)

    @field_validator("code")
    @classmethod
    def _clean_code(cls, value: str) -> str:
        return clean_required_text(value, min_length=2, label="Department code").upper()

    @field_validator("name")
    @classmethod
    def _clean_dept_name(cls, value: str) -> str:
        return clean_required_text(value, min_length=2, label="Department name")


class DepartmentUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    code: str | None = Field(default=None, min_length=2, max_length=20)
    name: str | None = Field(default=None, min_length=2, max_length=120)
    is_active: bool | None = None

    @field_validator("code")
    @classmethod
    def _clean_opt_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return clean_required_text(value, min_length=2, label="Department code").upper()

    @field_validator("name")
    @classmethod
    def _clean_opt_dept_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return clean_required_text(value, min_length=2, label="Department name")


class DepartmentResponse(BaseModel):
    id: int
    code: str
    name: str
    is_active: bool = True
    created_at: str | None = None

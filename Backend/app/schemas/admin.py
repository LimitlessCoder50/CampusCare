"""Administrator portal schemas: analytics, invites, accounts & categories."""

from typing import Annotated
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.auth import CategoryBadge, OfficeRole
from app.schemas.category import RoomItem
from app.schemas.common import (
    clean_optional_text,
    clean_required_text,
    normalize_code_text,
    normalize_room_name,
    normalize_title_text,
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
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None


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
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None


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
        return normalize_title_text(clean_required_text(value, min_length=2, label="Category name"))

    @field_validator("description")
    @classmethod
    def _strip_desc(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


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
        return normalize_title_text(clean_required_text(value, min_length=2, label="Category name"))

    @field_validator("description")
    @classmethod
    def _strip_opt_desc(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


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
        return normalize_code_text(clean_required_text(value, min_length=2, label="Department code"))

    @field_validator("name")
    @classmethod
    def _clean_dept_name(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Department name"))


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
        return normalize_code_text(clean_required_text(value, min_length=2, label="Department code"))

    @field_validator("name")
    @classmethod
    def _clean_opt_dept_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_title_text(clean_required_text(value, min_length=2, label="Department name"))


class DepartmentResponse(BaseModel):
    id: int
    code: str
    name: str
    is_active: bool = True
    created_at: str | None = None


class BuildingCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    code: str | None = Field(default=None, max_length=20)

    @field_validator("name")
    @classmethod
    def _clean_bldg_name(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Building name"))

    @field_validator("code")
    @classmethod
    def _clean_bldg_code(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_code_text(cleaned) if cleaned else None


class BuildingUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    code: str | None = Field(default=None, max_length=20)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _clean_opt_bldg_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_title_text(clean_required_text(value, min_length=2, label="Building name"))

    @field_validator("code")
    @classmethod
    def _clean_opt_bldg_code(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_code_text(cleaned) if cleaned else None


class RoomCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    building_id: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _clean_room_name(cls, value: str) -> str:
        cleaned = normalize_room_name(clean_required_text(value, min_length=1, label="Room name"))
        if len(cleaned) > 120:
            raise ValueError("Room name must be 120 characters or fewer.")
        return cleaned


class RoomUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _clean_opt_room_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = normalize_room_name(clean_required_text(value, min_length=1, label="Room name"))
        if len(cleaned) > 120:
            raise ValueError("Room name must be 120 characters or fewer.")
        return cleaned


class RoomBulkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    building_id: int = Field(ge=1)
    names: list[str] = Field(min_length=1, max_length=100)

    @field_validator("names")
    @classmethod
    def _clean_bulk_names(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            text = normalize_room_name(raw)
            if not text:
                continue
            if len(text) > 120:
                raise ValueError("Each room name must be 120 characters or fewer.")
            cleaned.append(text)
        if not cleaned:
            raise ValueError("At least one valid room name is required.")
        if len(cleaned) > 100:
            raise ValueError("You can add up to 100 rooms at a time.")
        return cleaned


class RoomBulkCreateResponse(BaseModel):
    created: list[RoomItem] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class AdminSMSTestRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    phone_number: str = Field(min_length=9, max_length=30)
    message: str | None = Field(default=None, max_length=160)

    @field_validator("phone_number")
    @classmethod
    def _clean_test_phone(cls, value: str) -> str:
        normalized = validate_optional_ph_phone(value)
        if not normalized:
            raise ValueError("Please enter a valid Philippine mobile number (e.g., 09171234567).")
        return normalized

    @field_validator("message")
    @classmethod
    def _clean_test_message(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class AdminSMSTestResponse(BaseModel):
    success: bool
    status: str
    recipient_masked: str
    attempt_count: int = 0
    gateway_message_id: str | None = None
    detail: str

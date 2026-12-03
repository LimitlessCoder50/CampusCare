"""Authentication, OTP registration, Google sync, invite activation, and reset schemas."""

import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator

_SAFE_SCHOOL_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_/ ]{1,49}$")

from app.schemas.common import (
    clean_optional_text,
    clean_required_text,
    format_display_name,
    normalize_code_text,
    normalize_title_text,
    validate_optional_ph_phone,
)

PortalRole = Literal["user", "maintenance", "supply_office", "budget_office", "admin"]
OfficeRole = Literal["supply_office", "budget_office"]


class CategoryBadge(BaseModel):
    id: int
    name: str
    is_primary: bool = True


class ActorProfileResponse(BaseModel):
    id: str
    role: PortalRole
    email: str
    first_name: str
    middle_name: str | None = None
    last_name: str
    school_id: str | None = None
    profile_completed: bool | None = None
    department: str | None = None
    phone_number: str | None = None
    avatar_url: str | None = None
    is_available: bool | None = None
    specialties: list[CategoryBadge] = Field(default_factory=list)
    is_active: bool = True

    @computed_field
    @property
    def display_name(self) -> str:
        return format_display_name(self.first_name, self.middle_name, self.last_name)


class AuthSessionResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int | None = None
    role: PortalRole
    requires_school_id: bool = False
    profile: ActorProfileResponse


class PortalLoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    portal_role: PortalRole | None = None
    remember_me: bool = False


class RefreshSessionRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    refresh_token: str | None = Field(default=None, max_length=4096)
    portal_role: PortalRole | None = None

    @field_validator("refresh_token")
    @classmethod
    def _clean_refresh_token(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class RegisterInitRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    school_id: str = Field(min_length=2, max_length=50)
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_req_name(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=1, label="Name"))

    @field_validator("school_id")
    @classmethod
    def _clean_req_school_id(cls, value: str) -> str:
        cleaned = normalize_code_text(clean_required_text(value, min_length=2, label="School ID"))
        if not _SAFE_SCHOOL_ID_RE.match(cleaned):
            raise ValueError("School ID contains invalid characters.")
        return cleaned

    @field_validator("middle_name")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None


class RegisterInitResponse(BaseModel):
    message: str
    email: str
    expires_in_seconds: int
    cooldown_seconds: int


class RegisterVerifyOtpRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    otp: str = Field(pattern=r"^\d{6}$")


class RegisterResendOtpRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr


class GoogleSyncRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    access_token: str = Field(min_length=1, max_length=4096)
    refresh_token: str | None = Field(default=None, max_length=4096)

    @field_validator("access_token")
    @classmethod
    def _clean_access_token(cls, value: str) -> str:
        return clean_required_text(value, min_length=1, label="Access token")

    @field_validator("refresh_token")
    @classmethod
    def _clean_refresh_token(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class CompleteSchoolIdRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    school_id: str = Field(min_length=2, max_length=50)

    @field_validator("school_id")
    @classmethod
    def _clean_school_id(cls, value: str) -> str:
        cleaned = normalize_code_text(clean_required_text(value, min_length=2, label="School ID"))
        if not _SAFE_SCHOOL_ID_RE.match(cleaned):
            raise ValueError("School ID contains invalid characters.")
        return cleaned


class UserNameUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_req_name(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=1, label="Name"))

    @field_validator("middle_name")
    @classmethod
    def _clean_opt_name(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr
    portal_role: PortalRole | None = None


class ResetPasswordVerifyResponse(BaseModel):
    valid: bool
    email: str
    role: PortalRole
    redirect_login_path: str


class ResetPasswordConfirmRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    token: str = Field(min_length=10, max_length=512)
    new_password: str = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ResetPasswordConfirmResponse(BaseModel):
    message: str
    role: PortalRole
    redirect_login_path: str


class MaintenanceInviteVerifyResponse(BaseModel):
    valid: bool
    email: str
    department: str | None = None
    assigned_categories: list[CategoryBadge]


class MaintenanceActivateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    token: str = Field(min_length=10, max_length=512)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone_number: str | None = Field(default=None, max_length=30)
    department: str | None = Field(default=None, max_length=100)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_req(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=1, label="Name"))

    @field_validator("phone_number")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)

    @field_validator("middle_name", "department")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None


class OfficeInviteVerifyResponse(BaseModel):
    valid: bool
    role: OfficeRole
    email: str


class OfficeActivateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    token: str = Field(min_length=10, max_length=512)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone_number: str | None = Field(default=None, max_length=30)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_office_req(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=1, label="Name"))

    @field_validator("phone_number")
    @classmethod
    def _validate_office_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)

    @field_validator("middle_name")
    @classmethod
    def _clean_office_opt(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None

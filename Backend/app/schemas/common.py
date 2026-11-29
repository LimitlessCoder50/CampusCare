"""Shared schema helpers, strict request config, and generic responses."""

from pydantic import BaseModel, ConfigDict

from app.core.exceptions import ValidationError as AppValidationError
from app.core.security import normalize_ph_phone

REQUEST_MODEL_CONFIG = ConfigDict(str_strip_whitespace=True, extra="forbid")


class StrictRequestModel(BaseModel):
    """Base request model that strips string whitespace and rejects unexpected fields."""

    model_config = REQUEST_MODEL_CONFIG


def clean_required_text(value: str, *, min_length: int = 1, label: str = "This field") -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{label} cannot be blank.")
    if len(cleaned) < min_length:
        raise ValueError(f"{label} must be at least {min_length} characters.")
    return cleaned


def clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def validate_optional_ph_phone(value: str | None) -> str | None:
    cleaned = clean_optional_text(value)
    if cleaned is None:
        return None
    try:
        return normalize_ph_phone(cleaned)
    except AppValidationError as exc:
        raise ValueError(exc.message) from exc


def format_display_name(
    first_name: str,
    middle_name: str | None,
    last_name: str,
) -> str:
    """Format separate name columns dynamically without storing full_name in the DB."""
    parts = [first_name.strip()]
    if middle_name and middle_name.strip():
        parts.append(middle_name.strip())
    parts.append(last_name.strip())
    return " ".join(p for p in parts if p)


class MessageResponse(BaseModel):
    message: str


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


class PublicConfigResponse(BaseModel):
    supabase_url: str
    supabase_anon_key: str
    allowed_email_domain: str

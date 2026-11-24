"""Shared schema helpers and generic responses."""

from pydantic import BaseModel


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


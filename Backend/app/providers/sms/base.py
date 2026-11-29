"""Abstract protocol, phone sanitizer, and result model for SMS providers."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.exceptions import ValidationError
from app.core.security import normalize_ph_phone


@dataclass(frozen=True)
class SMSResult:
    success: bool
    provider: str
    status: str  # sent | failed | mocked
    raw_response: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None


def prepare_sms_phone(phone_number: str) -> str:
    """Normalize and validate a Philippine mobile number before calling an SMS gateway."""
    normalized = normalize_ph_phone(phone_number)
    if not normalized:
        raise ValidationError("Recipient mobile number is empty.", code="INVALID_PHONE_NUMBER")
    return normalized


class SMSProvider(Protocol):
    """Contract implemented by all SMS gateway adapters (Mock, Semaphore, PhilSMS, iProg)."""

    name: str

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        """Send an SMS and return structured result without raising on gateway failure."""
        ...

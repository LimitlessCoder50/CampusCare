"""Abstract protocol and result model for SMS providers."""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class SMSResult:
    success: bool
    provider: str
    status: str  # sent | failed | mocked
    raw_response: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None


class SMSProvider(Protocol):
    """Contract implemented by all SMS gateway adapters (Mock, Semaphore, PhilSMS)."""

    name: str

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        """Send an SMS and return structured result without raising on gateway failure."""
        ...


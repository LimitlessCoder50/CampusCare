"""Abstract protocol and data models for email providers."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class EmailMessage:
    to_email: str
    subject: str
    html_body: str
    text_body: str
    log_dispatch: bool = True


class EmailProvider(Protocol):
    """Contract implemented by all CampusCare email adapters."""

    name: str

    async def send(self, message: EmailMessage) -> None:
        """Deliver an email message or raise ExternalServiceError on failure."""
        ...


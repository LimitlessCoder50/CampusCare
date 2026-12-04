"""Factory for selecting the configured EmailProvider adapter with dispatch logging."""

import logging
from typing import Any

from app.core.config import Settings
from app.providers.email.base import EmailMessage, EmailProvider
from app.providers.email.console import ConsoleEmailProvider
from app.providers.email.gmail_smtp import GmailSMTPProvider

logger = logging.getLogger("campuscare.email")


class LoggingEmailProvider:
    """Thin wrapper that records transactional email dispatches for Admin Notification Logs."""

    def __init__(self, inner: EmailProvider, log_repo: Any) -> None:
        self._inner = inner
        self._logs = log_repo
        self.name = inner.name

    async def send(self, message: EmailMessage) -> None:
        try:
            await self._inner.send(message)
        except Exception as exc:
            if message.log_dispatch:
                await self._record(message, status="failed", error=str(exc))
            raise
        if message.log_dispatch:
            status = "mocked" if self._inner.name == "console" else "sent"
            await self._record(message, status=status, error=None)

    async def _record(self, message: EmailMessage, *, status: str, error: str | None) -> None:
        try:
            await self._logs.insert_audit_log(
                actor_id=None,
                actor_role="system",
                action="EMAIL_DISPATCHED",
                entity_type="notification",
                entity_id=None,
                metadata={
                    "channel": "email",
                    "provider": self._inner.name,
                    "recipient_address": message.to_email,
                    "subject": message.subject,
                    "status": status,
                    "error": error[:300] if error else None,
                },
            )
        except Exception as log_exc:
            logger.warning("Failed to record EMAIL_DISPATCHED log: %s", type(log_exc).__name__)


def build_email_provider(settings: Settings, *, log_repo: Any = None) -> EmailProvider:
    provider = settings.email_provider.strip().lower()
    inner: EmailProvider = (
        GmailSMTPProvider(settings)
        if provider in ("gmail_smtp", "smtp", "brevo")
        else ConsoleEmailProvider()
    )
    if log_repo is not None:
        return LoggingEmailProvider(inner, log_repo)
    return inner


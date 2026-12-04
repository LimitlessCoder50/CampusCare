"""Gmail SMTP email adapter using STARTTLS via stdlib smtplib."""

import asyncio
from email.message import EmailMessage as MimeEmailMessage
from email.utils import formataddr
import smtplib

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.providers.email.base import EmailMessage


class GmailSMTPProvider:
    """Delivers transactional emails (OTP, invites, resets, SMS fallback) via Gmail SMTP."""

    name = "gmail_smtp"

    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host.strip()
        self._port = int(settings.smtp_port)
        self._user = settings.smtp_user.strip()
        self._password = settings.resolved_smtp_password
        self._from_address = settings.resolved_mail_from
        self._from_name = settings.smtp_from_name

    def _send_sync(self, message: EmailMessage) -> None:
        if not self._host or not self._user or not self._password:
            raise ExternalServiceError(
                "SMTP credentials are missing. Configure SMTP_HOST, SMTP_USER, and SMTP_PASS "
                "(or SMTP_APP_PASSWORD), or set EMAIL_PROVIDER=console for local testing."
            )

        mime = MimeEmailMessage()
        mime["Subject"] = message.subject
        mime["From"] = formataddr((self._from_name, self._from_address or self._user))
        mime["To"] = message.to_email
        mime.set_content(message.text_body)
        mime.add_alternative(message.html_body, subtype="html")

        try:
            with smtplib.SMTP(self._host, self._port, timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self._user, self._password)
                server.send_message(mime)
        except Exception as exc:
            raise ExternalServiceError(f"Failed to deliver email via SMTP: {exc}") from exc

    async def send(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self._send_sync, message)


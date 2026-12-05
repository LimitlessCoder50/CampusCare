"""SMTP email adapter supporting STARTTLS (ports 2525/587) and SSL (port 465) via smtplib."""

import asyncio
from email.message import EmailMessage as MimeEmailMessage
from email.utils import formataddr
import logging
import smtplib

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.providers.email.base import EmailMessage

logger = logging.getLogger("campuscare.smtp")


class GmailSMTPProvider:
    """Delivers transactional emails (OTP, invites, resets, alerts, SMS fallback) via SMTP."""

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

        sender_address = self._from_address or self._user
        mime = MimeEmailMessage()
        mime["Subject"] = message.subject
        mime["From"] = formataddr((self._from_name, sender_address))
        mime["To"] = message.to_email
        mime.set_content(message.text_body)
        mime.add_alternative(message.html_body, subtype="html")

        try:
            if self._port == 465:
                with smtplib.SMTP_SSL(self._host, self._port, timeout=15) as server:
                    server.ehlo()
                    server.login(self._user, self._password)
                    server.send_message(mime, from_addr=sender_address)
            else:
                with smtplib.SMTP(self._host, self._port, timeout=15) as server:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                    server.login(self._user, self._password)
                    server.send_message(mime, from_addr=sender_address)
        except Exception as exc:
            safe_err = str(exc)
            if self._password:
                safe_err = safe_err.replace(self._password, "***")
            logger.error(
                "SMTP delivery failed host=%s port=%d from=%s to=%s error=%s: %s",
                self._host,
                self._port,
                sender_address,
                message.to_email,
                type(exc).__name__,
                safe_err,
            )
            raise ExternalServiceError(f"Failed to deliver email via SMTP: {safe_err}") from exc

    async def send(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self._send_sync, message)


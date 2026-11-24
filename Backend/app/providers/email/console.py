"""Local development console email provider (logs OTPs & links without SMTP)."""

import logging
from app.providers.email.base import EmailMessage

logger = logging.getLogger("campuscare.email")


class ConsoleEmailProvider:
    """Prints emails to server logs for local development without SMTP credentials."""

    name = "console"

    async def send(self, message: EmailMessage) -> None:
        logger.info(
            "\n"
            "================ [CAMPUSCARE CONSOLE EMAIL] ================\n"
            "To      : %s\n"
            "Subject : %s\n"
            "------------------------------------------------------------\n"
            "%s\n"
            "============================================================",
            message.to_email,
            message.subject,
            message.text_body,
        )


"""Zero-cost local Mock SMS provider for development and testing."""

import logging
from app.core.exceptions import ValidationError
from app.providers.sms.base import SMSResult, prepare_sms_phone

logger = logging.getLogger("campuscare.sms")


class MockSMSProvider:
    name = "mock"

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        try:
            normalized = prepare_sms_phone(phone_number)
        except ValidationError as exc:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message=exc.message,
            )

        logger.info("[MOCK SMS] To: %s | Body: %s", normalized, message)
        return SMSResult(
            success=True,
            provider=self.name,
            status="mocked",
            raw_response={"to": normalized, "message": message, "mode": "mock"},
        )

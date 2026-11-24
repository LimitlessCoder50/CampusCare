"""Zero-cost local Mock SMS provider for development and testing."""

import logging
from app.providers.sms.base import SMSResult

logger = logging.getLogger("campuscare.sms")


class MockSMSProvider:
    name = "mock"

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        logger.info("[MOCK SMS] To: %s | Body: %s", phone_number, message)
        return SMSResult(
            success=True,
            provider=self.name,
            status="mocked",
            raw_response={"to": phone_number, "message": message, "mode": "mock"},
        )


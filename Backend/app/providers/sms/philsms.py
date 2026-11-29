"""PhilSMS PH API adapter (ready for Phase 3)."""

import httpx
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.providers.sms.base import SMSResult, prepare_sms_phone


class PhilSMSProvider:
    name = "philsms"
    _ENDPOINT = "https://app.philsms.com/api/v3/sms/send"

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.sms_api_key
        self._sender = settings.sms_sender_name

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        if not self._api_key:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message="PhilSMS SMS_API_KEY is not configured.",
            )
        try:
            normalized = prepare_sms_phone(phone_number)
        except ValidationError as exc:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message=exc.message,
            )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "recipient": normalized.lstrip("+"),
            "sender_id": self._sender or "PhilSMS",
            "type": "plain",
            "message": message,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self._ENDPOINT, headers=headers, json=payload)
            if resp.status_code >= 400:
                return SMSResult(
                    success=False,
                    provider=self.name,
                    status="failed",
                    raw_response={"http_status": resp.status_code, "body": resp.text},
                    error_message=f"PhilSMS returned HTTP {resp.status_code}",
                )
            return SMSResult(
                success=True,
                provider=self.name,
                status="sent",
                raw_response={"response": resp.json()},
            )
        except Exception as exc:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message=str(exc),
            )


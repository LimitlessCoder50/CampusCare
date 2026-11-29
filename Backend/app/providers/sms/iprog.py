"""iProg SMS PH API adapter (pluggable SMSProvider implementation)."""

import httpx
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.providers.sms.base import SMSResult, prepare_sms_phone


class IPRogSMSProvider:
    name = "iprog"
    _ENDPOINT = "https://sms.iprogtech.com/api/v1/sms_messages"

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.sms_api_key

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        if not self._api_key:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message="iProg SMS_API_KEY is not configured.",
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
        payload = {
            "api_token": self._api_key,
            "phone_number": normalized.lstrip("+"),
            "message": message,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self._ENDPOINT, json=payload)
            if resp.status_code >= 400:
                return SMSResult(
                    success=False,
                    provider=self.name,
                    status="failed",
                    raw_response={"http_status": resp.status_code, "body": resp.text},
                    error_message=f"iProg returned HTTP {resp.status_code}",
                )
            data = resp.json()
            if isinstance(data, dict) and data.get("status") == 500:
                return SMSResult(
                    success=False,
                    provider=self.name,
                    status="failed",
                    raw_response={"response": data},
                    error_message=str(data.get("message") or "iProg gateway error"),
                )
            return SMSResult(
                success=True,
                provider=self.name,
                status="sent",
                raw_response={"response": data},
            )
        except Exception as exc:
            return SMSResult(
                success=False,
                provider=self.name,
                status="failed",
                error_message=str(exc),
            )


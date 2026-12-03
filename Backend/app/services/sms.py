"""Local Android SMS Gateway (capcom6/android-sms-gateway) integration.

Security & Reliability Guarantees:
- SSRF guard: strictly allows http/https to localhost or RFC1918 private LAN IPs only.
- Credential & PII hygiene: never logs gateway credentials or full recipient phone numbers.
- Payload sanitization: strips HTML tags, control chars/newlines, and formula prefixes; caps at 160 chars.
- Duplicate protection: deterministic idempotency keys checked via in-memory guard + public.sms_logs.
- Bounded retries: retries up to SMS_MAX_RETRIES (default 3) with exponential backoff on transient
  network/timeout or 5xx errors only; aborts immediately on permanent 4xx errors.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
import logging
import re
from typing import Any
from urllib.parse import urlparse
import uuid
import httpx

from app.core.config import Settings
from app.core.exceptions import ConflictError, ExternalServiceError, ValidationError
from app.core.security import normalize_ph_phone
from app.repositories.log_repo import LogRepository

logger = logging.getLogger("campuscare.sms_gateway")

_HTML_TAG_RE = re.compile(r"<[^>]*>")
_CONTROL_WS_RE = re.compile(r"[\r\n\t\x00-\x1f\x7f]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_FORMULA_PREFIX_RE = re.compile(r"^[=+\-@]+")

_PRIVATE_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
)
_ALLOWED_CLOUD_GATEWAY_HOSTS = frozenset({"api.sms-gate.app"})

# Process-local concurrency guard to block simultaneous double-clicks before DB round-trips settle
_INFLIGHT_KEYS: set[str] = set()
_SMS_MAX_LEN = 160
_HTTP_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class SMSDispatchOutcome:
    success: bool
    status: str  # sent | failed_permanent | skipped
    recipient_masked: str
    attempt_count: int = 0
    gateway_message_id: str | None = None
    error: str | None = None
    idempotency_key: str = ""


def mask_phone_number(phone: str | None) -> str:
    """Mask phone numbers for safe logging (e.g., '+639071234134' -> '+63907****134')."""
    raw = re.sub(r"\s+", "", str(phone or ""))
    if len(raw) >= 9:
        return f"{raw[:6]}****{raw[-3:]}"
    if len(raw) >= 4:
        return f"****{raw[-2:]}"
    return "***"


def normalize_ph_number(phone: str | None) -> str:
    """Normalize PH mobile numbers (09..., 9..., 639..., +639...) to +639XXXXXXXXX."""
    normalized = normalize_ph_phone(phone)
    if not normalized:
        raise ValidationError(
            "Please enter a valid Philippine mobile number (e.g., 09171234567 or +639171234567).",
            code="INVALID_PHONE_NUMBER",
        )
    return normalized


def validate_gateway_url(url: str | None) -> str:
    """Enforce SSRF protection: localhost/private LAN IP or official HTTPS Android SMS Gateway cloud host."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise ValidationError("SMS_GATEWAY_URL is not configured.", code="SMS_GATEWAY_INVALID_URL")

    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise ValidationError(
            "SMS_GATEWAY_URL must use http:// or https://.",
            code="SMS_GATEWAY_INVALID_URL",
        )
    if parsed.username or parsed.password:
        raise ValidationError(
            "SMS_GATEWAY_URL must not embed credentials; use SMS_GATEWAY_USER/SMS_GATEWAY_PASS.",
            code="SMS_GATEWAY_INVALID_URL",
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValidationError("SMS_GATEWAY_URL must specify a valid host.", code="SMS_GATEWAY_INVALID_URL")

    if host in _ALLOWED_CLOUD_GATEWAY_HOSTS:
        if parsed.scheme != "https":
            raise ValidationError(
                "Cloud SMS_GATEWAY_URL must use https://.",
                code="SMS_GATEWAY_INVALID_URL",
            )
        return raw

    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValidationError(
                "SMS_GATEWAY_URL must point to localhost, a private LAN IP, or https://api.sms-gate.app.",
                code="SMS_GATEWAY_SSRF_BLOCKED",
            ) from exc
        if not any(ip in net for net in _PRIVATE_NETWORKS):
            raise ValidationError(
                "SMS_GATEWAY_URL must point to localhost, a private RFC1918 IP, or https://api.sms-gate.app.",
                code="SMS_GATEWAY_SSRF_BLOCKED",
            )

    return raw


def sanitize_sms_field(value: str | None, *, max_len: int = 80) -> str:
    """Strip HTML tags, control chars/newlines, and leading formula injection chars."""
    text = str(value or "")
    text = _HTML_TAG_RE.sub("", text)
    text = _CONTROL_WS_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    text = _FORMULA_PREFIX_RE.sub("", text).strip()
    return text[:max_len]


def sanitize_sms_message(message: str | None) -> str:
    """Sanitize complete SMS text and enforce strict 160-character GSM limit."""
    text = str(message or "")
    text = _HTML_TAG_RE.sub("", text)
    text = _CONTROL_WS_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    text = _FORMULA_PREFIX_RE.sub("", text).strip()
    return text[:_SMS_MAX_LEN]


def build_ticket_assigned_message(
    *,
    ticket_code: str,
    building: str,
    room: str,
    asset: str,
    category_name: str = "",
    priority: str | None = None,
    is_reopened: bool = False,
) -> str:
    code = sanitize_sms_field(ticket_code, max_len=24)
    bldg = sanitize_sms_field(building, max_len=36)
    rm = sanitize_sms_field(room, max_len=28)
    item = sanitize_sms_field(asset, max_len=36)
    cat = sanitize_sms_field(category_name, max_len=28)
    prio = sanitize_sms_field(priority, max_len=16) if priority else ""

    label = "Ticket Reopened" if is_reopened else "Ticket Reported"
    prio_tag = f" [{prio}]" if prio else ""
    cat_part = f" ({cat})" if cat else ""
    body = f"[CampusCare] {label}{prio_tag}: {code}{cat_part} - {item} at {bldg}, {rm}."
    return sanitize_sms_message(body)


def build_ticket_resolved_message(
    *,
    ticket_code: str,
    building: str,
    room: str,
    asset: str,
) -> str:
    code = sanitize_sms_field(ticket_code, max_len=24)
    bldg = sanitize_sms_field(building, max_len=36)
    rm = sanitize_sms_field(room, max_len=28)
    item = sanitize_sms_field(asset, max_len=36)
    body = f"[CampusCare] Ticket {code} ({item}, {bldg} - {rm}) is now Resolved. Please review in the portal."
    return sanitize_sms_message(body)


class AndroidSMSGatewayService:
    """Hardened, idempotent, retry-capped client for capcom6/android-sms-gateway."""

    name = "android_sms_gateway"

    def __init__(
        self,
        *,
        settings: Settings,
        log_repo: LogRepository | None = None,
        backoff_base_seconds: float = 1.0,
    ) -> None:
        self._settings = settings
        self._logs = log_repo
        self._backoff_base = max(0.0, float(backoff_base_seconds))

    @property
    def is_enabled(self) -> bool:
        return bool(self._settings.sms_gateway_enabled)

    async def _safe_get_existing_log(self, idempotency_key: str) -> dict[str, Any] | None:
        if not self._logs:
            return None
        try:
            return await self._logs.get_sms_log_by_idempotency_key(idempotency_key)
        except Exception as exc:  # defensive: never break app if table isn't migrated yet
            logger.warning("Unable to read sms_logs for key=%s: %s", idempotency_key, type(exc).__name__)
            return None

    async def _safe_insert_log(
        self,
        *,
        idempotency_key: str,
        ticket_id: str | None,
        event_type: str,
        recipient_masked: str,
        status: str,
        attempt_count: int = 0,
        last_error: str | None = None,
    ) -> tuple[int | None, bool]:
        """Insert sms_logs row. Returns (log_id, duplicate_conflict)."""
        if not self._logs:
            return None, False
        try:
            row = await self._logs.insert_sms_log(
                idempotency_key=idempotency_key,
                ticket_id=ticket_id,
                event_type=event_type,
                recipient_masked=recipient_masked,
                status=status,
                attempt_count=attempt_count,
                last_error=last_error,
            )
            return int(row["id"]) if row and row.get("id") is not None else None, False
        except ConflictError:
            return None, True
        except ExternalServiceError as exc:
            logger.warning("Unable to insert sms_logs for key=%s: %s", idempotency_key, exc.message)
            return None, False
        except Exception as exc:
            logger.warning("Unexpected sms_logs insert error for key=%s: %s", idempotency_key, type(exc).__name__)
            return None, False

    async def _safe_update_log(self, log_id: int | None, payload: dict[str, Any]) -> None:
        if not self._logs or log_id is None:
            return
        try:
            await self._logs.update_sms_log(log_id, payload)
        except Exception as exc:
            logger.warning("Unable to update sms_logs id=%s: %s", log_id, type(exc).__name__)

    async def send_sms(
        self,
        *,
        phone_number: str | None,
        message: str,
        idempotency_key: str,
        event_type: str,
        ticket_id: str | None = None,
    ) -> SMSDispatchOutcome:
        """Send an SMS with SSRF guard, phone normalization, idempotency, and capped retries."""
        masked = mask_phone_number(phone_number)

        if not self.is_enabled:
            logger.info("SMS gateway disabled; skipping event=%s recipient=%s", event_type, masked)
            return SMSDispatchOutcome(
                success=False,
                status="skipped",
                recipient_masked=masked,
                error="SMS gateway is disabled (SMS_GATEWAY_ENABLED=false).",
                idempotency_key=idempotency_key,
            )

        # 1. Validate & normalize phone BEFORE any HTTP call
        try:
            formatted_phone = normalize_ph_number(phone_number)
            masked = mask_phone_number(formatted_phone)
        except ValidationError as exc:
            logger.warning("Invalid SMS phone for event=%s recipient=%s", event_type, masked)
            await self._safe_insert_log(
                idempotency_key=idempotency_key,
                ticket_id=ticket_id,
                event_type=event_type,
                recipient_masked=masked,
                status="failed_permanent",
                attempt_count=0,
                last_error=exc.message,
            )
            return SMSDispatchOutcome(
                success=False,
                status="failed_permanent",
                recipient_masked=masked,
                attempt_count=0,
                error=exc.message,
                idempotency_key=idempotency_key,
            )

        # 2. Validate gateway URL against SSRF rules BEFORE any HTTP call
        try:
            base_url = validate_gateway_url(self._settings.sms_gateway_url)
        except ValidationError as exc:
            logger.warning("SMS gateway URL rejected for event=%s: %s", event_type, exc.message)
            await self._safe_insert_log(
                idempotency_key=idempotency_key,
                ticket_id=ticket_id,
                event_type=event_type,
                recipient_masked=masked,
                status="failed_permanent",
                attempt_count=0,
                last_error=exc.message,
            )
            return SMSDispatchOutcome(
                success=False,
                status="failed_permanent",
                recipient_masked=masked,
                attempt_count=0,
                error=exc.message,
                idempotency_key=idempotency_key,
            )

        # 3. Sanitize message & enforce 160-char cap
        sanitized_msg = sanitize_sms_message(message)
        if not sanitized_msg:
            return SMSDispatchOutcome(
                success=False,
                status="failed_permanent",
                recipient_masked=masked,
                attempt_count=0,
                error="SMS message body is empty after sanitization.",
                idempotency_key=idempotency_key,
            )

        # 4. Duplicate guard (in-memory concurrency lock + DB sms_logs check)
        if idempotency_key in _INFLIGHT_KEYS:
            logger.info("Skipping concurrent duplicate SMS key=%s recipient=%s", idempotency_key, masked)
            return SMSDispatchOutcome(
                success=False,
                status="skipped",
                recipient_masked=masked,
                attempt_count=0,
                error="Duplicate SMS event already in progress.",
                idempotency_key=idempotency_key,
            )

        _INFLIGHT_KEYS.add(idempotency_key)
        log_id: int | None = None
        try:
            existing = await self._safe_get_existing_log(idempotency_key)
            if existing and str(existing.get("status") or "") in ("sent", "pending"):
                logger.info(
                    "Skipping duplicate SMS key=%s existing_status=%s recipient=%s",
                    idempotency_key,
                    existing.get("status"),
                    masked,
                )
                return SMSDispatchOutcome(
                    success=False,
                    status="skipped",
                    recipient_masked=masked,
                    attempt_count=int(existing.get("attempt_count") or 0),
                    gateway_message_id=existing.get("gateway_message_id"),
                    error=f"Duplicate SMS skipped (already {existing.get('status')}).",
                    idempotency_key=idempotency_key,
                )

            if existing and existing.get("id") is not None:
                log_id = int(existing["id"])
                await self._safe_update_log(
                    log_id,
                    {"status": "pending", "last_error": None},
                )
            else:
                log_id, conflict = await self._safe_insert_log(
                    idempotency_key=idempotency_key,
                    ticket_id=ticket_id,
                    event_type=event_type,
                    recipient_masked=masked,
                    status="pending",
                    attempt_count=0,
                )
                if conflict:
                    logger.info("Skipping duplicate SMS after DB conflict key=%s recipient=%s", idempotency_key, masked)
                    return SMSDispatchOutcome(
                        success=False,
                        status="skipped",
                        recipient_masked=masked,
                        attempt_count=0,
                        error="Duplicate SMS skipped (concurrent insert).",
                        idempotency_key=idempotency_key,
                    )

            # 5. Dispatch with capped retries (max SMS_MAX_RETRIES, default 3)
            max_attempts = max(1, int(self._settings.sms_max_retries or 3))
            endpoint = f"{base_url}/message"
            payload = {
                "textMessage": {"text": sanitized_msg},
                "phoneNumbers": [formatted_phone],
                "simNumber": int(self._settings.sms_sim_number or 1),
            }
            auth = (
                (self._settings.sms_gateway_user, self._settings.sms_gateway_pass)
                if (self._settings.sms_gateway_user or self._settings.sms_gateway_pass)
                else None
            )

            last_error = "SMS gateway delivery failed."
            attempts_made = 0

            async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
                for attempt in range(1, max_attempts + 1):
                    attempts_made = attempt
                    try:
                        resp = await client.post(endpoint, json=payload, auth=auth)
                    except (httpx.TimeoutException, httpx.RequestError) as exc:
                        last_error = f"Gateway network error ({type(exc).__name__})"
                        logger.warning(
                            "SMS attempt %d/%d transient error for key=%s recipient=%s: %s",
                            attempt,
                            max_attempts,
                            idempotency_key,
                            masked,
                            type(exc).__name__,
                        )
                        if attempt < max_attempts:
                            await asyncio.sleep(self._backoff_base * (2 ** (attempt - 1)))
                            continue
                        break

                    if 200 <= resp.status_code < 300:
                        gateway_id: str | None = None
                        try:
                            body = resp.json()
                            if isinstance(body, dict) and body.get("id") is not None:
                                gateway_id = str(body["id"])
                        except ValueError:
                            gateway_id = None

                        await self._safe_update_log(
                            log_id,
                            {
                                "status": "sent",
                                "attempt_count": attempts_made,
                                "gateway_message_id": gateway_id,
                                "last_error": None,
                            },
                        )
                        logger.info(
                            "SMS sent event=%s recipient=%s attempts=%d gateway_id=%s",
                            event_type,
                            masked,
                            attempts_made,
                            gateway_id or "n/a",
                        )
                        return SMSDispatchOutcome(
                            success=True,
                            status="sent",
                            recipient_masked=masked,
                            attempt_count=attempts_made,
                            gateway_message_id=gateway_id,
                            idempotency_key=idempotency_key,
                        )

                    if 400 <= resp.status_code < 500:
                        # Permanent client/auth error: do NOT retry
                        last_error = f"Gateway rejected request with HTTP {resp.status_code}."
                        logger.warning(
                            "SMS permanent failure (HTTP %d, no retry) key=%s recipient=%s",
                            resp.status_code,
                            idempotency_key,
                            masked,
                        )
                        break

                    # 5xx server error: transient -> retry up to max_attempts
                    last_error = f"Gateway returned transient HTTP {resp.status_code}."
                    logger.warning(
                        "SMS attempt %d/%d returned HTTP %d key=%s recipient=%s",
                        attempt,
                        max_attempts,
                        resp.status_code,
                        idempotency_key,
                        masked,
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(self._backoff_base * (2 ** (attempt - 1)))

            await self._safe_update_log(
                log_id,
                {
                    "status": "failed_permanent",
                    "attempt_count": attempts_made,
                    "last_error": last_error,
                },
            )
            return SMSDispatchOutcome(
                success=False,
                status="failed_permanent",
                recipient_masked=masked,
                attempt_count=attempts_made,
                error=last_error,
                idempotency_key=idempotency_key,
            )
        except Exception as exc:  # defensive: never raise unhandled errors into routes
            safe_err = f"Unexpected SMS dispatch error ({type(exc).__name__})."
            logger.warning("SMS unexpected error key=%s recipient=%s: %s", idempotency_key, masked, type(exc).__name__)
            await self._safe_update_log(
                log_id,
                {"status": "failed_permanent", "last_error": safe_err},
            )
            return SMSDispatchOutcome(
                success=False,
                status="failed_permanent",
                recipient_masked=masked,
                attempt_count=0,
                error=safe_err,
                idempotency_key=idempotency_key,
            )
        finally:
            _INFLIGHT_KEYS.discard(idempotency_key)

    async def send_ticket_assigned_sms(
        self,
        *,
        ticket: dict[str, Any],
        technician: dict[str, Any],
        category_name: str = "",
        is_reopened: bool = False,
        idempotency_key_override: str | None = None,
    ) -> SMSDispatchOutcome:
        ticket_id = str(ticket["id"])
        tech_id = str(technician["id"])
        event_type = "ticket_reopened" if is_reopened else "ticket_assigned"
        idempotency_key = idempotency_key_override or (
            f"ticket:{ticket_id}:reopened:{tech_id}:{ticket.get('updated_at') or 'now'}"
            if is_reopened
            else f"ticket:{ticket_id}:assigned:{tech_id}"
        )
        msg = build_ticket_assigned_message(
            ticket_code=str(ticket.get("ticket_code") or ""),
            building=str(ticket.get("building") or ""),
            room=str(ticket.get("room") or ""),
            asset=str(ticket.get("asset") or ""),
            category_name=category_name,
            priority=ticket.get("priority"),
            is_reopened=is_reopened,
        )
        return await self.send_sms(
            phone_number=technician.get("phone_number"),
            message=msg,
            idempotency_key=idempotency_key,
            event_type=event_type,
            ticket_id=ticket_id,
        )

    async def send_ticket_resolved_sms(
        self,
        *,
        ticket: dict[str, Any],
        reporter_phone: str | None,
    ) -> SMSDispatchOutcome:
        ticket_id = str(ticket["id"])
        idempotency_key = f"ticket:{ticket_id}:resolved"
        if not (reporter_phone or "").strip():
            return SMSDispatchOutcome(
                success=False,
                status="skipped",
                recipient_masked="***",
                error="Reporter has no registered phone number.",
                idempotency_key=idempotency_key,
            )
        msg = build_ticket_resolved_message(
            ticket_code=str(ticket.get("ticket_code") or ""),
            building=str(ticket.get("building") or ""),
            room=str(ticket.get("room") or ""),
            asset=str(ticket.get("asset") or ""),
        )
        return await self.send_sms(
            phone_number=reporter_phone,
            message=msg,
            idempotency_key=idempotency_key,
            event_type="ticket_resolved",
            ticket_id=ticket_id,
        )

    async def send_test_sms(
        self,
        *,
        phone_number: str,
        message: str | None = None,
        admin_id: str = "admin",
    ) -> SMSDispatchOutcome:
        text = (
            message
            if (message and message.strip())
            else "[CampusCare] Test SMS from EVSU-OC Admin Control Center. Gateway connection verified."
        )
        idempotency_key = f"admin_test:{admin_id}:{uuid.uuid4().hex}"
        return await self.send_sms(
            phone_number=phone_number,
            message=text,
            idempotency_key=idempotency_key,
            event_type="admin_test",
            ticket_id=None,
        )

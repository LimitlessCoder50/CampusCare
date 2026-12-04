"""Notification orchestration: SMS primary dispatch, automatic Gmail failover & delivery logs."""

from dataclasses import replace
import logging
from typing import Any
import uuid

from app.core.config import Settings
from app.core.exceptions import NotFoundError, ValidationError
from app.core.security import normalize_ph_phone
from app.providers.email.base import EmailProvider
from app.providers.email.templates import build_ticket_alert_email
from app.providers.sms.base import SMSProvider, SMSResult
from app.repositories.category_repo import CategoryRepository
from app.repositories.log_repo import LogRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.ticket_repo import TicketRepository
from app.repositories.user_repo import UserRepository
from app.schemas.common import format_display_name
from app.schemas.logs import AuditLogResponse, NotificationLogResponse
from app.services.audit_service import AuditService
from app.services.sms import AndroidSMSGatewayService, build_ticket_assigned_message, mask_phone_number

logger = logging.getLogger("campuscare.notify")


class NotificationService:
    """Delivers maintenance alerts via SMS with automatic Gmail SMTP failover."""

    def __init__(
        self,
        *,
        settings: Settings,
        sms_provider: SMSProvider,
        email_provider: EmailProvider,
        log_repo: LogRepository,
        ticket_repo: TicketRepository,
        maintenance_repo: MaintenanceRepository,
        category_repo: CategoryRepository,
        audit_service: AuditService,
        sms_gateway: AndroidSMSGatewayService | None = None,
        user_repo: UserRepository | None = None,
    ) -> None:
        self._settings = settings
        self._sms = sms_provider
        self._email = email_provider
        self._logs = log_repo
        self._tickets = ticket_repo
        self._maintenance = maintenance_repo
        self._categories = category_repo
        self._audit = audit_service
        self._sms_gateway = sms_gateway
        self._users = user_repo

    @staticmethod
    def format_sms_message(
        ticket: dict[str, Any],
        category_name: str,
        *,
        is_reopened: bool = False,
    ) -> str:
        return build_ticket_assigned_message(
            ticket_code=str(ticket.get("ticket_code") or ""),
            building=str(ticket.get("building") or ""),
            room=str(ticket.get("room") or ""),
            asset=str(ticket.get("asset") or ""),
            category_name=category_name,
            priority=ticket.get("priority"),
            is_reopened=is_reopened,
        )

    async def _send_email_fallback(
        self,
        *,
        ticket: dict[str, Any],
        category_name: str,
        technician: dict[str, Any],
        fallback_reason: str,
        is_reopened: bool = False,
    ) -> dict[str, Any]:
        tech_id = str(technician["id"])
        tech_email = technician["email"]
        portal_url = f"{self._settings.frontend_base_url}/users/login.html"

        msg = replace(
            build_ticket_alert_email(
                to_email=tech_email,
                first_name=technician["first_name"],
                ticket_code=ticket["ticket_code"],
                category_name=category_name,
                asset=ticket["asset"],
                building=ticket["building"],
                room=ticket["room"],
                description=ticket["description"],
                portal_url=portal_url,
                fallback_reason=fallback_reason,
                is_reopened=is_reopened,
            ),
            log_dispatch=False,
        )

        try:
            await self._email.send(msg)
            log_row = await self._logs.insert_notification_log(
                ticket_id=str(ticket["id"]),
                recipient_id=tech_id,
                channel="email_fallback",
                fallback_reason=fallback_reason,
                recipient_address=tech_email,
                message_body=msg.text_body,
                provider=self._email.name,
                status="sent",
                provider_response={"subject": msg.subject},
            )
            return {"sms_sent": 0, "email_fallback": 1, "failed": 0, "latest_log": log_row}
        except Exception as exc:
            logger.warning("Email fallback failed for technician %s: %s", tech_id, exc)
            log_row = await self._logs.insert_notification_log(
                ticket_id=str(ticket["id"]),
                recipient_id=tech_id,
                channel="email_fallback",
                fallback_reason=fallback_reason,
                recipient_address=tech_email,
                message_body=msg.text_body,
                provider=self._email.name,
                status="failed",
                provider_response={"error": str(exc)},
            )
            return {"sms_sent": 0, "email_fallback": 0, "failed": 1, "latest_log": log_row}

    async def notify_technician(
        self,
        *,
        ticket: dict[str, Any],
        category_name: str,
        technician: dict[str, Any],
        is_reopened: bool = False,
        resend_log_id: int | None = None,
    ) -> dict[str, Any]:
        """Attempt SMS when phone is present; automatically fail over to Gmail on failure or missing phone."""
        tech_id = str(technician["id"])
        raw_phone = (technician.get("phone_number") or "").strip()

        if not raw_phone:
            return await self._send_email_fallback(
                ticket=ticket,
                category_name=category_name,
                technician=technician,
                fallback_reason="no_phone",
                is_reopened=is_reopened,
            )

        sms_body = self.format_sms_message(ticket, category_name, is_reopened=is_reopened)
        phone = raw_phone

        if self._sms_gateway and self._sms_gateway.is_enabled:
            override_key = (
                f"ticket:{ticket['id']}:resend:{resend_log_id}:{uuid.uuid4().hex[:8]}"
                if resend_log_id is not None
                else None
            )
            outcome = await self._sms_gateway.send_ticket_assigned_sms(
                ticket=ticket,
                technician=technician,
                category_name=category_name,
                is_reopened=is_reopened,
                idempotency_key_override=override_key,
            )
            if outcome.status == "skipped":
                return {"sms_sent": 0, "email_fallback": 0, "failed": 0, "skipped": 1}
            phone = outcome.recipient_masked
            sms_res = SMSResult(
                success=outcome.success,
                provider=self._sms_gateway.name,
                status="sent" if outcome.success else "failed",
                raw_response={
                    "gateway_message_id": outcome.gateway_message_id,
                    "attempt_count": outcome.attempt_count,
                    "idempotency_key": outcome.idempotency_key,
                },
                error_message=outcome.error,
            )
        else:
            try:
                normalized_phone = normalize_ph_phone(raw_phone)
                if not normalized_phone:
                    raise ValidationError("Recipient mobile number is invalid.")
                phone = normalized_phone
                sms_res = await self._sms.send_sms(phone, sms_body)
            except ValidationError as exc:
                sms_res = SMSResult(
                    success=False,
                    provider=self._sms.name,
                    status="failed",
                    error_message=exc.message,
                )
            except Exception as exc:  # defensive: treat uncaught adapter error as failed SMS
                sms_res = SMSResult(
                    success=False,
                    provider=self._sms.name,
                    status="failed",
                    error_message=str(exc),
                )

        sms_resp_payload = dict(sms_res.raw_response) if sms_res.raw_response else {}
        if sms_res.error_message:
            sms_resp_payload["error"] = sms_res.error_message

        sms_log_row = await self._logs.insert_notification_log(
            ticket_id=str(ticket["id"]),
            recipient_id=tech_id,
            channel="sms",
            fallback_reason=None,
            recipient_address=mask_phone_number(phone) if self._sms_gateway and self._sms_gateway.is_enabled else phone,
            message_body=sms_body,
            provider=sms_res.provider,
            status=sms_res.status,
            provider_response=sms_resp_payload or None,
        )

        if sms_res.success:
            return {"sms_sent": 1, "email_fallback": 0, "failed": 0, "latest_log": sms_log_row}

        # SMS failed -> automatic failover to Gmail SMTP
        fallback_outcome = await self._send_email_fallback(
            ticket=ticket,
            category_name=category_name,
            technician=technician,
            fallback_reason="sms_failed",
            is_reopened=is_reopened,
        )
        await self._audit.record(
            actor_id=None,
            actor_role="system",
            action="NOTIFICATION_FAILOVER_EMAIL",
            entity_type="notification",
            entity_id=str(ticket["id"]),
            metadata={
                "ticket_code": ticket["ticket_code"],
                "recipient_id": tech_id,
                "phone_number": phone,
                "sms_error": sms_res.error_message,
                "email_status": fallback_outcome["latest_log"]["status"],
            },
        )
        return {
            "sms_sent": 0,
            "email_fallback": fallback_outcome["email_fallback"],
            "failed": 1 + fallback_outcome["failed"],
            "latest_log": fallback_outcome["latest_log"],
        }

    # ── Admin Monitoring & Resend ───────────────────────────────────────────

    async def _enrich_notification_logs(self, rows: list[dict[str, Any]]) -> list[NotificationLogResponse]:
        if not rows:
            return []

        tech_ids = [str(r["recipient_id"]) for r in rows if r.get("recipient_id")]
        tech_map = await self._maintenance.list_by_ids(tech_ids)
        ticket_cache: dict[str, str | None] = {}

        enriched: list[NotificationLogResponse] = []
        for r in rows:
            tid = str(r["ticket_id"])
            if tid not in ticket_cache:
                t_row = await self._tickets.get_by_id(tid)
                ticket_cache[tid] = t_row["ticket_code"] if t_row else None

            rid = str(r["recipient_id"])
            tech = tech_map.get(rid)
            recipient_name = (
                format_display_name(tech["first_name"], tech.get("middle_name"), tech["last_name"])
                if tech
                else None
            )

            enriched.append(
                NotificationLogResponse(
                    id=int(r["id"]),
                    ticket_id=tid,
                    ticket_code=ticket_cache[tid],
                    recipient_id=rid,
                    recipient_name=recipient_name,
                    channel=r["channel"],
                    fallback_reason=r.get("fallback_reason"),
                    recipient_address=r["recipient_address"],
                    message_body=r["message_body"],
                    provider=r["provider"],
                    status=r["status"],
                    provider_response=r.get("provider_response"),
                    sent_at=str(r["sent_at"]),
                )
            )
        return enriched

    async def list_notification_logs(
        self,
        *,
        ticket_id: str | None = None,
        channel: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[NotificationLogResponse]:
        notif_rows: list[dict[str, Any]] = []
        if channel != "email":
            notif_rows = await self._logs.list_notification_logs(
                ticket_id=ticket_id,
                channel=channel,
                status=status,
                limit=limit,
            )

        items = await self._enrich_notification_logs(notif_rows)

        # Track idempotency keys already present in notification_logs to avoid duplicates
        seen_sms_keys: set[str] = set()
        for r in notif_rows:
            if r.get("channel") == "sms" and isinstance(r.get("provider_response"), dict):
                ikey = str(r["provider_response"].get("idempotency_key") or "").strip()
                if ikey:
                    seen_sms_keys.add(ikey)

        # Merge sms_logs entries (e.g. admin_test, ticket_resolved) that don't live in notification_logs
        if channel in (None, "", "sms"):
            try:
                sms_rows = await self._logs.list_sms_logs(ticket_id=ticket_id, limit=limit)
            except Exception:
                sms_rows = []

            event_labels = {
                "admin_test": "Admin Test SMS",
                "ticket_resolved": "Ticket Resolved SMS",
                "ticket_assigned": "Ticket Alert SMS",
                "ticket_reopened": "Ticket Reopened SMS",
            }
            ticket_cache: dict[str, str | None] = {}
            for s in sms_rows:
                raw_status = str(s.get("status") or "")
                if raw_status not in ("sent", "failed_permanent"):
                    continue
                mapped_status = "sent" if raw_status == "sent" else "failed"
                if status and mapped_status != status:
                    continue
                ikey = str(s.get("idempotency_key") or "").strip()
                if ikey and ikey in seen_sms_keys:
                    continue

                ev_type = str(s.get("event_type") or "sms")
                ev_label = event_labels.get(ev_type, ev_type.replace("_", " ").title())
                tid = str(s["ticket_id"]) if s.get("ticket_id") else None
                t_code: str | None = None
                if tid:
                    if tid not in ticket_cache:
                        t_row = await self._tickets.get_by_id(tid)
                        ticket_cache[tid] = t_row["ticket_code"] if t_row else None
                    t_code = ticket_cache[tid]

                rec_name = "Admin Test Recipient" if ev_type == "admin_test" else "Ticket Reporter"
                items.append(
                    NotificationLogResponse(
                        id=-int(s["id"]),
                        ticket_id=tid,
                        ticket_code=t_code,
                        event_label=ev_label,
                        recipient_id=None,
                        recipient_name=rec_name,
                        channel="sms",
                        fallback_reason=None,
                        recipient_address=str(s.get("recipient_masked") or "***"),
                        message_body=ev_label,
                        provider="android_sms_gateway",
                        status=mapped_status,
                        provider_response={
                            "event_type": ev_type,
                            "attempt_count": int(s.get("attempt_count") or 0),
                            "gateway_message_id": s.get("gateway_message_id"),
                            "error": s.get("last_error"),
                        },
                        can_resend=False,
                        sent_at=str(s.get("created_at") or ""),
                    )
                )

        # Merge transactional Gmail dispatches (Supply/Budget alerts, OTPs, Invites, Password resets)
        if channel in (None, "", "email") and not ticket_id:
            try:
                email_audits = await self._logs.list_audit_logs(
                    action="EMAIL_DISPATCHED",
                    entity_type="notification",
                    limit=limit,
                )
            except Exception:
                email_audits = []

            for a in email_audits:
                meta = a.get("metadata") if isinstance(a.get("metadata"), dict) else {}
                mapped_status = str(meta.get("status") or "sent")
                if mapped_status not in ("sent", "failed", "mocked"):
                    mapped_status = "failed"
                if status and mapped_status != status:
                    continue
                subject = str(meta.get("subject") or "Email Notification").strip()
                items.append(
                    NotificationLogResponse(
                        id=-(10_000_000 + int(a["id"])),
                        ticket_id=None,
                        ticket_code=None,
                        event_label=subject,
                        recipient_id=None,
                        recipient_name="Email Recipient",
                        channel="email",
                        fallback_reason=None,
                        recipient_address=str(meta.get("recipient_address") or ""),
                        message_body=subject,
                        provider=str(meta.get("provider") or "gmail_smtp"),
                        status=mapped_status,
                        provider_response={"subject": subject, "error": meta.get("error")},
                        can_resend=False,
                        sent_at=str(a.get("created_at") or ""),
                    )
                )

        items.sort(key=lambda item: item.sent_at, reverse=True)
        return items[:limit]

    async def resend_notification(
        self,
        log_id: int,
        *,
        admin_id: str,
        ip_address: str | None = None,
    ) -> NotificationLogResponse:
        original = await self._logs.get_notification_log_by_id(log_id)
        if not original:
            raise NotFoundError("Notification log record not found.", code="NOTIFICATION_LOG_NOT_FOUND")

        ticket = await self._tickets.get_by_id(str(original["ticket_id"]))
        if not ticket:
            raise NotFoundError("Associated ticket no longer exists.", code="TICKET_NOT_FOUND")

        technician = await self._maintenance.get_by_id(str(original["recipient_id"]))
        if not technician:
            raise NotFoundError("Associated maintenance technician no longer exists.", code="PERSONNEL_NOT_FOUND")

        category = await self._categories.get_by_id(int(ticket["category_id"]))
        category_name = category["name"] if category else "General"

        outcome = await self.notify_technician(
            ticket=ticket,
            category_name=category_name,
            technician=technician,
            is_reopened=False,
            resend_log_id=log_id,
        )
        latest_log = outcome.get("latest_log") or original

        await self._audit.record(
            actor_id=admin_id,
            actor_role="admin",
            action="NOTIFICATION_RESENT",
            entity_type="notification",
            entity_id=str(log_id),
            metadata={
                "ticket_code": ticket["ticket_code"],
                "recipient_id": str(technician["id"]),
                "new_status": latest_log["status"],
            },
            ip_address=ip_address,
        )

        enriched = await self._enrich_notification_logs([latest_log])
        return enriched[0]

    async def notify_ticket_resolved_sms(self, ticket_id: str) -> None:
        """Non-blocking SMS alert when a ticket transitions to Resolved (never raises)."""
        if not self._sms_gateway or not self._sms_gateway.is_enabled:
            return
        try:
            ticket = await self._tickets.get_by_id(ticket_id)
            if not ticket or not ticket.get("reporter_id") or not self._users:
                return
            reporter = await self._users.get_by_id(str(ticket["reporter_id"]))
            reporter_phone = (reporter or {}).get("phone_number")
            if not reporter_phone:
                return
            await self._sms_gateway.send_ticket_resolved_sms(
                ticket=ticket,
                reporter_phone=str(reporter_phone),
            )
        except Exception as exc:
            logger.warning(
                "Non-blocking resolved SMS notification failed for ticket=%s: %s",
                ticket_id,
                type(exc).__name__,
            )

    async def list_audit_logs(
        self,
        *,
        action: str | None = None,
        actor_role: str | None = None,
        entity_type: str | None = None,
        limit: int = 100,
    ) -> list[AuditLogResponse]:
        rows = await self._logs.list_audit_logs(
            action=action,
            actor_role=actor_role,
            entity_type=entity_type,
            limit=limit,
        )
        return [
            AuditLogResponse(
                id=int(r["id"]),
                actor_id=str(r["actor_id"]) if r.get("actor_id") else None,
                actor_role=r["actor_role"],
                action=r["action"],
                entity_type=r["entity_type"],
                entity_id=r.get("entity_id"),
                metadata=r.get("metadata") or {},
                ip_address=r.get("ip_address"),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]


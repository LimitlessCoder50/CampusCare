"""Category-based broadcast routing service for maintenance ticket notifications."""

import asyncio
import logging
from typing import Any

from app.repositories.category_repo import CategoryRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.ticket_repo import TicketRepository
from app.schemas.common import format_display_name
from app.schemas.logs import DispatchSummaryResponse
from app.services.audit_service import AuditService
from app.services.notification_service import NotificationService

logger = logging.getLogger("campuscare.routing")


class RoutingService:
    """Broadcasts ticket alerts and auto-routes queued tickets when personnel return on duty."""

    def __init__(
        self,
        *,
        ticket_repo: TicketRepository,
        maintenance_repo: MaintenanceRepository,
        category_repo: CategoryRepository,
        notification_service: NotificationService,
        audit_service: AuditService,
    ) -> None:
        self._tickets = ticket_repo
        self._maintenance = maintenance_repo
        self._categories = category_repo
        self._notify = notification_service
        self._audit = audit_service

    async def assign_queued_tickets_for_personnel(
        self,
        personnel_id: str,
        *,
        actor_id: str,
        actor_role: str,
        ip_address: str | None = None,
    ) -> list[dict[str, Any]]:
        """Auto-route the oldest unassigned queued ticket to a newly on-duty idle technician."""
        tech = await self._maintenance.get_by_id(personnel_id)
        if not tech or not tech.get("is_active", True) or not tech.get("is_available", True):
            return []

        specs = await self._maintenance.get_specialties(personnel_id)
        category_ids = [int(s["id"]) for s in specs if s.get("id") is not None]
        if not category_ids:
            return []

        # Idle-first rule: only auto-assign if technician currently has 0 open tickets
        active_tickets = await self._tickets.list_active_by_assignees([personnel_id])
        if active_tickets:
            return []

        queued = await self._tickets.list_unassigned_pending_by_categories(category_ids, limit=10)
        if not queued:
            return []

        display_name = format_display_name(
            tech["first_name"],
            tech.get("middle_name"),
            tech["last_name"],
        )
        routed: list[dict[str, Any]] = []
        for candidate in queued:
            tid = str(candidate["id"])
            assigned = await self._tickets.assign_queued_ticket_atomic(tid, personnel_id)
            if not assigned:
                continue

            await asyncio.gather(
                self._tickets.add_ticket_update(
                    ticket_id=tid,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    old_status="pending",
                    new_status="pending",
                    remarks=(
                        f"Auto-routed from queue to {display_name} upon returning on duty "
                        "(awaiting acknowledgement)."
                    ),
                ),
                self._audit.record(
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action="TICKET_AUTO_ROUTED_ON_DUTY",
                    entity_type="ticket",
                    entity_id=tid,
                    metadata={
                        "ticket_code": assigned.get("ticket_code"),
                        "assigned_to": personnel_id,
                        "assigned_to_name": display_name,
                    },
                    ip_address=ip_address,
                ),
            )
            routed.append(assigned)
            break

        return routed

    async def broadcast_ticket_alert(
        self,
        ticket: dict[str, Any],
        *,
        is_reopened: bool = False,
    ) -> DispatchSummaryResponse:
        ticket_id = str(ticket["id"])
        ticket_code = str(ticket["ticket_code"])
        category_id = int(ticket["category_id"])

        category_name = ticket.get("category_name")
        if not category_name:
            cat = await self._categories.get_by_id(category_id)
            category_name = cat["name"] if cat else "General"

        assigned_to = str(ticket["assigned_to"]) if ticket.get("assigned_to") else None
        if assigned_to:
            assigned_tech = await self._maintenance.get_by_id(assigned_to)
            technicians = (
                [assigned_tech]
                if assigned_tech
                and assigned_tech.get("is_active", True)
                and assigned_tech.get("is_available", True)
                else []
            )
        else:
            technicians = await self._maintenance.list_active_available_by_category(category_id)
        if not technicians:
            await self._audit.record(
                actor_id=None,
                actor_role="system",
                action="ROUTING_NO_AVAILABLE_PERSONNEL",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={
                    "ticket_code": ticket_code,
                    "category_id": category_id,
                    "category_name": category_name,
                    "is_reopened": is_reopened,
                },
            )
            return DispatchSummaryResponse(
                ticket_id=ticket_id,
                ticket_code=ticket_code,
                matched_personnel_count=0,
            )

        sms_sent = 0
        email_fallback = 0
        failed = 0

        for tech in technicians:
            try:
                outcome = await self._notify.notify_technician(
                    ticket=ticket,
                    category_name=category_name,
                    technician=tech,
                    is_reopened=is_reopened,
                )
                sms_sent += int(outcome.get("sms_sent") or 0)
                email_fallback += int(outcome.get("email_fallback") or 0)
                failed += int(outcome.get("failed") or 0)
            except Exception as exc:  # pragma: no cover - defensive isolation across broadcast loop
                failed += 1
                logger.warning("Broadcast dispatch error for %s: %s", tech.get("id"), exc)

        await self._audit.record(
            actor_id=None,
            actor_role="system",
            action="TICKET_REOPEN_DISPATCHED" if is_reopened else "TICKET_ROUTING_DISPATCHED",
            entity_type="ticket",
            entity_id=ticket_id,
            metadata={
                "ticket_code": ticket_code,
                "category_name": category_name,
                "matched_personnel": len(technicians),
                "sms_sent": sms_sent,
                "email_fallback": email_fallback,
                "failed": failed,
            },
        )

        return DispatchSummaryResponse(
            ticket_id=ticket_id,
            ticket_code=ticket_code,
            matched_personnel_count=len(technicians),
            sms_sent_count=sms_sent,
            email_fallback_count=email_fallback,
            failed_count=failed,
        )


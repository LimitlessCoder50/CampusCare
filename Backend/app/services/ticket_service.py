"""Ticketing business logic: filing, duplicate awareness, rate-limiting, tracking & feedback."""

import asyncio
from datetime import datetime, timedelta, timezone
import secrets
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from app.providers.storage.base import StorageProvider
from app.repositories.category_repo import CategoryRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.ticket_repo import TicketRepository
from app.schemas.category import CategoryResponse
from app.schemas.common import format_display_name
from app.schemas.ticket import (
    DuplicateCheckResponse,
    DuplicateTicketAlertItem,
    TicketCancelRequest,
    TicketDetailResponse,
    TicketFeedbackRequest,
    TicketReopenRequest,
    TicketSummaryResponse,
    TicketUpdateItem,
    UserAlertItem,
    UserDashboardFeedResponse,
    UserDashboardStats,
)
from app.services.audit_service import AuditService


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def auto_confirm_overdue_rows(
    rows: list[dict[str, Any]],
    *,
    ticket_repo: TicketRepository,
    audit_service: AuditService,
    auto_confirm_days: int,
) -> list[dict[str, Any]]:
    """Auto-confirm & close resolved tickets that have waited >= auto_confirm_days."""
    if not rows or auto_confirm_days <= 0:
        return rows

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=auto_confirm_days)
    updated_rows: list[dict[str, Any]] = []

    for row in rows:
        if row.get("status") == "resolved":
            resolved_dt = _parse_iso_utc(row.get("resolved_at"))
            if resolved_dt and resolved_dt <= cutoff:
                tid = str(row["id"])
                closed = await ticket_repo.auto_close_resolved_ticket_atomic(tid)
                if closed:
                    await asyncio.gather(
                        ticket_repo.add_ticket_update(
                            ticket_id=tid,
                            actor_id=str(row["reporter_id"]),
                            actor_role="user",
                            old_status="resolved",
                            new_status="closed",
                            remarks=(
                                f"Auto-confirmed and closed after {auto_confirm_days} days "
                                "without reporter response."
                            ),
                        ),
                        audit_service.record(
                            actor_id=None,
                            actor_role="system",
                            action="TICKET_AUTO_CONFIRMED",
                            entity_type="ticket",
                            entity_id=tid,
                            metadata={
                                "ticket_code": closed.get("ticket_code"),
                                "auto_confirm_days": auto_confirm_days,
                            },
                        ),
                    )
                    updated_rows.append(closed)
                    continue
        updated_rows.append(row)

    return updated_rows


def _clean_required_text(value: str, label: str, max_len: int, min_len: int = 3) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{label} is required.", code="MISSING_FIELD")
    if len(cleaned) < min_len:
        raise ValidationError(
            f"{label} must be at least {min_len} characters.",
            code="FIELD_TOO_SHORT",
        )
    if len(cleaned) > max_len:
        raise ValidationError(
            f"{label} must not exceed {max_len} characters.",
            code="FIELD_TOO_LONG",
        )
    return cleaned


class TicketService:
    """Orchestrates campus asset reporting, tracking, and lifecycle updates."""

    def __init__(
        self,
        *,
        settings: Settings,
        ticket_repo: TicketRepository,
        category_repo: CategoryRepository,
        maintenance_repo: MaintenanceRepository,
        storage: StorageProvider,
        audit_service: AuditService,
    ) -> None:
        self._settings = settings
        self._tickets = ticket_repo
        self._categories = category_repo
        self._maintenance = maintenance_repo
        self._storage = storage
        self._audit = audit_service

    # ── Helpers ─────────────────────────────────────────────────────────────

    async def _resolve_assignee_name(self, assigned_to: str | None) -> str | None:
        if not assigned_to:
            return None
        row = await self._maintenance.get_by_id(assigned_to)
        if not row:
            return None
        return format_display_name(row["first_name"], row.get("middle_name"), row["last_name"])

    async def _select_auto_assignee(
        self,
        category_id: int,
        *,
        exclude_ticket_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Pick an idle (0 open tickets) specialty technician randomly, or None if all are busy."""
        candidates = await self._maintenance.list_active_available_by_category(int(category_id))
        if not candidates:
            return None

        candidate_ids = [str(c["id"]) for c in candidates]
        active_rows = await self._tickets.list_active_by_assignees(candidate_ids)

        active_counts: dict[str, int] = {cid: 0 for cid in candidate_ids}
        for r in active_rows:
            if exclude_ticket_id and str(r.get("id") or "") == exclude_ticket_id:
                continue
            aid = str(r.get("assigned_to") or "")
            if aid in active_counts:
                active_counts[aid] += 1

        idle_candidates = [c for c in candidates if active_counts[str(c["id"])] == 0]
        if not idle_candidates:
            return None
        return secrets.choice(idle_candidates)

    async def _build_summaries(
        self,
        rows: list[dict[str, Any]],
        cat_map: dict[int, dict[str, Any]],
    ) -> list[TicketSummaryResponse]:
        if not rows:
            return []
        assignee_ids = [str(r["assigned_to"]) for r in rows if r.get("assigned_to")]
        tech_map = await self._maintenance.list_by_ids(assignee_ids) if assignee_ids else {}

        items: list[TicketSummaryResponse] = []
        for row in rows:
            cat_id = int(row["category_id"])
            cat_name = cat_map.get(cat_id, {}).get("name", "General")
            assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None
            tech = tech_map.get(assigned_to) if assigned_to else None
            assigned_name = (
                format_display_name(tech["first_name"], tech.get("middle_name"), tech["last_name"])
                if tech
                else None
            )
            items.append(
                TicketSummaryResponse(
                    id=str(row["id"]),
                    ticket_code=row["ticket_code"],
                    category_id=cat_id,
                    category_name=cat_name,
                    building=row["building"],
                    room=row["room"],
                    asset=row["asset"],
                    description=row["description"],
                    status=row["status"],
                    photo_url=None,
                    resolution_photo_url=None,
                    resolution_notes=row.get("resolution_notes"),
                    reporter_rating=row.get("reporter_rating"),
                    assigned_to=assigned_to,
                    assigned_to_name=assigned_name,
                    created_at=str(row["created_at"]),
                    updated_at=str(row["updated_at"]),
                    resolved_at=str(row["resolved_at"]) if row.get("resolved_at") else None,
                )
            )
        return items

    async def _to_detail(self, row: dict[str, Any]) -> TicketDetailResponse:
        assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None
        cat_map, raw_updates, photo_url, res_photo_url, assigned_name = await asyncio.gather(
            self._categories.list_all_map(),
            self._tickets.list_ticket_updates(str(row["id"])),
            self._storage.get_signed_url(row.get("photo_url")),
            self._storage.get_signed_url(row.get("resolution_photo_url")),
            self._resolve_assignee_name(assigned_to),
        )
        cat_id = int(row["category_id"])
        cat_name = cat_map.get(cat_id, {}).get("name", "General")
        updates = [
            TicketUpdateItem(
                id=int(u["id"]),
                actor_id=str(u["actor_id"]),
                actor_role=u["actor_role"],
                old_status=u.get("old_status"),
                new_status=u["new_status"],
                remarks=u.get("remarks"),
                created_at=str(u["created_at"]),
            )
            for u in raw_updates
        ]
        return TicketDetailResponse(
            id=str(row["id"]),
            ticket_code=row["ticket_code"],
            category_id=cat_id,
            category_name=cat_name,
            building=row["building"],
            room=row["room"],
            asset=row["asset"],
            description=row["description"],
            status=row["status"],
            photo_url=photo_url,
            resolution_photo_url=res_photo_url,
            resolution_notes=row.get("resolution_notes"),
            reporter_rating=row.get("reporter_rating"),
            assigned_to=assigned_to,
            assigned_to_name=assigned_name,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            resolved_at=str(row["resolved_at"]) if row.get("resolved_at") else None,
            updates=updates,
        )

    async def _get_owned_ticket(self, reporter_id: str, ticket_id: str) -> dict[str, Any]:
        row = await self._tickets.get_by_id(ticket_id)
        if not row:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")
        if str(row["reporter_id"]) != reporter_id:
            raise AuthorizationError(
                "You do not have permission to access this ticket.",
                code="TICKET_FORBIDDEN",
            )
        return row

    # ── Public / Reporter Operations ────────────────────────────────────────

    async def list_active_categories(self) -> list[CategoryResponse]:
        rows = await self._categories.list_active()
        return [CategoryResponse(**r) for r in rows]

    async def check_open_duplicates(self, building: str, room: str) -> DuplicateCheckResponse:
        rows = await self._tickets.find_open_by_building_room(building, room)
        if not rows:
            return DuplicateCheckResponse(has_duplicates=False, matches=[])

        cat_map = await self._categories.list_all_map()
        matches = [
            DuplicateTicketAlertItem(
                id=str(r["id"]),
                ticket_code=r["ticket_code"],
                category_name=cat_map.get(int(r["category_id"]), {}).get("name", "General"),
                building=r["building"],
                room=r["room"],
                asset=r["asset"],
                status=r["status"],
                created_at=str(r["created_at"]),
            )
            for r in rows[:5]
        ]
        return DuplicateCheckResponse(has_duplicates=True, matches=matches)

    async def create_ticket(
        self,
        *,
        reporter_id: str,
        category_id: int,
        building: str,
        room: str,
        asset: str,
        description: str,
        photo_bytes: bytes,
        photo_filename: str | None = None,
        ip_address: str | None = None,
    ) -> TicketDetailResponse:
        clean_building = _clean_required_text(building, "Building", 150)
        clean_room = _clean_required_text(room, "Room", 150)
        clean_asset = _clean_required_text(asset, "Asset", 150)
        clean_description = _clean_required_text(description, "Description", 1000)

        since_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        category, recent = await asyncio.gather(
            self._categories.get_by_id(category_id, bypass_cache=True),
            self._tickets.list_recent_by_reporter_since(reporter_id, since_iso),
        )
        if not category or not category.get("is_active", True):
            raise ValidationError("Selected problem category is invalid.", code="INVALID_CATEGORY")

        # Rolling 1-hour rate limit protects against spam & SMS drain
        if len(recent) >= self._settings.ticket_rate_limit_per_hour:
            raise RateLimitError(
                f"You have reached the hourly limit of {self._settings.ticket_rate_limit_per_hour} "
                "ticket submissions. Please try again later.",
                code="TICKET_RATE_LIMITED",
            )

        object_path, assignee = await asyncio.gather(
            self._storage.upload_image(
                folder=f"evidence/{reporter_id}",
                raw_bytes=photo_bytes,
                original_filename=photo_filename,
            ),
            self._select_auto_assignee(int(category_id)),
        )
        assignee_id = str(assignee["id"]) if assignee else None
        assignee_name = (
            format_display_name(assignee["first_name"], assignee.get("middle_name"), assignee["last_name"])
            if assignee
            else None
        )

        created = await self._tickets.create_ticket(
            {
                "reporter_id": reporter_id,
                "category_id": int(category_id),
                "building": clean_building,
                "room": clean_room,
                "asset": clean_asset,
                "description": clean_description,
                "status": "pending",
                "photo_url": object_path,
                "assigned_to": assignee_id,
            }
        )
        ticket_id = str(created["id"])
        initial_remark = (
            f"Ticket submitted and auto-assigned to {assignee_name} (awaiting acknowledgement)."
            if assignee_name
            else "Ticket submitted by reporter."
        )

        initial_update, _, signed_photo_url = await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=reporter_id,
                actor_role="user",
                old_status=None,
                new_status="pending",
                remarks=initial_remark,
            ),
            self._audit.record(
                actor_id=reporter_id,
                actor_role="user",
                action="TICKET_CREATED",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={
                    "ticket_code": created["ticket_code"],
                    "category": category["name"],
                    "building": clean_building,
                    "room": clean_room,
                    "asset": clean_asset,
                    "auto_assigned_to": assignee_id,
                },
                ip_address=ip_address,
            ),
            self._storage.get_signed_url(object_path),
        )

        return TicketDetailResponse(
            id=ticket_id,
            ticket_code=created["ticket_code"],
            category_id=int(category_id),
            category_name=category["name"],
            building=created["building"],
            room=created["room"],
            asset=created["asset"],
            description=created["description"],
            status=created["status"],
            photo_url=signed_photo_url,
            resolution_photo_url=None,
            resolution_notes=created.get("resolution_notes"),
            reporter_rating=created.get("reporter_rating"),
            assigned_to=assignee_id,
            assigned_to_name=assignee_name,
            created_at=str(created["created_at"]),
            updated_at=str(created["updated_at"]),
            resolved_at=None,
            updates=[
                TicketUpdateItem(
                    id=int(initial_update["id"]),
                    actor_id=str(initial_update["actor_id"]),
                    actor_role=initial_update["actor_role"],
                    old_status=initial_update.get("old_status"),
                    new_status=initial_update["new_status"],
                    remarks=initial_update.get("remarks"),
                    created_at=str(initial_update["created_at"]),
                )
            ],
        )

    async def get_user_dashboard_feed(
        self,
        reporter_id: str,
        *,
        limit: int = 5,
    ) -> UserDashboardFeedResponse:
        rows, cat_map = await asyncio.gather(
            self._tickets.list_by_reporter(reporter_id),
            self._categories.list_all_map(),
        )
        rows = await auto_confirm_overdue_rows(
            rows,
            ticket_repo=self._tickets,
            audit_service=self._audit,
            auto_confirm_days=self._settings.auto_confirm_days,
        )
        counts = {
            "total": len(rows),
            "pending": 0,
            "in_progress": 0,
            "on_hold": 0,
            "resolved": 0,
            "closed": 0,
            "rejected": 0,
        }
        for r in rows:
            st = r.get("status")
            if st in counts:
                counts[st] += 1

        recent = await self._build_summaries(rows[:limit], cat_map)
        return UserDashboardFeedResponse(
            stats=UserDashboardStats(**counts),
            recent_tickets=recent,
        )

    async def list_user_tickets(
        self,
        reporter_id: str,
        *,
        status: str | None = None,
        search: str | None = None,
    ) -> list[TicketSummaryResponse]:
        # Fetch all reporter tickets when filtering by resolved/closed so overdue resolved tickets
        # auto-confirm before the status filter is applied.
        fetch_status = None if status in ("resolved", "closed") else status
        rows, cat_map = await asyncio.gather(
            self._tickets.list_by_reporter(reporter_id, status=fetch_status),
            self._categories.list_all_map(),
        )
        rows = await auto_confirm_overdue_rows(
            rows,
            ticket_repo=self._tickets,
            audit_service=self._audit,
            auto_confirm_days=self._settings.auto_confirm_days,
        )
        if status and status != "all":
            rows = [r for r in rows if r.get("status") == status]
        items = await self._build_summaries(rows, cat_map)

        term = (search or "").strip().lower()
        if not term:
            return items

        return [
            t
            for t in items
            if term in t.ticket_code.lower()
            or term in t.asset.lower()
            or term in t.building.lower()
            or term in t.room.lower()
            or term in t.category_name.lower()
        ]

    @staticmethod
    def _alert_title(actor_role: str, old_status: str | None, new_status: str) -> str:
        if new_status == "resolved":
            return "Repair Completed — Please Confirm"
        if actor_role == "maintenance" and old_status == "pending" and new_status == "in_progress":
            return "Ticket Claimed — Work Started"
        if actor_role == "maintenance" and old_status == "on_hold" and new_status == "in_progress":
            return "Repair Work Resumed"
        if new_status == "on_hold":
            return "Ticket Put On Hold"
        if actor_role == "admin" and new_status == "closed":
            return "Ticket Closed by Administrator"
        if new_status == "rejected":
            return "Ticket Rejected"
        if actor_role == "admin":
            return "Ticket Updated by Administrator"
        return "Ticket Status Updated"

    async def list_user_alerts(
        self,
        reporter_id: str,
        *,
        limit: int = 50,
    ) -> list[UserAlertItem]:
        tickets = await self._tickets.list_by_reporter(reporter_id, limit=300)
        if not tickets:
            return []
        tickets = await auto_confirm_overdue_rows(
            tickets,
            ticket_repo=self._tickets,
            audit_service=self._audit,
            auto_confirm_days=self._settings.auto_confirm_days,
        )

        ticket_map = {str(t["id"]): t for t in tickets}
        raw_updates = await self._tickets.list_updates_for_tickets(
            list(ticket_map.keys()),
            actor_roles=["maintenance", "admin"],
            limit=limit,
        )

        alerts: list[UserAlertItem] = []
        for u in raw_updates:
            ticket = ticket_map.get(str(u["ticket_id"]))
            if not ticket:
                continue
            actor_role = str(u["actor_role"])
            old_status = u.get("old_status")
            new_status = str(u["new_status"])
            remarks = str(u.get("remarks") or "").strip()
            alerts.append(
                UserAlertItem(
                    id=int(u["id"]),
                    ticket_id=str(ticket["id"]),
                    ticket_code=ticket["ticket_code"],
                    asset=ticket["asset"],
                    building=ticket["building"],
                    room=ticket["room"],
                    actor_role=actor_role,
                    old_status=old_status,
                    new_status=new_status,
                    current_ticket_status=ticket["status"],
                    title=self._alert_title(actor_role, old_status, new_status),
                    message=remarks or f"{ticket['ticket_code']} moved to {new_status.replace('_', ' ')}.",
                    action_required=(new_status == "resolved" and str(ticket["status"]) == "resolved"),
                    created_at=str(u["created_at"]),
                )
            )
        return alerts

    async def get_user_ticket_detail(
        self,
        reporter_id: str,
        ticket_id: str,
    ) -> TicketDetailResponse:
        row = await self._get_owned_ticket(reporter_id, ticket_id)
        rows = await auto_confirm_overdue_rows(
            [row],
            ticket_repo=self._tickets,
            audit_service=self._audit,
            auto_confirm_days=self._settings.auto_confirm_days,
        )
        return await self._to_detail(rows[0])

    async def submit_feedback(
        self,
        *,
        reporter_id: str,
        ticket_id: str,
        payload: TicketFeedbackRequest,
        ip_address: str | None = None,
    ) -> TicketDetailResponse:
        row = await self._get_owned_ticket(reporter_id, ticket_id)
        row = (
            await auto_confirm_overdue_rows(
                [row],
                ticket_repo=self._tickets,
                audit_service=self._audit,
                auto_confirm_days=self._settings.auto_confirm_days,
            )
        )[0]
        if row["status"] != "resolved":
            raise ValidationError(
                "Feedback can only be submitted once a ticket is marked Resolved.",
                code="INVALID_STATUS_TRANSITION",
            )

        next_status = "closed" if payload.confirm_close else "resolved"
        updated = await self._tickets.update_ticket(
            ticket_id,
            {"reporter_rating": payload.rating, "status": next_status},
        )
        if not updated:
            raise NotFoundError("Ticket not found.")

        remark_text = payload.remarks or f"Reporter confirmed resolution ({payload.rating}/5 stars)."
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=reporter_id,
                actor_role="user",
                old_status="resolved",
                new_status=next_status,
                remarks=remark_text,
            ),
            self._audit.record(
                actor_id=reporter_id,
                actor_role="user",
                action="TICKET_FEEDBACK_SUBMITTED",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={"rating": payload.rating, "new_status": next_status},
                ip_address=ip_address,
            ),
        )
        return await self._to_detail(updated)

    async def reopen_ticket(
        self,
        *,
        reporter_id: str,
        ticket_id: str,
        payload: TicketReopenRequest,
        ip_address: str | None = None,
    ) -> TicketDetailResponse:
        row = await self._get_owned_ticket(reporter_id, ticket_id)
        row = (
            await auto_confirm_overdue_rows(
                [row],
                ticket_repo=self._tickets,
                audit_service=self._audit,
                auto_confirm_days=self._settings.auto_confirm_days,
            )
        )[0]
        if row["status"] != "resolved":
            raise ValidationError(
                "Only Resolved tickets can be reopened.",
                code="INVALID_STATUS_TRANSITION",
            )

        assignee = await self._select_auto_assignee(int(row["category_id"]), exclude_ticket_id=ticket_id)
        assignee_id = str(assignee["id"]) if assignee else None
        updated = await self._tickets.update_ticket(
            ticket_id,
            {"status": "pending", "resolved_at": None, "assigned_to": assignee_id},
        )
        if not updated:
            raise NotFoundError("Ticket not found.")

        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=reporter_id,
                actor_role="user",
                old_status="resolved",
                new_status="pending",
                remarks=f"Reopened by reporter: {payload.reason}",
            ),
            self._audit.record(
                actor_id=reporter_id,
                actor_role="user",
                action="TICKET_REOPENED",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={"reason": payload.reason, "auto_assigned_to": assignee_id},
                ip_address=ip_address,
            ),
        )
        return await self._to_detail(updated)

    async def cancel_ticket(
        self,
        *,
        reporter_id: str,
        ticket_id: str,
        payload: TicketCancelRequest,
        ip_address: str | None = None,
    ) -> TicketDetailResponse:
        row = await self._get_owned_ticket(reporter_id, ticket_id)
        if row["status"] != "pending":
            raise ValidationError(
                "Only Pending tickets can be cancelled.",
                code="INVALID_STATUS_TRANSITION",
            )

        updated = await self._tickets.update_ticket(ticket_id, {"status": "closed"})
        if not updated:
            raise NotFoundError("Ticket not found.")

        reason = payload.reason or "Cancelled by reporter."
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=reporter_id,
                actor_role="user",
                old_status="pending",
                new_status="closed",
                remarks=reason,
            ),
            self._audit.record(
                actor_id=reporter_id,
                actor_role="user",
                action="TICKET_CANCELLED_BY_USER",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={"reason": reason},
                ip_address=ip_address,
            ),
        )
        return await self._to_detail(updated)


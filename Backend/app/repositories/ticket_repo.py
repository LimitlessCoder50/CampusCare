"""Repository for public.tickets and public.ticket_updates tables."""

import re
from typing import Any
from app.core.supabase import SupabaseGateway

_WS_RE = re.compile(r"\s+")


def _norm_place(value: str) -> str:
    return _WS_RE.sub(" ", value.strip()).lower()


_TICKET_COLS = (
    "id,ticket_code,reporter_id,assigned_to,category_id,building,room,asset,description,"
    "status,photo_url,resolution_photo_url,resolution_notes,reporter_rating,created_at,updated_at,resolved_at"
)


class TicketRepository:
    """Data access for campus asset tickets and chronological status updates."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    async def create_ticket(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("tickets", payload)

    async def get_by_id(self, ticket_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("tickets", columns=_TICKET_COLS, filters={"id": f"eq.{ticket_id}"})

    async def list_by_ids(self, ticket_ids: list[str]) -> list[dict[str, Any]]:
        unique = [tid for tid in dict.fromkeys(ticket_ids) if tid]
        if not unique:
            return []
        return await self._db.select("tickets", columns=_TICKET_COLS, filters={"id": f"in.({','.join(unique)})"})

    async def list_all(
        self,
        *,
        status: str | None = None,
        category_id: int | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {}
        if status and status != "all":
            filters["status"] = f"eq.{status}"
        if category_id is not None:
            filters["category_id"] = f"eq.{int(category_id)}"
        return await self._db.select(
            "tickets",
            filters=filters or None,
            order="created_at.desc",
            limit=limit,
        )

    async def list_by_reporter(
        self,
        reporter_id: str,
        *,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {"reporter_id": f"eq.{reporter_id}"}
        if status and status != "all":
            filters["status"] = f"eq.{status}"
        return await self._db.select(
            "tickets",
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )

    async def list_recent_by_reporter_since(
        self,
        reporter_id: str,
        since_iso: str,
    ) -> list[dict[str, Any]]:
        return await self._db.select(
            "tickets",
            columns="id,created_at",
            filters={
                "reporter_id": f"eq.{reporter_id}",
                "created_at": f"gte.{since_iso}",
            },
        )

    async def find_open_by_building_room(self, building: str, room: str) -> list[dict[str, Any]]:
        norm_b = _norm_place(building)
        norm_r = _norm_place(room)
        if not norm_b or not norm_r:
            return []

        rows = await self._db.select(
            "tickets",
            columns="id,ticket_code,category_id,building,room,asset,status,created_at",
            filters={"status": "in.(pending,in_progress,on_hold)"},
            order="created_at.desc",
            limit=100,
        )
        return [
            r
            for r in rows
            if _norm_place(str(r.get("building") or "")) == norm_b
            and _norm_place(str(r.get("room") or "")) == norm_r
        ]

    async def update_ticket(self, ticket_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "tickets",
            filters={"id": f"eq.{ticket_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def list_unclaimed_by_categories(
        self,
        category_ids: list[int],
        *,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        unique_ids = list(dict.fromkeys(int(cid) for cid in category_ids if cid is not None))
        if not unique_ids:
            return []
        joined = ",".join(str(cid) for cid in unique_ids)
        return await self._db.select(
            "tickets",
            filters={
                "status": "eq.pending",
                "assigned_to": "is.null",
                "category_id": f"in.({joined})",
            },
            order="created_at.desc",
            limit=limit,
        )

    async def list_by_assignee(
        self,
        personnel_id: str,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {"assigned_to": f"eq.{personnel_id}"}
        if status and status != "all":
            filters["status"] = f"eq.{status}"
        return await self._db.select(
            "tickets",
            filters=filters,
            order="updated_at.desc",
            limit=limit,
        )

    async def claim_ticket_atomic(
        self,
        ticket_id: str,
        personnel_id: str,
    ) -> dict[str, Any] | None:
        """Atomically claim an unclaimed pending ticket (First-to-Claim race guard)."""
        rows = await self._db.update(
            "tickets",
            filters={
                "id": f"eq.{ticket_id}",
                "status": "eq.pending",
                "assigned_to": "is.null",
            },
            payload={
                "assigned_to": personnel_id,
                "status": "in_progress",
            },
        )
        return rows[0] if rows else None

    async def claim_reopened_by_assignee_atomic(
        self,
        ticket_id: str,
        personnel_id: str,
    ) -> dict[str, Any] | None:
        """Atomically acknowledge/claim a pending ticket already assigned to this technician."""
        rows = await self._db.update(
            "tickets",
            filters={
                "id": f"eq.{ticket_id}",
                "status": "eq.pending",
                "assigned_to": f"eq.{personnel_id}",
            },
            payload={"status": "in_progress"},
        )
        return rows[0] if rows else None

    async def list_active_by_assignees(self, personnel_ids: list[str]) -> list[dict[str, Any]]:
        """List open (pending, in_progress, on_hold) tickets assigned to any given technician."""
        unique_ids = [pid for pid in dict.fromkeys(personnel_ids) if pid]
        if not unique_ids:
            return []
        joined = ",".join(unique_ids)
        return await self._db.select(
            "tickets",
            columns="id,assigned_to,status",
            filters={
                "assigned_to": f"in.({joined})",
                "status": "in.(pending,in_progress,on_hold)",
            },
        )

    async def list_unassigned_pending_by_categories(
        self,
        category_ids: list[int],
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List unassigned queued pending tickets for the given categories, oldest first."""
        unique_ids = [int(cid) for cid in dict.fromkeys(category_ids)]
        if not unique_ids:
            return []
        joined = ",".join(str(cid) for cid in unique_ids)
        return await self._db.select(
            "tickets",
            filters={
                "status": "eq.pending",
                "assigned_to": "is.null",
                "category_id": f"in.({joined})",
            },
            order="created_at.asc",
            limit=limit,
        )

    async def assign_queued_ticket_atomic(
        self,
        ticket_id: str,
        personnel_id: str,
    ) -> dict[str, Any] | None:
        """Atomically assign an unassigned queued pending ticket to a returning on-duty technician."""
        rows = await self._db.update(
            "tickets",
            filters={
                "id": f"eq.{ticket_id}",
                "status": "eq.pending",
                "assigned_to": "is.null",
            },
            payload={"assigned_to": personnel_id},
        )
        return rows[0] if rows else None

    async def auto_close_resolved_ticket_atomic(self, ticket_id: str) -> dict[str, Any] | None:
        """Atomically close a resolved ticket once the auto-confirm window has elapsed."""
        rows = await self._db.update(
            "tickets",
            filters={
                "id": f"eq.{ticket_id}",
                "status": "eq.resolved",
            },
            payload={"status": "closed"},
        )
        return rows[0] if rows else None

    async def add_ticket_update(
        self,
        *,
        ticket_id: str,
        actor_id: str,
        actor_role: str,
        old_status: str | None,
        new_status: str,
        remarks: str | None = None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "ticket_updates",
            {
                "ticket_id": ticket_id,
                "actor_id": actor_id,
                "actor_role": actor_role,
                "old_status": old_status,
                "new_status": new_status,
                "remarks": remarks,
            },
        )

    async def list_ticket_updates(self, ticket_id: str) -> list[dict[str, Any]]:
        return await self._db.select(
            "ticket_updates",
            filters={"ticket_id": f"eq.{ticket_id}"},
            order="created_at.asc",
        )

    async def list_updates_for_tickets(
        self,
        ticket_ids: list[str],
        *,
        actor_roles: list[str] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        unique_ids = [tid for tid in dict.fromkeys(ticket_ids) if tid]
        if not unique_ids:
            return []
        filters: dict[str, str] = {"ticket_id": f"in.({','.join(unique_ids)})"}
        if actor_roles:
            clean_roles = [r for r in dict.fromkeys(actor_roles) if r]
            if clean_roles:
                filters["actor_role"] = f"in.({','.join(clean_roles)})"
        return await self._db.select(
            "ticket_updates",
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )


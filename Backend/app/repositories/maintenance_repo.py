"""Repository for maintenance_personnel, maintenance_invitations, and specialties."""

from typing import Any
from app.core.supabase import SupabaseGateway


_MAINT_COLS = "id,first_name,middle_name,last_name,email,department,phone_number,is_available,is_active,created_at"


class MaintenanceRepository:
    """Data access for maintenance staff, admin-assigned specialties, and invites."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    async def get_by_id(self, personnel_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "maintenance_personnel",
            columns=_MAINT_COLS,
            filters={"id": f"eq.{personnel_id}"},
        )

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "maintenance_personnel",
            filters={"email": f"eq.{email.lower()}"},
        )

    async def update_personnel(
        self,
        personnel_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            "maintenance_personnel",
            filters={"id": f"eq.{personnel_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def set_availability(
        self,
        personnel_id: str,
        is_available: bool,
    ) -> dict[str, Any] | None:
        return await self.update_personnel(personnel_id, {"is_available": bool(is_available)})

    async def create_personnel(
        self,
        *,
        personnel_id: str,
        email: str,
        first_name: str,
        middle_name: str | None,
        last_name: str,
        department: str | None,
        phone_number: str | None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "maintenance_personnel",
            {
                "id": personnel_id,
                "email": email.lower(),
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "department": department,
                "phone_number": phone_number,
                "is_available": True,
                "is_active": True,
            },
        )

    async def get_specialties(self, personnel_id: str) -> list[dict[str, Any]]:
        rows = await self._db.select(
            "maintenance_specialties",
            columns="category_id,is_primary,categories(id,name,is_active)",
            filters={"personnel_id": f"eq.{personnel_id}"},
        )
        specialties: list[dict[str, Any]] = []
        for row in rows:
            cat = row.get("categories")
            if isinstance(cat, dict):
                specialties.append(
                    {
                        "id": cat["id"],
                        "name": cat["name"],
                        "is_primary": bool(row.get("is_primary", True)),
                    }
                )
        return specialties

    async def assign_specialties(self, personnel_id: str, category_ids: list[int]) -> None:
        payloads = [
            {
                "personnel_id": personnel_id,
                "category_id": cid,
                "is_primary": idx == 0,
            }
            for idx, cid in enumerate(dict.fromkeys(category_ids))
        ]
        await self._db.insert_many("maintenance_specialties", payloads)

    async def replace_specialties(self, personnel_id: str, category_ids: list[int]) -> None:
        await self._db.delete(
            "maintenance_specialties",
            filters={"personnel_id": f"eq.{personnel_id}"},
        )
        await self.assign_specialties(personnel_id, category_ids)

    async def list_all_personnel(self, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select(
            "maintenance_personnel",
            order="created_at.desc",
            limit=limit,
        )

    async def list_all_specialties_map(self) -> dict[str, list[dict[str, Any]]]:
        rows = await self._db.select(
            "maintenance_specialties",
            columns="personnel_id,category_id,is_primary,categories(id,name,is_active)",
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            pid = str(row.get("personnel_id") or "")
            cat = row.get("categories")
            if not pid or not isinstance(cat, dict):
                continue
            grouped.setdefault(pid, []).append(
                {
                    "id": cat["id"],
                    "name": cat["name"],
                    "is_primary": bool(row.get("is_primary", True)),
                }
            )
        return grouped

    async def list_by_ids(self, personnel_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique_ids = [pid for pid in dict.fromkeys(personnel_ids) if pid]
        if not unique_ids:
            return {}
        joined = ",".join(unique_ids)
        rows = await self._db.select(
            "maintenance_personnel",
            columns=_MAINT_COLS,
            filters={"id": f"in.({joined})"},
        )
        return {str(r["id"]): r for r in rows}

    async def list_active_available_by_category(self, category_id: int) -> list[dict[str, Any]]:
        links = await self._db.select(
            "maintenance_specialties",
            columns="personnel_id",
            filters={"category_id": f"eq.{int(category_id)}"},
        )
        unique_ids = [str(r["personnel_id"]) for r in links if r.get("personnel_id")]
        unique_ids = list(dict.fromkeys(unique_ids))
        if not unique_ids:
            return []

        joined = ",".join(unique_ids)
        return await self._db.select(
            "maintenance_personnel",
            filters={
                "id": f"in.({joined})",
                "is_active": "eq.true",
                "is_available": "eq.true",
            },
            order="created_at.asc",
        )

    # ── Invitations ─────────────────────────────────────────────────────────

    async def get_invitation_by_hash(self, token_hash: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "maintenance_invitations",
            filters={"token_hash": f"eq.{token_hash}"},
        )

    async def get_pending_invitation_by_email(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "maintenance_invitations",
            filters={"email": f"eq.{email.strip().lower()}", "status": "eq.pending"},
        )

    async def mark_invitation_accepted(self, invitation_id: str, used_at_iso: str) -> None:
        await self._db.update(
            "maintenance_invitations",
            filters={"id": f"eq.{invitation_id}"},
            payload={"status": "accepted", "used_at": used_at_iso},
        )

    async def mark_invitation_expired(self, invitation_id: str) -> None:
        await self._db.update(
            "maintenance_invitations",
            filters={"id": f"eq.{invitation_id}"},
            payload={"status": "expired"},
        )

    async def create_invitation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("maintenance_invitations", payload)

    async def list_invitations(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return await self._db.select(
            "maintenance_invitations",
            order="created_at.desc",
            limit=limit,
        )

    async def get_invitation_by_id(self, invitation_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "maintenance_invitations",
            filters={"id": f"eq.{invitation_id}"},
        )

    async def update_invitation(
        self,
        invitation_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            "maintenance_invitations",
            filters={"id": f"eq.{invitation_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def revoke_pending_invitations_for_email(self, email: str) -> None:
        await self._db.update(
            "maintenance_invitations",
            filters={"email": f"eq.{email.lower()}", "status": "eq.pending"},
            payload={"status": "revoked"},
        )


"""Repository for supply_office_personnel, budget_office_personnel, and office_invitations."""

from typing import Any
from app.core.supabase import SupabaseGateway
from app.schemas.auth import OfficeRole


_OFFICE_STAFF_COLS = "id,first_name,middle_name,last_name,email,phone_number,is_active,created_at"


class OfficeRepository:
    """Data access for Supply Office & Budget Office staff accounts and email invitations."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    @staticmethod
    def table_for_role(role: OfficeRole) -> str:
        return "supply_office_personnel" if role == "supply_office" else "budget_office_personnel"

    async def get_by_id(self, role: OfficeRole, personnel_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            self.table_for_role(role),
            columns=_OFFICE_STAFF_COLS,
            filters={"id": f"eq.{personnel_id}"},
        )

    async def get_by_email(self, role: OfficeRole, email: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            self.table_for_role(role),
            columns=_OFFICE_STAFF_COLS,
            filters={"email": f"eq.{email.lower()}"},
        )

    async def find_by_email_any(self, email: str) -> dict[str, Any] | None:
        return await self.get_by_email("supply_office", email) or await self.get_by_email("budget_office", email)

    async def get_by_ids(self, role: OfficeRole, personnel_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique_ids = [pid for pid in dict.fromkeys(personnel_ids) if pid]
        if not unique_ids:
            return {}
        rows = await self._db.select(
            self.table_for_role(role),
            columns=_OFFICE_STAFF_COLS,
            filters={"id": f"in.({','.join(unique_ids)})"},
        )
        return {str(r["id"]): r for r in rows}

    async def list_all(self, role: OfficeRole, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select(
            self.table_for_role(role),
            columns=_OFFICE_STAFF_COLS,
            order="created_at.desc",
            limit=limit,
        )

    async def list_active(self, role: OfficeRole, *, limit: int = 200) -> list[dict[str, Any]]:
        return await self._db.select(
            self.table_for_role(role),
            columns="id,first_name,middle_name,last_name,email,is_active",
            filters={"is_active": "eq.true"},
            order="created_at.asc",
            limit=limit,
        )

    async def create_personnel(
        self,
        *,
        role: OfficeRole,
        personnel_id: str,
        email: str,
        first_name: str,
        middle_name: str | None,
        last_name: str,
        phone_number: str | None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            self.table_for_role(role),
            {
                "id": personnel_id,
                "email": email.lower(),
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "phone_number": phone_number,
                "is_active": True,
            },
        )

    async def update_personnel(
        self,
        role: OfficeRole,
        personnel_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            self.table_for_role(role),
            filters={"id": f"eq.{personnel_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

    # ── Office Invitations ──────────────────────────────────────────────────

    async def create_invitation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("office_invitations", payload)

    async def get_invitation_by_hash(self, token_hash: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "office_invitations",
            filters={"token_hash": f"eq.{token_hash}"},
        )

    async def get_pending_invitation_by_email(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "office_invitations",
            filters={"email": f"eq.{email.strip().lower()}", "status": "eq.pending"},
        )

    async def get_invitation_by_id(self, invitation_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "office_invitations",
            filters={"id": f"eq.{invitation_id}"},
        )

    async def list_invitations(self, *, role: OfficeRole | None = None, limit: int = 200) -> list[dict[str, Any]]:
        filters: dict[str, str] = {}
        if role:
            filters["role"] = f"eq.{role}"
        return await self._db.select(
            "office_invitations",
            filters=filters or None,
            order="created_at.desc",
            limit=limit,
        )

    async def update_invitation(self, invitation_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "office_invitations",
            filters={"id": f"eq.{invitation_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def revoke_pending_invitations_for_email(self, email: str, role: OfficeRole) -> None:
        await self._db.update(
            "office_invitations",
            filters={
                "email": f"eq.{email.lower()}",
                "role": f"eq.{role}",
                "status": "eq.pending",
            },
            payload={"status": "revoked"},
        )

    async def mark_invitation_accepted(self, invitation_id: str, used_at_iso: str) -> None:
        await self.update_invitation(invitation_id, {"status": "accepted", "used_at": used_at_iso})

    async def mark_invitation_expired(self, invitation_id: str) -> None:
        await self.update_invitation(invitation_id, {"status": "expired"})

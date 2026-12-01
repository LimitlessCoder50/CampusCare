"""Repository for public.admins table."""

from typing import Any
from app.core.supabase import SupabaseGateway


_ADMIN_COLS = "id,first_name,middle_name,last_name,email,is_active,created_at"


class AdminRepository:
    """Data access for Administrator accounts."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    async def get_by_id(self, admin_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("admins", columns=_ADMIN_COLS, filters={"id": f"eq.{admin_id}"})

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one("admins", columns=_ADMIN_COLS, filters={"email": f"eq.{email.lower()}"})


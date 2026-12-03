"""Repository for public.users and public.registration_otps tables."""

from typing import Any
from app.core.supabase import SupabaseGateway


_USER_COLS = "id,first_name,middle_name,last_name,email,school_id,profile_completed,is_active,created_at"


class UserRepository:
    """Data access for Student/Faculty accounts and pending OTP registrations."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("users", columns=_USER_COLS, filters={"id": f"eq.{user_id}"})

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one("users", filters={"email": f"eq.{email.lower()}"})

    async def get_by_school_id(self, school_id: str) -> dict[str, Any] | None:
        safe_id = school_id.strip().replace("%", "").replace("*", "")
        if not safe_id:
            return None
        return await self._db.select_one(
            "users",
            filters={"school_id": f"ilike.{safe_id}"},
        )

    async def list_by_ids(self, user_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique_ids = [uid for uid in dict.fromkeys(user_ids) if uid]
        if not unique_ids:
            return {}
        joined = ",".join(unique_ids)
        rows = await self._db.select(
            "users",
            columns=_USER_COLS,
            filters={"id": f"in.({joined})"},
        )
        return {str(r["id"]): r for r in rows}

    async def list_all(self, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select(
            "users",
            order="created_at.desc",
            limit=limit,
        )

    async def set_active(self, user_id: str, is_active: bool) -> dict[str, Any] | None:
        rows = await self._db.update(
            "users",
            filters={"id": f"eq.{user_id}"},
            payload={"is_active": bool(is_active)},
        )
        return rows[0] if rows else None

    async def create_user_profile(
        self,
        *,
        user_id: str,
        email: str,
        first_name: str,
        middle_name: str | None,
        last_name: str,
        school_id: str | None,
        profile_completed: bool,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "users",
            {
                "id": user_id,
                "email": email.lower(),
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "school_id": school_id,
                "profile_completed": profile_completed,
                "is_active": True,
            },
        )

    async def set_school_id(self, user_id: str, school_id: str) -> dict[str, Any] | None:
        rows = await self._db.update(
            "users",
            filters={"id": f"eq.{user_id}"},
            payload={"school_id": school_id.strip(), "profile_completed": True},
        )
        return rows[0] if rows else None

    async def update_name(
        self,
        user_id: str,
        *,
        first_name: str,
        middle_name: str | None,
        last_name: str,
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            "users",
            filters={"id": f"eq.{user_id}"},
            payload={
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
            },
        )
        return rows[0] if rows else None

    # ── Pending Registration OTPs ───────────────────────────────────────────

    async def upsert_registration_otp(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.upsert("registration_otps", payload, on_conflict="email")

    async def get_registration_otp(self, email: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "registration_otps",
            filters={"email": f"eq.{email.lower()}"},
        )

    async def increment_otp_attempts(self, email: str, attempts: int) -> None:
        await self._db.update(
            "registration_otps",
            filters={"email": f"eq.{email.lower()}"},
            payload={"attempts": attempts},
        )

    async def update_otp_resend(
        self,
        email: str,
        *,
        otp_hash: str,
        expires_at: str,
        last_sent_at: str,
    ) -> None:
        await self._db.update(
            "registration_otps",
            filters={"email": f"eq.{email.lower()}"},
            payload={
                "otp_hash": otp_hash,
                "attempts": 0,
                "expires_at": expires_at,
                "last_sent_at": last_sent_at,
            },
        )

    async def delete_registration_otp(self, email: str) -> None:
        await self._db.delete("registration_otps", filters={"email": f"eq.{email.lower()}"})


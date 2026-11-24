"""Repository for public.password_reset_tokens table."""

from typing import Any
from app.core.supabase import SupabaseGateway


class TokenRepository:
    """Data access for single-use expiring password reset tokens across all 3 roles."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    async def invalidate_active_resets(self, user_id: str, role: str, used_at_iso: str) -> None:
        await self._db.update(
            "password_reset_tokens",
            filters={"user_id": f"eq.{user_id}", "role": f"eq.{role}", "used_at": "is.null"},
            payload={"used_at": used_at_iso},
        )

    async def create_reset_token(
        self,
        *,
        user_id: str,
        role: str,
        email: str,
        token_hash: str,
        expires_at_iso: str,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "password_reset_tokens",
            {
                "user_id": user_id,
                "role": role,
                "email": email.lower(),
                "token_hash": token_hash,
                "expires_at": expires_at_iso,
            },
        )

    async def get_reset_by_hash(self, token_hash: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "password_reset_tokens",
            filters={"token_hash": f"eq.{token_hash}"},
        )

    async def mark_reset_used(self, token_id: str, used_at_iso: str) -> None:
        await self._db.update(
            "password_reset_tokens",
            filters={"id": f"eq.{token_id}"},
            payload={"used_at": used_at_iso},
        )


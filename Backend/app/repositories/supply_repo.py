"""Repository for spare_parts, assets, parts_requests, and inventory_transactions."""

from typing import Any
from app.core.supabase import SupabaseGateway


class SupplyRepository:
    """Data access for Supply Office spare parts stock, assets/warranties, and parts requests."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    # ── Spare Parts & Stock Ledger ──────────────────────────────────────────

    async def list_parts(self, *, active_only: bool = False, limit: int = 500) -> list[dict[str, Any]]:
        filters = {"is_active": "eq.true"} if active_only else None
        return await self._db.select(
            "spare_parts",
            filters=filters,
            order="name.asc",
            limit=limit,
        )

    async def get_part_by_id(self, part_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("spare_parts", filters={"id": f"eq.{part_id}"})

    async def get_part_by_sku(self, sku: str) -> dict[str, Any] | None:
        return await self._db.select_one("spare_parts", filters={"sku": f"eq.{sku}"})

    async def get_parts_by_ids(self, part_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [pid for pid in dict.fromkeys(part_ids) if pid]
        if not unique:
            return {}
        rows = await self._db.select("spare_parts", filters={"id": f"in.({','.join(unique)})"})
        return {str(r["id"]): r for r in rows}

    async def create_part(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("spare_parts", payload)

    async def update_part(self, part_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("spare_parts", filters={"id": f"eq.{part_id}"}, payload=payload)
        return rows[0] if rows else None

    async def delete_part(self, part_id: str) -> None:
        await self._db.delete("spare_parts", filters={"id": f"eq.{part_id}"})

    async def deduct_stock_atomic(self, part_id: str, quantity: int) -> dict[str, Any] | None:
        """Atomically deduct quantity_on_hand if enough stock exists."""
        part = await self.get_part_by_id(part_id)
        if not part:
            return None
        current_qty = int(part.get("quantity_on_hand") or 0)
        if current_qty < quantity:
            return None
        rows = await self._db.update(
            "spare_parts",
            filters={
                "id": f"eq.{part_id}",
                "quantity_on_hand": f"eq.{current_qty}",
            },
            payload={"quantity_on_hand": current_qty - quantity},
        )
        return rows[0] if rows else None

    async def record_transaction(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("inventory_transactions", payload)

    async def list_transactions(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return await self._db.select(
            "inventory_transactions",
            order="created_at.desc",
            limit=limit,
        )

    # ── Assets & Warranties ─────────────────────────────────────────────────

    async def list_assets(self, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select("assets", order="asset_tag.asc", limit=limit)

    async def get_asset_by_id(self, asset_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("assets", filters={"id": f"eq.{asset_id}"})

    async def get_asset_by_tag(self, asset_tag: str) -> dict[str, Any] | None:
        return await self._db.select_one("assets", filters={"asset_tag": f"eq.{asset_tag}"})

    async def get_assets_by_ids(self, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [aid for aid in dict.fromkeys(asset_ids) if aid]
        if not unique:
            return {}
        rows = await self._db.select("assets", filters={"id": f"in.({','.join(unique)})"})
        return {str(r["id"]): r for r in rows}

    async def create_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("assets", payload)

    async def update_asset(self, asset_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("assets", filters={"id": f"eq.{asset_id}"}, payload=payload)
        return rows[0] if rows else None

    # ── Parts & Replacement Requests ────────────────────────────────────────

    async def create_parts_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("parts_requests", payload)

    async def get_parts_request_by_id(self, request_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("parts_requests", filters={"id": f"eq.{request_id}"})

    async def list_parts_requests(
        self,
        *,
        status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] | None = None
        if status and status != "all":
            filters = {"status": f"eq.{status}"}
        return await self._db.select(
            "parts_requests",
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )

    async def list_parts_requests_by_ids(self, request_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [rid for rid in dict.fromkeys(request_ids) if rid]
        if not unique:
            return {}
        rows = await self._db.select("parts_requests", filters={"id": f"in.({','.join(unique)})"})
        return {str(r["id"]): r for r in rows}

    async def list_parts_requests_by_ticket_ids(self, ticket_ids: list[str]) -> list[dict[str, Any]]:
        unique = [tid for tid in dict.fromkeys(ticket_ids) if tid]
        if not unique:
            return []
        return await self._db.select(
            "parts_requests",
            filters={"ticket_id": f"in.({','.join(unique)})"},
            order="created_at.desc",
            limit=300,
        )

    async def update_parts_request(self, request_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("parts_requests", filters={"id": f"eq.{request_id}"}, payload=payload)
        return rows[0] if rows else None

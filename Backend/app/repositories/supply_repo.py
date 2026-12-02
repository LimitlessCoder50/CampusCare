"""Repository for spare_parts, assets, parts_requests, and inventory_transactions."""

from typing import Any
from app.core.exceptions import ExternalServiceError
from app.core.supabase import SupabaseGateway

_SPARE_PART_COLS = (
    "id,sku,name,category_id,quantity_on_hand,reorder_level,unit,unit_cost,is_active,created_at,updated_at"
)
_ASSET_COLS = (
    "id,asset_tag,name,brand,category_id,department_id,building,room,serial_number,"
    "supplier,supplier_contact,purchase_date,warranty_expires_at,status,created_at"
)
_PARTS_REQ_COLS = (
    "id,request_code,ticket_id,requested_by,asset_id,spare_part_id,department_id,category_id,"
    "unit,request_type,item_name,quantity,justification,status,handled_by_supply,supply_remarks,"
    "arrived_at,issued_at,claimed_at,created_at"
)
_PARTS_REQ_EMBED_COLS = (
    f"{_PARTS_REQ_COLS},"
    "tickets(id,ticket_code,asset,building,room,category_id,description,photo_url,status,created_at,reporter_id,assigned_to,"
    "users(id,first_name,middle_name,last_name,school_id,email)),"
    "maintenance_personnel(id,first_name,middle_name,last_name,email,department),"
    "supply_office_personnel(id,first_name,middle_name,last_name,email),"
    "assets(id,asset_tag,name,warranty_expires_at,department_id),"
    "spare_parts(id,sku,name,quantity_on_hand,category_id,unit),"
    "budget_requests(id,budget_code,parts_request_id,department_id,fiscal_year,estimated_cost,"
    "approved_amount,status,order_reference,expected_delivery_date,budget_remarks,reviewed_at)"
)
_INV_TX_EMBED_COLS = (
    "id,spare_part_id,parts_request_id,transaction_type,quantity_delta,balance_after,"
    "remarks,created_at,spare_parts(name,sku)"
)
_INV_TX_COLS = (
    "id,spare_part_id,parts_request_id,transaction_type,quantity_delta,balance_after,remarks,created_at"
)


class SupplyRepository:
    """Data access for Supply Office spare parts stock, assets/warranties, and parts requests."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    # ── Spare Parts & Stock Ledger ──────────────────────────────────────────

    async def list_parts(self, *, active_only: bool = False, limit: int = 500) -> list[dict[str, Any]]:
        filters = {"is_active": "eq.true"} if active_only else None
        return await self._db.select(
            "spare_parts",
            columns=_SPARE_PART_COLS,
            filters=filters,
            order="name.asc",
            limit=limit,
        )

    async def list_part_skus(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        return await self._db.select("spare_parts", columns="sku", limit=limit)

    async def list_part_stock_summary(self, *, active_only: bool = True, limit: int = 500) -> list[dict[str, Any]]:
        filters = {"is_active": "eq.true"} if active_only else None
        return await self._db.select(
            "spare_parts",
            columns="id,name,quantity_on_hand",
            filters=filters,
            limit=limit,
        )

    async def get_part_by_id(self, part_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "spare_parts",
            columns=_SPARE_PART_COLS,
            filters={"id": f"eq.{part_id}"},
        )

    async def get_part_by_sku(self, sku: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "spare_parts",
            columns=_SPARE_PART_COLS,
            filters={"sku": f"eq.{sku}"},
        )

    async def get_parts_by_ids(self, part_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [pid for pid in dict.fromkeys(part_ids) if pid]
        if not unique:
            return {}
        rows = await self._db.select(
            "spare_parts",
            columns=_SPARE_PART_COLS,
            filters={"id": f"in.({','.join(unique)})"},
        )
        return {str(r["id"]): r for r in rows}

    async def create_part(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("spare_parts", payload)

    async def update_part(self, part_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("spare_parts", filters={"id": f"eq.{part_id}"}, payload=payload)
        return rows[0] if rows else None

    async def delete_part(self, part_id: str) -> None:
        await self._db.delete("spare_parts", filters={"id": f"eq.{part_id}"})

    async def deduct_stock_atomic(
        self,
        part_id: str,
        quantity: int,
        *,
        current_row: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically deduct quantity_on_hand if enough stock exists."""
        part = current_row or await self.get_part_by_id(part_id)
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
        try:
            return await self._db.select(
                "inventory_transactions",
                columns=_INV_TX_EMBED_COLS,
                order="created_at.desc",
                limit=limit,
            )
        except ExternalServiceError:
            return await self._db.select(
                "inventory_transactions",
                columns=_INV_TX_COLS,
                order="created_at.desc",
                limit=limit,
            )

    # ── Assets & Warranties ─────────────────────────────────────────────────

    async def list_assets(self, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select("assets", columns=_ASSET_COLS, order="asset_tag.asc", limit=limit)

    async def list_asset_tags(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        return await self._db.select("assets", columns="asset_tag", limit=limit)

    async def list_asset_summary(self, *, limit: int = 500) -> list[dict[str, Any]]:
        return await self._db.select("assets", columns="id,asset_tag,warranty_expires_at", limit=limit)

    async def get_asset_by_id(self, asset_id: str) -> dict[str, Any] | None:
        return await self._db.select_one("assets", columns=_ASSET_COLS, filters={"id": f"eq.{asset_id}"})

    async def get_asset_by_tag(self, asset_tag: str) -> dict[str, Any] | None:
        return await self._db.select_one("assets", columns=_ASSET_COLS, filters={"asset_tag": f"eq.{asset_tag}"})

    async def get_assets_by_ids(self, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [aid for aid in dict.fromkeys(asset_ids) if aid]
        if not unique:
            return {}
        rows = await self._db.select(
            "assets",
            columns=_ASSET_COLS,
            filters={"id": f"in.({','.join(unique)})"},
        )
        return {str(r["id"]): r for r in rows}

    async def create_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("assets", payload)

    async def update_asset(self, asset_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("assets", filters={"id": f"eq.{asset_id}"}, payload=payload)
        return rows[0] if rows else None

    # ── Parts & Replacement Requests ────────────────────────────────────────

    async def create_parts_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("parts_requests", payload)

    async def create_parts_requests_bulk(self, payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return await self._db.insert_many("parts_requests", payloads)

    async def get_parts_request_by_id(self, request_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "parts_requests",
            columns=_PARTS_REQ_COLS,
            filters={"id": f"eq.{request_id}"},
        )

    async def get_parts_request_enriched(self, request_id: str) -> dict[str, Any] | None:
        try:
            return await self._db.select_one(
                "parts_requests",
                columns=_PARTS_REQ_EMBED_COLS,
                filters={"id": f"eq.{request_id}"},
            )
        except ExternalServiceError:
            return await self.get_parts_request_by_id(request_id)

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
            columns=_PARTS_REQ_COLS,
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )

    async def list_parts_requests_enriched(
        self,
        *,
        status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] | None = None
        if status and status != "all":
            filters = {"status": f"eq.{status}"}
        try:
            return await self._db.select(
                "parts_requests",
                columns=_PARTS_REQ_EMBED_COLS,
                filters=filters,
                order="created_at.desc",
                limit=limit,
            )
        except ExternalServiceError:
            return await self.list_parts_requests(status=status, limit=limit)

    async def list_parts_requests_by_ids(self, request_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [rid for rid in dict.fromkeys(request_ids) if rid]
        if not unique:
            return {}
        rows = await self._db.select(
            "parts_requests",
            columns=_PARTS_REQ_COLS,
            filters={"id": f"in.({','.join(unique)})"},
        )
        return {str(r["id"]): r for r in rows}

    async def list_parts_requests_by_ticket_ids(self, ticket_ids: list[str]) -> list[dict[str, Any]]:
        unique = [tid for tid in dict.fromkeys(ticket_ids) if tid]
        if not unique:
            return []
        return await self._db.select(
            "parts_requests",
            columns=_PARTS_REQ_COLS,
            filters={"ticket_id": f"in.({','.join(unique)})"},
            order="created_at.desc",
            limit=300,
        )

    async def update_parts_request(self, request_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update("parts_requests", filters={"id": f"eq.{request_id}"}, payload=payload)
        return rows[0] if rows else None

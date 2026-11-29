"""Supply Office business logic: spare parts inventory, assets & warranties, and parts requests."""

import asyncio
from datetime import date, datetime, timezone
import re
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.providers.email.base import EmailProvider
from app.providers.email.templates import build_procurement_alert_email
from app.providers.storage.base import StorageProvider
from app.repositories.budget_repo import BudgetRepository
from app.repositories.category_repo import CategoryRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.office_repo import OfficeRepository
from app.repositories.supply_repo import SupplyRepository
from app.repositories.ticket_repo import TicketRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import ActorProfileResponse, UserNameUpdateRequest
from app.schemas.common import MessageResponse, format_display_name
from app.schemas.supply import (
    AssetCreateRequest,
    AssetResponse,
    AssetUpdateRequest,
    InventoryTransactionResponse,
    LinkedBudgetSummary,
    PartsRequestArriveRequest,
    PartsRequestCreateRequest,
    PartsRequestEscalateBudgetRequest,
    PartsRequestIssueRequest,
    PartsRequestSummary,
    SparePartCreateRequest,
    SparePartResponse,
    SparePartUpdateRequest,
    StockAdjustRequest,
    SupplyDashboardResponse,
    SupplyDashboardStats,
    WarrantyStatus,
)
from app.services.audit_service import AuditService


MIN_SPARE_PART_STOCK_THRESHOLD = 2


def _category_sku_prefix(category_name: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", str(category_name or ""))
    if not tokens:
        return "PART"
    first = tokens[0].upper()
    if len(first) == 1 and len(tokens) > 1:
        return (first + tokens[1].upper())[:4]
    return first[:4]


def compute_warranty_status(warranty_expires_at: str | None) -> WarrantyStatus:
    if not warranty_expires_at:
        return "none"
    try:
        exp = date.fromisoformat(str(warranty_expires_at)[:10])
    except ValueError:
        return "none"
    return "active" if exp >= datetime.now(timezone.utc).date() else "expired"


class SupplyService:
    """Orchestrates Supply Office inventory, assets/warranties, and maintenance parts fulfillment."""

    def __init__(
        self,
        *,
        settings: Settings,
        supply_repo: SupplyRepository,
        budget_repo: BudgetRepository,
        ticket_repo: TicketRepository,
        maintenance_repo: MaintenanceRepository,
        office_repo: OfficeRepository,
        category_repo: CategoryRepository,
        email_provider: EmailProvider,
        audit_service: AuditService,
        user_repo: UserRepository | None = None,
        storage: StorageProvider | None = None,
    ) -> None:
        self._settings = settings
        self._supply = supply_repo
        self._budget = budget_repo
        self._tickets = ticket_repo
        self._maintenance = maintenance_repo
        self._offices = office_repo
        self._categories = category_repo
        self._email = email_provider
        self._audit = audit_service
        self._users = user_repo
        self._storage = storage

    # ── Helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _to_spare_part(row: dict[str, Any], cat_map: dict[int, dict[str, Any]]) -> SparePartResponse:
        cat_id = int(row["category_id"])
        qty = int(row.get("quantity_on_hand") or 0)
        return SparePartResponse(
            id=str(row["id"]),
            sku=row["sku"],
            name=row["name"],
            category_id=cat_id,
            category_name=cat_map.get(cat_id, {}).get("name", "General"),
            quantity_on_hand=qty,
            reorder_level=MIN_SPARE_PART_STOCK_THRESHOLD,
            is_low_stock=qty <= MIN_SPARE_PART_STOCK_THRESHOLD,
            unit=row.get("unit") or "pcs",
            unit_cost=float(row["unit_cost"]) if row.get("unit_cost") is not None else None,
            is_active=bool(row.get("is_active", True)),
            updated_at=str(row.get("updated_at") or row.get("created_at") or ""),
        )

    async def _generate_part_sku(self, category_name: str) -> str:
        prefix = _category_sku_prefix(category_name)
        pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
        existing_parts = await self._supply.list_parts()
        max_num = 0
        for part in existing_parts:
            m = pattern.match(str(part.get("sku") or "").upper())
            if m:
                max_num = max(max_num, int(m.group(1)))
        next_num = max_num + 1
        while True:
            candidate = f"{prefix}-{next_num:04d}"
            if not await self._supply.get_part_by_sku(candidate):
                return candidate
            next_num += 1

    @staticmethod
    def _to_asset(
        row: dict[str, Any],
        cat_map: dict[int, dict[str, Any]],
        dept_map: dict[int, dict[str, Any]],
    ) -> AssetResponse:
        cat_id = int(row["category_id"])
        dept_id = int(row["department_id"])
        warranty_exp = str(row["warranty_expires_at"])[:10] if row.get("warranty_expires_at") else None
        return AssetResponse(
            id=str(row["id"]),
            asset_tag=row["asset_tag"],
            name=row["name"],
            category_id=cat_id,
            category_name=cat_map.get(cat_id, {}).get("name", "General"),
            department_id=dept_id,
            department_name=dept_map.get(dept_id, {}).get("name", f"Dept #{dept_id}"),
            building=row["building"],
            room=row["room"],
            serial_number=row.get("serial_number"),
            supplier=row.get("supplier"),
            purchase_date=str(row["purchase_date"])[:10] if row.get("purchase_date") else None,
            warranty_expires_at=warranty_exp,
            warranty_status=compute_warranty_status(warranty_exp),
            status=row.get("status") or "active",
            created_at=str(row.get("created_at") or ""),
        )

    async def enrich_parts_requests(self, rows: list[dict[str, Any]]) -> list[PartsRequestSummary]:
        if not rows:
            return []
        ticket_ids = [str(r["ticket_id"]) for r in rows if r.get("ticket_id")]
        tech_ids = [str(r["requested_by"]) for r in rows if r.get("requested_by")]
        asset_ids = [str(r["asset_id"]) for r in rows if r.get("asset_id")]
        part_ids = [str(r["spare_part_id"]) for r in rows if r.get("spare_part_id")]
        req_ids = [str(r["id"]) for r in rows]

        tickets_list, tech_map, asset_map, part_map, dept_map, budget_map, cat_map = await asyncio.gather(
            self._tickets.list_by_ids(ticket_ids) if hasattr(self._tickets, "list_by_ids") else asyncio.sleep(0, result=[]),
            self._maintenance.list_by_ids(tech_ids),
            self._supply.get_assets_by_ids(asset_ids),
            self._supply.get_parts_by_ids(part_ids),
            self._budget.get_departments_map(),
            self._budget.list_budget_requests_by_parts_ids(req_ids),
            self._categories.list_all_map(),
        )
        ticket_map: dict[str, dict[str, Any]] = {str(t["id"]): t for t in tickets_list}
        if not ticket_map and ticket_ids:
            # Fallback if repo does not implement batch helper in tests
            fetched = await asyncio.gather(*(self._tickets.get_by_id(tid) for tid in dict.fromkeys(ticket_ids)))
            ticket_map = {str(t["id"]): t for t in fetched if t}

        reporter_ids = [str(t["reporter_id"]) for t in ticket_map.values() if t.get("reporter_id")]
        user_map = (
            await self._users.list_by_ids(reporter_ids)
            if self._users and reporter_ids
            else {}
        )
        photo_paths = list(dict.fromkeys(
            str(t["photo_url"]) for t in ticket_map.values() if t.get("photo_url")
        ))
        signed_photo_map: dict[str, str | None] = {}
        if self._storage and photo_paths:
            urls = await asyncio.gather(
                *(self._storage.get_signed_url(p) for p in photo_paths),
                return_exceptions=True,
            )
            signed_photo_map = {
                path: (url if isinstance(url, str) else None)
                for path, url in zip(photo_paths, urls)
            }

        summaries: list[PartsRequestSummary] = []
        for r in rows:
            tid = str(r["ticket_id"])
            t = ticket_map.get(tid, {})
            tech = tech_map.get(str(r.get("requested_by") or ""))
            requester_name = (
                format_display_name(tech["first_name"], tech.get("middle_name"), tech["last_name"])
                if tech
                else "Maintenance Technician"
            )
            rep_row = user_map.get(str(t.get("reporter_id") or ""))
            reporter_name = (
                format_display_name(rep_row["first_name"], rep_row.get("middle_name"), rep_row["last_name"])
                if rep_row
                else None
            )
            ticket_cat_id = int(t["category_id"]) if t.get("category_id") else None
            ticket_cat_name = cat_map.get(ticket_cat_id, {}).get("name") if ticket_cat_id else None
            ticket_photo_path = str(t["photo_url"]) if t.get("photo_url") else None
            asset_id = str(r["asset_id"]) if r.get("asset_id") else None
            asset_row = asset_map.get(asset_id) if asset_id else None
            warranty_exp = (
                str(asset_row["warranty_expires_at"])[:10]
                if asset_row and asset_row.get("warranty_expires_at")
                else None
            )
            part_id = str(r["spare_part_id"]) if r.get("spare_part_id") else None
            part_row = part_map.get(part_id) if part_id else None
            dept_id = int(r["department_id"]) if r.get("department_id") else None
            dept_name = dept_map.get(dept_id, {}).get("name") if dept_id else None

            b_row = budget_map.get(str(r["id"]))
            linked_budget: LinkedBudgetSummary | None = None
            if b_row:
                b_dept_id = int(b_row["department_id"])
                linked_budget = LinkedBudgetSummary(
                    id=str(b_row["id"]),
                    budget_code=b_row["budget_code"],
                    department_id=b_dept_id,
                    department_name=dept_map.get(b_dept_id, {}).get("name", f"Dept #{b_dept_id}"),
                    fiscal_year=int(b_row["fiscal_year"]),
                    estimated_cost=round(float(b_row["estimated_cost"]), 2),
                    approved_amount=(
                        round(float(b_row["approved_amount"]), 2)
                        if b_row.get("approved_amount") is not None
                        else None
                    ),
                    status=b_row["status"],
                    order_reference=b_row.get("order_reference"),
                    expected_delivery_date=b_row.get("expected_delivery_date"),
                    budget_remarks=b_row.get("budget_remarks"),
                    reviewed_at=str(b_row["reviewed_at"]) if b_row.get("reviewed_at") else None,
                )

            summaries.append(
                PartsRequestSummary(
                    id=str(r["id"]),
                    request_code=r["request_code"],
                    ticket_id=tid,
                    ticket_code=t.get("ticket_code", "EVSU-TICKET"),
                    ticket_asset=t.get("asset", r["item_name"]),
                    ticket_building=t.get("building", "—"),
                    ticket_room=t.get("room", "—"),
                    ticket_category_name=ticket_cat_name,
                    ticket_description=t.get("description"),
                    ticket_photo_url=signed_photo_map.get(ticket_photo_path) if ticket_photo_path else None,
                    ticket_created_at=str(t["created_at"]) if t.get("created_at") else None,
                    reporter_name=reporter_name,
                    reporter_school_id=rep_row.get("school_id") if rep_row else None,
                    reporter_email=rep_row.get("email") if rep_row else None,
                    requester_name=requester_name,
                    requester_email=tech.get("email") if tech else None,
                    requester_department=tech.get("department") if tech else None,
                    asset_id=asset_id,
                    asset_tag=asset_row.get("asset_tag") if asset_row else None,
                    warranty_status=compute_warranty_status(warranty_exp),
                    warranty_expires_at=warranty_exp,
                    spare_part_id=part_id,
                    spare_part_name=part_row.get("name") if part_row else None,
                    spare_part_stock=int(part_row["quantity_on_hand"]) if part_row else None,
                    department_id=dept_id,
                    department_name=dept_name,
                    request_type=r["request_type"],
                    item_name=r["item_name"],
                    quantity=int(r.get("quantity") or 1),
                    justification=r["justification"],
                    status=r["status"],
                    supply_remarks=r.get("supply_remarks"),
                    arrived_at=str(r["arrived_at"]) if r.get("arrived_at") else None,
                    issued_at=str(r["issued_at"]) if r.get("issued_at") else None,
                    created_at=str(r.get("created_at") or ""),
                    budget_request=linked_budget,
                )
            )
        return summaries

    async def _notify_office_staff(
        self,
        *,
        role: str,
        subject_title: str,
        intro_text: str,
        details: list[tuple[str, str]],
        portal_path: str,
        button_label: str,
        accent_hex: str,
    ) -> None:
        staff = await self._offices.list_active(role)  # type: ignore[arg-type]
        if not staff:
            return
        portal_url = f"{self._settings.frontend_base_url}{portal_path}"
        for member in staff:
            try:
                msg = build_procurement_alert_email(
                    to_email=member["email"],
                    first_name=member["first_name"],
                    subject_title=subject_title,
                    intro_text=intro_text,
                    details=details,
                    portal_url=portal_url,
                    button_label=button_label,
                    accent_hex=accent_hex,
                )
                await self._email.send(msg)
            except Exception:
                pass

    async def _notify_technician_email(
        self,
        *,
        technician_id: str,
        subject_title: str,
        intro_text: str,
        details: list[tuple[str, str]],
    ) -> None:
        tech = await self._maintenance.get_by_id(technician_id)
        if not tech or not tech.get("is_active", True):
            return
        portal_url = f"{self._settings.frontend_base_url}/maintenance/login.html"
        try:
            msg = build_procurement_alert_email(
                to_email=tech["email"],
                first_name=tech["first_name"],
                subject_title=subject_title,
                intro_text=intro_text,
                details=details,
                portal_url=portal_url,
                button_label="Open Maintenance Portal",
                accent_hex="#1E6B37",
            )
            await self._email.send(msg)
        except Exception:
            pass

    # ── Dashboard ───────────────────────────────────────────────────────────

    async def get_dashboard(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
    ) -> SupplyDashboardResponse:
        all_reqs, parts, assets = await asyncio.gather(
            self._supply.list_parts_requests(),
            self._supply.list_parts(active_only=True),
            self._supply.list_assets(),
        )
        stats = SupplyDashboardStats(
            pending_supply=sum(1 for r in all_reqs if r.get("status") == "pending_supply"),
            awaiting_budget=sum(1 for r in all_reqs if r.get("status") == "awaiting_budget"),
            ordered=sum(1 for r in all_reqs if r.get("status") == "ordered"),
            arrived=sum(1 for r in all_reqs if r.get("status") == "arrived"),
            issued=sum(1 for r in all_reqs if r.get("status") == "issued"),
            low_stock_parts=sum(
                1 for p in parts if int(p.get("quantity_on_hand") or 0) <= MIN_SPARE_PART_STOCK_THRESHOLD
            ),
            total_assets=len(assets),
        )
        filtered = (
            [r for r in all_reqs if r.get("status") == status]
            if status and status != "all"
            else all_reqs
        )
        summaries = await self.enrich_parts_requests(filtered)
        term = (search or "").strip().lower()
        if term:
            summaries = [
                s
                for s in summaries
                if term in s.request_code.lower()
                or term in s.ticket_code.lower()
                or term in s.item_name.lower()
                or term in s.requester_name.lower()
                or term in (s.reporter_name or "").lower()
                or term in s.ticket_building.lower()
                or term in s.ticket_room.lower()
                or term in (s.asset_tag or "").lower()
            ]
        return SupplyDashboardResponse(stats=stats, requests=summaries)

    # ── Spare Parts Inventory CRUD ──────────────────────────────────────────

    async def list_spare_parts(
        self,
        *,
        category_id: int | None = None,
        search: str | None = None,
        low_stock_only: bool = False,
    ) -> list[SparePartResponse]:
        rows, cat_map = await asyncio.gather(
            self._supply.list_parts(),
            self._categories.list_all_map(),
        )
        items = [self._to_spare_part(r, cat_map) for r in rows]
        if category_id:
            items = [p for p in items if p.category_id == int(category_id)]
        if low_stock_only:
            items = [p for p in items if p.is_low_stock]
        term = (search or "").strip().lower()
        if term:
            items = [p for p in items if term in p.name.lower() or term in p.sku.lower()]
        return items

    async def create_spare_part(
        self,
        actor: ActorProfileResponse,
        payload: SparePartCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> SparePartResponse:
        cat = await self._categories.get_by_id(payload.category_id)
        if not cat:
            raise ValidationError("Selected category does not exist.", code="INVALID_CATEGORY")

        sku = payload.sku or await self._generate_part_sku(cat["name"])
        if await self._supply.get_part_by_sku(sku):
            raise ConflictError(f"SKU '{sku}' already exists.", code="SKU_EXISTS")

        created = await self._supply.create_part(
            {
                "sku": sku,
                "name": payload.name,
                "category_id": payload.category_id,
                "quantity_on_hand": payload.quantity_on_hand,
                "reorder_level": MIN_SPARE_PART_STOCK_THRESHOLD,
                "unit": payload.unit,
                "unit_cost": payload.unit_cost,
                "is_active": True,
            }
        )
        if payload.quantity_on_hand > 0:
            await self._supply.record_transaction(
                {
                    "spare_part_id": str(created["id"]),
                    "actor_id": actor.id,
                    "transaction_type": "stock_in",
                    "quantity_delta": payload.quantity_on_hand,
                    "balance_after": payload.quantity_on_hand,
                    "remarks": "Initial spare part stock entry",
                }
            )
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="SPARE_PART_CREATED",
            entity_type="spare_part",
            entity_id=str(created["id"]),
            metadata={"sku": created["sku"], "name": created["name"], "qty": payload.quantity_on_hand},
            ip_address=ip_address,
        )
        cat_map = await self._categories.list_all_map()
        return self._to_spare_part(created, cat_map)

    async def update_spare_part(
        self,
        actor: ActorProfileResponse,
        part_id: str,
        payload: SparePartUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> SparePartResponse:
        existing = await self._supply.get_part_by_id(part_id)
        if not existing:
            raise NotFoundError("Spare part not found.", code="PART_NOT_FOUND")
        old_qty = int(existing.get("quantity_on_hand") or 0)
        updates: dict[str, Any] = {}
        for key in ("name", "category_id", "unit", "quantity_on_hand", "unit_cost", "is_active"):
            if key in payload.model_fields_set and getattr(payload, key) is not None:
                updates[key] = getattr(payload, key)
        if updates:
            updated = await self._supply.update_part(part_id, updates)
            if updated:
                existing = updated
            if "quantity_on_hand" in updates and int(updates["quantity_on_hand"]) != old_qty:
                new_qty = int(updates["quantity_on_hand"])
                delta = new_qty - old_qty
                await self._supply.record_transaction(
                    {
                        "spare_part_id": part_id,
                        "actor_id": actor.id,
                        "transaction_type": "stock_in" if delta > 0 else "adjustment",
                        "quantity_delta": delta,
                        "balance_after": new_qty,
                        "remarks": "Stock updated via spare part edit",
                    }
                )
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="SPARE_PART_UPDATED",
            entity_type="spare_part",
            entity_id=part_id,
            metadata={"sku": existing["sku"], "fields": sorted(updates.keys())},
            ip_address=ip_address,
        )
        cat_map = await self._categories.list_all_map()
        return self._to_spare_part(existing, cat_map)

    async def delete_spare_part(
        self,
        actor: ActorProfileResponse,
        part_id: str,
        *,
        ip_address: str | None = None,
    ) -> MessageResponse:
        existing = await self._supply.get_part_by_id(part_id)
        if not existing:
            raise NotFoundError("Spare part not found.", code="PART_NOT_FOUND")
        await self._supply.delete_part(part_id)
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="SPARE_PART_DELETED",
            entity_type="spare_part",
            entity_id=part_id,
            metadata={"sku": existing["sku"], "name": existing["name"]},
            ip_address=ip_address,
        )
        return MessageResponse(message=f"Spare part {existing['sku']} deleted.")

    async def adjust_stock(
        self,
        actor: ActorProfileResponse,
        part_id: str,
        payload: StockAdjustRequest,
        *,
        ip_address: str | None = None,
    ) -> SparePartResponse:
        part = await self._supply.get_part_by_id(part_id)
        if not part:
            raise NotFoundError("Spare part not found.", code="PART_NOT_FOUND")
        current = int(part.get("quantity_on_hand") or 0)
        new_qty = current + int(payload.quantity_delta)
        if new_qty < 0:
            raise ValidationError(
                f"Stock cannot go below zero (current: {current}).",
                code="INSUFFICIENT_STOCK",
            )
        updated = await self._supply.update_part(part_id, {"quantity_on_hand": new_qty})
        tx_type = "stock_in" if payload.quantity_delta > 0 else "adjustment"
        await asyncio.gather(
            self._supply.record_transaction(
                {
                    "spare_part_id": part_id,
                    "actor_id": actor.id,
                    "transaction_type": tx_type,
                    "quantity_delta": int(payload.quantity_delta),
                    "balance_after": new_qty,
                    "remarks": payload.remarks,
                }
            ),
            self._audit.record(
                actor_id=actor.id,
                actor_role="supply_office",
                action="SPARE_PART_STOCK_ADJUSTED",
                entity_type="spare_part",
                entity_id=part_id,
                metadata={
                    "sku": part["sku"],
                    "name": part["name"],
                    "delta": payload.quantity_delta,
                    "balance_after": new_qty,
                },
                ip_address=ip_address,
            ),
        )
        cat_map = await self._categories.list_all_map()
        return self._to_spare_part(updated or {**part, "quantity_on_hand": new_qty}, cat_map)

    async def list_transactions(self) -> list[InventoryTransactionResponse]:
        txs, parts = await asyncio.gather(
            self._supply.list_transactions(limit=100),
            self._supply.list_parts(),
        )
        part_map = {str(p["id"]): p for p in parts}
        return [
            InventoryTransactionResponse(
                id=int(t["id"]),
                spare_part_id=str(t["spare_part_id"]),
                spare_part_name=part_map.get(str(t["spare_part_id"]), {}).get("name", "Spare Part"),
                sku=part_map.get(str(t["spare_part_id"]), {}).get("sku", "—"),
                parts_request_id=str(t["parts_request_id"]) if t.get("parts_request_id") else None,
                transaction_type=t["transaction_type"],
                quantity_delta=int(t["quantity_delta"]),
                balance_after=int(t["balance_after"]),
                remarks=t.get("remarks"),
                created_at=str(t.get("created_at") or ""),
            )
            for t in txs
        ]

    # ── Campus Assets & Warranties CRUD ─────────────────────────────────────

    async def list_assets(
        self,
        *,
        department_id: int | None = None,
        warranty_status: WarrantyStatus | None = None,
        search: str | None = None,
    ) -> list[AssetResponse]:
        rows, cat_map, dept_map = await asyncio.gather(
            self._supply.list_assets(),
            self._categories.list_all_map(),
            self._budget.get_departments_map(),
        )
        items = [self._to_asset(r, cat_map, dept_map) for r in rows]
        if department_id:
            items = [a for a in items if a.department_id == int(department_id)]
        if warranty_status:
            items = [a for a in items if a.warranty_status == warranty_status]
        term = (search or "").strip().lower()
        if term:
            items = [
                a
                for a in items
                if term in a.asset_tag.lower()
                or term in a.name.lower()
                or term in a.building.lower()
                or term in a.room.lower()
                or term in (a.serial_number or "").lower()
            ]
        return items

    async def create_asset(
        self,
        actor: ActorProfileResponse,
        payload: AssetCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> AssetResponse:
        if await self._supply.get_asset_by_tag(payload.asset_tag):
            raise ConflictError(f"Asset tag '{payload.asset_tag}' already exists.", code="ASSET_TAG_EXISTS")
        dept = await self._budget.get_department_by_id(payload.department_id)
        if not dept:
            raise ValidationError("Selected department does not exist.", code="INVALID_DEPARTMENT")

        created = await self._supply.create_asset(
            {
                "asset_tag": payload.asset_tag,
                "name": payload.name,
                "category_id": payload.category_id,
                "department_id": payload.department_id,
                "building": payload.building,
                "room": payload.room,
                "serial_number": payload.serial_number,
                "supplier": payload.supplier,
                "purchase_date": payload.purchase_date,
                "warranty_expires_at": payload.warranty_expires_at,
                "status": payload.status,
            }
        )
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="ASSET_REGISTERED",
            entity_type="asset",
            entity_id=str(created["id"]),
            metadata={"asset_tag": created["asset_tag"], "name": created["name"]},
            ip_address=ip_address,
        )
        cat_map, dept_map = await asyncio.gather(
            self._categories.list_all_map(),
            self._budget.get_departments_map(),
        )
        return self._to_asset(created, cat_map, dept_map)

    async def update_asset(
        self,
        actor: ActorProfileResponse,
        asset_id: str,
        payload: AssetUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> AssetResponse:
        existing = await self._supply.get_asset_by_id(asset_id)
        if not existing:
            raise NotFoundError("Asset not found.", code="ASSET_NOT_FOUND")
        updates: dict[str, Any] = {}
        for key in (
            "name",
            "category_id",
            "department_id",
            "building",
            "room",
            "serial_number",
            "supplier",
            "purchase_date",
            "warranty_expires_at",
            "status",
        ):
            if key in payload.model_fields_set:
                updates[key] = getattr(payload, key)
        if updates:
            updated = await self._supply.update_asset(asset_id, updates)
            if updated:
                existing = updated
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="ASSET_UPDATED",
            entity_type="asset",
            entity_id=asset_id,
            metadata={"asset_tag": existing["asset_tag"], "fields": sorted(updates.keys())},
            ip_address=ip_address,
        )
        cat_map, dept_map = await asyncio.gather(
            self._categories.list_all_map(),
            self._budget.get_departments_map(),
        )
        return self._to_asset(existing, cat_map, dept_map)

    # ── Procurement Workflow: Maintenance -> Supply -> Budget ─────────────────

    async def create_parts_request_from_maintenance(
        self,
        personnel: ActorProfileResponse,
        ticket_id: str,
        payload: PartsRequestCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        ticket = await self._tickets.get_by_id(ticket_id)
        if not ticket:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")
        if str(ticket.get("assigned_to") or "") != personnel.id:
            raise AuthorizationError(
                "Only the assigned technician can request parts for this ticket.",
                code="NOT_TICKET_ASSIGNEE",
            )
        if ticket.get("status") not in ("in_progress", "on_hold"):
            raise ValidationError(
                "Parts can only be requested while the ticket is In Progress or On Hold.",
                code="INVALID_STATUS_TRANSITION",
            )

        dept_id = payload.department_id
        if payload.asset_id:
            asset = await self._supply.get_asset_by_id(payload.asset_id)
            if not asset:
                raise ValidationError("Selected asset record not found.", code="ASSET_NOT_FOUND")
            if dept_id is None:
                dept_id = int(asset["department_id"])

        if payload.spare_part_id:
            part = await self._supply.get_part_by_id(payload.spare_part_id)
            if not part:
                raise ValidationError("Selected spare part not found.", code="PART_NOT_FOUND")

        created = await self._supply.create_parts_request(
            {
                "ticket_id": ticket_id,
                "requested_by": personnel.id,
                "asset_id": payload.asset_id,
                "spare_part_id": payload.spare_part_id,
                "department_id": dept_id,
                "request_type": payload.request_type,
                "item_name": payload.item_name,
                "quantity": payload.quantity,
                "justification": payload.justification,
                "status": "pending_supply",
            }
        )

        old_status = str(ticket["status"])
        if old_status == "in_progress":
            await self._tickets.update_ticket(ticket_id, {"status": "on_hold"})

        req_label = "Asset Replacement" if payload.request_type == "asset_replacement" else "Spare Parts"
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=personnel.id,
                actor_role="maintenance",
                old_status=old_status,
                new_status="on_hold",
                remarks=(
                    f"Requested {req_label} from Supply Office ({created['request_code']}): "
                    f"{payload.quantity}x {payload.item_name}."
                ),
            ),
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action="PARTS_REQUEST_CREATED",
                entity_type="parts_request",
                entity_id=str(created["id"]),
                metadata={
                    "request_code": created["request_code"],
                    "ticket_code": ticket["ticket_code"],
                    "item_name": payload.item_name,
                    "quantity": payload.quantity,
                },
                ip_address=ip_address,
            ),
        )

        await self._notify_office_staff(
            role="supply_office",
            subject_title=f"New Parts Request {created['request_code']} ({ticket['ticket_code']})",
            intro_text=f"{personnel.display_name} requested parts/replacement for an active repair ticket:",
            details=[
                ("Request Code", created["request_code"]),
                ("Ticket", f"{ticket['ticket_code']} ({ticket['building']} - {ticket['room']})"),
                ("Item", f"{payload.quantity}x {payload.item_name}"),
                ("Justification", payload.justification),
            ],
            portal_path="/supply-office/login.html",
            button_label="Open Supply Office Portal",
            accent_hex="#0F4C81",
        )
        enriched = await self.enrich_parts_requests([created])
        return enriched[0]

    async def issue_parts_request(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestIssueRequest,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_by_id(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") not in ("pending_supply", "arrived"):
            raise ValidationError(
                f"Cannot issue parts request from status '{req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        part_id = payload.spare_part_id or (str(req["spare_part_id"]) if req.get("spare_part_id") else None)
        asset_id = payload.asset_id or (str(req["asset_id"]) if req.get("asset_id") else None)
        qty = int(req.get("quantity") or 1)

        if req.get("status") == "pending_supply":
            if not part_id:
                raise ValidationError(
                    "Please select an existing spare part from inventory before issuing.",
                    code="SPARE_PART_REQUIRED",
                )
            existing_part = await self._supply.get_part_by_id(part_id)
            if not existing_part:
                raise NotFoundError(
                    "Selected spare part does not exist in inventory.",
                    code="PART_NOT_FOUND",
                )
            updated_part = await self._supply.deduct_stock_atomic(part_id, qty)
            if not updated_part:
                raise ValidationError(
                    "Insufficient spare parts stock on hand to issue this request.",
                    code="INSUFFICIENT_STOCK",
                )
            await self._supply.record_transaction(
                {
                    "spare_part_id": part_id,
                    "parts_request_id": request_id,
                    "actor_id": supply_actor.id,
                    "transaction_type": "issued",
                    "quantity_delta": -qty,
                    "balance_after": int(updated_part["quantity_on_hand"]),
                    "remarks": f"Issued for {req['request_code']}",
                }
            )
        elif part_id and not await self._supply.get_part_by_id(part_id):
            raise NotFoundError(
                "Selected spare part does not exist in inventory.",
                code="PART_NOT_FOUND",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        update_fields: dict[str, Any] = {
            "status": "issued",
            "handled_by_supply": supply_actor.id,
            "issued_at": now_iso,
            "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
        }
        if part_id:
            update_fields["spare_part_id"] = part_id
        if asset_id:
            update_fields["asset_id"] = asset_id

        updated = await self._supply.update_parts_request(request_id, update_fields)
        if not updated:
            raise NotFoundError("Parts request not found.")

        ticket = await self._tickets.get_by_id(str(req["ticket_id"]))
        note_suffix = f" Note: {payload.supply_remarks}" if payload.supply_remarks else ""
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=(
                    f"Supply Office approved & issued {qty}x {req['item_name']} "
                    f"({req['request_code']}) — ready for Maintenance to resume repair.{note_suffix}"
                ),
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="PARTS_REQUEST_ISSUED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={
                    "request_code": req["request_code"],
                    "ticket_code": ticket["ticket_code"] if ticket else None,
                    "item_name": req["item_name"],
                    "quantity": qty,
                },
                ip_address=ip_address,
            ),
        )

        await self._notify_technician_email(
            technician_id=str(req["requested_by"]),
            subject_title=f"Parts Ready for Pickup: {req['request_code']}",
            intro_text="Supply Office approved and issued your requested parts/item. You may now resume your repair.",
            details=[
                ("Request Code", req["request_code"]),
                ("Ticket", ticket["ticket_code"] if ticket else str(req["ticket_id"])),
                ("Item", f"{qty}x {req['item_name']}"),
            ],
        )
        enriched = await self.enrich_parts_requests([updated])
        return enriched[0]

    async def escalate_to_budget(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestEscalateBudgetRequest,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_by_id(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") not in ("pending_supply", "budget_rejected"):
            raise ValidationError(
                f"Cannot escalate parts request from status '{req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        dept = await self._budget.get_department_by_id(payload.department_id)
        if not dept or not dept.get("is_active", True):
            raise ValidationError("Selected department does not exist or is inactive.", code="INVALID_DEPARTMENT")

        fiscal_year = payload.fiscal_year or datetime.now(timezone.utc).year
        existing_budget_req = await self._budget.get_budget_request_by_parts_id(request_id)
        if existing_budget_req:
            b_req = await self._budget.update_budget_request(
                str(existing_budget_req["id"]),
                {
                    "department_id": payload.department_id,
                    "fiscal_year": fiscal_year,
                    "requested_by_supply": supply_actor.id,
                    "estimated_cost": round(float(payload.estimated_cost), 2),
                    "approved_amount": None,
                    "quotation_notes": payload.quotation_notes,
                    "status": "pending",
                    "reviewed_by_budget": None,
                    "order_reference": None,
                    "expected_delivery_date": None,
                    "budget_remarks": None,
                    "reviewed_at": None,
                },
            )
        else:
            b_req = await self._budget.create_budget_request(
                {
                    "parts_request_id": request_id,
                    "department_id": payload.department_id,
                    "fiscal_year": fiscal_year,
                    "requested_by_supply": supply_actor.id,
                    "estimated_cost": round(float(payload.estimated_cost), 2),
                    "quotation_notes": payload.quotation_notes,
                    "status": "pending",
                }
            )

        req_updates: dict[str, Any] = {
            "status": "awaiting_budget",
            "department_id": payload.department_id,
            "handled_by_supply": supply_actor.id,
        }
        if payload.asset_id:
            req_updates["asset_id"] = payload.asset_id

        updated = await self._supply.update_parts_request(request_id, req_updates)
        ticket = await self._tickets.get_by_id(str(req["ticket_id"]))
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=(
                    f"Supply Office escalated {req['request_code']} ({req['item_name']}) to Budget Office "
                    f"for {dept['name']} (Est. ₱{payload.estimated_cost:,.2f})."
                ),
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="BUDGET_REQUEST_CREATED",
                entity_type="budget_request",
                entity_id=str(b_req["id"]) if b_req else request_id,
                metadata={
                    "budget_code": b_req.get("budget_code") if b_req else None,
                    "request_code": req["request_code"],
                    "department": dept["name"],
                    "estimated_cost": round(float(payload.estimated_cost), 2),
                },
                ip_address=ip_address,
            ),
        )

        await self._notify_office_staff(
            role="budget_office",
            subject_title=f"Budget Approval Requested: {b_req.get('budget_code') if b_req else req['request_code']}",
            intro_text="Supply Office submitted a procurement budget request for department budget review:",
            details=[
                ("Budget Code", str(b_req.get("budget_code") if b_req else "—")),
                ("Department", f"{dept['name']} (FY {fiscal_year})"),
                ("Item", f"{req['quantity']}x {req['item_name']}"),
                ("Estimated Cost", f"PHP {payload.estimated_cost:,.2f}"),
            ],
            portal_path="/budget-office/login.html",
            button_label="Open Budget Office Portal",
            accent_hex="#92400E",
        )
        enriched = await self.enrich_parts_requests([updated or req])
        return enriched[0]

    async def mark_request_arrived(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestArriveRequest,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_by_id(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") != "ordered":
            raise ValidationError(
                "Only ordered items awaiting delivery can be marked as arrived.",
                code="INVALID_STATUS_TRANSITION",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        updated = await self._supply.update_parts_request(
            request_id,
            {
                "status": "arrived",
                "arrived_at": now_iso,
                "handled_by_supply": supply_actor.id,
                "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
            },
        )
        if payload.update_asset_warranty_expires_at and req.get("asset_id"):
            await self._supply.update_asset(
                str(req["asset_id"]),
                {"warranty_expires_at": payload.update_asset_warranty_expires_at, "status": "active"},
            )

        ticket = await self._tickets.get_by_id(str(req["ticket_id"]))
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=f"Ordered item arrived at Supply Office ({req['request_code']}: {req['item_name']}).",
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="PARTS_REQUEST_ARRIVED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={"request_code": req["request_code"], "item_name": req["item_name"]},
                ip_address=ip_address,
            ),
        )

        if payload.issue_immediately:
            return await self.issue_parts_request(
                supply_actor,
                request_id,
                PartsRequestIssueRequest(supply_remarks=payload.supply_remarks),
                ip_address=ip_address,
            )

        enriched = await self.enrich_parts_requests([updated or req])
        return enriched[0]

    async def update_profile(
        self,
        actor: ActorProfileResponse,
        payload: UserNameUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        updated = await self._offices.update_personnel(
            "supply_office",
            actor.id,
            {
                "first_name": payload.first_name,
                "middle_name": payload.middle_name,
                "last_name": payload.last_name,
            },
        )
        if not updated:
            raise NotFoundError("Supply Office personnel record not found.")
        await self._audit.record(
            actor_id=actor.id,
            actor_role="supply_office",
            action="OFFICE_PROFILE_UPDATED",
            entity_type="supply_office",
            entity_id=actor.id,
            metadata={"first_name": payload.first_name, "last_name": payload.last_name},
            ip_address=ip_address,
        )
        return ActorProfileResponse(
            id=str(updated["id"]),
            role="supply_office",
            email=updated["email"],
            first_name=updated["first_name"],
            middle_name=updated.get("middle_name"),
            last_name=updated["last_name"],
            phone_number=updated.get("phone_number"),
            is_active=bool(updated.get("is_active", True)),
        )

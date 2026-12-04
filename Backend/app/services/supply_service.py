"""Supply Office business logic: spare parts inventory, assets & warranties, and parts requests."""

import asyncio
from datetime import date, datetime, timezone
import re
from typing import Any
from fastapi import BackgroundTasks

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
    PartsRequestBatchCreateRequest,
    PartsRequestCreateRequest,
    PartsRequestDeclineRequest,
    PartsRequestEscalateBudgetRequest,
    PartsRequestIssueRequest,
    PartsRequestPlaceOrderRequest,
    PartsRequestSummary,
    SparePartCreateRequest,
    SparePartResponse,
    SparePartUpdateRequest,
    StockAdjustRequest,
    SupplyDashboardResponse,
    SupplyDashboardStats,
    SupplyDirectRequestCreate,
    WarrantyStatus,
)
from app.services.audit_service import AuditService


MIN_SPARE_PART_STOCK_THRESHOLD = 2
_ACTIVE_PROCUREMENT_STATUSES = {
    "pending_supply",
    "awaiting_budget",
    "budget_approved",
    "ordered",
    "arrived",
    "issued",
}


def _category_sku_prefix(category_name: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", str(category_name or ""))
    if not tokens:
        return "PART"
    first = tokens[0].upper()
    if len(first) == 1 and len(tokens) > 1:
        return (first + tokens[1].upper())[:4]
    return first[:4]


_ASSET_QTY_MARKER = "@@QTY:"


def _parse_asset_serial_and_qty(raw_serial: str | None) -> tuple[str | None, int]:
    if not raw_serial:
        return None, 1
    text = str(raw_serial)
    if _ASSET_QTY_MARKER in text:
        head, tail = text.rsplit(_ASSET_QTY_MARKER, 1)
        try:
            qty = max(1, int(tail.strip()))
        except ValueError:
            qty = 1
        clean_serial = head.strip() or None
        return clean_serial, qty
    return text.strip() or None, 1


def _encode_asset_serial_and_qty(serial: str | None, qty: int) -> str | None:
    clean_serial, _ = _parse_asset_serial_and_qty(serial)
    safe_qty = max(1, int(qty or 1))
    if safe_qty <= 1:
        return clean_serial
    return f"{clean_serial}{_ASSET_QTY_MARKER}{safe_qty}" if clean_serial else f"{_ASSET_QTY_MARKER}{safe_qty}"


def _is_stockroom_asset_row(row: dict[str, Any]) -> bool:
    bldg = str(row.get("building") or "").strip().lower()
    rm = str(row.get("room") or "").strip().lower()
    return (not bldg and not rm) or (bldg == "supply office" and rm == "stockroom")


def _asset_identity_key(row: dict[str, Any]) -> tuple[str, str, int, str, str]:
    return (
        str(row.get("name") or "").strip().lower(),
        str(row.get("brand") or "").strip().lower(),
        int(row.get("category_id") or 0),
        str(row.get("supplier") or "").strip().lower(),
        str(row.get("warranty_expires_at") or "")[:10],
    )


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
        existing_parts = await self._supply.list_part_skus()
        existing_skus: set[str] = set()
        max_num = 0
        for part in existing_parts:
            sku_upper = str(part.get("sku") or "").upper()
            if sku_upper:
                existing_skus.add(sku_upper)
            m = pattern.match(sku_upper)
            if m:
                max_num = max(max_num, int(m.group(1)))
        next_num = max_num + 1
        while f"{prefix}-{next_num:04d}" in existing_skus:
            next_num += 1
        return f"{prefix}-{next_num:04d}"

    @staticmethod
    def _to_asset(
        row: dict[str, Any],
        cat_map: dict[int, dict[str, Any]],
        dept_map: dict[int, dict[str, Any]],
    ) -> AssetResponse:
        cat_id = int(row["category_id"])
        dept_id = int(row["department_id"]) if row.get("department_id") is not None else None
        dept_name = (
            dept_map.get(dept_id, {}).get("name", f"Dept #{dept_id}")
            if dept_id is not None
            else "Supply Office (Unassigned)"
        )
        warranty_exp = str(row["warranty_expires_at"])[:10] if row.get("warranty_expires_at") else None
        clean_serial, asset_qty = _parse_asset_serial_and_qty(row.get("serial_number"))
        return AssetResponse(
            id=str(row["id"]),
            asset_tag=row["asset_tag"],
            name=row["name"],
            brand=row.get("brand"),
            category_id=cat_id,
            category_name=cat_map.get(cat_id, {}).get("name", "General"),
            department_id=dept_id,
            department_name=dept_name,
            building=row.get("building"),
            room=row.get("room"),
            serial_number=clean_serial,
            quantity=asset_qty,
            supplier=row.get("supplier"),
            supplier_contact=row.get("supplier_contact"),
            purchase_date=str(row["purchase_date"])[:10] if row.get("purchase_date") else None,
            warranty_expires_at=warranty_exp,
            warranty_status=compute_warranty_status(warranty_exp),
            status=row.get("status") or "active",
            created_at=str(row.get("created_at") or ""),
        )

    async def enrich_parts_requests(
        self,
        rows: list[dict[str, Any]],
        *,
        prefetched_tickets: dict[str, dict[str, Any]] | None = None,
        prefetched_assets: dict[str, dict[str, Any]] | None = None,
        prefetched_parts: dict[str, dict[str, Any]] | None = None,
        prefetched_budgets: dict[str, dict[str, Any]] | None = None,
        prefetched_supply_staff: dict[str, dict[str, Any]] | None = None,
        prefetched_depts: dict[int, dict[str, Any]] | None = None,
        prefetched_categories: dict[int, dict[str, Any]] | None = None,
    ) -> list[PartsRequestSummary]:
        if not rows:
            return []

        ticket_map: dict[str, dict[str, Any]] = dict(prefetched_tickets or {})
        asset_map: dict[str, dict[str, Any]] = dict(prefetched_assets or {})
        part_map: dict[str, dict[str, Any]] = dict(prefetched_parts or {})
        budget_map: dict[str, dict[str, Any]] = dict(prefetched_budgets or {})
        tech_map: dict[str, dict[str, Any]] = {}
        supply_staff_map: dict[str, dict[str, Any]] = dict(prefetched_supply_staff or {})
        user_map: dict[str, dict[str, Any]] = {}
        has_budget_embed = False

        # Extract any PostgREST relational embeds already fetched on the primary rows
        for r in rows:
            t_emb = r.get("tickets")
            if isinstance(t_emb, dict) and t_emb.get("id"):
                ticket_map.setdefault(str(t_emb["id"]), t_emb)
                u_emb = t_emb.get("users")
                if isinstance(u_emb, dict) and u_emb.get("id"):
                    user_map.setdefault(str(u_emb["id"]), u_emb)
            m_emb = r.get("maintenance_personnel")
            if isinstance(m_emb, dict) and m_emb.get("id"):
                tech_map.setdefault(str(m_emb["id"]), m_emb)
            s_emb = r.get("supply_office_personnel")
            if isinstance(s_emb, dict) and s_emb.get("id"):
                supply_staff_map.setdefault(str(s_emb["id"]), s_emb)
            a_emb = r.get("assets")
            if isinstance(a_emb, dict) and a_emb.get("id"):
                asset_map.setdefault(str(a_emb["id"]), a_emb)
            sp_emb = r.get("spare_parts")
            if isinstance(sp_emb, dict) and sp_emb.get("id"):
                part_map.setdefault(str(sp_emb["id"]), sp_emb)
            if "budget_requests" in r:
                has_budget_embed = True
                br_emb = r.get("budget_requests")
                if isinstance(br_emb, list) and br_emb:
                    br_emb = br_emb[0]
                if isinstance(br_emb, dict) and br_emb.get("parts_request_id"):
                    budget_map.setdefault(str(br_emb["parts_request_id"]), br_emb)

        # Extract nested reporter embeds from any prefetched_tickets dicts too
        for t in ticket_map.values():
            u_emb = t.get("users")
            if isinstance(u_emb, dict) and u_emb.get("id"):
                user_map.setdefault(str(u_emb["id"]), u_emb)

        missing_ticket_ids = [
            str(r["ticket_id"])
            for r in rows
            if r.get("ticket_id") and str(r["ticket_id"]) not in ticket_map
        ]
        missing_tech_ids = [
            str(r["requested_by"])
            for r in rows
            if r.get("requested_by") and str(r["requested_by"]) not in tech_map
        ]
        missing_supply_ids = [
            str(r["handled_by_supply"])
            for r in rows
            if not r.get("ticket_id")
            and r.get("handled_by_supply")
            and str(r["handled_by_supply"]) not in supply_staff_map
        ]
        missing_asset_ids = [
            str(r["asset_id"])
            for r in rows
            if r.get("asset_id") and str(r["asset_id"]) not in asset_map
        ]
        missing_part_ids = [
            str(r["spare_part_id"])
            for r in rows
            if r.get("spare_part_id") and str(r["spare_part_id"]) not in part_map
        ]
        missing_budget_req_ids = (
            []
            if (prefetched_budgets is not None or has_budget_embed)
            else [str(r["id"]) for r in rows if str(r["id"]) not in budget_map]
        )

        need_depts = prefetched_depts is None
        need_cats = prefetched_categories is None
        if (
            missing_ticket_ids
            or missing_tech_ids
            or missing_supply_ids
            or missing_asset_ids
            or missing_part_ids
            or missing_budget_req_ids
            or need_depts
            or need_cats
        ):
            tickets_list, fetched_tech, fetched_sup, fetched_assets, fetched_parts, dept_map, fetched_budgets, cat_map = await asyncio.gather(
                (
                    self._tickets.list_by_ids(missing_ticket_ids)
                    if missing_ticket_ids and hasattr(self._tickets, "list_by_ids")
                    else asyncio.sleep(0, result=[])
                ),
                self._maintenance.list_by_ids(missing_tech_ids) if missing_tech_ids else asyncio.sleep(0, result={}),
                self._offices.get_by_ids("supply_office", missing_supply_ids) if missing_supply_ids else asyncio.sleep(0, result={}),
                self._supply.get_assets_by_ids(missing_asset_ids) if missing_asset_ids else asyncio.sleep(0, result={}),
                self._supply.get_parts_by_ids(missing_part_ids) if missing_part_ids else asyncio.sleep(0, result={}),
                self._budget.get_departments_map() if need_depts else asyncio.sleep(0, result=prefetched_depts or {}),
                self._budget.list_budget_requests_by_parts_ids(missing_budget_req_ids) if missing_budget_req_ids else asyncio.sleep(0, result={}),
                self._categories.list_all_map() if need_cats else asyncio.sleep(0, result=prefetched_categories or {}),
            )
            for t in tickets_list:
                if t:
                    ticket_map[str(t["id"])] = t
            tech_map.update(fetched_tech)
            supply_staff_map.update(fetched_sup)
            asset_map.update(fetched_assets)
            part_map.update(fetched_parts)
            budget_map.update(fetched_budgets)
        else:
            dept_map = prefetched_depts or {}
            cat_map = prefetched_categories or {}

        still_missing_tids = [
            str(r["ticket_id"])
            for r in rows
            if r.get("ticket_id") and str(r["ticket_id"]) not in ticket_map
        ]
        if still_missing_tids:
            fetched = await asyncio.gather(*(self._tickets.get_by_id(tid) for tid in dict.fromkeys(still_missing_tids)))
            for t in fetched:
                if t:
                    ticket_map[str(t["id"])] = t

        missing_reporter_ids = [
            str(t["reporter_id"])
            for t in ticket_map.values()
            if t.get("reporter_id") and str(t["reporter_id"]) not in user_map
        ]
        photo_paths = list(dict.fromkeys(
            str(t["photo_url"]) for t in ticket_map.values() if t.get("photo_url")
        ))
        if (self._users and missing_reporter_ids) or (self._storage and photo_paths):
            fetched_users, url_results = await asyncio.gather(
                self._users.list_by_ids(missing_reporter_ids) if (self._users and missing_reporter_ids) else asyncio.sleep(0, result={}),
                (
                    asyncio.gather(*(self._storage.get_signed_url(p) for p in photo_paths), return_exceptions=True)
                    if (self._storage and photo_paths)
                    else asyncio.sleep(0, result=[])
                ),
            )
            user_map.update(fetched_users)
        else:
            url_results = []
        signed_photo_map: dict[str, str | None] = {
            path: (url if isinstance(url, str) else None)
            for path, url in zip(photo_paths, url_results)
        }

        summaries: list[PartsRequestSummary] = []
        for r in rows:
            tid = str(r["ticket_id"]) if r.get("ticket_id") else None
            is_direct = tid is None
            t = ticket_map.get(tid, {}) if tid else {}
            tech = tech_map.get(str(r.get("requested_by") or ""))
            sup_actor = supply_staff_map.get(str(r.get("handled_by_supply") or "")) if is_direct else None
            if is_direct:
                requester_name = (
                    format_display_name(sup_actor["first_name"], sup_actor.get("middle_name"), sup_actor["last_name"])
                    if sup_actor
                    else "Supply Office"
                )
                requester_email = sup_actor.get("email") if sup_actor else None
                requester_dept = "Supply Office"
            else:
                requester_name = (
                    format_display_name(tech["first_name"], tech.get("middle_name"), tech["last_name"])
                    if tech
                    else "Maintenance Technician"
                )
                requester_email = tech.get("email") if tech else None
                requester_dept = tech.get("department") if tech else None

            rep_row = user_map.get(str(t.get("reporter_id") or ""))
            reporter_name = (
                format_display_name(rep_row["first_name"], rep_row.get("middle_name"), rep_row["last_name"])
                if rep_row
                else None
            )
            req_cat_id = int(r["category_id"]) if r.get("category_id") else None
            ticket_cat_id = int(t["category_id"]) if t.get("category_id") else req_cat_id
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
                    is_direct_request=is_direct,
                    ticket_id=tid,
                    ticket_code="Direct Stock Request" if is_direct else t.get("ticket_code", "EVSU-TICKET"),
                    ticket_asset=r["item_name"] if is_direct else t.get("asset", r["item_name"]),
                    ticket_building="Supply Office" if is_direct else t.get("building", "—"),
                    ticket_room="Stockroom" if is_direct else t.get("room", "—"),
                    ticket_category_name=ticket_cat_name,
                    ticket_description=t.get("description"),
                    ticket_photo_url=signed_photo_map.get(ticket_photo_path) if ticket_photo_path else None,
                    ticket_created_at=str(t["created_at"]) if t.get("created_at") else None,
                    reporter_name=reporter_name,
                    reporter_school_id=rep_row.get("school_id") if rep_row else None,
                    reporter_email=rep_row.get("email") if rep_row else None,
                    requester_name=requester_name,
                    requester_email=requester_email,
                    requester_department=requester_dept,
                    asset_id=asset_id,
                    asset_tag=asset_row.get("asset_tag") if asset_row else None,
                    warranty_status=compute_warranty_status(warranty_exp),
                    warranty_expires_at=warranty_exp,
                    spare_part_id=part_id,
                    spare_part_name=part_row.get("name") if part_row else None,
                    spare_part_stock=int(part_row["quantity_on_hand"]) if part_row else None,
                    department_id=dept_id,
                    department_name=dept_name,
                    category_id=req_cat_id,
                    unit=r.get("unit"),
                    request_type=r["request_type"],
                    item_name=r["item_name"],
                    quantity=int(r.get("quantity") or 1),
                    justification=r["justification"],
                    status=r["status"],
                    supply_remarks=r.get("supply_remarks"),
                    arrived_at=str(r["arrived_at"]) if r.get("arrived_at") else None,
                    issued_at=str(r["issued_at"]) if r.get("issued_at") else None,
                    claimed_at=str(r["claimed_at"]) if r.get("claimed_at") else None,
                    created_at=str(r.get("created_at") or ""),
                    budget_request=linked_budget,
                )
            )
        return summaries

    @staticmethod
    async def _run_bg(
        background_tasks: BackgroundTasks | None,
        coro_fn: Any,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        if background_tasks is not None:
            background_tasks.add_task(coro_fn, *args, **kwargs)
        else:
            await coro_fn(*args, **kwargs)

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
        coros = [
            self._email.send(
                build_procurement_alert_email(
                    to_email=member["email"],
                    first_name=member["first_name"],
                    subject_title=subject_title,
                    intro_text=intro_text,
                    details=details,
                    portal_url=portal_url,
                    button_label=button_label,
                    accent_hex=accent_hex,
                )
            )
            for member in staff
        ]
        await asyncio.gather(*coros, return_exceptions=True)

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
        portal_url = f"{self._settings.frontend_base_url}/users/login.html"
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
        all_reqs, parts, assets, dept_map, cat_map = await asyncio.gather(
            self._supply.list_parts_requests_enriched(),
            self._supply.list_part_stock_summary(active_only=True),
            self._supply.list_asset_summary(),
            self._budget.get_departments_map(),
            self._categories.list_all_map(),
        )
        stats = SupplyDashboardStats(
            pending_supply=sum(1 for r in all_reqs if r.get("status") == "pending_supply"),
            awaiting_budget=sum(1 for r in all_reqs if r.get("status") == "awaiting_budget"),
            budget_approved=sum(1 for r in all_reqs if r.get("status") == "budget_approved"),
            ordered=sum(1 for r in all_reqs if r.get("status") == "ordered"),
            arrived=sum(1 for r in all_reqs if r.get("status") == "arrived"),
            issued=sum(1 for r in all_reqs if r.get("status") in ("issued", "claimed")),
            stocked=sum(1 for r in all_reqs if r.get("status") == "stocked"),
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
        summaries = await self.enrich_parts_requests(
            filtered,
            prefetched_parts={str(p["id"]): p for p in parts},
            prefetched_assets={str(a["id"]): a for a in assets},
            prefetched_depts=dept_map,
            prefetched_categories=cat_map,
        )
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

        if payload.sku:
            sku = payload.sku
            if await self._supply.get_part_by_sku(sku):
                raise ConflictError(f"SKU '{sku}' already exists.", code="SKU_EXISTS")
        else:
            sku = await self._generate_part_sku(cat["name"])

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
        cat_map, *_ = await asyncio.gather(
            self._categories.list_all_map(),
            self._audit.record(
                actor_id=actor.id,
                actor_role="supply_office",
                action="SPARE_PART_CREATED",
                entity_type="spare_part",
                entity_id=str(created["id"]),
                metadata={"sku": created["sku"], "name": created["name"], "qty": payload.quantity_on_hand},
                ip_address=ip_address,
            ),
            (
                self._supply.record_transaction(
                    {
                        "spare_part_id": str(created["id"]),
                        "actor_id": actor.id,
                        "transaction_type": "stock_in",
                        "quantity_delta": payload.quantity_on_hand,
                        "balance_after": payload.quantity_on_hand,
                        "remarks": "Initial spare part stock entry",
                    }
                )
                if payload.quantity_on_hand > 0
                else asyncio.sleep(0)
            ),
        )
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
        qty_changed_tx: dict[str, Any] | None = None
        if updates:
            updated = await self._supply.update_part(part_id, updates)
            if updated:
                existing = updated
            if "quantity_on_hand" in updates and int(updates["quantity_on_hand"]) != old_qty:
                new_qty = int(updates["quantity_on_hand"])
                delta = new_qty - old_qty
                qty_changed_tx = {
                    "spare_part_id": part_id,
                    "actor_id": actor.id,
                    "transaction_type": "stock_in" if delta > 0 else "adjustment",
                    "quantity_delta": delta,
                    "balance_after": new_qty,
                    "remarks": "Stock updated via spare part edit",
                }
        cat_map, *_ = await asyncio.gather(
            self._categories.list_all_map(),
            self._audit.record(
                actor_id=actor.id,
                actor_role="supply_office",
                action="SPARE_PART_UPDATED",
                entity_type="spare_part",
                entity_id=part_id,
                metadata={"sku": existing["sku"], "fields": sorted(updates.keys())},
                ip_address=ip_address,
            ),
            self._supply.record_transaction(qty_changed_tx) if qty_changed_tx else asyncio.sleep(0),
        )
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
        txs = await self._supply.list_transactions(limit=100)
        part_map: dict[str, dict[str, Any]] = {}
        missing_part_ids: list[str] = []
        for t in txs:
            pid = str(t["spare_part_id"])
            sp_emb = t.get("spare_parts")
            if isinstance(sp_emb, dict) and (sp_emb.get("name") or sp_emb.get("sku")):
                part_map[pid] = sp_emb
            elif pid not in part_map:
                missing_part_ids.append(pid)
        if missing_part_ids:
            part_map.update(await self._supply.get_parts_by_ids(missing_part_ids))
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
                or term in (a.brand or "").lower()
                or term in (a.supplier or "").lower()
                or term in (a.building or "").lower()
                or term in (a.room or "").lower()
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
        existing_asset, dept = await asyncio.gather(
            self._supply.get_asset_by_tag(payload.asset_tag),
            (
                self._budget.get_department_by_id(payload.department_id)
                if payload.department_id is not None
                else asyncio.sleep(0, result=None)
            ),
        )
        if existing_asset:
            raise ConflictError(f"Asset tag '{payload.asset_tag}' already exists.", code="ASSET_TAG_EXISTS")
        if payload.department_id is not None and not dept:
            raise ValidationError("Selected department does not exist.", code="INVALID_DEPARTMENT")

        created = await self._supply.create_asset(
            {
                "asset_tag": payload.asset_tag,
                "name": payload.name,
                "brand": payload.brand,
                "category_id": payload.category_id,
                "department_id": payload.department_id,
                "building": payload.building,
                "room": payload.room,
                "serial_number": payload.serial_number,
                "supplier": payload.supplier,
                "supplier_contact": payload.supplier_contact,
                "purchase_date": payload.purchase_date,
                "warranty_expires_at": payload.warranty_expires_at,
                "status": payload.status,
            }
        )
        _, cat_map, dept_map = await asyncio.gather(
            self._audit.record(
                actor_id=actor.id,
                actor_role="supply_office",
                action="ASSET_REGISTERED",
                entity_type="asset",
                entity_id=str(created["id"]),
                metadata={"asset_tag": created["asset_tag"], "name": created["name"]},
                ip_address=ip_address,
            ),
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
            "brand",
            "category_id",
            "department_id",
            "building",
            "room",
            "serial_number",
            "supplier",
            "supplier_contact",
            "purchase_date",
            "warranty_expires_at",
            "status",
        ):
            if key in payload.model_fields_set:
                updates[key] = getattr(payload, key)
        if "serial_number" in updates:
            _, existing_qty = _parse_asset_serial_and_qty(existing.get("serial_number"))
            updates["serial_number"] = _encode_asset_serial_and_qty(updates["serial_number"], existing_qty)
        if "department_id" in updates and updates["department_id"] is not None:
            if not await self._budget.get_department_by_id(int(updates["department_id"])):
                raise ValidationError("Selected department does not exist.", code="INVALID_DEPARTMENT")
        if updates:
            updated = await self._supply.update_asset(asset_id, updates)
            if updated:
                existing = updated
        _, cat_map, dept_map = await asyncio.gather(
            self._audit.record(
                actor_id=actor.id,
                actor_role="supply_office",
                action="ASSET_UPDATED",
                entity_type="asset",
                entity_id=asset_id,
                metadata={"asset_tag": existing["asset_tag"], "fields": sorted(updates.keys())},
                ip_address=ip_address,
            ),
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
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        ticket, asset, part = await asyncio.gather(
            self._tickets.get_by_id(ticket_id),
            self._supply.get_asset_by_id(payload.asset_id) if payload.asset_id else asyncio.sleep(0, result=None),
            self._supply.get_part_by_id(payload.spare_part_id) if payload.spare_part_id else asyncio.sleep(0, result=None),
        )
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
            if not asset:
                raise ValidationError("Selected asset record not found.", code="ASSET_NOT_FOUND")
            if dept_id is None and asset.get("department_id") is not None:
                dept_id = int(asset["department_id"])

        if payload.spare_part_id and not part:
            raise ValidationError("Selected spare part not found.", code="PART_NOT_FOUND")

        old_status = str(ticket["status"])
        created, *_ = await asyncio.gather(
            self._supply.create_parts_request(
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
            ),
            self._tickets.update_ticket(ticket_id, {"status": "on_hold"}) if old_status == "in_progress" else asyncio.sleep(0),
        )

        req_label = "Asset Replacement" if payload.request_type == "asset_replacement" else "Spare Parts"
        _, _, enriched = await asyncio.gather(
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
            self.enrich_parts_requests(
                [created],
                prefetched_tickets={str(ticket["id"]): ticket},
                prefetched_assets={str(asset["id"]): asset} if asset else {},
                prefetched_parts={str(part["id"]): part} if part else {},
                prefetched_budgets={},
            ),
        )

        await self._run_bg(
            background_tasks,
            self._notify_office_staff,
            role="supply_office",
            subject_title=f"New Parts Request {created['request_code']} ({ticket['ticket_code']})",
            intro_text=f"{personnel.display_name} requested parts/replacement for an active repair ticket:",
            details=[
                ("Request Code", created["request_code"]),
                ("Ticket", f"{ticket['ticket_code']} ({ticket['building']} - {ticket['room']})"),
                ("Item", f"{payload.quantity}x {payload.item_name}"),
                ("Justification", payload.justification),
            ],
            portal_path="/users/login.html",
            button_label="Open Supply Office Portal",
            accent_hex="#0F4C81",
        )
        return enriched[0]

    async def create_parts_requests_batch_from_maintenance(
        self,
        personnel: ActorProfileResponse,
        ticket_id: str,
        payload: PartsRequestBatchCreateRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> list[PartsRequestSummary]:
        asset_ids = [item.asset_id for item in payload.items if item.asset_id]
        part_ids = [item.spare_part_id for item in payload.items if item.spare_part_id]
        ticket, assets_map, parts_map = await asyncio.gather(
            self._tickets.get_by_id(ticket_id),
            self._supply.list_assets_by_ids(asset_ids) if asset_ids else asyncio.sleep(0, result={}),
            self._supply.list_parts_by_ids(part_ids) if part_ids else asyncio.sleep(0, result={}),
        )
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

        rows_to_insert: list[dict[str, Any]] = []
        for item in payload.items:
            dept_id = payload.department_id
            if item.asset_id:
                asset = assets_map.get(item.asset_id)
                if not asset:
                    raise ValidationError("Selected asset record not found.", code="ASSET_NOT_FOUND")
                if dept_id is None and asset.get("department_id") is not None:
                    dept_id = int(asset["department_id"])
            if item.spare_part_id and item.spare_part_id not in parts_map:
                raise ValidationError("Selected spare part not found.", code="PART_NOT_FOUND")
            rows_to_insert.append(
                {
                    "ticket_id": ticket_id,
                    "requested_by": personnel.id,
                    "asset_id": item.asset_id,
                    "spare_part_id": item.spare_part_id,
                    "department_id": dept_id,
                    "request_type": item.request_type,
                    "item_name": item.item_name,
                    "quantity": item.quantity,
                    "justification": payload.justification,
                    "status": "pending_supply",
                }
            )

        old_status = str(ticket["status"])
        created_rows, *_ = await asyncio.gather(
            self._supply.create_parts_requests_bulk(rows_to_insert),
            self._tickets.update_ticket(ticket_id, {"status": "on_hold"}) if old_status == "in_progress" else asyncio.sleep(0),
        )

        summary_items = [
            f"{r['quantity']}x {r['item_name']} ({r['request_code']})"
            for r in created_rows
        ]
        remark = (
            f"Requested {len(created_rows)} item{'s' if len(created_rows) != 1 else ''} from Supply Office: "
            + ", ".join(summary_items)
            + "."
        )
        _, _, enriched = await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=personnel.id,
                actor_role="maintenance",
                old_status=old_status,
                new_status="on_hold",
                remarks=remark,
            ),
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action="PARTS_REQUEST_BATCH_CREATED" if len(created_rows) > 1 else "PARTS_REQUEST_CREATED",
                entity_type="parts_request",
                entity_id=str(created_rows[0]["id"]),
                metadata={
                    "ticket_code": ticket["ticket_code"],
                    "count": len(created_rows),
                    "request_codes": [r["request_code"] for r in created_rows],
                    "items": [f"{r['quantity']}x {r['item_name']}" for r in created_rows],
                },
                ip_address=ip_address,
            ),
            self.enrich_parts_requests(
                created_rows,
                prefetched_tickets={str(ticket["id"]): ticket},
                prefetched_assets=assets_map,
                prefetched_parts=parts_map,
                prefetched_budgets={},
            ),
        )

        codes_label = ", ".join(r["request_code"] for r in created_rows)
        await self._run_bg(
            background_tasks,
            self._notify_office_staff,
            role="supply_office",
            subject_title=(
                f"New Supply Request ({len(created_rows)} items) — {ticket['ticket_code']}"
                if len(created_rows) > 1
                else f"New Parts Request {created_rows[0]['request_code']} ({ticket['ticket_code']})"
            ),
            intro_text=f"{personnel.display_name} requested parts/replacements for an active repair ticket:",
            details=[
                ("Request Code(s)", codes_label),
                ("Ticket", f"{ticket['ticket_code']} ({ticket['building']} - {ticket['room']})"),
                ("Items", ", ".join(f"{r['quantity']}x {r['item_name']}" for r in created_rows)),
                ("Justification", payload.justification),
            ],
            portal_path="/users/login.html",
            button_label="Open Supply Office Portal",
            accent_hex="#0F4C81",
        )
        return enriched

    async def create_direct_request(
        self,
        supply_actor: ActorProfileResponse,
        payload: SupplyDirectRequestCreate,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        is_spare = payload.request_type == "spare_part"
        dept, part, cat = await asyncio.gather(
            self._budget.get_department_by_id(payload.department_id),
            (
                self._supply.get_part_by_id(payload.spare_part_id)
                if (is_spare and payload.spare_part_id)
                else asyncio.sleep(0, result=None)
            ),
            (
                self._categories.get_by_id(payload.category_id)
                if payload.category_id
                else asyncio.sleep(0, result=None)
            ),
        )
        if not dept or not dept.get("is_active", True):
            raise ValidationError("Selected department does not exist or is inactive.", code="INVALID_DEPARTMENT")

        spare_part_id: str | None = None
        if is_spare and payload.spare_part_id:
            if not part:
                raise NotFoundError("Selected spare part does not exist in inventory.", code="PART_NOT_FOUND")
            spare_part_id = str(part["id"])
            cat_id = int(part["category_id"])
            unit: str | None = part.get("unit") or payload.unit
            item_name = payload.item_name or part["name"]
        else:
            if not payload.category_id or not cat:
                raise ValidationError("Selected category does not exist.", code="INVALID_CATEGORY")
            cat_id = int(payload.category_id)
            unit = payload.unit if is_spare else None
            item_name = payload.item_name

        fiscal_year = payload.fiscal_year or datetime.now(timezone.utc).year
        created = await self._supply.create_parts_request(
            {
                "ticket_id": None,
                "requested_by": None,
                "spare_part_id": spare_part_id,
                "department_id": payload.department_id,
                "category_id": cat_id,
                "unit": unit,
                "request_type": payload.request_type,
                "item_name": item_name,
                "quantity": payload.quantity,
                "justification": payload.quotation_notes,
                "status": "awaiting_budget",
                "handled_by_supply": supply_actor.id,
            }
        )
        req_id = str(created["id"])
        b_req = await self._budget.create_budget_request(
            {
                "parts_request_id": req_id,
                "department_id": payload.department_id,
                "fiscal_year": fiscal_year,
                "requested_by_supply": supply_actor.id,
                "estimated_cost": round(float(payload.estimated_cost), 2),
                "quotation_notes": payload.quotation_notes,
                "status": "pending",
            }
        )

        actor_row = {
            "id": supply_actor.id,
            "first_name": supply_actor.first_name,
            "middle_name": supply_actor.middle_name,
            "last_name": supply_actor.last_name,
            "email": supply_actor.email,
        }
        _, enriched = await asyncio.gather(
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="SUPPLY_DIRECT_REQUEST_CREATED",
                entity_type="parts_request",
                entity_id=req_id,
                metadata={
                    "request_code": created["request_code"],
                    "budget_code": b_req.get("budget_code") if b_req else None,
                    "request_type": payload.request_type,
                    "item_name": item_name,
                    "quantity": payload.quantity,
                    "department": dept["name"],
                    "estimated_cost": round(float(payload.estimated_cost), 2),
                },
                ip_address=ip_address,
            ),
            self.enrich_parts_requests(
                [created],
                prefetched_tickets={},
                prefetched_assets={},
                prefetched_parts={spare_part_id: part} if (spare_part_id and part) else {},
                prefetched_budgets={req_id: b_req} if b_req else {},
                prefetched_supply_staff={supply_actor.id: actor_row},
            ),
        )

        await self._run_bg(
            background_tasks,
            self._notify_office_staff,
            role="budget_office",
            subject_title=f"Budget Approval Requested: {b_req.get('budget_code') if b_req else created['request_code']}",
            intro_text="Supply Office submitted a standalone stock/asset budget request for department review:",
            details=[
                ("Budget Code", str(b_req.get("budget_code") if b_req else "—")),
                ("Request Code", created["request_code"]),
                ("Department", f"{dept['name']} (FY {fiscal_year})"),
                ("Item", f"{payload.quantity}x {item_name}"),
                ("Estimated Cost", f"PHP {payload.estimated_cost:,.2f}"),
            ],
            portal_path="/users/login.html",
            button_label="Open Budget Office Portal",
            accent_hex="#92400E",
        )
        return enriched[0]

    async def issue_parts_request(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestIssueRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        req, payload_part, payload_asset = await asyncio.gather(
            self._supply.get_parts_request_enriched(request_id),
            self._supply.get_part_by_id(payload.spare_part_id) if payload.spare_part_id else asyncio.sleep(0, result=None),
            self._supply.get_asset_by_id(payload.asset_id) if payload.asset_id else asyncio.sleep(0, result=None),
        )
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if payload.asset_id and not payload_asset:
            raise NotFoundError("Selected asset does not exist in inventory.", code="ASSET_NOT_FOUND")
        if not req.get("ticket_id"):
            raise ValidationError(
                "Direct Supply stock requests are automatically stocked upon arrival and do not require Maintenance issuance.",
                code="INVALID_STATUS_TRANSITION",
            )
        if req.get("status") not in ("pending_supply", "arrived"):
            raise ValidationError(
                f"Cannot issue parts request from status '{req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        part_id = payload.spare_part_id or (str(req["spare_part_id"]) if req.get("spare_part_id") else None)
        asset_id = payload.asset_id or (str(req["asset_id"]) if req.get("asset_id") else None)
        qty = int(req.get("quantity") or 1)
        emb_part = req.get("spare_parts") if isinstance(req.get("spare_parts"), dict) else None
        emb_ticket = req.get("tickets") if isinstance(req.get("tickets"), dict) else None

        updated_part: dict[str, Any] | None = None
        if req.get("status") == "pending_supply":
            if not part_id and not asset_id:
                if req.get("request_type") == "asset_replacement":
                    raise ValidationError(
                        "Please select an existing campus asset from inventory before issuing.",
                        code="ASSET_REQUIRED",
                    )
                raise ValidationError(
                    "Please select an existing spare part or campus asset from inventory before issuing.",
                    code="SPARE_PART_REQUIRED",
                )
            if part_id:
                existing_part = (
                    payload_part
                    if payload.spare_part_id
                    else (emb_part if emb_part and str(emb_part.get("id")) == part_id else await self._supply.get_part_by_id(part_id))
                )
                if not existing_part:
                    raise NotFoundError(
                        "Selected spare part does not exist in inventory.",
                        code="PART_NOT_FOUND",
                    )
                updated_part = await self._supply.deduct_stock_atomic(part_id, qty, current_row=existing_part)
                if not updated_part:
                    raise ValidationError(
                        "Insufficient spare parts stock on hand to issue this request.",
                        code="INSUFFICIENT_STOCK",
                    )
        elif part_id:
            existing_part = (
                payload_part
                if payload.spare_part_id
                else (emb_part if emb_part and str(emb_part.get("id")) == part_id else await self._supply.get_part_by_id(part_id))
            )
            if not existing_part:
                raise NotFoundError(
                    "Selected spare part does not exist in inventory.",
                    code="PART_NOT_FOUND",
                )
            updated_part = existing_part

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

        ticket = emb_ticket or await self._tickets.get_by_id(str(req["ticket_id"]))
        note_suffix = f" Note: {payload.supply_remarks}" if payload.supply_remarks else ""
        asset_location_updates: dict[str, Any] = {}
        if asset_id and ticket:
            if ticket.get("building"):
                asset_location_updates["building"] = ticket["building"]
            if ticket.get("room"):
                asset_location_updates["room"] = ticket["room"]
            if req.get("department_id") is not None:
                asset_location_updates["department_id"] = int(req["department_id"])

        asset_coros: list[Any] = []
        if asset_id:
            target_asset = payload_asset or await self._supply.get_asset_by_id(asset_id)
            if not target_asset:
                raise NotFoundError("Selected asset does not exist in inventory.", code="ASSET_NOT_FOUND")

            if req.get("status") == "pending_supply" and _is_stockroom_asset_row(target_asset):
                all_assets = await self._supply.list_assets()
                target_key = _asset_identity_key(target_asset)
                siblings = [
                    r
                    for r in all_assets
                    if (r.get("status") or "active") != "retired"
                    and _is_stockroom_asset_row(r)
                    and _asset_identity_key(r) == target_key
                ]
                siblings.sort(
                    key=lambda r: (
                        0 if str(r["id"]) == str(target_asset["id"]) else 1,
                        str(r.get("asset_tag") or ""),
                    )
                )
                pool = [(r, _parse_asset_serial_and_qty(r.get("serial_number"))[1]) for r in siblings]
                total_avail = sum(q for _, q in pool)
                if total_avail < qty:
                    raise ValidationError(
                        f"Insufficient asset stock on hand for {target_asset['name']} ({total_avail} available, {qty} requested).",
                        code="INSUFFICIENT_STOCK",
                    )

                remaining = qty
                deployed_asset_id: str | None = None
                for row_item, row_qty in pool:
                    if remaining <= 0:
                        break
                    rid = str(row_item["id"])
                    clean_sn, _ = _parse_asset_serial_and_qty(row_item.get("serial_number"))
                    if row_qty <= remaining:
                        if asset_location_updates:
                            asset_coros.append(self._supply.update_asset(rid, dict(asset_location_updates)))
                        if deployed_asset_id is None:
                            deployed_asset_id = rid
                        remaining -= row_qty
                    else:
                        leftover = row_qty - remaining
                        asset_coros.append(
                            self._supply.update_asset(
                                rid,
                                {"serial_number": _encode_asset_serial_and_qty(clean_sn, leftover)},
                            )
                        )
                        new_tag = self._next_asset_tag_from_existing(all_assets)
                        deployed_row = await self._supply.create_asset(
                            {
                                "asset_tag": new_tag,
                                "name": row_item["name"],
                                "brand": row_item.get("brand"),
                                "category_id": int(row_item["category_id"]),
                                "department_id": asset_location_updates.get("department_id", row_item.get("department_id")),
                                "building": asset_location_updates.get("building") or "Campus",
                                "room": asset_location_updates.get("room") or "Room",
                                "serial_number": _encode_asset_serial_and_qty(clean_sn, remaining),
                                "supplier": row_item.get("supplier"),
                                "supplier_contact": row_item.get("supplier_contact"),
                                "purchase_date": row_item.get("purchase_date"),
                                "warranty_expires_at": row_item.get("warranty_expires_at"),
                                "status": "active",
                            }
                        )
                        if deployed_asset_id is None:
                            deployed_asset_id = str(deployed_row["id"])
                        remaining = 0

                if deployed_asset_id:
                    asset_id = deployed_asset_id
                    update_fields["asset_id"] = deployed_asset_id
            elif asset_location_updates and _is_stockroom_asset_row(target_asset):
                asset_coros.append(self._supply.update_asset(asset_id, asset_location_updates))

        tx_coro = (
            self._supply.record_transaction(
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
            if (req.get("status") == "pending_supply" and updated_part and part_id)
            else asyncio.sleep(0)
        )
        updated, _, _, _ = await asyncio.gather(
            self._supply.update_parts_request(request_id, update_fields),
            tx_coro,
            asyncio.gather(*asset_coros) if asset_coros else asyncio.sleep(0),
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=(
                    f"Supply Office approved & issued {qty}x {req['item_name']} "
                    f"({req['request_code']}) — ready for Maintenance to claim.{note_suffix}"
                ),
            ),
        )
        await self._audit.record(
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
        )
        if not updated:
            raise NotFoundError("Parts request not found.")

        # If ticket wasn't embedded yet and an asset needs location auto-fill, apply it now
        if asset_id and ticket and not asset_location_updates:
            late_loc: dict[str, Any] = {}
            if ticket.get("building"):
                late_loc["building"] = ticket["building"]
            if ticket.get("room"):
                late_loc["room"] = ticket["room"]
            if req.get("department_id") is not None:
                late_loc["department_id"] = int(req["department_id"])
            if late_loc:
                await self._supply.update_asset(asset_id, late_loc)

        merged_req = {**req, **updated}
        if updated_part and part_id:
            merged_req["spare_parts"] = updated_part
        enriched = await self.enrich_parts_requests(
            [merged_req],
            prefetched_tickets={str(ticket["id"]): ticket} if ticket else None,
            prefetched_parts={part_id: updated_part} if (part_id and updated_part) else None,
        )

        await self._run_bg(
            background_tasks,
            self._notify_technician_email,
            technician_id=str(req["requested_by"]),
            subject_title=f"Parts Ready to Claim: {req['request_code']}",
            intro_text=(
                "Supply Office has issued your requested parts/asset and it is now ready to be claimed. "
                "Once you pick it up, confirm the claim in the Maintenance Portal to automatically resume work on your ticket."
            ),
            details=[
                ("Request Code", req["request_code"]),
                ("Ticket", ticket["ticket_code"] if ticket else str(req["ticket_id"])),
                ("Item", f"{qty}x {req['item_name']}"),
            ],
        )
        return enriched[0]

    async def decline_parts_request(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestDeclineRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_enriched(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if not req.get("ticket_id"):
            raise ValidationError(
                "Only Maintenance personnel requests can be declined by Supply Office.",
                code="INVALID_STATUS_TRANSITION",
            )
        if req.get("status") != "pending_supply":
            raise ValidationError(
                f"Cannot decline parts request from status '{req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        ticket_id = str(req["ticket_id"])
        emb_ticket = req.get("tickets") if isinstance(req.get("tickets"), dict) else None
        qty = int(req.get("quantity") or 1)
        note = payload.supply_remarks
        note_clause = f": {note}" if note else ""

        updated, fetched_ticket, _, _ = await asyncio.gather(
            self._supply.update_parts_request(
                request_id,
                {
                    "status": "supply_rejected",
                    "handled_by_supply": supply_actor.id,
                    "supply_remarks": note,
                },
            ),
            self._tickets.get_by_id(ticket_id) if not emb_ticket else asyncio.sleep(0, result=emb_ticket),
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                new_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                remarks=(
                    f"Supply Office declined {req['request_code']} ({qty}x {req['item_name']}){note_clause} "
                    "— Maintenance may submit a revised request."
                ),
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="PARTS_REQUEST_DECLINED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={
                    "request_code": req["request_code"],
                    "ticket_code": emb_ticket["ticket_code"] if emb_ticket else None,
                    "item_name": req["item_name"],
                    "quantity": qty,
                    "supply_remarks": note,
                },
                ip_address=ip_address,
            ),
        )
        if not updated:
            raise NotFoundError("Parts request not found.")
        ticket = fetched_ticket or emb_ticket
        merged_req = {**req, **updated}
        enriched = await self.enrich_parts_requests(
            [merged_req],
            prefetched_tickets={str(ticket["id"]): ticket} if ticket else None,
        )

        details: list[tuple[str, str]] = [
            ("Request Code", req["request_code"]),
            ("Ticket", ticket["ticket_code"] if ticket else ticket_id),
            ("Item", f"{qty}x {req['item_name']}"),
        ]
        if note:
            details.append(("Supply Office Note", note))
        if req.get("requested_by"):
            await self._run_bg(
                background_tasks,
                self._notify_technician_email,
                technician_id=str(req["requested_by"]),
                subject_title=f"Parts Request Declined: {req['request_code']}",
                intro_text=(
                    "Supply Office declined your parts/replacement request. "
                    "Please review the details below and submit a new request in the Maintenance Portal if needed."
                ),
                details=details,
            )
        return enriched[0]

    async def confirm_parts_claim(
        self,
        personnel: ActorProfileResponse,
        request_id: str,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_by_id(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")

        ticket = await self._tickets.get_by_id(str(req["ticket_id"]))
        is_requester = str(req.get("requested_by") or "") == personnel.id
        is_assignee = bool(ticket and str(ticket.get("assigned_to") or "") == personnel.id)
        if not is_requester and not is_assignee:
            raise AuthorizationError(
                "Only the requesting or assigned technician can confirm claiming this item.",
                code="PARTS_CLAIM_FORBIDDEN",
            )

        if req.get("status") != "issued":
            raise ValidationError(
                "Only issued requests awaiting pickup can be confirmed as claimed.",
                code="INVALID_STATUS_TRANSITION",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        updated = await self._supply.update_parts_request(
            request_id,
            {
                "status": "claimed",
                "claimed_at": now_iso,
            },
        )

        qty = int(req.get("quantity") or 1)
        old_ticket_status = str(ticket.get("status") or "on_hold") if ticket else "on_hold"
        resumed = False
        remaining_open = 0
        if ticket and old_ticket_status == "on_hold":
            sibling_reqs = await self._supply.list_parts_requests_by_ticket_ids([str(ticket["id"])])
            remaining_open = sum(
                1
                for r in sibling_reqs
                if str(r.get("id")) != str(request_id)
                and str(r.get("status") or "") in _ACTIVE_PROCUREMENT_STATUSES
            )
            if remaining_open == 0:
                await self._tickets.update_ticket(str(ticket["id"]), {"status": "in_progress"})
                new_ticket_status = "in_progress"
                resumed = True
                remark = (
                    f"Maintenance confirmed claim of {qty}x {req['item_name']} "
                    f"({req['request_code']}) — work automatically resumed."
                )
            else:
                new_ticket_status = old_ticket_status
                remark = (
                    f"Maintenance confirmed claim of {qty}x {req['item_name']} "
                    f"({req['request_code']}) — {remaining_open} other requested "
                    f"item{'s' if remaining_open != 1 else ''} still pending."
                )
        else:
            new_ticket_status = old_ticket_status
            remark = (
                f"Maintenance confirmed claim of {qty}x {req['item_name']} "
                f"({req['request_code']})."
            )

        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=personnel.id,
                actor_role="maintenance",
                old_status=old_ticket_status,
                new_status=new_ticket_status,
                remarks=remark,
            ),
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action="PARTS_REQUEST_CLAIMED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={
                    "request_code": req["request_code"],
                    "ticket_code": ticket["ticket_code"] if ticket else None,
                    "item_name": req["item_name"],
                    "quantity": qty,
                    "ticket_resumed": resumed,
                },
                ip_address=ip_address,
            ),
        )
        enriched = await self.enrich_parts_requests([updated or req])
        return enriched[0]

    async def escalate_to_budget(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestEscalateBudgetRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        req, dept = await asyncio.gather(
            self._supply.get_parts_request_enriched(request_id),
            self._budget.get_department_by_id(payload.department_id),
        )
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") not in ("pending_supply", "budget_rejected"):
            raise ValidationError(
                f"Cannot escalate parts request from status '{req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )
        if not dept or not dept.get("is_active", True):
            raise ValidationError("Selected department does not exist or is inactive.", code="INVALID_DEPARTMENT")

        emb_br = req.get("budget_requests")
        if isinstance(emb_br, list):
            emb_br = emb_br[0] if emb_br else None
        existing_budget_req = (
            emb_br
            if "budget_requests" in req
            else await self._budget.get_budget_request_by_parts_id(request_id)
        )

        fiscal_year = payload.fiscal_year or datetime.now(timezone.utc).year
        if existing_budget_req:
            budget_coro = self._budget.update_budget_request(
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
            budget_coro = self._budget.create_budget_request(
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

        ticket_id = str(req["ticket_id"]) if req.get("ticket_id") else None
        emb_ticket = req.get("tickets") if isinstance(req.get("tickets"), dict) else None
        b_req, updated, ticket, _ = await asyncio.gather(
            budget_coro,
            self._supply.update_parts_request(request_id, req_updates),
            (
                self._tickets.get_by_id(ticket_id)
                if (ticket_id and not emb_ticket)
                else asyncio.sleep(0, result=emb_ticket)
            ),
            (
                self._tickets.add_ticket_update(
                    ticket_id=ticket_id,
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    old_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                    new_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                    remarks=(
                        f"Supply Office escalated {req['request_code']} ({req['item_name']}) to Budget Office "
                        f"for {dept['name']} (Est. ₱{payload.estimated_cost:,.2f})."
                    ),
                )
                if ticket_id
                else asyncio.sleep(0)
            ),
        )
        merged_req = {**req, **(updated or {})}
        if b_req:
            merged_req["budget_requests"] = [b_req]
        _, enriched = await asyncio.gather(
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
            self.enrich_parts_requests(
                [merged_req],
                prefetched_tickets={str(ticket["id"]): ticket} if ticket else {},
                prefetched_budgets={request_id: b_req} if b_req else None,
            ),
        )

        await self._run_bg(
            background_tasks,
            self._notify_office_staff,
            role="budget_office",
            subject_title=f"Budget Approval Requested: {b_req.get('budget_code') if b_req else req['request_code']}",
            intro_text="Supply Office submitted a procurement budget request for department budget review:",
            details=[
                ("Budget Code", str(b_req.get("budget_code") if b_req else "—")),
                ("Department", f"{dept['name']} (FY {fiscal_year})"),
                ("Item", f"{req['quantity']}x {req['item_name']}"),
                ("Estimated Cost", f"PHP {payload.estimated_cost:,.2f}"),
            ],
            portal_path="/users/login.html",
            button_label="Open Budget Office Portal",
            accent_hex="#92400E",
        )
        return enriched[0]

    async def place_order(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestPlaceOrderRequest,
        *,
        ip_address: str | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_enriched(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") != "budget_approved":
            raise ValidationError(
                "Only budget-approved requests can be ordered.",
                code="INVALID_STATUS_TRANSITION",
            )

        emb_br = req.get("budget_requests")
        if isinstance(emb_br, list):
            emb_br = emb_br[0] if emb_br else None
        b_req = (
            emb_br
            if "budget_requests" in req
            else await self._budget.get_budget_request_by_parts_id(request_id)
        )

        ticket_id = str(req["ticket_id"]) if req.get("ticket_id") else None
        emb_ticket = req.get("tickets") if isinstance(req.get("tickets"), dict) else None
        qty = int(req.get("quantity") or 1)
        updated, updated_b_req, ticket, _, _ = await asyncio.gather(
            self._supply.update_parts_request(
                request_id,
                {
                    "status": "ordered",
                    "handled_by_supply": supply_actor.id,
                    "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
                },
            ),
            (
                self._budget.update_budget_request(
                    str(b_req["id"]),
                    {
                        "order_reference": payload.order_reference,
                        "expected_delivery_date": payload.expected_delivery_date,
                    },
                )
                if b_req
                else asyncio.sleep(0, result=None)
            ),
            (
                self._tickets.get_by_id(ticket_id)
                if (ticket_id and not emb_ticket)
                else asyncio.sleep(0, result=emb_ticket)
            ),
            (
                self._tickets.add_ticket_update(
                    ticket_id=ticket_id,
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    old_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                    new_status=emb_ticket.get("status") if emb_ticket else "on_hold",
                    remarks=(
                        f"Supply Office placed order for {qty}x {req['item_name']} "
                        f"({req['request_code']}, Ref: {payload.order_reference}) — awaiting delivery."
                    ),
                )
                if ticket_id
                else asyncio.sleep(0)
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="PARTS_REQUEST_ORDERED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={
                    "request_code": req["request_code"],
                    "item_name": req["item_name"],
                    "order_reference": payload.order_reference,
                    "expected_delivery_date": payload.expected_delivery_date,
                },
                ip_address=ip_address,
            ),
        )

        b_row = updated_b_req or b_req
        merged_req = {**req, **(updated or {})}
        if b_row:
            merged_req["budget_requests"] = [b_row]
        enriched = await self.enrich_parts_requests(
            [merged_req],
            prefetched_tickets={str(ticket["id"]): ticket} if ticket else {},
            prefetched_budgets={request_id: b_row} if b_row else None,
        )
        return enriched[0]

    @staticmethod
    def _next_asset_tag_from_existing(existing: list[dict[str, Any]]) -> str:
        max_num = 0
        existing_tags: set[str] = set()
        pattern = re.compile(r"^EVSU-AST-(\d+)$", re.IGNORECASE)
        for row in existing:
            tag_upper = str(row.get("asset_tag") or "").strip().upper()
            if tag_upper:
                existing_tags.add(tag_upper)
            match = pattern.match(tag_upper)
            if match:
                max_num = max(max_num, int(match.group(1)))
        next_num = max_num + 1
        while f"EVSU-AST-{next_num:04d}" in existing_tags:
            next_num += 1
        return f"EVSU-AST-{next_num:04d}"

    async def _generate_asset_tag(self, existing_assets: list[dict[str, Any]] | None = None) -> str:
        existing = existing_assets if existing_assets is not None else await self._supply.list_asset_tags()
        return self._next_asset_tag_from_existing(existing)

    async def mark_request_arrived(
        self,
        supply_actor: ActorProfileResponse,
        request_id: str,
        payload: PartsRequestArriveRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> PartsRequestSummary:
        req = await self._supply.get_parts_request_enriched(request_id)
        if not req:
            raise NotFoundError("Parts request not found.", code="PARTS_REQUEST_NOT_FOUND")
        if req.get("status") != "ordered":
            raise ValidationError(
                "Only ordered items awaiting delivery can be marked as arrived.",
                code="INVALID_STATUS_TRANSITION",
            )

        emb_br = req.get("budget_requests")
        if isinstance(emb_br, list):
            emb_br = emb_br[0] if emb_br else None
        b_req = (
            emb_br
            if "budget_requests" in req
            else await self._budget.get_budget_request_by_parts_id(request_id)
        )
        emb_ticket = req.get("tickets") if isinstance(req.get("tickets"), dict) else None
        emb_part = req.get("spare_parts") if isinstance(req.get("spare_parts"), dict) else None

        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        today_iso = now.date().isoformat()
        qty = int(req.get("quantity") or 1)
        ticket_id = str(req["ticket_id"]) if req.get("ticket_id") else None
        is_direct = ticket_id is None

        # Standalone Supply Office spare-part arrival -> auto-add/restock Spare Parts Inventory
        if is_direct and req.get("request_type") == "spare_part":
            part_id = str(req["spare_part_id"]) if req.get("spare_part_id") else None
            existing_part = (
                emb_part
                if (part_id and emb_part and str(emb_part.get("id")) == part_id)
                else (await self._supply.get_part_by_id(part_id) if part_id else None)
            )
            if existing_part and part_id:
                new_qty = int(existing_part.get("quantity_on_hand") or 0) + qty
                part_obj = await self._supply.update_part(part_id, {"quantity_on_hand": new_qty}) or {
                    **existing_part,
                    "quantity_on_hand": new_qty,
                }
                linked_part_id = part_id
                tx_remarks = f"Restocked from {req['request_code']}"
                part_audit_action = "SPARE_PART_STOCK_ADJUSTED"
                part_audit_meta = {
                    "sku": part_obj["sku"],
                    "name": part_obj["name"],
                    "delta": qty,
                    "balance_after": new_qty,
                }
            else:
                cat_map = await self._categories.list_all_map()
                cat_id = int(req["category_id"]) if req.get("category_id") else next(iter(cat_map.keys()), 1)
                cat_name = cat_map.get(cat_id, {}).get("name", "General")
                sku = await self._generate_part_sku(cat_name)
                total_cost = float((b_req.get("approved_amount") if b_req else None) or (b_req.get("estimated_cost") if b_req else None) or 0)
                unit_cost = round(total_cost / qty, 2) if total_cost > 0 else None
                part_obj = await self._supply.create_part(
                    {
                        "sku": sku,
                        "name": req["item_name"],
                        "category_id": cat_id,
                        "quantity_on_hand": qty,
                        "reorder_level": MIN_SPARE_PART_STOCK_THRESHOLD,
                        "unit": req.get("unit") or "pcs",
                        "unit_cost": unit_cost,
                        "is_active": True,
                    }
                )
                linked_part_id = str(part_obj["id"])
                new_qty = qty
                tx_remarks = f"Added to inventory from {req['request_code']}"
                part_audit_action = "SPARE_PART_CREATED"
                part_audit_meta = {"sku": part_obj["sku"], "name": part_obj["name"], "qty": qty}

            updated, *_ = await asyncio.gather(
                self._supply.update_parts_request(
                    request_id,
                    {
                        "status": "stocked",
                        "arrived_at": now_iso,
                        "handled_by_supply": supply_actor.id,
                        "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
                        "spare_part_id": linked_part_id,
                    },
                ),
                self._supply.record_transaction(
                    {
                        "spare_part_id": linked_part_id,
                        "parts_request_id": request_id,
                        "actor_id": supply_actor.id,
                        "transaction_type": "stock_in",
                        "quantity_delta": qty,
                        "balance_after": new_qty,
                        "remarks": tx_remarks,
                    }
                ),
                self._audit.record(
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    action=part_audit_action,
                    entity_type="spare_part",
                    entity_id=linked_part_id,
                    metadata=part_audit_meta,
                    ip_address=ip_address,
                ),
                self._audit.record(
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    action="PARTS_REQUEST_ARRIVED",
                    entity_type="parts_request",
                    entity_id=request_id,
                    metadata={
                        "request_code": req["request_code"],
                        "item_name": req["item_name"],
                        "quantity": qty,
                        "spare_part_id": linked_part_id,
                        "is_direct_request": True,
                    },
                    ip_address=ip_address,
                ),
            )
            merged_req = {**req, **(updated or {}), "spare_parts": part_obj}
            enriched = await self.enrich_parts_requests(
                [merged_req],
                prefetched_tickets={},
                prefetched_assets={},
                prefetched_parts={linked_part_id: part_obj},
                prefetched_budgets={request_id: b_req} if b_req else {},
            )
            return enriched[0]

        # Ticket-linked arrivals and standalone Asset arrivals require Brand, Seller, and Contact (Warranty is optional)
        if not payload.brand:
            raise ValidationError("Brand is required when receiving this item.", code="ARRIVAL_DETAILS_REQUIRED")
        if not payload.supplier or len(payload.supplier) < 2:
            raise ValidationError("Seller / Supplier is required when receiving this item.", code="ARRIVAL_DETAILS_REQUIRED")
        if not payload.supplier_contact or len(payload.supplier_contact) < 5:
            raise ValidationError("Contact number is required when receiving this item.", code="ARRIVAL_DETAILS_REQUIRED")

        # Standalone Supply Office asset arrival -> auto-register ONE single bulk asset tag in Assets & Warranty
        if is_direct:
            cat_map, all_existing_assets = await asyncio.gather(
                self._categories.list_all_map(),
                self._supply.list_assets(),
            )
            cat_id = int(req["category_id"]) if req.get("category_id") else next(iter(cat_map.keys()), 1)
            candidate_key = (
                str(req["item_name"] or "").strip().lower(),
                str(payload.brand or "").strip().lower(),
                cat_id,
                str(payload.supplier or "").strip().lower(),
                str(payload.warranty_expires_at or "")[:10],
            )
            matching_stock = next(
                (
                    r
                    for r in all_existing_assets
                    if (r.get("status") or "active") != "retired"
                    and _is_stockroom_asset_row(r)
                    and _asset_identity_key(r) == candidate_key
                ),
                None,
            )
            if matching_stock:
                clean_sn, prev_qty = _parse_asset_serial_and_qty(matching_stock.get("serial_number"))
                first_asset = await self._supply.update_asset(
                    str(matching_stock["id"]),
                    {"serial_number": _encode_asset_serial_and_qty(clean_sn, prev_qty + qty)},
                ) or matching_stock
            else:
                asset_tag = self._next_asset_tag_from_existing(all_existing_assets)
                first_asset = await self._supply.create_asset(
                    {
                        "asset_tag": asset_tag,
                        "name": req["item_name"],
                        "brand": payload.brand,
                        "category_id": cat_id,
                        "department_id": None,
                        "building": "Supply Office",
                        "room": "Stockroom",
                        "serial_number": _encode_asset_serial_and_qty(None, qty),
                        "supplier": payload.supplier,
                        "supplier_contact": payload.supplier_contact,
                        "purchase_date": today_iso,
                        "warranty_expires_at": payload.warranty_expires_at,
                        "status": "active",
                    }
                )
            linked_asset_id = str(first_asset["id"])
            updated, *_ = await asyncio.gather(
                self._supply.update_parts_request(
                    request_id,
                    {
                        "status": "stocked",
                        "arrived_at": now_iso,
                        "handled_by_supply": supply_actor.id,
                        "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
                        "asset_id": linked_asset_id,
                    },
                ),
                self._audit.record(
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    action="ASSET_REGISTERED",
                    entity_type="asset",
                    entity_id=linked_asset_id,
                    metadata={
                        "asset_tag": first_asset["asset_tag"],
                        "name": first_asset["name"],
                        "quantity": qty,
                        "from_request": req["request_code"],
                    },
                    ip_address=ip_address,
                ),
                self._audit.record(
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    action="PARTS_REQUEST_ARRIVED",
                    entity_type="parts_request",
                    entity_id=request_id,
                    metadata={
                        "request_code": req["request_code"],
                        "item_name": req["item_name"],
                        "quantity": qty,
                        "brand": payload.brand,
                        "supplier": payload.supplier,
                        "supplier_contact": payload.supplier_contact,
                        "warranty_expires_at": payload.warranty_expires_at,
                        "asset_id": linked_asset_id,
                        "registered_count": 1,
                        "is_direct_request": True,
                    },
                    ip_address=ip_address,
                ),
            )
            merged_req = {**req, **(updated or {}), "assets": first_asset}
            enriched = await self.enrich_parts_requests(
                [merged_req],
                prefetched_tickets={},
                prefetched_assets={linked_asset_id: first_asset},
                prefetched_budgets={request_id: b_req} if b_req else {},
            )
            return enriched[0]

        linked_asset_id = str(req["asset_id"]) if req.get("asset_id") else None
        creating_new_asset = not (linked_asset_id and req.get("request_type") == "spare_part")
        ticket, existing_assets = await asyncio.gather(
            self._tickets.get_by_id(ticket_id) if not emb_ticket else asyncio.sleep(0, result=emb_ticket),
            self._supply.list_asset_tags() if creating_new_asset else asyncio.sleep(0, result=[]),
        )

        dept_id = req.get("department_id") or (b_req.get("department_id") if b_req else None)
        if not dept_id:
            active_depts = await self._budget.list_departments(active_only=True)
            dept_id = active_depts[0]["id"] if active_depts else None

        cat_id = int(ticket["category_id"]) if ticket and ticket.get("category_id") else None
        if not cat_id:
            cat_map = await self._categories.list_all_map()
            cat_id = next(iter(cat_map.keys()), 1)

        asset_obj: dict[str, Any] | None = None
        new_asset_registered = False
        if not creating_new_asset and linked_asset_id:
            asset_obj = await self._supply.update_asset(
                linked_asset_id,
                {
                    "brand": payload.brand,
                    "supplier": payload.supplier,
                    "supplier_contact": payload.supplier_contact,
                    "purchase_date": today_iso,
                    "warranty_expires_at": payload.warranty_expires_at,
                    "status": "active",
                },
            )
        else:
            asset_tag = self._next_asset_tag_from_existing(existing_assets)
            new_asset, _ = await asyncio.gather(
                self._supply.create_asset(
                    {
                        "asset_tag": asset_tag,
                        "name": req["item_name"],
                        "brand": payload.brand,
                        "category_id": cat_id,
                        "department_id": int(dept_id) if dept_id is not None else None,
                        "building": ticket["building"] if ticket and ticket.get("building") else "Campus",
                        "room": ticket["room"] if ticket and ticket.get("room") else "Supply",
                        "serial_number": None,
                        "supplier": payload.supplier,
                        "supplier_contact": payload.supplier_contact,
                        "purchase_date": today_iso,
                        "warranty_expires_at": payload.warranty_expires_at,
                        "status": "active",
                    }
                ),
                (
                    self._supply.update_asset(linked_asset_id, {"status": "replaced"})
                    if (linked_asset_id and req.get("request_type") == "asset_replacement")
                    else asyncio.sleep(0)
                ),
            )
            asset_obj = new_asset
            linked_asset_id = str(new_asset["id"])
            new_asset_registered = True

        update_fields: dict[str, Any] = {
            "status": "issued" if payload.issue_immediately else "arrived",
            "arrived_at": now_iso,
            "handled_by_supply": supply_actor.id,
            "supply_remarks": payload.supply_remarks or req.get("supply_remarks"),
            "asset_id": linked_asset_id,
        }
        if payload.issue_immediately:
            update_fields["issued_at"] = now_iso

        qty = int(req.get("quantity") or 1)
        ticket_status = ticket.get("status") if ticket else "on_hold"
        warranty_suffix = f", Warranty until {payload.warranty_expires_at}" if payload.warranty_expires_at else ""
        tasks: list[Any] = [
            self._supply.update_parts_request(request_id, update_fields),
            self._tickets.add_ticket_update(
                ticket_id=str(req["ticket_id"]),
                actor_id=supply_actor.id,
                actor_role="supply_office",
                old_status=ticket_status,
                new_status=ticket_status,
                remarks=(
                    f"Ordered item arrived at Supply Office ({req['request_code']}: {payload.brand} {req['item_name']}, "
                    f"Seller: {payload.supplier}{warranty_suffix})."
                ),
            ),
            self._audit.record(
                actor_id=supply_actor.id,
                actor_role="supply_office",
                action="PARTS_REQUEST_ARRIVED",
                entity_type="parts_request",
                entity_id=request_id,
                metadata={
                    "request_code": req["request_code"],
                    "item_name": req["item_name"],
                    "brand": payload.brand,
                    "supplier": payload.supplier,
                    "supplier_contact": payload.supplier_contact,
                    "warranty_expires_at": payload.warranty_expires_at,
                    "asset_id": linked_asset_id,
                },
                ip_address=ip_address,
            ),
        ]
        if new_asset_registered and asset_obj:
            tasks.append(
                self._audit.record(
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    action="ASSET_REGISTERED",
                    entity_type="asset",
                    entity_id=linked_asset_id,
                    metadata={
                        "asset_tag": asset_obj["asset_tag"],
                        "name": asset_obj["name"],
                        "from_request": req["request_code"],
                    },
                    ip_address=ip_address,
                )
            )
        if payload.issue_immediately:
            note_suffix = f" Note: {payload.supply_remarks}" if payload.supply_remarks else ""
            tasks.extend([
                self._tickets.add_ticket_update(
                    ticket_id=str(req["ticket_id"]),
                    actor_id=supply_actor.id,
                    actor_role="supply_office",
                    old_status=ticket_status,
                    new_status=ticket_status,
                    remarks=(
                        f"Supply Office approved & issued {qty}x {req['item_name']} "
                        f"({req['request_code']}) — ready for Maintenance to claim.{note_suffix}"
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
            ])

        results = await asyncio.gather(*tasks)
        updated = results[0]
        merged_req = {**req, **(updated or update_fields)}
        if asset_obj:
            merged_req["assets"] = asset_obj
        enriched = await self.enrich_parts_requests(
            [merged_req],
            prefetched_tickets={str(ticket["id"]): ticket} if ticket else None,
            prefetched_assets={str(asset_obj["id"]): asset_obj} if asset_obj else None,
            prefetched_budgets={request_id: b_req} if b_req else None,
        )

        if payload.issue_immediately:
            await self._run_bg(
                background_tasks,
                self._notify_technician_email,
                technician_id=str(req["requested_by"]),
                subject_title=f"Parts Ready to Claim: {req['request_code']}",
                intro_text=(
                    "Supply Office has issued your requested parts/asset and it is now ready to be claimed. "
                    "Once you pick it up, confirm the claim in the Maintenance Portal to automatically resume work on your ticket."
                ),
                details=[
                    ("Request Code", req["request_code"]),
                    ("Ticket", ticket["ticket_code"] if ticket else str(req["ticket_id"])),
                    ("Item", f"{qty}x {req['item_name']}"),
                ],
            )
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

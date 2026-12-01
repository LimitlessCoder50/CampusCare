"""Budget Office business logic: department asset budgets, approvals, and declines."""

import asyncio
from datetime import datetime, timezone
import re
from typing import Any
from fastapi import BackgroundTasks

from app.core.config import Settings
from app.core.exceptions import NotFoundError, ValidationError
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
from app.schemas.auth import ActorProfileResponse
from app.schemas.budget import (
    BudgetApproveRequest,
    BudgetDashboardKPIs,
    BudgetDashboardResponse,
    BudgetRejectRequest,
    BudgetRequestResponse,
    DepartmentBudgetResponse,
    DepartmentBudgetUpsertRequest,
)
from app.schemas.common import format_display_name
from app.schemas.supply import OfficeProfileUpdateRequest
from app.services.audit_service import AuditService
from app.services.supply_service import compute_warranty_status


def _generate_department_code(name: str, existing_codes: set[str]) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    if len(words) == 1:
        base = words[0][:12].upper()
    elif len(words) >= 2:
        base = "".join(w[0] for w in words)[:10].upper()
    else:
        base = ""
    if len(base) < 2:
        base = re.sub(r"[^A-Za-z0-9]", "", name).upper()[:10] or "DEPT"
    if base not in existing_codes:
        return base
    n = 2
    while f"{base}{n}" in existing_codes:
        n += 1
    return f"{base}{n}"


class BudgetService:
    """Orchestrates Budget Office fiscal allocations, approvals, and order commitments."""

    def __init__(
        self,
        *,
        settings: Settings,
        budget_repo: BudgetRepository,
        supply_repo: SupplyRepository,
        ticket_repo: TicketRepository,
        office_repo: OfficeRepository,
        maintenance_repo: MaintenanceRepository,
        email_provider: EmailProvider,
        audit_service: AuditService,
        category_repo: CategoryRepository | None = None,
        user_repo: UserRepository | None = None,
        storage: StorageProvider | None = None,
    ) -> None:
        self._settings = settings
        self._budget = budget_repo
        self._supply = supply_repo
        self._tickets = ticket_repo
        self._offices = office_repo
        self._maintenance = maintenance_repo
        self._email = email_provider
        self._audit = audit_service
        self._categories = category_repo
        self._users = user_repo
        self._storage = storage

    @staticmethod
    def _to_budget_row(
        dept: dict[str, Any],
        budget_row: dict[str, Any] | None,
        fiscal_year: int,
    ) -> DepartmentBudgetResponse:
        allocated = round(float(budget_row.get("allocated_amount") or 0), 2) if budget_row else 0.0
        committed = round(float(budget_row.get("committed_amount") or 0), 2) if budget_row else 0.0
        remaining = round(max(0.0, allocated - committed), 2)
        util = round((committed / allocated) * 100.0, 1) if allocated > 0 else 0.0
        return DepartmentBudgetResponse(
            id=int(budget_row["id"]) if budget_row else 0,
            department_id=int(dept["id"]),
            department_code=dept["code"],
            department_name=dept["name"],
            fiscal_year=fiscal_year,
            allocated_amount=allocated,
            committed_amount=committed,
            remaining_amount=remaining,
            utilization_pct=util,
            updated_at=str(budget_row.get("updated_at") or "") if budget_row else "",
        )

    async def get_dashboard(
        self,
        *,
        fiscal_year: int | None = None,
        status: str | None = None,
        search: str | None = None,
    ) -> BudgetDashboardResponse:
        target_year = fiscal_year or datetime.now(timezone.utc).year
        depts, all_budgets, all_reqs, cat_map = await asyncio.gather(
            self._budget.list_departments(),
            self._budget.list_budgets(),
            self._budget.list_budget_requests_enriched(),
            self._categories.list_all_map() if self._categories else asyncio.sleep(0, result={}),
        )
        dept_map = {int(d["id"]): d for d in depts}
        budgets = [b for b in all_budgets if int(b.get("fiscal_year") or 0) == target_year]
        budget_by_dept = {int(b["department_id"]): b for b in budgets}

        dept_budget_items = [
            self._to_budget_row(d, budget_by_dept.get(int(d["id"])), target_year)
            for d in depts
            if d.get("is_active", True) or int(d["id"]) in budget_by_dept
        ]
        dept_budget_by_year: dict[tuple[int, int], tuple[float, float, float]] = {}
        for b in all_budgets:
            alloc = round(float(b.get("allocated_amount") or 0), 2)
            comm = round(float(b.get("committed_amount") or 0), 2)
            rem = round(max(0.0, alloc - comm), 2)
            dept_budget_by_year[(int(b["department_id"]), int(b["fiscal_year"]))] = (alloc, comm, rem)
        # Ensure every request's (dept, fy) is marked known so no redundant DB query fires for missing years
        for r in all_reqs:
            dept_budget_by_year.setdefault((int(r["department_id"]), int(r["fiscal_year"])), (0.0, 0.0, 0.0))

        filtered_reqs = (
            [r for r in all_reqs if r.get("status") == status]
            if status and status != "all"
            else all_reqs
        )
        req_items = await self._enrich_budget_requests(
            filtered_reqs,
            dept_map=dept_map,
            dept_budget_by_year=dept_budget_by_year,
            prefetched_categories=cat_map,
        )

        term = (search or "").strip().lower()
        if term:
            req_items = [
                item
                for item in req_items
                if term in item.budget_code.lower()
                or term in item.request_code.lower()
                or term in item.ticket_code.lower()
                or term in item.item_name.lower()
                or term in item.department_name.lower()
            ]

        kpis = BudgetDashboardKPIs(
            total_allocated=round(sum(b.allocated_amount for b in dept_budget_items), 2),
            total_committed=round(sum(b.committed_amount for b in dept_budget_items), 2),
            total_remaining=round(sum(b.remaining_amount for b in dept_budget_items), 2),
            pending_requests=sum(1 for r in all_reqs if r.get("status") == "pending"),
            approved_count=sum(1 for r in all_reqs if r.get("status") == "approved"),
            rejected_count=sum(1 for r in all_reqs if r.get("status") == "rejected"),
        )
        return BudgetDashboardResponse(
            fiscal_year=target_year,
            kpis=kpis,
            budgets=dept_budget_items,
            requests=req_items,
        )

    async def _enrich_budget_requests(
        self,
        rows: list[dict[str, Any]],
        *,
        dept_map: dict[int, dict[str, Any]],
        dept_budget_by_year: dict[tuple[int, int], tuple[float, float, float]],
        prefetched_parts: dict[str, dict[str, Any]] | None = None,
        prefetched_tickets: dict[str, dict[str, Any]] | None = None,
        prefetched_budget_staff: dict[str, dict[str, Any]] | None = None,
        prefetched_categories: dict[int, dict[str, Any]] | None = None,
    ) -> list[BudgetRequestResponse]:
        if not rows:
            return []

        parts_map: dict[str, dict[str, Any]] = dict(prefetched_parts or {})
        ticket_map: dict[str, dict[str, Any]] = dict(prefetched_tickets or {})
        supply_staff_map: dict[str, dict[str, Any]] = {}
        budget_staff_map: dict[str, dict[str, Any]] = dict(prefetched_budget_staff or {})
        tech_map: dict[str, dict[str, Any]] = {}
        asset_map: dict[str, dict[str, Any]] = {}
        part_map: dict[str, dict[str, Any]] = {}
        user_map: dict[str, dict[str, Any]] = {}

        # Extract any PostgREST relational embeds already returned in the primary query
        for r in rows:
            sup_emb = r.get("supply_office_personnel")
            if isinstance(sup_emb, dict) and sup_emb.get("id"):
                supply_staff_map[str(sup_emb["id"])] = sup_emb
            bud_emb = r.get("budget_office_personnel")
            if isinstance(bud_emb, dict) and bud_emb.get("id"):
                budget_staff_map.setdefault(str(bud_emb["id"]), bud_emb)
            pr_emb = r.get("parts_requests")
            if isinstance(pr_emb, dict) and pr_emb.get("id"):
                pr_id = str(pr_emb["id"])
                parts_map.setdefault(pr_id, pr_emb)
                t_emb = pr_emb.get("tickets")
                if isinstance(t_emb, dict) and t_emb.get("id"):
                    ticket_map.setdefault(str(t_emb["id"]), t_emb)
                    u_emb = t_emb.get("users")
                    if isinstance(u_emb, dict) and u_emb.get("id"):
                        user_map.setdefault(str(u_emb["id"]), u_emb)
                m_emb = pr_emb.get("maintenance_personnel")
                if isinstance(m_emb, dict) and m_emb.get("id"):
                    tech_map.setdefault(str(m_emb["id"]), m_emb)
                a_emb = pr_emb.get("assets")
                if isinstance(a_emb, dict) and a_emb.get("id"):
                    asset_map.setdefault(str(a_emb["id"]), a_emb)
                sp_emb = pr_emb.get("spare_parts")
                if isinstance(sp_emb, dict) and sp_emb.get("id"):
                    part_map.setdefault(str(sp_emb["id"]), sp_emb)

        missing_parts_ids = [
            str(r["parts_request_id"])
            for r in rows
            if r.get("parts_request_id") and str(r["parts_request_id"]) not in parts_map
        ]
        missing_supply_ids = [
            str(r["requested_by_supply"])
            for r in rows
            if r.get("requested_by_supply") and str(r["requested_by_supply"]) not in supply_staff_map
        ]
        missing_budget_ids = [
            str(r["reviewed_by_budget"])
            for r in rows
            if r.get("reviewed_by_budget") and str(r["reviewed_by_budget"]) not in budget_staff_map
        ]
        missing_budget_pairs = list(
            {
                (int(r["department_id"]), int(r["fiscal_year"]))
                for r in rows
                if (int(r["department_id"]), int(r["fiscal_year"])) not in dept_budget_by_year
            }
        )
        missing_years = list(dict.fromkeys(y for _, y in missing_budget_pairs))

        # Batch fetch any unembedded Wave-1 relations + missing fiscal-year budgets in parallel (no N+1)
        if missing_parts_ids or missing_supply_ids or missing_budget_ids or missing_years:
            fetched_parts, fetched_sup, fetched_bud, fetched_yr_budgets = await asyncio.gather(
                self._supply.list_parts_requests_by_ids(missing_parts_ids) if missing_parts_ids else asyncio.sleep(0, result={}),
                self._offices.get_by_ids("supply_office", missing_supply_ids) if missing_supply_ids else asyncio.sleep(0, result={}),
                self._offices.get_by_ids("budget_office", missing_budget_ids) if missing_budget_ids else asyncio.sleep(0, result={}),
                self._budget.list_budgets_by_years(missing_years) if missing_years else asyncio.sleep(0, result=[]),
            )
            parts_map.update(fetched_parts)
            supply_staff_map.update(fetched_sup)
            budget_staff_map.update(fetched_bud)
            for yr_row in fetched_yr_budgets:
                alloc = round(float(yr_row.get("allocated_amount") or 0), 2)
                comm = round(float(yr_row.get("committed_amount") or 0), 2)
                dept_budget_by_year[(int(yr_row["department_id"]), int(yr_row["fiscal_year"]))] = (
                    alloc,
                    comm,
                    round(max(0.0, alloc - comm), 2),
                )
            for pair in missing_budget_pairs:
                dept_budget_by_year.setdefault(pair, (0.0, 0.0, 0.0))

        # Extract nested embeds from any prefetched_parts dicts too
        for pr in parts_map.values():
            t_emb = pr.get("tickets")
            if isinstance(t_emb, dict) and t_emb.get("id"):
                ticket_map.setdefault(str(t_emb["id"]), t_emb)
                u_emb = t_emb.get("users")
                if isinstance(u_emb, dict) and u_emb.get("id"):
                    user_map.setdefault(str(u_emb["id"]), u_emb)
            m_emb = pr.get("maintenance_personnel")
            if isinstance(m_emb, dict) and m_emb.get("id"):
                tech_map.setdefault(str(m_emb["id"]), m_emb)
            a_emb = pr.get("assets")
            if isinstance(a_emb, dict) and a_emb.get("id"):
                asset_map.setdefault(str(a_emb["id"]), a_emb)
            sp_emb = pr.get("spare_parts")
            if isinstance(sp_emb, dict) and sp_emb.get("id"):
                part_map.setdefault(str(sp_emb["id"]), sp_emb)

        missing_ticket_ids = [
            str(p["ticket_id"])
            for p in parts_map.values()
            if p.get("ticket_id") and str(p["ticket_id"]) not in ticket_map
        ]
        missing_tech_ids = [
            str(p["requested_by"])
            for p in parts_map.values()
            if p.get("requested_by") and str(p["requested_by"]) not in tech_map
        ]
        missing_asset_ids = [
            str(p["asset_id"])
            for p in parts_map.values()
            if p.get("asset_id") and str(p["asset_id"]) not in asset_map
        ]
        missing_part_ids = [
            str(p["spare_part_id"])
            for p in parts_map.values()
            if p.get("spare_part_id") and str(p["spare_part_id"]) not in part_map
        ]

        need_cats = prefetched_categories is None and self._categories is not None
        if missing_ticket_ids or missing_tech_ids or missing_asset_ids or missing_part_ids or need_cats:
            tickets_coro = (
                (
                    self._tickets.list_by_ids(missing_ticket_ids)
                    if hasattr(self._tickets, "list_by_ids")
                    else asyncio.gather(*(self._tickets.get_by_id(tid) for tid in dict.fromkeys(missing_ticket_ids)))
                )
                if missing_ticket_ids
                else asyncio.sleep(0, result=[])
            )
            tickets_raw, fetched_techs, fetched_assets, fetched_sparts, cat_map = await asyncio.gather(
                tickets_coro,
                self._maintenance.list_by_ids(missing_tech_ids) if missing_tech_ids else asyncio.sleep(0, result={}),
                self._supply.get_assets_by_ids(missing_asset_ids) if missing_asset_ids else asyncio.sleep(0, result={}),
                self._supply.get_parts_by_ids(missing_part_ids) if missing_part_ids else asyncio.sleep(0, result={}),
                self._categories.list_all_map() if need_cats else asyncio.sleep(0, result=prefetched_categories or {}),
            )
            for t in tickets_raw:
                if t:
                    ticket_map[str(t["id"])] = t
            tech_map.update(fetched_techs)
            asset_map.update(fetched_assets)
            part_map.update(fetched_sparts)
        else:
            cat_map = prefetched_categories or {}

        missing_reporter_ids = [
            str(t["reporter_id"])
            for t in ticket_map.values()
            if t.get("reporter_id") and str(t["reporter_id"]) not in user_map
        ]
        photo_paths = list(dict.fromkeys(str(t["photo_url"]) for t in ticket_map.values() if t.get("photo_url")))
        if (self._users and missing_reporter_ids) or (self._storage and photo_paths):
            fetched_users, photo_urls = await asyncio.gather(
                self._users.list_by_ids(missing_reporter_ids) if (self._users and missing_reporter_ids) else asyncio.sleep(0, result={}),
                asyncio.gather(*(self._storage.get_signed_url(p) for p in photo_paths), return_exceptions=True)
                if (self._storage and photo_paths)
                else asyncio.sleep(0, result=[]),
            )
            user_map.update(fetched_users)
        else:
            photo_urls = []
        signed_photo_map = {
            path: (url if isinstance(url, str) else None)
            for path, url in zip(photo_paths, photo_urls)
        }

        req_items: list[BudgetRequestResponse] = []
        for r in rows:
            pr = parts_map.get(str(r["parts_request_id"]), {})
            tid = str(pr["ticket_id"]) if pr.get("ticket_id") else None
            is_direct = tid is None
            ticket = ticket_map.get(tid, {}) if tid else {}
            did = int(r["department_id"])
            fy = int(r["fiscal_year"])
            dept = dept_map.get(did, {})
            sup_row = supply_staff_map.get(str(r.get("requested_by_supply") or ""))
            bud_row = budget_staff_map.get(str(r.get("reviewed_by_budget") or ""))
            tech_row = tech_map.get(str(pr.get("requested_by") or ""))
            rep_row = user_map.get(str(ticket.get("reporter_id") or ""))
            asset_row = asset_map.get(str(pr.get("asset_id") or ""))
            part_row = part_map.get(str(pr.get("spare_part_id") or ""))

            req_name = (
                format_display_name(sup_row["first_name"], sup_row.get("middle_name"), sup_row["last_name"])
                if sup_row
                else "Supply Office"
            )
            rev_name = (
                format_display_name(bud_row["first_name"], bud_row.get("middle_name"), bud_row["last_name"])
                if bud_row
                else None
            )
            maint_name = (
                format_display_name(tech_row["first_name"], tech_row.get("middle_name"), tech_row["last_name"])
                if tech_row
                else None
            )
            reporter_name = (
                format_display_name(rep_row["first_name"], rep_row.get("middle_name"), rep_row["last_name"])
                if rep_row
                else None
            )
            ticket_cat_id = (
                int(ticket["category_id"])
                if ticket.get("category_id")
                else (int(pr["category_id"]) if is_direct and pr.get("category_id") else None)
            )
            ticket_cat_name = cat_map.get(ticket_cat_id, {}).get("name") if ticket_cat_id else None
            ticket_photo_path = str(ticket["photo_url"]) if ticket.get("photo_url") else None
            warranty_exp = (
                str(asset_row["warranty_expires_at"])[:10]
                if asset_row and asset_row.get("warranty_expires_at")
                else None
            )
            alloc_amt, comm_amt, rem = dept_budget_by_year.get((did, fy), (0.0, 0.0, 0.0))

            req_items.append(
                BudgetRequestResponse(
                    id=str(r["id"]),
                    budget_code=r["budget_code"],
                    parts_request_id=str(r["parts_request_id"]),
                    request_code=pr.get("request_code", "PR-REQ"),
                    is_direct_request=is_direct,
                    ticket_id=tid,
                    ticket_code="Direct Stock Request" if is_direct else ticket.get("ticket_code", "EVSU-TICKET"),
                    item_name=pr.get("item_name", "Requested Item"),
                    quantity=int(pr.get("quantity") or 1),
                    request_type=pr.get("request_type", "spare_part"),
                    department_id=did,
                    department_code=dept.get("code", "DEPT"),
                    department_name=dept.get("name", f"Dept #{did}"),
                    fiscal_year=fy,
                    estimated_cost=round(float(r["estimated_cost"]), 2),
                    approved_amount=(
                        round(float(r["approved_amount"]), 2)
                        if r.get("approved_amount") is not None
                        else None
                    ),
                    department_remaining_budget=rem,
                    quotation_notes=r["quotation_notes"],
                    status=r["status"],
                    requested_by_name=req_name,
                    reviewed_by_name=rev_name,
                    order_reference=r.get("order_reference"),
                    expected_delivery_date=r.get("expected_delivery_date"),
                    budget_remarks=r.get("budget_remarks"),
                    reviewed_at=str(r["reviewed_at"]) if r.get("reviewed_at") else None,
                    created_at=str(r.get("created_at") or ""),
                    ticket_asset=pr.get("item_name") if is_direct else ticket.get("asset"),
                    ticket_building="Supply Office" if is_direct else ticket.get("building"),
                    ticket_room="Stockroom" if is_direct else ticket.get("room"),
                    ticket_category_name=ticket_cat_name,
                    ticket_description=ticket.get("description"),
                    ticket_photo_url=signed_photo_map.get(ticket_photo_path) if ticket_photo_path else None,
                    ticket_created_at=str(ticket["created_at"]) if ticket.get("created_at") else None,
                    reporter_name=reporter_name,
                    reporter_school_id=rep_row.get("school_id") if rep_row else None,
                    reporter_email=rep_row.get("email") if rep_row else None,
                    maintenance_requester_name=maint_name,
                    maintenance_requester_email=tech_row.get("email") if tech_row else None,
                    maintenance_requester_department=tech_row.get("department") if tech_row else None,
                    justification=pr.get("justification"),
                    parts_request_status=pr.get("status"),
                    supply_remarks=pr.get("supply_remarks"),
                    asset_tag=asset_row.get("asset_tag") if asset_row else None,
                    warranty_status=compute_warranty_status(warranty_exp),
                    warranty_expires_at=warranty_exp,
                    spare_part_name=part_row.get("name") if part_row else None,
                    spare_part_stock=int(part_row["quantity_on_hand"]) if part_row else None,
                    department_allocated_budget=alloc_amt,
                    department_committed_budget=comm_amt,
                    requested_by_email=sup_row.get("email") if sup_row else None,
                )
            )
        return req_items

    async def upsert_department_budget(
        self,
        budget_actor: ActorProfileResponse,
        payload: DepartmentBudgetUpsertRequest,
        *,
        ip_address: str | None = None,
    ) -> DepartmentBudgetResponse:
        is_new_dept = False
        if payload.department_id is not None:
            dept = await self._budget.get_department_by_id(payload.department_id)
            if not dept:
                raise NotFoundError("Department not found.", code="DEPARTMENT_NOT_FOUND")
        else:
            assert payload.department_name is not None
            all_depts = await self._budget.list_departments()
            target = payload.department_name.strip().lower()
            dept = next(
                (
                    d
                    for d in all_depts
                    if str(d.get("name", "")).strip().lower() == target
                    or str(d.get("code", "")).strip().lower() == target
                ),
                None,
            )
            if dept:
                if not dept.get("is_active", True):
                    dept = await self._budget.update_department(int(dept["id"]), {"is_active": True}) or dept
            else:
                existing_codes = {str(d.get("code", "")).strip().upper() for d in all_depts}
                code = _generate_department_code(payload.department_name, existing_codes)
                dept = await self._budget.create_department(code=code, name=payload.department_name)
                is_new_dept = True

        dept_id = int(dept["id"])
        alloc = round(float(payload.allocated_amount), 2)
        existing = (
            None
            if is_new_dept
            else await self._budget.get_budget_for_dept_year(dept_id, payload.fiscal_year)
        )
        if existing:
            committed = round(float(existing.get("committed_amount") or 0), 2)
            if alloc < committed:
                raise ValidationError(
                    f"Allocated budget (PHP {alloc:,.2f}) cannot be less than already committed amount (PHP {committed:,.2f}).",
                    code="BUDGET_BELOW_COMMITTED",
                )
            row = await self._budget.update_budget(int(existing["id"]), {"allocated_amount": alloc})
        else:
            row = await self._budget.create_budget(
                department_id=dept_id,
                fiscal_year=payload.fiscal_year,
                allocated_amount=alloc,
            )

        audit_coros = [
            self._audit.record(
                actor_id=budget_actor.id,
                actor_role="budget_office",
                action="DEPARTMENT_BUDGET_UPDATED",
                entity_type="department_budget",
                entity_id=str(row["id"]) if row else str(dept_id),
                metadata={
                    "department": dept["name"],
                    "fiscal_year": payload.fiscal_year,
                    "allocated_amount": alloc,
                },
                ip_address=ip_address,
            ),
        ]
        if is_new_dept:
            audit_coros.append(
                self._audit.record(
                    actor_id=budget_actor.id,
                    actor_role="budget_office",
                    action="DEPARTMENT_CREATED",
                    entity_type="department",
                    entity_id=str(dept["id"]),
                    metadata={"code": dept["code"], "name": dept["name"]},
                    ip_address=ip_address,
                )
            )
        await asyncio.gather(*audit_coros)
        return self._to_budget_row(dept, row, payload.fiscal_year)

    async def _notify_approval_emails(
        self,
        *,
        budget_code: str,
        item_name: str,
        quantity: int,
        approved_amount: float,
        budget_remarks: str | None,
    ) -> None:
        supply_staff = await self._offices.list_active("supply_office")
        if not supply_staff:
            return
        portal_url = f"{self._settings.frontend_base_url}/supply-office/login.html"
        details: list[tuple[str, str]] = [
            ("Budget Code", budget_code),
            ("Item", f"{quantity}x {item_name}"),
            ("Approved Amount", f"PHP {approved_amount:,.2f}"),
        ]
        if budget_remarks:
            details.append(("Budget Remarks", budget_remarks))
        await asyncio.gather(
            *(
                self._email.send(
                    build_procurement_alert_email(
                        to_email=member["email"],
                        first_name=member["first_name"],
                        subject_title=f"Budget Approved — Ready to Order: {budget_code}",
                        intro_text="Budget Office approved the request. Please place the order in the Supply Office portal:",
                        details=details,
                        portal_url=portal_url,
                        button_label="Place Order in Supply Portal",
                        accent_hex="#0F4C81",
                    )
                )
                for member in supply_staff
            ),
            return_exceptions=True,
        )

    async def _notify_rejection_emails(
        self,
        *,
        budget_code: str,
        request_code: str,
        item_name: str,
        reason: str,
        ticket_code: str,
        tech_id: str,
    ) -> None:
        supply_staff, tech = await asyncio.gather(
            self._offices.list_active("supply_office"),
            self._maintenance.get_by_id(tech_id) if tech_id else asyncio.sleep(0, result=None),
        )
        coros = [
            self._email.send(
                build_procurement_alert_email(
                    to_email=member["email"],
                    first_name=member["first_name"],
                    subject_title=f"Budget Request Declined: {budget_code}",
                    intro_text="Budget Office declined this procurement request (ticket remains On Hold):",
                    details=[
                        ("Budget Code", budget_code),
                        ("Item", item_name),
                        ("Reason", reason),
                    ],
                    portal_url=f"{self._settings.frontend_base_url}/supply-office/login.html",
                    button_label="Open Supply Office Portal",
                    accent_hex="#991B1B",
                )
            )
            for member in supply_staff
        ]
        if tech and tech.get("is_active", True):
            coros.append(
                self._email.send(
                    build_procurement_alert_email(
                        to_email=tech["email"],
                        first_name=tech["first_name"],
                        subject_title=f"Parts Budget Declined: {request_code}",
                        intro_text="Budget Office declined funding for your requested part/replacement. Your ticket remains On Hold:",
                        details=[
                            ("Ticket", ticket_code),
                            ("Item", item_name),
                            ("Reason", reason),
                        ],
                        portal_url=f"{self._settings.frontend_base_url}/maintenance/login.html",
                        button_label="Open Maintenance Portal",
                        accent_hex="#1E6B37",
                    )
                )
            )
        if coros:
            await asyncio.gather(*coros, return_exceptions=True)

    async def approve_request(
        self,
        budget_actor: ActorProfileResponse,
        budget_request_id: str,
        payload: BudgetApproveRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> BudgetRequestResponse:
        b_req = await self._budget.get_budget_request_enriched(budget_request_id)
        if not b_req:
            raise NotFoundError("Budget request not found.", code="BUDGET_REQUEST_NOT_FOUND")
        if b_req.get("status") != "pending":
            raise ValidationError(
                f"Cannot approve budget request from status '{b_req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        dept_id = int(b_req["department_id"])
        fy = int(b_req["fiscal_year"])
        amount = round(float(b_req["estimated_cost"]), 2)
        parts_req_id = str(b_req["parts_request_id"])
        emb_pr = b_req.get("parts_requests") if isinstance(b_req.get("parts_requests"), dict) else None

        budget_row, dept, pr_row, cat_map = await asyncio.gather(
            self._budget.get_budget_for_dept_year(dept_id, fy),
            self._budget.get_department_by_id(dept_id),
            asyncio.sleep(0, result=emb_pr) if emb_pr else self._supply.get_parts_request_by_id(parts_req_id),
            self._categories.list_all_map() if self._categories else asyncio.sleep(0, result={}),
        )
        if not budget_row:
            raise ValidationError(
                f"No fiscal year {fy} asset budget allocation exists for this department.",
                code="INSUFFICIENT_DEPARTMENT_BUDGET",
            )
        committed_row = await self._budget.commit_budget_atomic(
            int(budget_row["id"]),
            amount,
            current_row=budget_row,
        )
        if not committed_row:
            rem = round(max(0.0, float(budget_row["allocated_amount"]) - float(budget_row["committed_amount"])), 2)
            raise ValidationError(
                f"Insufficient remaining department budget (Remaining: PHP {rem:,.2f}, Required: PHP {amount:,.2f}).",
                code="INSUFFICIENT_DEPARTMENT_BUDGET",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        ticket_id = str(pr_row.get("ticket_id") or "") if pr_row else ""
        emb_ticket = pr_row.get("tickets") if (pr_row and isinstance(pr_row.get("tickets"), dict)) else None
        ticket = emb_ticket

        updated_b_req, parts_req, fetched_ticket, _, _ = await asyncio.gather(
            self._budget.update_budget_request(
                budget_request_id,
                {
                    "status": "approved",
                    "approved_amount": amount,
                    "budget_remarks": payload.budget_remarks,
                    "reviewed_by_budget": budget_actor.id,
                    "reviewed_at": now_iso,
                },
            ),
            self._supply.update_parts_request(parts_req_id, {"status": "budget_approved"}),
            (
                self._tickets.get_by_id(ticket_id)
                if (ticket_id and not ticket)
                else asyncio.sleep(0, result=ticket)
            ),
            (
                self._tickets.add_ticket_update(
                    ticket_id=ticket_id,
                    actor_id=budget_actor.id,
                    actor_role="budget_office",
                    old_status=ticket.get("status") if ticket else "on_hold",
                    new_status=ticket.get("status") if ticket else "on_hold",
                    remarks=(
                        f"Budget Office approved PHP {amount:,.2f} for {(pr_row or {}).get('item_name', 'item')} "
                        f"({b_req['budget_code']}) — Supply Office can now place the order."
                    ),
                )
                if ticket_id
                else asyncio.sleep(0)
            ),
            self._audit.record(
                actor_id=budget_actor.id,
                actor_role="budget_office",
                action="BUDGET_REQUEST_APPROVED",
                entity_type="budget_request",
                entity_id=budget_request_id,
                metadata={
                    "budget_code": b_req["budget_code"],
                    "department": dept["name"] if dept else str(dept_id),
                    "approved_amount": amount,
                },
                ip_address=ip_address,
            ),
        )
        ticket = fetched_ticket or ticket
        final_pr = {**(pr_row or {}), **(parts_req or {})}
        final_b_req = {
            **b_req,
            **(
                updated_b_req
                or {
                    "status": "approved",
                    "approved_amount": amount,
                    "budget_remarks": payload.budget_remarks,
                    "reviewed_by_budget": budget_actor.id,
                    "reviewed_at": now_iso,
                }
            ),
        }
        alloc_amt = round(float(committed_row.get("allocated_amount") or 0), 2)
        comm_amt = round(float(committed_row.get("committed_amount") or 0), 2)
        rem_amt = round(max(0.0, alloc_amt - comm_amt), 2)
        actor_row = {
            "id": budget_actor.id,
            "first_name": budget_actor.first_name,
            "middle_name": budget_actor.middle_name,
            "last_name": budget_actor.last_name,
            "email": budget_actor.email,
        }

        enriched = await self._enrich_budget_requests(
            [final_b_req],
            dept_map={dept_id: dept} if dept else {},
            dept_budget_by_year={(dept_id, fy): (alloc_amt, comm_amt, rem_amt)},
            prefetched_parts={parts_req_id: final_pr} if final_pr else {},
            prefetched_tickets={ticket_id: ticket} if ticket else None,
            prefetched_budget_staff={budget_actor.id: actor_row},
            prefetched_categories=cat_map,
        )

        notify_kwargs = {
            "budget_code": b_req["budget_code"],
            "item_name": final_pr.get("item_name", "Item"),
            "quantity": int(final_pr.get("quantity") or 1),
            "approved_amount": amount,
            "budget_remarks": payload.budget_remarks,
        }
        if background_tasks is not None:
            background_tasks.add_task(self._notify_approval_emails, **notify_kwargs)
        else:
            await self._notify_approval_emails(**notify_kwargs)

        if not enriched:
            raise NotFoundError("Budget request not found after update.")
        return enriched[0]

    async def reject_request(
        self,
        budget_actor: ActorProfileResponse,
        budget_request_id: str,
        payload: BudgetRejectRequest,
        *,
        ip_address: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> BudgetRequestResponse:
        b_req = await self._budget.get_budget_request_enriched(budget_request_id)
        if not b_req:
            raise NotFoundError("Budget request not found.", code="BUDGET_REQUEST_NOT_FOUND")
        if b_req.get("status") != "pending":
            raise ValidationError(
                f"Cannot decline budget request from status '{b_req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        dept_id = int(b_req["department_id"])
        fy = int(b_req["fiscal_year"])
        parts_req_id = str(b_req["parts_request_id"])
        emb_pr = b_req.get("parts_requests") if isinstance(b_req.get("parts_requests"), dict) else None
        emb_ticket = emb_pr.get("tickets") if (emb_pr and isinstance(emb_pr.get("tickets"), dict)) else None
        ticket_id = str(emb_pr.get("ticket_id") or "") if emb_pr else ""

        updated_b_req, parts_req, dept, yr_row = await asyncio.gather(
            self._budget.update_budget_request(
                budget_request_id,
                {
                    "status": "rejected",
                    "budget_remarks": payload.budget_remarks,
                    "reviewed_by_budget": budget_actor.id,
                    "reviewed_at": now_iso,
                },
            ),
            self._supply.update_parts_request(parts_req_id, {"status": "budget_rejected"}),
            self._budget.get_department_by_id(dept_id),
            self._budget.get_budget_for_dept_year(dept_id, fy),
        )
        pr_row = {**(emb_pr or {}), **(parts_req or {})}
        if not pr_row:
            pr_row = await self._supply.get_parts_request_by_id(parts_req_id) or {}
        ticket_id = str(pr_row.get("ticket_id") or "")
        ticket = emb_ticket or (await self._tickets.get_by_id(ticket_id) if ticket_id else None)
        final_b_req = {
            **b_req,
            **(
                updated_b_req
                or {
                    "status": "rejected",
                    "budget_remarks": payload.budget_remarks,
                    "reviewed_by_budget": budget_actor.id,
                    "reviewed_at": now_iso,
                }
            ),
        }
        if yr_row:
            alloc_amt = round(float(yr_row.get("allocated_amount") or 0), 2)
            comm_amt = round(float(yr_row.get("committed_amount") or 0), 2)
            budget_triple = (alloc_amt, comm_amt, round(max(0.0, alloc_amt - comm_amt), 2))
        else:
            budget_triple = (0.0, 0.0, 0.0)
        actor_row = {
            "id": budget_actor.id,
            "first_name": budget_actor.first_name,
            "middle_name": budget_actor.middle_name,
            "last_name": budget_actor.last_name,
            "email": budget_actor.email,
        }

        _, _, enriched = await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=budget_actor.id,
                actor_role="budget_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=(
                    f"Budget Office declined {b_req['budget_code']}: {payload.budget_remarks} "
                    "(ticket remains On Hold)."
                ),
            )
            if ticket_id
            else asyncio.sleep(0),
            self._audit.record(
                actor_id=budget_actor.id,
                actor_role="budget_office",
                action="BUDGET_REQUEST_REJECTED",
                entity_type="budget_request",
                entity_id=budget_request_id,
                metadata={
                    "budget_code": b_req["budget_code"],
                    "department": dept["name"] if dept else str(dept_id),
                    "reason": payload.budget_remarks,
                },
                ip_address=ip_address,
            ),
            self._enrich_budget_requests(
                [final_b_req],
                dept_map={dept_id: dept} if dept else {},
                dept_budget_by_year={(dept_id, fy): budget_triple},
                prefetched_parts={parts_req_id: pr_row} if pr_row else {},
                prefetched_tickets={ticket_id: ticket} if ticket else None,
                prefetched_budget_staff={budget_actor.id: actor_row},
            ),
        )

        notify_kwargs = {
            "budget_code": b_req["budget_code"],
            "request_code": pr_row.get("request_code", b_req["budget_code"]),
            "item_name": pr_row.get("item_name", "Item"),
            "reason": payload.budget_remarks,
            "ticket_code": ticket["ticket_code"] if ticket else ticket_id,
            "tech_id": str(pr_row.get("requested_by") or ""),
        }
        if background_tasks is not None:
            background_tasks.add_task(self._notify_rejection_emails, **notify_kwargs)
        else:
            await self._notify_rejection_emails(**notify_kwargs)

        if not enriched:
            raise NotFoundError("Budget request not found after update.")
        return enriched[0]

    async def update_profile(
        self,
        actor: ActorProfileResponse,
        payload: OfficeProfileUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        updated = await self._offices.update_personnel(
            "budget_office",
            actor.id,
            {"phone_number": payload.phone_number},
        )
        if not updated:
            raise NotFoundError("Budget Office personnel record not found.")
        await self._audit.record(
            actor_id=actor.id,
            actor_role="budget_office",
            action="OFFICE_PROFILE_UPDATED",
            entity_type="budget_office",
            entity_id=actor.id,
            metadata={"has_phone": bool(payload.phone_number)},
            ip_address=ip_address,
        )
        return ActorProfileResponse(
            id=str(updated["id"]),
            role="budget_office",
            email=updated["email"],
            first_name=updated["first_name"],
            middle_name=updated.get("middle_name"),
            last_name=updated["last_name"],
            phone_number=updated.get("phone_number"),
            is_active=bool(updated.get("is_active", True)),
        )

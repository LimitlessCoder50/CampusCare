"""Budget Office business logic: department asset budgets, approval & ordering, and declines."""

import asyncio
from datetime import datetime, timezone
from typing import Any

from app.core.config import Settings
from app.core.exceptions import NotFoundError, ValidationError
from app.providers.email.base import EmailProvider
from app.providers.email.templates import build_procurement_alert_email
from app.repositories.budget_repo import BudgetRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.office_repo import OfficeRepository
from app.repositories.supply_repo import SupplyRepository
from app.repositories.ticket_repo import TicketRepository
from app.schemas.auth import ActorProfileResponse
from app.schemas.budget import (
    BudgetApproveOrderRequest,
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
    ) -> None:
        self._settings = settings
        self._budget = budget_repo
        self._supply = supply_repo
        self._tickets = ticket_repo
        self._offices = office_repo
        self._maintenance = maintenance_repo
        self._email = email_provider
        self._audit = audit_service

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
        depts, budgets, all_reqs = await asyncio.gather(
            self._budget.list_departments(),
            self._budget.list_budgets(fiscal_year=target_year),
            self._budget.list_budget_requests(),
        )
        dept_map = {int(d["id"]): d for d in depts}
        budget_by_dept = {int(b["department_id"]): b for b in budgets}

        dept_budget_items = [
            self._to_budget_row(d, budget_by_dept.get(int(d["id"])), target_year)
            for d in depts
            if d.get("is_active", True) or int(d["id"]) in budget_by_dept
        ]
        remaining_by_dept_year: dict[tuple[int, int], float] = {}
        for b in budgets:
            alloc = float(b.get("allocated_amount") or 0)
            comm = float(b.get("committed_amount") or 0)
            remaining_by_dept_year[(int(b["department_id"]), int(b["fiscal_year"]))] = round(
                max(0.0, alloc - comm), 2
            )

        filtered_reqs = (
            [r for r in all_reqs if r.get("status") == status]
            if status and status != "all"
            else all_reqs
        )
        parts_ids = [str(r["parts_request_id"]) for r in filtered_reqs if r.get("parts_request_id")]
        supply_ids = [str(r["requested_by_supply"]) for r in filtered_reqs if r.get("requested_by_supply")]
        budget_ids = [str(r["reviewed_by_budget"]) for r in filtered_reqs if r.get("reviewed_by_budget")]

        parts_map, supply_staff_map, budget_staff_map = await asyncio.gather(
            self._supply.list_parts_requests_by_ids(parts_ids),
            self._offices.get_by_ids("supply_office", supply_ids),
            self._offices.get_by_ids("budget_office", budget_ids),
        )
        ticket_ids = [str(p["ticket_id"]) for p in parts_map.values() if p.get("ticket_id")]
        tickets_list = (
            await self._tickets.list_by_ids(ticket_ids)
            if hasattr(self._tickets, "list_by_ids")
            else [t for t in await asyncio.gather(*(self._tickets.get_by_id(tid) for tid in dict.fromkeys(ticket_ids))) if t]
        )
        ticket_map = {str(t["id"]): t for t in tickets_list}

        req_items: list[BudgetRequestResponse] = []
        for r in filtered_reqs:
            pr = parts_map.get(str(r["parts_request_id"]), {})
            tid = str(pr.get("ticket_id") or "")
            ticket = ticket_map.get(tid, {})
            did = int(r["department_id"])
            fy = int(r["fiscal_year"])
            dept = dept_map.get(did, {})
            sup_row = supply_staff_map.get(str(r.get("requested_by_supply") or ""))
            bud_row = budget_staff_map.get(str(r.get("reviewed_by_budget") or ""))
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

            # Look up exact year remaining budget if different from selected dashboard year
            rem = remaining_by_dept_year.get((did, fy))
            if rem is None:
                yr_row = await self._budget.get_budget_for_dept_year(did, fy)
                rem = (
                    round(max(0.0, float(yr_row["allocated_amount"]) - float(yr_row["committed_amount"])), 2)
                    if yr_row
                    else 0.0
                )
                remaining_by_dept_year[(did, fy)] = rem

            req_items.append(
                BudgetRequestResponse(
                    id=str(r["id"]),
                    budget_code=r["budget_code"],
                    parts_request_id=str(r["parts_request_id"]),
                    request_code=pr.get("request_code", "PR-REQ"),
                    ticket_id=tid,
                    ticket_code=ticket.get("ticket_code", "EVSU-TICKET"),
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
                )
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
            approved_ordered_count=sum(1 for r in all_reqs if r.get("status") == "approved_ordered"),
            rejected_count=sum(1 for r in all_reqs if r.get("status") == "rejected"),
        )
        return BudgetDashboardResponse(
            fiscal_year=target_year,
            kpis=kpis,
            budgets=dept_budget_items,
            requests=req_items,
        )

    async def upsert_department_budget(
        self,
        budget_actor: ActorProfileResponse,
        payload: DepartmentBudgetUpsertRequest,
        *,
        ip_address: str | None = None,
    ) -> DepartmentBudgetResponse:
        dept = await self._budget.get_department_by_id(payload.department_id)
        if not dept:
            raise NotFoundError("Department not found.", code="DEPARTMENT_NOT_FOUND")

        alloc = round(float(payload.allocated_amount), 2)
        existing = await self._budget.get_budget_for_dept_year(payload.department_id, payload.fiscal_year)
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
                department_id=payload.department_id,
                fiscal_year=payload.fiscal_year,
                allocated_amount=alloc,
            )

        await self._audit.record(
            actor_id=budget_actor.id,
            actor_role="budget_office",
            action="DEPARTMENT_BUDGET_UPDATED",
            entity_type="department_budget",
            entity_id=str(row["id"]) if row else str(payload.department_id),
            metadata={
                "department": dept["name"],
                "fiscal_year": payload.fiscal_year,
                "allocated_amount": alloc,
            },
            ip_address=ip_address,
        )
        return self._to_budget_row(dept, row, payload.fiscal_year)

    async def approve_and_order(
        self,
        budget_actor: ActorProfileResponse,
        budget_request_id: str,
        payload: BudgetApproveOrderRequest,
        *,
        ip_address: str | None = None,
    ) -> BudgetRequestResponse:
        b_req = await self._budget.get_budget_request_by_id(budget_request_id)
        if not b_req:
            raise NotFoundError("Budget request not found.", code="BUDGET_REQUEST_NOT_FOUND")
        if b_req.get("status") != "pending":
            raise ValidationError(
                f"Cannot approve budget request from status '{b_req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        dept_id = int(b_req["department_id"])
        fy = int(b_req["fiscal_year"])
        amount = round(
            float(payload.approved_amount if payload.approved_amount is not None else b_req["estimated_cost"]),
            2,
        )

        budget_row = await self._budget.get_budget_for_dept_year(dept_id, fy)
        if not budget_row:
            raise ValidationError(
                f"No fiscal year {fy} asset budget allocation exists for this department.",
                code="INSUFFICIENT_DEPARTMENT_BUDGET",
            )
        committed_ok = await self._budget.commit_budget_atomic(int(budget_row["id"]), amount)
        if not committed_ok:
            rem = round(max(0.0, float(budget_row["allocated_amount"]) - float(budget_row["committed_amount"])), 2)
            raise ValidationError(
                f"Insufficient remaining department budget (Remaining: PHP {rem:,.2f}, Required: PHP {amount:,.2f}).",
                code="INSUFFICIENT_DEPARTMENT_BUDGET",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        await self._budget.update_budget_request(
            budget_request_id,
            {
                "status": "approved_ordered",
                "approved_amount": amount,
                "order_reference": payload.order_reference,
                "expected_delivery_date": payload.expected_delivery_date,
                "budget_remarks": payload.budget_remarks,
                "reviewed_by_budget": budget_actor.id,
                "reviewed_at": now_iso,
            },
        )
        parts_req = await self._supply.update_parts_request(
            str(b_req["parts_request_id"]),
            {"status": "ordered"},
        )
        pr_row = parts_req or await self._supply.get_parts_request_by_id(str(b_req["parts_request_id"])) or {}
        ticket_id = str(pr_row.get("ticket_id") or "")
        ticket = await self._tickets.get_by_id(ticket_id) if ticket_id else None
        dept = await self._budget.get_department_by_id(dept_id)

        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=budget_actor.id,
                actor_role="budget_office",
                old_status=ticket.get("status") if ticket else "on_hold",
                new_status=ticket.get("status") if ticket else "on_hold",
                remarks=(
                    f"Budget Office approved PHP {amount:,.2f} & ordered {pr_row.get('item_name', 'item')} "
                    f"(Ref: {payload.order_reference}) — Supply Office awaiting delivery."
                ),
            )
            if ticket_id
            else asyncio.sleep(0),
            self._audit.record(
                actor_id=budget_actor.id,
                actor_role="budget_office",
                action="BUDGET_REQUEST_APPROVED_ORDERED",
                entity_type="budget_request",
                entity_id=budget_request_id,
                metadata={
                    "budget_code": b_req["budget_code"],
                    "department": dept["name"] if dept else str(dept_id),
                    "approved_amount": amount,
                    "order_reference": payload.order_reference,
                },
                ip_address=ip_address,
            ),
        )

        # Notify active Supply Office staff that item is approved & ordered
        supply_staff = await self._offices.list_active("supply_office")
        portal_url = f"{self._settings.frontend_base_url}/supply-office/login.html"
        for member in supply_staff:
            try:
                await self._email.send(
                    build_procurement_alert_email(
                        to_email=member["email"],
                        first_name=member["first_name"],
                        subject_title=f"Budget Approved & Item Ordered: {b_req['budget_code']}",
                        intro_text="Budget Office approved the request and placed the order. Mark as Arrived once delivered:",
                        details=[
                            ("Budget Code", b_req["budget_code"]),
                            ("Item", f"{pr_row.get('quantity', 1)}x {pr_row.get('item_name', 'Item')}"),
                            ("Order Reference", payload.order_reference),
                            ("Approved Amount", f"PHP {amount:,.2f}"),
                        ],
                        portal_url=portal_url,
                        button_label="Track Delivery in Supply Portal",
                        accent_hex="#0F4C81",
                    )
                )
            except Exception:
                pass

        dash = await self.get_dashboard(fiscal_year=fy)
        match = next((r for r in dash.requests if r.id == budget_request_id), None)
        if not match:
            raise NotFoundError("Budget request not found after update.")
        return match

    async def reject_request(
        self,
        budget_actor: ActorProfileResponse,
        budget_request_id: str,
        payload: BudgetRejectRequest,
        *,
        ip_address: str | None = None,
    ) -> BudgetRequestResponse:
        b_req = await self._budget.get_budget_request_by_id(budget_request_id)
        if not b_req:
            raise NotFoundError("Budget request not found.", code="BUDGET_REQUEST_NOT_FOUND")
        if b_req.get("status") != "pending":
            raise ValidationError(
                f"Cannot decline budget request from status '{b_req.get('status')}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        await self._budget.update_budget_request(
            budget_request_id,
            {
                "status": "rejected",
                "budget_remarks": payload.budget_remarks,
                "reviewed_by_budget": budget_actor.id,
                "reviewed_at": now_iso,
            },
        )
        parts_req = await self._supply.update_parts_request(
            str(b_req["parts_request_id"]),
            {"status": "budget_rejected"},
        )
        pr_row = parts_req or await self._supply.get_parts_request_by_id(str(b_req["parts_request_id"])) or {}
        ticket_id = str(pr_row.get("ticket_id") or "")
        ticket = await self._tickets.get_by_id(ticket_id) if ticket_id else None
        dept = await self._budget.get_department_by_id(int(b_req["department_id"]))

        await asyncio.gather(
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
                    "department": dept["name"] if dept else str(b_req["department_id"]),
                    "reason": payload.budget_remarks,
                },
                ip_address=ip_address,
            ),
        )

        # Notify Supply Office and assigned Maintenance technician
        supply_staff = await self._offices.list_active("supply_office")
        for member in supply_staff:
            try:
                await self._email.send(
                    build_procurement_alert_email(
                        to_email=member["email"],
                        first_name=member["first_name"],
                        subject_title=f"Budget Request Declined: {b_req['budget_code']}",
                        intro_text="Budget Office declined this procurement request (ticket remains On Hold):",
                        details=[
                            ("Budget Code", b_req["budget_code"]),
                            ("Item", pr_row.get("item_name", "Item")),
                            ("Reason", payload.budget_remarks),
                        ],
                        portal_url=f"{self._settings.frontend_base_url}/supply-office/login.html",
                        button_label="Open Supply Office Portal",
                        accent_hex="#991B1B",
                    )
                )
            except Exception:
                pass

        tech_id = str(pr_row.get("requested_by") or "")
        if tech_id:
            tech = await self._maintenance.get_by_id(tech_id)
            if tech and tech.get("is_active", True):
                try:
                    await self._email.send(
                        build_procurement_alert_email(
                            to_email=tech["email"],
                            first_name=tech["first_name"],
                            subject_title=f"Parts Budget Declined: {pr_row.get('request_code', b_req['budget_code'])}",
                            intro_text="Budget Office declined funding for your requested part/replacement. Your ticket remains On Hold:",
                            details=[
                                ("Ticket", ticket["ticket_code"] if ticket else ticket_id),
                                ("Item", pr_row.get("item_name", "Item")),
                                ("Reason", payload.budget_remarks),
                            ],
                            portal_url=f"{self._settings.frontend_base_url}/maintenance/login.html",
                            button_label="Open Maintenance Portal",
                            accent_hex="#1E6B37",
                        )
                    )
                except Exception:
                    pass

        dash = await self.get_dashboard(fiscal_year=int(b_req["fiscal_year"]))
        match = next((r for r in dash.requests if r.id == budget_request_id), None)
        if not match:
            raise NotFoundError("Budget request not found after update.")
        return match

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

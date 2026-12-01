"""Maintenance personnel business logic: specialty queue, atomic claim, repair progress & profile."""

import asyncio
from datetime import datetime, timezone
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.providers.storage.base import StorageProvider
from app.repositories.budget_repo import BudgetRepository
from app.repositories.category_repo import CategoryRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.supply_repo import SupplyRepository
from app.repositories.ticket_repo import TicketRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import ActorProfileResponse, CategoryBadge
from app.schemas.common import format_display_name
from app.schemas.maintenance import (
    MaintenanceAlertItem,
    MaintenanceAvailabilityResponse,
    MaintenanceDashboardStats,
    MaintenanceProfileUpdateRequest,
    MaintenanceQueueResponse,
    MaintenanceScope,
    MaintenanceTargetStatus,
    MaintenanceTicketDetail,
    MaintenanceTicketSummary,
    ReadyToClaimItem,
)
from app.schemas.supply import PartsRequestSummary
from app.schemas.ticket import TicketUpdateItem
from app.services.audit_service import AuditService
from app.services.ticket_service import auto_confirm_overdue_rows

_PROCUREMENT_LABELS: dict[str, str] = {
    "pending_supply": "Awaiting Supply",
    "awaiting_budget": "Awaiting Budget",
    "budget_approved": "Budget Approved — Ready to Order",
    "ordered": "Ordered — Awaiting Arrival",
    "arrived": "Arrived at Supply",
    "issued": "Ready to Claim",
    "claimed": "Claimed by Maintenance",
    "supply_rejected": "Declined by Supply",
    "budget_rejected": "Budget Declined",
}


class MaintenanceService:
    """Orchestrates technician ticket claiming, repairs, duty status, and contact updates."""

    def __init__(
        self,
        *,
        settings: Settings,
        ticket_repo: TicketRepository,
        maintenance_repo: MaintenanceRepository,
        user_repo: UserRepository,
        category_repo: CategoryRepository,
        storage: StorageProvider,
        audit_service: AuditService,
        supply_repo: SupplyRepository | None = None,
        budget_repo: BudgetRepository | None = None,
    ) -> None:
        self._settings = settings
        self._tickets = ticket_repo
        self._maintenance = maintenance_repo
        self._users = user_repo
        self._categories = category_repo
        self._storage = storage
        self._audit = audit_service
        self._supply = supply_repo
        self._budget = budget_repo

    # ── Helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _specialty_ids(personnel: ActorProfileResponse) -> set[int]:
        return {int(spec.id) for spec in personnel.specialties}

    @staticmethod
    def _extract_reopen_info(updates: list[dict[str, Any]]) -> tuple[bool, str | None, str | None]:
        """Return (is_reopened, clean_reason, reopened_at) from the latest user reopen update."""
        latest_reopen: dict[str, Any] | None = None
        for u in updates:
            if u.get("old_status") == "resolved" and u.get("new_status") == "pending":
                if latest_reopen is None or str(u.get("created_at") or "") >= str(latest_reopen.get("created_at") or ""):
                    latest_reopen = u
        if not latest_reopen:
            return False, None, None
        raw_remarks = str(latest_reopen.get("remarks") or "").strip()
        prefix = "Reopened by reporter:"
        if raw_remarks.startswith(prefix):
            raw_remarks = raw_remarks[len(prefix):].strip()
        return (
            True,
            raw_remarks or "Reopened by reporter.",
            str(latest_reopen.get("created_at") or "") or None,
        )

    def _build_summary_sync(
        self,
        row: dict[str, Any],
        *,
        personnel: ActorProfileResponse,
        specialty_ids: set[int],
        cat_map: dict[int, dict[str, Any]],
        user_map: dict[str, dict[str, Any]],
        tech_map: dict[str, dict[str, Any]],
        reopen_info: tuple[bool, str | None, str | None] = (False, None, None),
        photo_url: str | None = None,
        res_photo_url: str | None = None,
        procurement_status: str | None = None,
    ) -> MaintenanceTicketSummary:
        cat_id = int(row["category_id"])
        cat_name = cat_map.get(cat_id, {}).get("name", "General")
        reporter_row = user_map.get(str(row["reporter_id"]))
        if reporter_row:
            reporter_name = format_display_name(
                reporter_row["first_name"],
                reporter_row.get("middle_name"),
                reporter_row["last_name"],
            )
            reporter_school_id = reporter_row.get("school_id")
        else:
            reporter_name = "Campus User"
            reporter_school_id = None

        assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None
        if not assigned_to:
            assigned_to_name = None
        elif assigned_to == personnel.id:
            assigned_to_name = personnel.display_name
        else:
            tech_row = tech_map.get(assigned_to)
            assigned_to_name = (
                format_display_name(tech_row["first_name"], tech_row.get("middle_name"), tech_row["last_name"])
                if tech_row
                else None
            )

        is_claimed_by_me = assigned_to == personnel.id
        can_claim = (
            bool(personnel.is_available)
            and row.get("status") == "pending"
            and (assigned_to is None or is_claimed_by_me)
            and cat_id in specialty_ids
        )
        is_reopened, reopen_reason, reopened_at = reopen_info

        return MaintenanceTicketSummary(
            id=str(row["id"]),
            ticket_code=row["ticket_code"],
            category_id=cat_id,
            category_name=cat_name,
            building=row["building"],
            room=row["room"],
            asset=row["asset"],
            description=row["description"],
            status=row["status"],
            photo_url=photo_url,
            resolution_photo_url=res_photo_url,
            resolution_notes=row.get("resolution_notes"),
            reporter_rating=row.get("reporter_rating"),
            assigned_to=assigned_to,
            assigned_to_name=assigned_to_name,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            resolved_at=str(row["resolved_at"]) if row.get("resolved_at") else None,
            reporter_name=reporter_name,
            reporter_school_id=reporter_school_id,
            is_claimed_by_me=is_claimed_by_me,
            can_claim=can_claim,
            is_reopened=is_reopened,
            reopen_reason=reopen_reason,
            reopened_at=reopened_at,
            procurement_status=procurement_status,
            procurement_label=_PROCUREMENT_LABELS.get(procurement_status) if procurement_status else None,
        )

    async def get_supply_catalog(self) -> dict[str, Any]:
        if not self._supply or not self._budget:
            return {"parts": [], "assets": [], "departments": []}
        parts, assets, depts, cat_map, dept_map = await asyncio.gather(
            self._supply.list_parts(active_only=True),
            self._supply.list_assets(),
            self._budget.list_departments(active_only=True),
            self._categories.list_all_map(),
            self._budget.get_departments_map(),
        )
        return {
            "parts": [
                {
                    "id": str(p["id"]),
                    "sku": p["sku"],
                    "name": p["name"],
                    "category_id": int(p["category_id"]),
                    "category_name": cat_map.get(int(p["category_id"]), {}).get("name", "General"),
                    "quantity_on_hand": int(p.get("quantity_on_hand") or 0),
                    "unit": p.get("unit") or "pcs",
                }
                for p in parts
            ],
            "assets": [
                {
                    "id": str(a["id"]),
                    "asset_tag": a["asset_tag"],
                    "name": a["name"],
                    "department_id": int(a["department_id"]) if a.get("department_id") is not None else None,
                    "department_name": (
                        dept_map.get(int(a["department_id"]), {}).get("name", "")
                        if a.get("department_id") is not None
                        else "Supply Office (Unassigned)"
                    ),
                    "building": a.get("building"),
                    "room": a.get("room"),
                }
                for a in assets
                if a.get("status") != "retired"
            ],
            "departments": [
                {"id": int(d["id"]), "code": d["code"], "name": d["name"]}
                for d in depts
            ],
        }

    async def _build_detail(
        self,
        row: dict[str, Any],
        personnel: ActorProfileResponse,
    ) -> MaintenanceTicketDetail:
        assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None

        async def _load_tech() -> dict[str, Any] | None:
            if not assigned_to or assigned_to == personnel.id:
                return None
            return await self._maintenance.get_by_id(assigned_to)

        cat_map, user_map, raw_updates, photo_url, res_photo_url, tech_row, raw_parts_reqs = await asyncio.gather(
            self._categories.list_all_map(),
            self._users.list_by_ids([str(row["reporter_id"])]),
            self._tickets.list_ticket_updates(str(row["id"])),
            self._storage.get_signed_url(row.get("photo_url")),
            self._storage.get_signed_url(row.get("resolution_photo_url")),
            _load_tech(),
            self._supply.list_parts_requests_by_ticket_ids([str(row["id"])])
            if self._supply
            else asyncio.sleep(0, result=[]),
        )
        tech_map = {assigned_to: tech_row} if (assigned_to and tech_row) else {}
        reopen_info = self._extract_reopen_info(raw_updates)
        latest_proc = (
            raw_parts_reqs[0].get("status")
            if raw_parts_reqs and row.get("status") in ("in_progress", "on_hold")
            else None
        )
        summary = self._build_summary_sync(
            row,
            personnel=personnel,
            specialty_ids=self._specialty_ids(personnel),
            cat_map=cat_map,
            user_map=user_map,
            tech_map=tech_map,
            reopen_info=reopen_info,
            photo_url=photo_url,
            res_photo_url=res_photo_url,
            procurement_status=latest_proc,
        )
        updates = [
            TicketUpdateItem(
                id=int(u["id"]),
                actor_id=str(u["actor_id"]),
                actor_role=u["actor_role"],
                old_status=u.get("old_status"),
                new_status=u["new_status"],
                remarks=u.get("remarks"),
                created_at=str(u["created_at"]),
            )
            for u in raw_updates
        ]
        parts_summaries: list[PartsRequestSummary] = []
        if raw_parts_reqs:
            dept_map = await self._budget.get_departments_map() if self._budget else {}
            budget_map = (
                await self._budget.list_budget_requests_by_parts_ids([str(pr["id"]) for pr in raw_parts_reqs])
                if self._budget
                else {}
            )
            for pr in raw_parts_reqs:
                dept_id = int(pr["department_id"]) if pr.get("department_id") else None
                b_row = budget_map.get(str(pr["id"]))
                linked_b = None
                if b_row:
                    from app.schemas.supply import LinkedBudgetSummary
                    bdid = int(b_row["department_id"])
                    linked_b = LinkedBudgetSummary(
                        id=str(b_row["id"]),
                        budget_code=b_row["budget_code"],
                        department_id=bdid,
                        department_name=dept_map.get(bdid, {}).get("name", f"Dept #{bdid}"),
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
                parts_summaries.append(
                    PartsRequestSummary(
                        id=str(pr["id"]),
                        request_code=pr["request_code"],
                        ticket_id=str(pr["ticket_id"]),
                        ticket_code=row["ticket_code"],
                        ticket_asset=row["asset"],
                        ticket_building=row["building"],
                        ticket_room=row["room"],
                        requester_name=personnel.display_name,
                        asset_id=str(pr["asset_id"]) if pr.get("asset_id") else None,
                        spare_part_id=str(pr["spare_part_id"]) if pr.get("spare_part_id") else None,
                        department_id=dept_id,
                        department_name=dept_map.get(dept_id, {}).get("name") if dept_id else None,
                        request_type=pr["request_type"],
                        item_name=pr["item_name"],
                        quantity=int(pr.get("quantity") or 1),
                        justification=pr["justification"],
                        status=pr["status"],
                        supply_remarks=pr.get("supply_remarks"),
                        arrived_at=str(pr["arrived_at"]) if pr.get("arrived_at") else None,
                        issued_at=str(pr["issued_at"]) if pr.get("issued_at") else None,
                        claimed_at=str(pr["claimed_at"]) if pr.get("claimed_at") else None,
                        created_at=str(pr.get("created_at") or ""),
                        budget_request=linked_b,
                    )
                )
        return MaintenanceTicketDetail(**summary.model_dump(), updates=updates, parts_requests=parts_summaries)

    # ── Queue & Detail ──────────────────────────────────────────────────────

    async def get_queue(
        self,
        personnel: ActorProfileResponse,
        *,
        scope: MaintenanceScope = "all",
        status: str | None = None,
        search: str | None = None,
    ) -> MaintenanceQueueResponse:
        is_on_duty = bool(personnel.is_available)
        specialty_ids = self._specialty_ids(personnel)
        unclaimed, mine, cat_map = await asyncio.gather(
            self._tickets.list_unclaimed_by_categories(list(specialty_ids))
            if is_on_duty
            else asyncio.sleep(0, result=[]),
            self._tickets.list_by_assignee(personnel.id),
            self._categories.list_all_map(),
        )

        by_id: dict[str, dict[str, Any]] = {}
        for row in unclaimed:
            by_id[str(row["id"])] = row
        for row in mine:
            by_id[str(row["id"])] = row

        all_rows = await auto_confirm_overdue_rows(
            list(by_id.values()),
            ticket_repo=self._tickets,
            audit_service=self._audit,
            auto_confirm_days=self._settings.auto_confirm_days,
        )
        all_ids = [str(r["id"]) for r in all_rows]
        all_reporter_ids = [str(r["reporter_id"]) for r in all_rows if r.get("reporter_id")]
        other_tech_ids = [
            str(r["assigned_to"])
            for r in all_rows
            if r.get("assigned_to") and str(r["assigned_to"]) != personnel.id
        ]

        user_map, tech_map, user_updates, parts_reqs = await asyncio.gather(
            self._users.list_by_ids(all_reporter_ids),
            self._maintenance.list_by_ids(other_tech_ids) if other_tech_ids else asyncio.sleep(0, result={}),
            self._tickets.list_updates_for_tickets(all_ids, actor_roles=["user"], limit=300)
            if all_ids
            else asyncio.sleep(0, result=[]),
            self._supply.list_parts_requests_by_ticket_ids(all_ids)
            if (self._supply and all_ids)
            else asyncio.sleep(0, result=[]),
        )
        latest_proc_by_ticket: dict[str, str] = {}
        ready_to_claim: list[ReadyToClaimItem] = []
        declined_requests: list[ReadyToClaimItem] = []
        for pr in parts_reqs:
            ptid = str(pr.get("ticket_id") or "")
            is_latest = bool(ptid and ptid not in latest_proc_by_ticket)
            if is_latest:
                latest_proc_by_ticket[ptid] = str(pr.get("status") or "")
            if pr.get("status") == "issued":
                t_row = by_id.get(ptid)
                is_req = str(pr.get("requested_by") or "") == personnel.id
                is_assg = bool(t_row and str(t_row.get("assigned_to") or "") == personnel.id)
                if is_req or is_assg:
                    ready_to_claim.append(
                        ReadyToClaimItem(
                            id=str(pr["id"]),
                            request_code=str(pr.get("request_code") or ""),
                            ticket_id=ptid,
                            ticket_code=str(t_row.get("ticket_code") or "EVSU-TICKET") if t_row else "EVSU-TICKET",
                            ticket_asset=str(t_row.get("asset") or pr.get("item_name") or "") if t_row else str(pr.get("item_name") or ""),
                            item_name=str(pr.get("item_name") or ""),
                            quantity=int(pr.get("quantity") or 1),
                            request_type=str(pr.get("request_type") or "spare_part"),
                            supply_remarks=pr.get("supply_remarks"),
                            issued_at=str(pr["issued_at"]) if pr.get("issued_at") else None,
                        )
                    )
            elif is_latest and pr.get("status") == "supply_rejected":
                t_row = by_id.get(ptid)
                is_req = str(pr.get("requested_by") or "") == personnel.id
                is_assg = bool(t_row and str(t_row.get("assigned_to") or "") == personnel.id)
                if (is_req or is_assg) and t_row and t_row.get("status") in ("in_progress", "on_hold"):
                    declined_requests.append(
                        ReadyToClaimItem(
                            id=str(pr["id"]),
                            request_code=str(pr.get("request_code") or ""),
                            ticket_id=ptid,
                            ticket_code=str(t_row.get("ticket_code") or "EVSU-TICKET"),
                            ticket_asset=str(t_row.get("asset") or pr.get("item_name") or ""),
                            item_name=str(pr.get("item_name") or ""),
                            quantity=int(pr.get("quantity") or 1),
                            request_type=str(pr.get("request_type") or "spare_part"),
                            supply_remarks=pr.get("supply_remarks"),
                            issued_at=str(pr.get("updated_at") or pr.get("created_at") or "") or None,
                        )
                    )

        updates_by_ticket: dict[str, list[dict[str, Any]]] = {}
        for upd in user_updates:
            tid = str(upd.get("ticket_id") or "")
            if tid:
                updates_by_ticket.setdefault(tid, []).append(upd)

        reopen_map: dict[str, tuple[bool, str | None, str | None]] = {}
        for tid, upds in updates_by_ticket.items():
            info = self._extract_reopen_info(upds)
            if info[0]:
                reopen_map[tid] = info

        stats = MaintenanceDashboardStats(
            total_visible=len(all_rows),
            ready_to_claim_count=len(ready_to_claim),
        )
        for r in all_rows:
            st = r.get("status")
            tid = str(r["id"])
            assigned = str(r.get("assigned_to") or "")
            is_my_reopened_pending = tid in reopen_map and assigned == personnel.id and st == "pending"
            if tid in reopen_map and st in ("pending", "in_progress", "on_hold"):
                stats.reopened_count += 1
            if is_on_duty and st == "pending" and (not assigned or assigned == personnel.id) and not is_my_reopened_pending:
                stats.available_queue += 1
            elif assigned == personnel.id:
                if st == "in_progress":
                    stats.my_in_progress += 1
                elif st == "on_hold":
                    stats.my_on_hold += 1
                elif st in ("resolved", "closed"):
                    stats.my_resolved += 1

        # Filter by scope
        if scope == "available":
            scoped_rows = (
                [
                    r for r in all_rows
                    if r.get("status") == "pending"
                    and (not r.get("assigned_to") or str(r.get("assigned_to")) == personnel.id)
                    and not (str(r["id"]) in reopen_map and str(r.get("assigned_to") or "") == personnel.id)
                ]
                if is_on_duty
                else []
            )
        elif scope == "mine":
            scoped_rows = [
                r for r in all_rows
                if str(r.get("assigned_to") or "") == personnel.id
                and (r.get("status") != "pending" or str(r["id"]) in reopen_map)
            ]
        elif scope == "reopened":
            if status and status != "all":
                scoped_rows = [r for r in all_rows if str(r["id"]) in reopen_map]
            else:
                scoped_rows = [
                    r for r in all_rows
                    if str(r["id"]) in reopen_map
                    and r.get("status") in ("pending", "in_progress", "on_hold")
                ]
        else:
            scoped_rows = all_rows

        if status and status != "all":
            scoped_rows = [r for r in scoped_rows if r.get("status") == status]

        # Put actionable open tickets / recent updates first
        scoped_rows.sort(
            key=lambda r: (str(r.get("updated_at") or ""), str(r.get("created_at") or "")),
            reverse=True,
        )

        summaries = [
            self._build_summary_sync(
                r,
                personnel=personnel,
                specialty_ids=specialty_ids,
                cat_map=cat_map,
                user_map=user_map,
                tech_map=tech_map,
                reopen_info=reopen_map.get(str(r["id"]), (False, None, None)),
                photo_url=None,
                res_photo_url=None,
                procurement_status=(
                    latest_proc_by_ticket.get(str(r["id"]))
                    if r.get("status") in ("in_progress", "on_hold")
                    else None
                ),
            )
            for r in scoped_rows
        ]

        term = (search or "").strip().lower()
        if term:
            summaries = [
                item
                for item in summaries
                if term in item.ticket_code.lower()
                or term in item.asset.lower()
                or term in item.building.lower()
                or term in item.room.lower()
                or term in item.description.lower()
                or term in item.category_name.lower()
                or term in item.reporter_name.lower()
                or term in (item.reopen_reason or "").lower()
            ]

        return MaintenanceQueueResponse(
            stats=stats,
            is_available=bool(personnel.is_available),
            specialties=personnel.specialties,
            tickets=summaries,
            ready_to_claim=ready_to_claim,
            declined_requests=declined_requests,
        )

    async def list_alerts(
        self,
        personnel: ActorProfileResponse,
        *,
        limit: int = 50,
    ) -> list[MaintenanceAlertItem]:
        is_on_duty = bool(personnel.is_available)
        specialty_ids = self._specialty_ids(personnel)
        unclaimed, mine = await asyncio.gather(
            self._tickets.list_unclaimed_by_categories(list(specialty_ids))
            if is_on_duty
            else asyncio.sleep(0, result=[]),
            self._tickets.list_by_assignee(personnel.id),
        )

        by_id: dict[str, dict[str, Any]] = {}
        for row in unclaimed:
            by_id[str(row["id"])] = row
        for row in mine:
            by_id[str(row["id"])] = row

        if not by_id:
            return []

        all_ids = list(by_id.keys())
        raw_updates, parts_reqs = await asyncio.gather(
            self._tickets.list_updates_for_tickets(
                all_ids,
                actor_roles=["user", "admin"],
                limit=limit * 2,
            ),
            self._supply.list_parts_requests_by_ticket_ids(all_ids)
            if self._supply
            else asyncio.sleep(0, result=[]),
        )

        alerts: list[MaintenanceAlertItem] = []

        for u in raw_updates:
            tid = str(u.get("ticket_id") or "")
            ticket = by_id.get(tid)
            if not ticket:
                continue
            actor_role = str(u.get("actor_role") or "")
            old_status = u.get("old_status")
            new_status = str(u.get("new_status") or "")
            remarks = str(u.get("remarks") or "").strip()
            assigned = str(ticket.get("assigned_to") or "")
            curr_status = str(ticket.get("status") or "")

            category: str = "ticket"
            title = "Ticket Status Updated"
            message = remarks or f"{ticket['ticket_code']} moved to {new_status.replace('_', ' ')}."
            action_required = False
            action_label: str | None = None

            if actor_role == "user" and old_status == "resolved" and new_status == "pending":
                category = "reopened"
                title = "Ticket Reopened by Reporter"
                clean_reason = remarks[len("Reopened by reporter:"):].strip() if remarks.startswith("Reopened by reporter:") else remarks
                message = clean_reason or "Reporter reopened this ticket for further work."
                action_required = curr_status == "pending" and (not assigned or assigned == personnel.id)
                action_label = "Acknowledge" if (action_required and assigned == personnel.id) else ("Claim" if action_required else None)
            elif actor_role == "user" and old_status is None and new_status == "pending":
                category = "ticket"
                title = "New Ticket Assigned to You" if assigned == personnel.id else "New Ticket in Your Queue"
                message = remarks or f"New repair report for {ticket['asset']}."
                action_required = curr_status == "pending" and (not assigned or assigned == personnel.id)
                action_label = "Acknowledge" if (action_required and assigned == personnel.id) else ("Claim" if action_required else None)
            elif actor_role == "user" and new_status == "closed":
                category = "ticket"
                title = "Ticket Cancelled by Reporter" if old_status == "pending" else "Resolution Confirmed by Reporter"
                message = remarks or f"{ticket['ticket_code']} was closed by the reporter."
            elif actor_role == "admin":
                category = "admin"
                if new_status == "closed":
                    title = "Ticket Closed by Administrator"
                elif new_status == "rejected":
                    title = "Ticket Rejected by Administrator"
                else:
                    title = "Ticket Updated by Administrator"
                message = remarks or f"{ticket['ticket_code']} was updated by an administrator."
            else:
                continue

            alerts.append(
                MaintenanceAlertItem(
                    id=f"tu-{u['id']}",
                    ticket_id=tid,
                    ticket_code=str(ticket["ticket_code"]),
                    asset=str(ticket["asset"]),
                    building=str(ticket["building"]),
                    room=str(ticket["room"]),
                    category=category,  # type: ignore[arg-type]
                    title=title,
                    message=message,
                    action_required=action_required,
                    action_label=action_label,
                    created_at=str(u.get("created_at") or ""),
                )
            )

        for pr in parts_reqs:
            tid = str(pr.get("ticket_id") or "")
            ticket = by_id.get(tid)
            if not ticket:
                continue
            is_req = str(pr.get("requested_by") or "") == personnel.id
            is_assg = str(ticket.get("assigned_to") or "") == personnel.id
            if not (is_req or is_assg):
                continue

            pr_status = str(pr.get("status") or "")
            if pr_status in ("pending_supply", "claimed", "cancelled"):
                continue

            req_code = str(pr.get("request_code") or "")
            item_name = str(pr.get("item_name") or "")
            qty = int(pr.get("quantity") or 1)
            supply_remarks = str(pr.get("supply_remarks") or "").strip()
            curr_status = str(ticket.get("status") or "")

            action_required = False
            action_label = None
            if pr_status == "issued":
                title = "Parts Ready to Claim at Supply Office"
                message = f"{req_code} ({item_name} ×{qty}) is ready for pickup."
                if supply_remarks:
                    message += f" Note: {supply_remarks}"
                action_required = True
                action_label = "Confirm Pickup"
                ts = str(pr.get("issued_at") or pr.get("updated_at") or pr.get("created_at") or "")
            elif pr_status == "supply_rejected":
                title = "Supply Request Declined"
                message = f"{req_code} ({item_name}) was declined by Supply Office."
                if supply_remarks:
                    message += f" Note: {supply_remarks}"
                action_required = curr_status in ("in_progress", "on_hold")
                action_label = "Revise Request" if action_required else None
                ts = str(pr.get("updated_at") or pr.get("created_at") or "")
            elif pr_status == "budget_rejected":
                title = "Budget Request Declined"
                message = f"{req_code} ({item_name}) budget request was declined."
                ts = str(pr.get("updated_at") or pr.get("created_at") or "")
            else:
                label = _PROCUREMENT_LABELS.get(pr_status, pr_status.replace("_", " ").title())
                title = f"Supply Update: {label}"
                message = f"{req_code} ({item_name} ×{qty}) — {label}."
                ts = str(pr.get("arrived_at") or pr.get("updated_at") or pr.get("created_at") or "")

            alerts.append(
                MaintenanceAlertItem(
                    id=f"pr-{pr['id']}-{pr_status}",
                    ticket_id=tid,
                    ticket_code=str(ticket["ticket_code"]),
                    asset=str(ticket["asset"]),
                    building=str(ticket["building"]),
                    room=str(ticket["room"]),
                    category="supply",
                    title=title,
                    message=message,
                    action_required=action_required,
                    action_label=action_label,
                    created_at=ts,
                )
            )

        alerts.sort(key=lambda a: a.created_at, reverse=True)
        return alerts[:limit]

    async def get_ticket_detail(
        self,
        personnel: ActorProfileResponse,
        ticket_id: str,
    ) -> MaintenanceTicketDetail:
        row = await self._tickets.get_by_id(ticket_id)
        if not row:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")

        assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None
        in_specialty = int(row["category_id"]) in self._specialty_ids(personnel)
        is_claimable = (
            bool(personnel.is_available)
            and row.get("status") == "pending"
            and (assigned_to is None or assigned_to == personnel.id)
            and in_specialty
        )

        if assigned_to != personnel.id and not is_claimable:
            raise AuthorizationError(
                "You do not have permission to view this ticket.",
                code="TICKET_FORBIDDEN",
            )
        return await self._build_detail(row, personnel)

    # ── Atomic First-to-Claim & Work Progress ───────────────────────────────

    async def claim_ticket(
        self,
        personnel: ActorProfileResponse,
        ticket_id: str,
        *,
        ip_address: str | None = None,
    ) -> MaintenanceTicketDetail:
        if not personnel.is_available:
            raise AuthorizationError(
                "You are currently Off Duty and cannot claim or acknowledge tickets.",
                code="PERSONNEL_OFF_DUTY",
            )
        row = await self._tickets.get_by_id(ticket_id)
        if not row:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")

        if int(row["category_id"]) not in self._specialty_ids(personnel):
            raise AuthorizationError(
                "This ticket is outside your assigned specialization.",
                code="SPECIALTY_MISMATCH",
            )

        updated = await self._tickets.claim_ticket_atomic(ticket_id, personnel.id)
        if not updated and str(row.get("assigned_to") or "") == personnel.id and row.get("status") == "pending":
            updated = await self._tickets.claim_reopened_by_assignee_atomic(ticket_id, personnel.id)
        if not updated:
            raise ConflictError(
                "This ticket has already been claimed by another technician or is no longer pending.",
                code="TICKET_ALREADY_CLAIMED",
            )

        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=personnel.id,
                actor_role="maintenance",
                old_status="pending",
                new_status="in_progress",
                remarks=f"Claimed by {personnel.display_name} — work started.",
            ),
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action="TICKET_CLAIMED",
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={
                    "ticket_code": updated["ticket_code"],
                    "category_id": updated["category_id"],
                },
                ip_address=ip_address,
            ),
        )
        return await self._build_detail(updated, personnel)

    async def update_ticket_status(
        self,
        personnel: ActorProfileResponse,
        ticket_id: str,
        *,
        new_status: MaintenanceTargetStatus,
        remarks: str | None = None,
        resolution_notes: str | None = None,
        photo_bytes: bytes | None = None,
        photo_filename: str | None = None,
        ip_address: str | None = None,
    ) -> MaintenanceTicketDetail:
        row = await self._tickets.get_by_id(ticket_id)
        if not row:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")

        if str(row.get("assigned_to") or "") != personnel.id:
            raise AuthorizationError(
                "Only the assigned technician can update this ticket's repair status.",
                code="NOT_TICKET_ASSIGNEE",
            )

        current_status = str(row["status"])
        clean_remarks = (remarks or "").strip()
        clean_notes = (resolution_notes or "").strip()

        update_payload: dict[str, Any] = {"status": new_status}
        timeline_remark: str

        if current_status == "in_progress" and new_status == "on_hold":
            if len(clean_remarks) < 5:
                raise ValidationError(
                    "Please enter a brief hold reason (at least 5 characters).",
                    code="HOLD_REASON_REQUIRED",
                )
            if len(clean_remarks) > 500:
                raise ValidationError("Hold reason must not exceed 500 characters.", code="FIELD_TOO_LONG")
            timeline_remark = f"Put On Hold: {clean_remarks}"

        elif current_status == "on_hold" and new_status == "in_progress":
            timeline_remark = clean_remarks or "Resumed work on ticket."

        elif current_status in ("in_progress", "on_hold") and new_status == "resolved":
            if len(clean_notes) < 5:
                raise ValidationError(
                    "Please enter technician resolution notes (at least 5 characters).",
                    code="RESOLUTION_NOTES_REQUIRED",
                )
            if len(clean_notes) > 1000:
                raise ValidationError(
                    "Resolution notes must not exceed 1000 characters.",
                    code="FIELD_TOO_LONG",
                )
            if not photo_bytes:
                raise ValidationError(
                    "Please attach an after-repair proof photo before resolving this ticket.",
                    code="RESOLUTION_PHOTO_REQUIRED",
                )
            update_payload["resolution_notes"] = clean_notes
            update_payload["resolved_at"] = datetime.now(timezone.utc).isoformat()

            object_path = await self._storage.upload_image(
                folder=f"resolution/{personnel.id}",
                raw_bytes=photo_bytes,
                original_filename=photo_filename,
            )
            update_payload["resolution_photo_url"] = object_path

            if current_status == "on_hold":
                timeline_remark = f"Resumed & Marked Resolved: {clean_notes}"
            else:
                timeline_remark = f"Marked Resolved: {clean_notes}"
        else:
            raise ValidationError(
                f"Cannot transition ticket from '{current_status}' to '{new_status}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        updated = await self._tickets.update_ticket(ticket_id, update_payload)
        if not updated:
            raise NotFoundError("Ticket not found.")

        action_name = "TICKET_RESOLVED" if new_status == "resolved" else "TICKET_STATUS_UPDATED"
        await asyncio.gather(
            self._tickets.add_ticket_update(
                ticket_id=ticket_id,
                actor_id=personnel.id,
                actor_role="maintenance",
                old_status=current_status,
                new_status=new_status,
                remarks=timeline_remark,
            ),
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action=action_name,
                entity_type="ticket",
                entity_id=ticket_id,
                metadata={
                    "ticket_code": updated["ticket_code"],
                    "old_status": current_status,
                    "new_status": new_status,
                    "has_resolution_photo": bool(update_payload.get("resolution_photo_url")),
                },
                ip_address=ip_address,
            ),
        )
        return await self._build_detail(updated, personnel)

    # ── Duty Availability & Contact Profile ─────────────────────────────────

    async def toggle_availability(
        self,
        personnel: ActorProfileResponse,
        is_available: bool,
        *,
        ip_address: str | None = None,
    ) -> MaintenanceAvailabilityResponse:
        updated = await self._maintenance.set_availability(personnel.id, is_available)
        if not updated:
            raise NotFoundError("Maintenance personnel record not found.")

        await self._audit.record(
            actor_id=personnel.id,
            actor_role="maintenance",
            action="MAINTENANCE_AVAILABILITY_UPDATED",
            entity_type="maintenance",
            entity_id=personnel.id,
            metadata={"is_available": bool(is_available)},
            ip_address=ip_address,
        )

        msg = (
            "You are now On Duty and will receive broadcast alerts for new matching tickets."
            if is_available
            else "You are now Off Duty and paused from new broadcast alerts."
        )
        return MaintenanceAvailabilityResponse(is_available=bool(is_available), message=msg)

    async def update_profile(
        self,
        personnel: ActorProfileResponse,
        payload: MaintenanceProfileUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        updated = await self._maintenance.update_personnel(
            personnel.id,
            {
                "phone_number": payload.phone_number,
                "department": payload.department,
            },
        )
        if not updated:
            raise NotFoundError("Maintenance personnel record not found.")

        _, raw_specs = await asyncio.gather(
            self._audit.record(
                actor_id=personnel.id,
                actor_role="maintenance",
                action="MAINTENANCE_PROFILE_UPDATED",
                entity_type="maintenance",
                entity_id=personnel.id,
                metadata={
                    "has_phone": bool(payload.phone_number),
                    "department": payload.department,
                },
                ip_address=ip_address,
            ),
            self._maintenance.get_specialties(personnel.id),
        )
        return ActorProfileResponse(
            id=str(updated["id"]),
            role="maintenance",
            email=updated["email"],
            first_name=updated["first_name"],
            middle_name=updated.get("middle_name"),
            last_name=updated["last_name"],
            department=updated.get("department"),
            phone_number=updated.get("phone_number"),
            is_available=bool(updated.get("is_available", True)),
            specialties=[CategoryBadge(**spec) for spec in raw_specs],
            is_active=bool(updated.get("is_active", True)),
        )


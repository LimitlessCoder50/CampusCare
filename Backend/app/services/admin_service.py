"""Administrator business logic: analytics, invites, personnel, users, categories & ticket oversight."""

import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.security import generate_secure_token, hash_token
from app.providers.email.base import EmailProvider
from app.providers.email.templates import (
    build_maintenance_invite_email,
    build_office_invite_email,
)
from app.providers.storage.base import StorageProvider
from app.repositories.admin_repo import AdminRepository
from app.repositories.budget_repo import BudgetRepository
from app.repositories.category_repo import CategoryRepository
from app.repositories.log_repo import LogRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.office_repo import OfficeRepository
from app.repositories.ticket_repo import TicketRepository
from app.repositories.user_repo import UserRepository
from app.schemas.admin import (
    AdminAnalyticsResponse,
    AdminCategoryCreateRequest,
    AdminCategoryUpdateRequest,
    AdminKPIStats,
    AdminMaintenanceItem,
    AdminMaintenanceUpdateRequest,
    AdminOfficePersonnelItem,
    AdminOfficePersonnelUpdateRequest,
    AdminTicketDetail,
    AdminTicketSummary,
    AdminUserItem,
    BuildingCreateRequest,
    BuildingUpdateRequest,
    ChartSeriesItem,
    DepartmentCreateRequest,
    DepartmentResponse,
    DepartmentUpdateRequest,
    MaintenanceInvitationResponse,
    MaintenanceInviteCreateRequest,
    OfficeInvitationResponse,
    OfficeInviteCreateRequest,
    RoomBulkCreateRequest,
    RoomBulkCreateResponse,
    RoomCreateRequest,
    RoomUpdateRequest,
)
from app.schemas.auth import ActorProfileResponse, CategoryBadge, OfficeRole
from app.schemas.category import BuildingItem, CategoryResponse, RoomItem
from app.schemas.common import format_display_name
from app.schemas.ticket import TicketUpdateItem
from app.services.audit_service import AuditService

_STATUS_LABELS = [
    ("pending", "Pending"),
    ("in_progress", "In Progress"),
    ("on_hold", "On Hold"),
    ("resolved", "Resolved"),
    ("closed", "Closed"),
    ("rejected", "Rejected"),
]


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _last_n_month_keys(now: datetime, count: int = 6) -> list[str]:
    year, month = now.year, now.month
    keys: list[str] = []
    for _ in range(count):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()
    return keys


class AdminService:
    """Orchestrates administrator operations across campus reporting and workforce."""

    def __init__(
        self,
        *,
        settings: Settings,
        ticket_repo: TicketRepository,
        user_repo: UserRepository,
        maintenance_repo: MaintenanceRepository,
        admin_repo: AdminRepository,
        category_repo: CategoryRepository,
        log_repo: LogRepository,
        storage: StorageProvider,
        email_provider: EmailProvider,
        audit_service: AuditService,
        office_repo: OfficeRepository | None = None,
        budget_repo: BudgetRepository | None = None,
    ) -> None:
        self._settings = settings
        self._tickets = ticket_repo
        self._users = user_repo
        self._maintenance = maintenance_repo
        self._admins = admin_repo
        self._categories = category_repo
        self._logs = log_repo
        self._storage = storage
        self._email = email_provider
        self._audit = audit_service
        self._offices = office_repo
        self._budget = budget_repo

    # ── Shared Helpers ──────────────────────────────────────────────────────

    async def _email_exists_anywhere(self, email: str) -> bool:
        office_hit = await self._offices.find_by_email_any(email) if self._offices else None
        return bool(
            await self._users.get_by_email(email)
            or await self._maintenance.get_by_email(email)
            or office_hit
            or await self._admins.get_by_email(email)
        )

    async def _validate_active_categories(self, category_ids: list[int]) -> list[dict[str, Any]]:
        unique_ids = list(dict.fromkeys(int(cid) for cid in category_ids))
        if not unique_ids:
            raise ValidationError("Select at least one specialization category.", code="MISSING_SPECIALTY")
        cats = await self._categories.list_by_ids(unique_ids)
        cat_by_id = {int(c["id"]): c for c in cats}
        ordered: list[dict[str, Any]] = []
        for cid in unique_ids:
            cat = cat_by_id.get(cid)
            if not cat or not cat.get("is_active", True):
                raise ValidationError(
                    f"Category ID {cid} does not exist or is inactive.",
                    code="INVALID_CATEGORY",
                )
            ordered.append(cat)
        return ordered

    def _to_invite_response(
        self,
        row: dict[str, Any],
        cat_map: dict[int, dict[str, Any]],
    ) -> MaintenanceInvitationResponse:
        cat_ids = [int(cid) for cid in (row.get("category_ids") or [])]
        badges = [
            CategoryBadge(
                id=cid,
                name=cat_map.get(cid, {}).get("name", f"Category #{cid}"),
                is_primary=(idx == 0),
            )
            for idx, cid in enumerate(cat_ids)
        ]
        return MaintenanceInvitationResponse(
            id=str(row["id"]),
            email=row["email"],
            department=row.get("department"),
            categories=badges,
            status=row["status"],
            expires_at=str(row["expires_at"]),
            used_at=str(row["used_at"]) if row.get("used_at") else None,
            created_at=str(row["created_at"]),
        )

    def _to_maintenance_item(
        self,
        row: dict[str, Any],
        spec_map: dict[str, list[dict[str, Any]]],
    ) -> AdminMaintenanceItem:
        pid = str(row["id"])
        badges = [CategoryBadge(**s) for s in spec_map.get(pid, [])]
        return AdminMaintenanceItem(
            id=pid,
            email=row["email"],
            first_name=row["first_name"],
            middle_name=row.get("middle_name"),
            last_name=row["last_name"],
            display_name=format_display_name(
                row["first_name"],
                row.get("middle_name"),
                row["last_name"],
            ),
            department=row.get("department"),
            phone_number=row.get("phone_number"),
            is_available=bool(row.get("is_available", True)),
            is_active=bool(row.get("is_active", True)),
            specialties=badges,
            created_at=str(row.get("created_at") or ""),
        )

    async def _to_admin_ticket_summary(
        self,
        row: dict[str, Any],
        cat_map: dict[int, dict[str, Any]],
        user_map: dict[str, dict[str, Any]],
        tech_map: dict[str, dict[str, Any]],
    ) -> AdminTicketSummary:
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
            reporter_email = reporter_row.get("email")
        else:
            reporter_name = "Campus User"
            reporter_school_id = None
            reporter_email = None

        assigned_to = str(row["assigned_to"]) if row.get("assigned_to") else None
        tech_row = tech_map.get(assigned_to) if assigned_to else None
        assigned_to_name = (
            format_display_name(tech_row["first_name"], tech_row.get("middle_name"), tech_row["last_name"])
            if tech_row
            else None
        )

        photo_url = await self._storage.get_signed_url(row.get("photo_url"))
        res_photo_url = await self._storage.get_signed_url(row.get("resolution_photo_url"))

        return AdminTicketSummary(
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
            reporter_email=reporter_email,
        )

    async def _build_admin_ticket_detail(self, row: dict[str, Any]) -> AdminTicketDetail:
        cat_map = await self._categories.list_all_map()
        user_map = await self._users.list_by_ids([str(row["reporter_id"])])
        tech_ids = [str(row["assigned_to"])] if row.get("assigned_to") else []
        tech_map = await self._maintenance.list_by_ids(tech_ids)
        summary = await self._to_admin_ticket_summary(row, cat_map, user_map, tech_map)

        raw_updates = await self._tickets.list_ticket_updates(str(row["id"]))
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
        return AdminTicketDetail(**summary.model_dump(), updates=updates)

    # ── 1. Dashboard Analytics (Chart.js) ───────────────────────────────────

    async def get_analytics(self) -> AdminAnalyticsResponse:
        tickets = await self._tickets.list_all(limit=1000)
        users = await self._users.list_all(limit=1000)
        personnel = await self._maintenance.list_all_personnel(limit=500)
        notif_logs = await self._logs.list_notification_logs(limit=200)
        cat_map = await self._categories.list_all_map()

        status_counts: Counter[str] = Counter()
        cat_counts: Counter[str] = Counter()
        building_counts: Counter[str] = Counter()
        month_counts: Counter[str] = Counter()
        resolution_durations_hours: list[float] = []

        for t in tickets:
            st = str(t.get("status") or "pending")
            status_counts[st] += 1

            cat_name = cat_map.get(int(t["category_id"]), {}).get("name", "General")
            cat_counts[cat_name] += 1

            bldg = str(t.get("building") or "").strip()
            if bldg:
                building_counts[bldg] += 1

            created_dt = _parse_dt(str(t.get("created_at") or ""))
            if created_dt:
                month_counts[f"{created_dt.year:04d}-{created_dt.month:02d}"] += 1

            resolved_dt = _parse_dt(str(t.get("resolved_at") or ""))
            if created_dt and resolved_dt and resolved_dt >= created_dt:
                resolution_durations_hours.append((resolved_dt - created_dt).total_seconds() / 3600.0)

        avg_hours = (
            round(sum(resolution_durations_hours) / len(resolution_durations_hours), 2)
            if resolution_durations_hours
            else None
        )

        available_maint = sum(
            1 for p in personnel if p.get("is_active", True) and p.get("is_available", True)
        )
        sms_sent = sum(
            1 for n in notif_logs if n.get("channel") == "sms" and n.get("status") in ("sent", "mocked")
        )
        email_fb = sum(
            1
            for n in notif_logs
            if n.get("channel") == "email_fallback" and n.get("status") in ("sent", "mocked")
        )
        failed_notif = sum(1 for n in notif_logs if n.get("status") == "failed")

        seen_sms_keys = {
            str(n["provider_response"].get("idempotency_key") or "").strip()
            for n in notif_logs
            if n.get("channel") == "sms" and isinstance(n.get("provider_response"), dict)
        }
        try:
            sms_rows = await self._logs.list_sms_logs(limit=200)
        except Exception:
            sms_rows = []
        for s in sms_rows:
            ikey = str(s.get("idempotency_key") or "").strip()
            if ikey and ikey in seen_sms_keys:
                continue
            st = str(s.get("status") or "")
            if st == "sent":
                sms_sent += 1
            elif st == "failed_permanent":
                failed_notif += 1

        open_tickets = (
            status_counts["pending"] + status_counts["in_progress"] + status_counts["on_hold"]
        )

        kpis = AdminKPIStats(
            total_tickets=len(tickets),
            open_tickets=open_tickets,
            pending=status_counts["pending"],
            in_progress=status_counts["in_progress"],
            on_hold=status_counts["on_hold"],
            resolved=status_counts["resolved"],
            closed=status_counts["closed"],
            rejected=status_counts["rejected"],
            avg_resolution_hours=avg_hours,
            total_users=len(users),
            total_maintenance=len(personnel),
            available_maintenance=available_maint,
            sms_sent_count=sms_sent,
            email_fallback_count=email_fb,
            failed_notifications_count=failed_notif,
        )

        by_status = [ChartSeriesItem(label=label, count=status_counts[key]) for key, label in _STATUS_LABELS]
        by_category = [
            ChartSeriesItem(label=name, count=count)
            for name, count in cat_counts.most_common()
        ]
        by_building = [
            ChartSeriesItem(label=name, count=count)
            for name, count in building_counts.most_common(8)
        ]

        month_keys = _last_n_month_keys(datetime.now(timezone.utc), 6)
        monthly_trend = [
            ChartSeriesItem(label=mk, count=month_counts[mk]) for mk in month_keys
        ]

        return AdminAnalyticsResponse(
            kpis=kpis,
            by_status=by_status,
            by_category=by_category,
            by_building=by_building,
            monthly_trend=monthly_trend,
        )

    # ── 2. Maintenance Invitations & Personnel Management ───────────────────

    async def invite_maintenance(
        self,
        admin: ActorProfileResponse,
        payload: MaintenanceInviteCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> MaintenanceInvitationResponse:
        email = str(payload.email).strip().lower()
        if await self._email_exists_anywhere(email):
            raise ConflictError(
                "An account with this email address already exists.",
                code="EMAIL_ALREADY_REGISTERED",
            )

        selected_cats = await self._validate_active_categories(payload.category_ids)
        unique_cat_ids = [int(c["id"]) for c in selected_cats]

        await self._maintenance.revoke_pending_invitations_for_email(email)

        raw_token = generate_secure_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=self._settings.invite_expiry_hours)
        created = await self._maintenance.create_invitation(
            {
                "email": email,
                "token_hash": hash_token(raw_token),
                "invited_by": admin.id,
                "category_ids": unique_cat_ids,
                "department": payload.department,
                "status": "pending",
                "expires_at": expires_at.isoformat(),
            }
        )

        invite_link = f"{self._settings.frontend_base_url}/maintenance/setup-password.html?token={raw_token}"
        msg = build_maintenance_invite_email(
            to_email=email,
            invite_link=invite_link,
            categories=[c["name"] for c in selected_cats],
            expiry_hours=self._settings.invite_expiry_hours,
        )
        await self._email.send(msg)

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="MAINTENANCE_INVITED",
            entity_type="invitation",
            entity_id=str(created["id"]),
            metadata={"email": email, "category_ids": unique_cat_ids},
            ip_address=ip_address,
        )

        cat_map = {int(c["id"]): c for c in selected_cats}
        return self._to_invite_response(created, cat_map)

    async def list_invitations(self) -> list[MaintenanceInvitationResponse]:
        rows = await self._maintenance.list_invitations()
        cat_map = await self._categories.list_all_map()
        return [self._to_invite_response(r, cat_map) for r in rows]

    async def resend_invitation(
        self,
        admin: ActorProfileResponse,
        invitation_id: str,
        *,
        ip_address: str | None = None,
    ) -> MaintenanceInvitationResponse:
        inv = await self._maintenance.get_invitation_by_id(invitation_id)
        if not inv:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")
        if inv.get("status") == "accepted":
            raise ValidationError(
                "This invitation has already been accepted.",
                code="INVITE_ALREADY_ACCEPTED",
            )

        email = str(inv["email"]).strip().lower()
        cat_ids = [int(cid) for cid in (inv.get("category_ids") or [])]
        cat_map = await self._categories.list_all_map()
        cat_names = [cat_map.get(cid, {}).get("name", f"Category #{cid}") for cid in cat_ids]

        raw_token = generate_secure_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=self._settings.invite_expiry_hours)
        updated = await self._maintenance.update_invitation(
            invitation_id,
            {
                "token_hash": hash_token(raw_token),
                "status": "pending",
                "expires_at": expires_at.isoformat(),
            },
        )
        if not updated:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")

        invite_link = f"{self._settings.frontend_base_url}/maintenance/setup-password.html?token={raw_token}"
        msg = build_maintenance_invite_email(
            to_email=email,
            invite_link=invite_link,
            categories=cat_names,
            expiry_hours=self._settings.invite_expiry_hours,
        )
        await self._email.send(msg)

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="MAINTENANCE_INVITE_RESENT",
            entity_type="invitation",
            entity_id=invitation_id,
            metadata={"email": email},
            ip_address=ip_address,
        )
        return self._to_invite_response(updated, cat_map)

    async def revoke_invitation(
        self,
        admin: ActorProfileResponse,
        invitation_id: str,
        *,
        ip_address: str | None = None,
    ) -> MaintenanceInvitationResponse:
        inv = await self._maintenance.get_invitation_by_id(invitation_id)
        if not inv:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")
        if inv.get("status") != "pending":
            raise ValidationError(
                "Only pending invitations can be revoked.",
                code="INVITE_NOT_PENDING",
            )

        updated = await self._maintenance.update_invitation(
            invitation_id,
            {"status": "revoked"},
        )
        if not updated:
            raise NotFoundError("Invitation not found.")

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="MAINTENANCE_INVITE_REVOKED",
            entity_type="invitation",
            entity_id=invitation_id,
            metadata={"email": inv["email"]},
            ip_address=ip_address,
        )
        cat_map = await self._categories.list_all_map()
        return self._to_invite_response(updated, cat_map)

    async def list_maintenance(self, *, search: str | None = None) -> list[AdminMaintenanceItem]:
        rows = await self._maintenance.list_all_personnel()
        spec_map = await self._maintenance.list_all_specialties_map()
        items = [self._to_maintenance_item(r, spec_map) for r in rows]

        term = (search or "").strip().lower()
        if not term:
            return items
        return [
            p
            for p in items
            if term in p.display_name.lower()
            or term in p.email.lower()
            or term in (p.department or "").lower()
            or any(term in s.name.lower() for s in p.specialties)
        ]

    async def update_maintenance(
        self,
        admin: ActorProfileResponse,
        personnel_id: str,
        payload: AdminMaintenanceUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> AdminMaintenanceItem:
        existing = await self._maintenance.get_by_id(personnel_id)
        if not existing:
            raise NotFoundError("Maintenance personnel account not found.", code="PERSONNEL_NOT_FOUND")

        fields_set = payload.model_fields_set
        if "category_ids" in fields_set:
            if not payload.category_ids:
                raise ValidationError(
                    "Select at least one specialization category.",
                    code="MISSING_SPECIALTY",
                )
            selected = await self._validate_active_categories(payload.category_ids)
            await self._maintenance.replace_specialties(
                personnel_id,
                [int(c["id"]) for c in selected],
            )

        update_payload: dict[str, Any] = {}
        for key in ("department", "phone_number", "is_active", "is_available"):
            if key in fields_set:
                update_payload[key] = getattr(payload, key)

        if update_payload:
            updated = await self._maintenance.update_personnel(personnel_id, update_payload)
            if updated:
                existing = updated

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="MAINTENANCE_UPDATED",
            entity_type="maintenance",
            entity_id=personnel_id,
            metadata={
                "updated_fields": sorted(fields_set),
                "category_ids": payload.category_ids if "category_ids" in fields_set else None,
            },
            ip_address=ip_address,
        )

        raw_specs = await self._maintenance.get_specialties(personnel_id)
        return self._to_maintenance_item(existing, {personnel_id: raw_specs})

    # ── 3. Student / Faculty Account Management ─────────────────────────────

    async def list_users(self, *, search: str | None = None) -> list[AdminUserItem]:
        rows = await self._users.list_all()
        items = [
            AdminUserItem(
                id=str(r["id"]),
                school_id=r.get("school_id"),
                email=r["email"],
                first_name=r["first_name"],
                middle_name=r.get("middle_name"),
                last_name=r["last_name"],
                display_name=format_display_name(
                    r["first_name"],
                    r.get("middle_name"),
                    r["last_name"],
                ),
                profile_completed=bool(r.get("profile_completed")),
                is_active=bool(r.get("is_active", True)),
                created_at=str(r.get("created_at") or ""),
            )
            for r in rows
        ]
        term = (search or "").strip().lower()
        if not term:
            return items
        return [
            u
            for u in items
            if term in u.display_name.lower()
            or term in u.email.lower()
            or term in (u.school_id or "").lower()
        ]

    async def set_user_active(
        self,
        admin: ActorProfileResponse,
        user_id: str,
        is_active: bool,
        *,
        ip_address: str | None = None,
    ) -> AdminUserItem:
        updated = await self._users.set_active(user_id, is_active)
        if not updated:
            raise NotFoundError("User account not found.", code="USER_NOT_FOUND")

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="USER_STATUS_UPDATED",
            entity_type="user",
            entity_id=user_id,
            metadata={"is_active": bool(is_active), "email": updated["email"]},
            ip_address=ip_address,
        )

        return AdminUserItem(
            id=str(updated["id"]),
            school_id=updated.get("school_id"),
            email=updated["email"],
            first_name=updated["first_name"],
            middle_name=updated.get("middle_name"),
            last_name=updated["last_name"],
            display_name=format_display_name(
                updated["first_name"],
                updated.get("middle_name"),
                updated["last_name"],
            ),
            profile_completed=bool(updated.get("profile_completed")),
            is_active=bool(updated.get("is_active", True)),
            created_at=str(updated.get("created_at") or ""),
        )

    # ── 4. Categories CRUD ──────────────────────────────────────────────────

    async def list_categories(self) -> list[CategoryResponse]:
        rows = await self._categories.list_all()
        return [CategoryResponse(**r) for r in rows]

    async def create_category(
        self,
        admin: ActorProfileResponse,
        payload: AdminCategoryCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> CategoryResponse:
        existing = await self._categories.list_all()
        if any(str(c["name"]).strip().lower() == payload.name.lower() for c in existing):
            raise ConflictError(
                f"A category named '{payload.name}' already exists.",
                code="CATEGORY_EXISTS",
            )

        created = await self._categories.create_category(
            name=payload.name,
            description=payload.description,
        )
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="CATEGORY_CREATED",
            entity_type="category",
            entity_id=str(created["id"]),
            metadata={"name": created["name"]},
            ip_address=ip_address,
        )
        return CategoryResponse(**created)

    async def update_category(
        self,
        admin: ActorProfileResponse,
        category_id: int,
        payload: AdminCategoryUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> CategoryResponse:
        existing = await self._categories.get_by_id(category_id)
        if not existing:
            raise NotFoundError("Category not found.", code="CATEGORY_NOT_FOUND")

        fields_set = payload.model_fields_set
        update_payload: dict[str, Any] = {}
        if "name" in fields_set and payload.name is not None:
            all_cats = await self._categories.list_all()
            if any(
                int(c["id"]) != int(category_id)
                and str(c["name"]).strip().lower() == payload.name.lower()
                for c in all_cats
            ):
                raise ConflictError(
                    f"Another category named '{payload.name}' already exists.",
                    code="CATEGORY_EXISTS",
                )
            update_payload["name"] = payload.name
        if "description" in fields_set:
            update_payload["description"] = payload.description
        if "is_active" in fields_set and payload.is_active is not None:
            update_payload["is_active"] = payload.is_active

        if update_payload:
            updated = await self._categories.update_category(category_id, update_payload)
            if updated:
                existing = updated

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="CATEGORY_UPDATED",
            entity_type="category",
            entity_id=str(category_id),
            metadata=update_payload,
            ip_address=ip_address,
        )
        return CategoryResponse(**existing)

    # ── 5. Ticket Oversight & Manual Overrides ──────────────────────────────

    async def list_tickets(
        self,
        *,
        status: str | None = None,
        category_id: int | None = None,
        search: str | None = None,
    ) -> list[AdminTicketSummary]:
        rows = await self._tickets.list_all(status=status, category_id=category_id)
        cat_map = await self._categories.list_all_map()
        user_ids = [str(r["reporter_id"]) for r in rows if r.get("reporter_id")]
        tech_ids = [str(r["assigned_to"]) for r in rows if r.get("assigned_to")]
        user_map = await self._users.list_by_ids(user_ids)
        tech_map = await self._maintenance.list_by_ids(tech_ids)

        items = [
            await self._to_admin_ticket_summary(r, cat_map, user_map, tech_map)
            for r in rows
        ]

        term = (search or "").strip().lower()
        if not term:
            return items
        return [
            t
            for t in items
            if term in t.ticket_code.lower()
            or term in t.asset.lower()
            or term in t.building.lower()
            or term in t.room.lower()
            or term in t.category_name.lower()
            or term in t.reporter_name.lower()
            or term in (t.assigned_to_name or "").lower()
        ]

    async def get_ticket_detail(self, ticket_id: str) -> AdminTicketDetail:
        row = await self._tickets.get_by_id(ticket_id)
        if not row:
            raise NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND")
        return await self._build_admin_ticket_detail(row)

    # ── 6. Supply Office & Budget Office Personnel Management ───────────────

    @staticmethod
    def _office_meta(role: OfficeRole) -> tuple[str, str, str]:
        if role == "supply_office":
            return ("Supply Office", "/supply-office/setup-password.html", "#0F4C81")
        return ("Budget Office", "/budget-office/setup-password.html", "#92400E")

    @staticmethod
    def _to_office_invite_response(row: dict[str, Any]) -> OfficeInvitationResponse:
        return OfficeInvitationResponse(
            id=str(row["id"]),
            role=row["role"],
            email=row["email"],
            status=row["status"],
            expires_at=str(row["expires_at"]),
            used_at=str(row["used_at"]) if row.get("used_at") else None,
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _to_office_personnel_item(role: OfficeRole, row: dict[str, Any]) -> AdminOfficePersonnelItem:
        return AdminOfficePersonnelItem(
            id=str(row["id"]),
            role=role,
            email=row["email"],
            first_name=row["first_name"],
            middle_name=row.get("middle_name"),
            last_name=row["last_name"],
            display_name=format_display_name(row["first_name"], row.get("middle_name"), row["last_name"]),
            phone_number=row.get("phone_number"),
            is_active=bool(row.get("is_active", True)),
            created_at=str(row.get("created_at") or ""),
        )

    async def invite_office_personnel(
        self,
        admin: ActorProfileResponse,
        payload: OfficeInviteCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> OfficeInvitationResponse:
        assert self._offices is not None
        email = str(payload.email).strip().lower()
        if await self._email_exists_anywhere(email):
            raise ConflictError(
                "An account with this email address already exists.",
                code="EMAIL_ALREADY_REGISTERED",
            )

        await self._offices.revoke_pending_invitations_for_email(email, payload.role)
        raw_token = generate_secure_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=self._settings.invite_expiry_hours)
        created = await self._offices.create_invitation(
            {
                "role": payload.role,
                "email": email,
                "token_hash": hash_token(raw_token),
                "invited_by": admin.id,
                "status": "pending",
                "expires_at": expires_at.isoformat(),
            }
        )

        label, setup_path, accent = self._office_meta(payload.role)
        invite_link = f"{self._settings.frontend_base_url}{setup_path}?token={raw_token}"
        await self._email.send(
            build_office_invite_email(
                to_email=email,
                role_label=label,
                invite_link=invite_link,
                expiry_hours=self._settings.invite_expiry_hours,
                accent_hex=accent,
            )
        )
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="OFFICE_INVITED",
            entity_type="invitation",
            entity_id=str(created["id"]),
            metadata={"email": email, "role": payload.role},
            ip_address=ip_address,
        )
        return self._to_office_invite_response(created)

    async def list_office_invitations(self, *, role: OfficeRole | None = None) -> list[OfficeInvitationResponse]:
        assert self._offices is not None
        rows = await self._offices.list_invitations(role=role)
        return [self._to_office_invite_response(r) for r in rows]

    async def resend_office_invitation(
        self,
        admin: ActorProfileResponse,
        invitation_id: str,
        *,
        ip_address: str | None = None,
    ) -> OfficeInvitationResponse:
        assert self._offices is not None
        inv = await self._offices.get_invitation_by_id(invitation_id)
        if not inv:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")
        if inv.get("status") == "accepted":
            raise ValidationError("This invitation has already been accepted.", code="INVITE_ALREADY_ACCEPTED")

        role: OfficeRole = inv["role"]
        email = str(inv["email"]).strip().lower()
        raw_token = generate_secure_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=self._settings.invite_expiry_hours)
        updated = await self._offices.update_invitation(
            invitation_id,
            {"token_hash": hash_token(raw_token), "status": "pending", "expires_at": expires_at.isoformat()},
        )
        if not updated:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")

        label, setup_path, accent = self._office_meta(role)
        invite_link = f"{self._settings.frontend_base_url}{setup_path}?token={raw_token}"
        await self._email.send(
            build_office_invite_email(
                to_email=email,
                role_label=label,
                invite_link=invite_link,
                expiry_hours=self._settings.invite_expiry_hours,
                accent_hex=accent,
            )
        )
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="OFFICE_INVITE_RESENT",
            entity_type="invitation",
            entity_id=invitation_id,
            metadata={"email": email, "role": role},
            ip_address=ip_address,
        )
        return self._to_office_invite_response(updated)

    async def revoke_office_invitation(
        self,
        admin: ActorProfileResponse,
        invitation_id: str,
        *,
        ip_address: str | None = None,
    ) -> OfficeInvitationResponse:
        assert self._offices is not None
        inv = await self._offices.get_invitation_by_id(invitation_id)
        if not inv:
            raise NotFoundError("Invitation not found.", code="INVITE_NOT_FOUND")
        if inv.get("status") != "pending":
            raise ValidationError("Only pending invitations can be revoked.", code="INVITE_NOT_PENDING")

        updated = await self._offices.update_invitation(invitation_id, {"status": "revoked"})
        if not updated:
            raise NotFoundError("Invitation not found.")
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="OFFICE_INVITE_REVOKED",
            entity_type="invitation",
            entity_id=invitation_id,
            metadata={"email": inv["email"], "role": inv["role"]},
            ip_address=ip_address,
        )
        return self._to_office_invite_response(updated)

    async def list_office_personnel(
        self,
        *,
        role: OfficeRole | None = None,
        search: str | None = None,
    ) -> list[AdminOfficePersonnelItem]:
        assert self._offices is not None
        roles: tuple[OfficeRole, ...] = (role,) if role else ("supply_office", "budget_office")
        items: list[AdminOfficePersonnelItem] = []
        for r in roles:
            rows = await self._offices.list_all(r)
            items.extend(self._to_office_personnel_item(r, row) for row in rows)
        items.sort(key=lambda i: i.created_at, reverse=True)
        term = (search or "").strip().lower()
        if not term:
            return items
        return [
            p
            for p in items
            if term in p.display_name.lower() or term in p.email.lower() or term in p.role.lower()
        ]

    async def update_office_personnel(
        self,
        admin: ActorProfileResponse,
        role: OfficeRole,
        personnel_id: str,
        payload: AdminOfficePersonnelUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> AdminOfficePersonnelItem:
        assert self._offices is not None
        existing = await self._offices.get_by_id(role, personnel_id)
        if not existing:
            raise NotFoundError("Office personnel account not found.", code="PERSONNEL_NOT_FOUND")
        updates: dict[str, Any] = {}
        for key in ("phone_number", "is_active"):
            if key in payload.model_fields_set:
                updates[key] = getattr(payload, key)
        if updates:
            updated = await self._offices.update_personnel(role, personnel_id, updates)
            if updated:
                existing = updated
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="OFFICE_PERSONNEL_UPDATED",
            entity_type=role,
            entity_id=personnel_id,
            metadata={"role": role, "email": existing["email"], "updated_fields": sorted(payload.model_fields_set)},
            ip_address=ip_address,
        )
        return self._to_office_personnel_item(role, existing)

    # ── 7. Departments CRUD ─────────────────────────────────────────────────

    async def list_departments(self) -> list[DepartmentResponse]:
        assert self._budget is not None
        rows = await self._budget.list_departments()
        return [DepartmentResponse(**r) for r in rows]

    async def create_department(
        self,
        admin: ActorProfileResponse,
        payload: DepartmentCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> DepartmentResponse:
        assert self._budget is not None
        existing = await self._budget.list_departments()
        if any(
            str(d["code"]).strip().upper() == payload.code or str(d["name"]).strip().lower() == payload.name.lower()
            for d in existing
        ):
            raise ConflictError("A department with this code or name already exists.", code="DEPARTMENT_EXISTS")
        created = await self._budget.create_department(code=payload.code, name=payload.name)
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="DEPARTMENT_CREATED",
            entity_type="department",
            entity_id=str(created["id"]),
            metadata={"code": created["code"], "name": created["name"]},
            ip_address=ip_address,
        )
        return DepartmentResponse(**created)

    async def update_department(
        self,
        admin: ActorProfileResponse,
        department_id: int,
        payload: DepartmentUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> DepartmentResponse:
        assert self._budget is not None
        existing = await self._budget.get_department_by_id(department_id)
        if not existing:
            raise NotFoundError("Department not found.", code="DEPARTMENT_NOT_FOUND")
        updates: dict[str, Any] = {}
        for key in ("code", "name", "is_active"):
            if key in payload.model_fields_set and getattr(payload, key) is not None:
                updates[key] = getattr(payload, key)
        if updates:
            updated = await self._budget.update_department(department_id, updates)
            if updated:
                existing = updated
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="DEPARTMENT_UPDATED",
            entity_type="department",
            entity_id=str(department_id),
            metadata=updates,
            ip_address=ip_address,
        )
        return DepartmentResponse(**existing)

    # ── 8. Campus Buildings & Rooms Management (Admin-Only) ─────────────────

    async def list_buildings(self) -> list[BuildingItem]:
        buildings, rooms = await asyncio.gather(
            self._categories.list_buildings(),
            self._categories.list_rooms(),
        )
        rooms_by_bldg: dict[int, list[RoomItem]] = {}
        for r in rooms:
            bid = int(r["building_id"])
            rooms_by_bldg.setdefault(bid, []).append(
                RoomItem(
                    id=int(r["id"]),
                    building_id=bid,
                    name=r["name"],
                    is_active=bool(r.get("is_active", True)),
                    created_at=str(r["created_at"]) if r.get("created_at") else None,
                )
            )
        return [
            BuildingItem(
                id=int(b["id"]),
                name=b["name"],
                code=b.get("code"),
                is_active=bool(b.get("is_active", True)),
                created_at=str(b["created_at"]) if b.get("created_at") else None,
                rooms=rooms_by_bldg.get(int(b["id"]), []),
            )
            for b in buildings
        ]

    async def create_building(
        self,
        admin: ActorProfileResponse,
        payload: BuildingCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> BuildingItem:
        existing = await self._categories.list_buildings()
        if any(str(b["name"]).strip().lower() == payload.name.lower() for b in existing):
            raise ConflictError(f"Building '{payload.name}' already exists.", code="BUILDING_EXISTS")
        created = await self._categories.create_building(name=payload.name, code=payload.code)
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="BUILDING_CREATED",
            entity_type="building",
            entity_id=str(created["id"]),
            metadata={"name": created["name"], "code": created.get("code")},
            ip_address=ip_address,
        )
        return BuildingItem(
            id=int(created["id"]),
            name=created["name"],
            code=created.get("code"),
            is_active=bool(created.get("is_active", True)),
            created_at=str(created["created_at"]) if created.get("created_at") else None,
            rooms=[],
        )

    async def update_building(
        self,
        admin: ActorProfileResponse,
        building_id: int,
        payload: BuildingUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> BuildingItem:
        existing = await self._categories.get_building_by_id(building_id)
        if not existing:
            raise NotFoundError("Building not found.", code="BUILDING_NOT_FOUND")

        fields_set = payload.model_fields_set
        updates: dict[str, Any] = {}
        if "name" in fields_set and payload.name is not None:
            all_bldgs = await self._categories.list_buildings()
            if any(
                int(b["id"]) != int(building_id)
                and str(b["name"]).strip().lower() == payload.name.lower()
                for b in all_bldgs
            ):
                raise ConflictError(f"Another building named '{payload.name}' already exists.", code="BUILDING_EXISTS")
            updates["name"] = payload.name
        if "code" in fields_set:
            updates["code"] = payload.code
        if "is_active" in fields_set and payload.is_active is not None:
            updates["is_active"] = payload.is_active

        if updates:
            updated = await self._categories.update_building(building_id, updates)
            if updated:
                existing = updated

        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="BUILDING_UPDATED",
            entity_type="building",
            entity_id=str(building_id),
            metadata=updates,
            ip_address=ip_address,
        )
        rooms = await self._categories.list_rooms(building_id=building_id)
        return BuildingItem(
            id=int(existing["id"]),
            name=existing["name"],
            code=existing.get("code"),
            is_active=bool(existing.get("is_active", True)),
            created_at=str(existing["created_at"]) if existing.get("created_at") else None,
            rooms=[
                RoomItem(
                    id=int(r["id"]),
                    building_id=int(r["building_id"]),
                    name=r["name"],
                    is_active=bool(r.get("is_active", True)),
                    created_at=str(r["created_at"]) if r.get("created_at") else None,
                )
                for r in rooms
            ],
        )

    async def delete_building(
        self,
        admin: ActorProfileResponse,
        building_id: int,
        *,
        ip_address: str | None = None,
    ) -> dict[str, str]:
        existing = await self._categories.get_building_by_id(building_id)
        if not existing:
            raise NotFoundError("Building not found.", code="BUILDING_NOT_FOUND")
        await self._categories.delete_building(building_id)
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="BUILDING_DELETED",
            entity_type="building",
            entity_id=str(building_id),
            metadata={"name": existing["name"]},
            ip_address=ip_address,
        )
        return {"message": f"Building '{existing['name']}' deleted."}

    async def create_room(
        self,
        admin: ActorProfileResponse,
        payload: RoomCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> RoomItem:
        bldg = await self._categories.get_building_by_id(payload.building_id)
        if not bldg:
            raise NotFoundError("Building not found.", code="BUILDING_NOT_FOUND")
        siblings = await self._categories.list_rooms(building_id=payload.building_id)
        if any(str(r["name"]).strip().lower() == payload.name.lower() for r in siblings):
            raise ConflictError(
                f"Room '{payload.name}' already exists in '{bldg['name']}'.",
                code="ROOM_EXISTS",
            )
        created = await self._categories.create_room(building_id=payload.building_id, name=payload.name)
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="ROOM_CREATED",
            entity_type="room",
            entity_id=str(created["id"]),
            metadata={"building_id": payload.building_id, "building_name": bldg["name"], "name": created["name"]},
            ip_address=ip_address,
        )
        return RoomItem(
            id=int(created["id"]),
            building_id=int(created["building_id"]),
            name=created["name"],
            is_active=bool(created.get("is_active", True)),
            created_at=str(created["created_at"]) if created.get("created_at") else None,
        )

    async def bulk_create_rooms(
        self,
        admin: ActorProfileResponse,
        payload: RoomBulkCreateRequest,
        *,
        ip_address: str | None = None,
    ) -> RoomBulkCreateResponse:
        bldg = await self._categories.get_building_by_id(payload.building_id)
        if not bldg:
            raise NotFoundError("Building not found.", code="BUILDING_NOT_FOUND")

        siblings = await self._categories.list_rooms(building_id=payload.building_id)
        existing_keys = {str(r["name"]).strip().lower() for r in siblings}

        seen_batch: set[str] = set()
        to_create: list[str] = []
        skipped: list[str] = []
        for name in payload.names:
            key = name.lower()
            if key in seen_batch:
                continue
            seen_batch.add(key)
            if key in existing_keys:
                skipped.append(name)
            else:
                to_create.append(name)

        if not to_create:
            raise ConflictError(
                f"All specified rooms already exist in '{bldg['name']}'.",
                code="ROOM_EXISTS",
            )

        rows = await self._categories.create_rooms_bulk(
            building_id=payload.building_id,
            names=to_create,
        )
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="ROOMS_BULK_CREATED",
            entity_type="building",
            entity_id=str(payload.building_id),
            metadata={
                "building_name": bldg["name"],
                "created_count": len(rows),
                "skipped_count": len(skipped),
                "names": [r["name"] for r in rows],
            },
            ip_address=ip_address,
        )
        items = [
            RoomItem(
                id=int(r["id"]),
                building_id=int(r["building_id"]),
                name=r["name"],
                is_active=bool(r.get("is_active", True)),
                created_at=str(r["created_at"]) if r.get("created_at") else None,
            )
            for r in rows
        ]
        return RoomBulkCreateResponse(created=items, skipped=skipped)

    async def update_room(
        self,
        admin: ActorProfileResponse,
        room_id: int,
        payload: RoomUpdateRequest,
        *,
        ip_address: str | None = None,
    ) -> RoomItem:
        existing = await self._categories.get_room_by_id(room_id)
        if not existing:
            raise NotFoundError("Room not found.", code="ROOM_NOT_FOUND")
        fields_set = payload.model_fields_set
        updates: dict[str, Any] = {}
        if "name" in fields_set and payload.name is not None:
            siblings = await self._categories.list_rooms(building_id=int(existing["building_id"]))
            if any(
                int(r["id"]) != int(room_id)
                and str(r["name"]).strip().lower() == payload.name.lower()
                for r in siblings
            ):
                raise ConflictError(f"Another room named '{payload.name}' already exists in this building.", code="ROOM_EXISTS")
            updates["name"] = payload.name
        if "is_active" in fields_set and payload.is_active is not None:
            updates["is_active"] = payload.is_active
        if updates:
            updated = await self._categories.update_room(room_id, updates)
            if updated:
                existing = updated
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="ROOM_UPDATED",
            entity_type="room",
            entity_id=str(room_id),
            metadata=updates,
            ip_address=ip_address,
        )
        return RoomItem(
            id=int(existing["id"]),
            building_id=int(existing["building_id"]),
            name=existing["name"],
            is_active=bool(existing.get("is_active", True)),
            created_at=str(existing["created_at"]) if existing.get("created_at") else None,
        )

    async def delete_room(
        self,
        admin: ActorProfileResponse,
        room_id: int,
        *,
        ip_address: str | None = None,
    ) -> dict[str, str]:
        existing = await self._categories.get_room_by_id(room_id)
        if not existing:
            raise NotFoundError("Room not found.", code="ROOM_NOT_FOUND")
        await self._categories.delete_room(room_id)
        await self._audit.record(
            actor_id=admin.id,
            actor_role="admin",
            action="ROOM_DELETED",
            entity_type="room",
            entity_id=str(room_id),
            metadata={"building_id": existing["building_id"], "name": existing["name"]},
            ip_address=ip_address,
        )
        return {"message": f"Room '{existing['name']}' deleted."}


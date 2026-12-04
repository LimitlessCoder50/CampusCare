"""FastAPI dependency injection wiring and role-based access control guards."""

import asyncio
import hashlib
import time
from typing import Annotated, Any
from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import extract_bearer_token, validate_jwt_token
from app.core.supabase import SupabaseGateway
from app.providers.email.base import EmailProvider
from app.providers.email.factory import build_email_provider
from app.providers.sms.base import SMSProvider
from app.providers.sms.factory import build_sms_provider
from app.providers.storage.base import StorageProvider
from app.providers.storage.factory import build_storage_provider
from app.repositories.admin_repo import AdminRepository
from app.repositories.budget_repo import BudgetRepository
from app.repositories.category_repo import CategoryRepository
from app.repositories.log_repo import LogRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.office_repo import OfficeRepository
from app.repositories.supply_repo import SupplyRepository
from app.repositories.ticket_repo import TicketRepository
from app.repositories.token_repo import TokenRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import ActorProfileResponse, PortalRole
from app.services.admin_service import AdminService
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService
from app.services.maintenance_service import MaintenanceService
from app.services.notification_service import NotificationService
from app.services.routing_service import RoutingService
from app.services.sms import AndroidSMSGatewayService
from app.services.supply_service import SupplyService
from app.services.ticket_service import TicketService


_SUPABASE_GATEWAYS: dict[tuple[str, str, str], SupabaseGateway] = {}


def get_supabase_gateway(
    settings: Annotated[Settings, Depends(get_settings)],
) -> SupabaseGateway:
    key = (
        settings.supabase_url.rstrip("/"),
        settings.supabase_anon_key,
        settings.supabase_service_role_key,
    )
    gw = _SUPABASE_GATEWAYS.get(key)
    if gw is None:
        if len(_SUPABASE_GATEWAYS) > 16:
            _SUPABASE_GATEWAYS.clear()
        gw = SupabaseGateway(settings)
        _SUPABASE_GATEWAYS[key] = gw
    return gw


def get_email_provider(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
) -> EmailProvider:
    return build_email_provider(settings, log_repo=LogRepository(db))


def get_sms_provider(
    settings: Annotated[Settings, Depends(get_settings)],
) -> SMSProvider:
    return build_sms_provider(settings)


def get_storage_provider(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
) -> StorageProvider:
    return build_storage_provider(settings, db)


def get_user_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> UserRepository:
    return UserRepository(db)


def get_maintenance_repo(
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
) -> MaintenanceRepository:
    return MaintenanceRepository(db)


def get_admin_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> AdminRepository:
    return AdminRepository(db)


def get_category_repo(
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
) -> CategoryRepository:
    return CategoryRepository(db)


def get_token_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> TokenRepository:
    return TokenRepository(db)


def get_log_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> LogRepository:
    return LogRepository(db)


def get_ticket_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> TicketRepository:
    return TicketRepository(db)


def get_office_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> OfficeRepository:
    return OfficeRepository(db)


def get_supply_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> SupplyRepository:
    return SupplyRepository(db)


def get_budget_repo(db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)]) -> BudgetRepository:
    return BudgetRepository(db)


def get_audit_service(log_repo: Annotated[LogRepository, Depends(get_log_repo)]) -> AuditService:
    return AuditService(log_repo)


def get_sms_gateway_service(
    settings: Annotated[Settings, Depends(get_settings)],
    log_repo: Annotated[LogRepository, Depends(get_log_repo)],
) -> AndroidSMSGatewayService:
    return AndroidSMSGatewayService(settings=settings, log_repo=log_repo)


def get_notification_service(
    settings: Annotated[Settings, Depends(get_settings)],
    sms_provider: Annotated[SMSProvider, Depends(get_sms_provider)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    log_repo: Annotated[LogRepository, Depends(get_log_repo)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    sms_gateway: Annotated[AndroidSMSGatewayService, Depends(get_sms_gateway_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
) -> NotificationService:
    return NotificationService(
        settings=settings,
        sms_provider=sms_provider,
        email_provider=email_provider,
        log_repo=log_repo,
        ticket_repo=ticket_repo,
        maintenance_repo=maintenance_repo,
        category_repo=category_repo,
        audit_service=audit_service,
        sms_gateway=sms_gateway,
        user_repo=user_repo,
    )


def get_routing_service(
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    notification_service: Annotated[NotificationService, Depends(get_notification_service)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> RoutingService:
    return RoutingService(
        ticket_repo=ticket_repo,
        maintenance_repo=maintenance_repo,
        category_repo=category_repo,
        notification_service=notification_service,
        audit_service=audit_service,
    )


def get_ticket_service(
    settings: Annotated[Settings, Depends(get_settings)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    storage: Annotated[StorageProvider, Depends(get_storage_provider)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> TicketService:
    return TicketService(
        settings=settings,
        ticket_repo=ticket_repo,
        category_repo=category_repo,
        maintenance_repo=maintenance_repo,
        storage=storage,
        audit_service=audit_service,
    )


def get_maintenance_service(
    settings: Annotated[Settings, Depends(get_settings)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    storage: Annotated[StorageProvider, Depends(get_storage_provider)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    supply_repo: Annotated[SupplyRepository, Depends(get_supply_repo)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
) -> MaintenanceService:
    return MaintenanceService(
        settings=settings,
        ticket_repo=ticket_repo,
        maintenance_repo=maintenance_repo,
        user_repo=user_repo,
        category_repo=category_repo,
        storage=storage,
        audit_service=audit_service,
        supply_repo=supply_repo,
        budget_repo=budget_repo,
    )


def get_supply_service(
    settings: Annotated[Settings, Depends(get_settings)],
    supply_repo: Annotated[SupplyRepository, Depends(get_supply_repo)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    storage: Annotated[StorageProvider, Depends(get_storage_provider)],
) -> SupplyService:
    return SupplyService(
        settings=settings,
        supply_repo=supply_repo,
        budget_repo=budget_repo,
        ticket_repo=ticket_repo,
        maintenance_repo=maintenance_repo,
        office_repo=office_repo,
        category_repo=category_repo,
        email_provider=email_provider,
        audit_service=audit_service,
        user_repo=user_repo,
        storage=storage,
    )


def get_budget_service(
    settings: Annotated[Settings, Depends(get_settings)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
    supply_repo: Annotated[SupplyRepository, Depends(get_supply_repo)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    storage: Annotated[StorageProvider, Depends(get_storage_provider)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> BudgetService:
    return BudgetService(
        settings=settings,
        budget_repo=budget_repo,
        supply_repo=supply_repo,
        ticket_repo=ticket_repo,
        office_repo=office_repo,
        maintenance_repo=maintenance_repo,
        category_repo=category_repo,
        user_repo=user_repo,
        storage=storage,
        email_provider=email_provider,
        audit_service=audit_service,
    )


def get_admin_service(
    settings: Annotated[Settings, Depends(get_settings)],
    ticket_repo: Annotated[TicketRepository, Depends(get_ticket_repo)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    log_repo: Annotated[LogRepository, Depends(get_log_repo)],
    storage: Annotated[StorageProvider, Depends(get_storage_provider)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
) -> AdminService:
    return AdminService(
        settings=settings,
        ticket_repo=ticket_repo,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        category_repo=category_repo,
        log_repo=log_repo,
        storage=storage,
        email_provider=email_provider,
        audit_service=audit_service,
        office_repo=office_repo,
        budget_repo=budget_repo,
    )


def get_auth_service(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    token_repo: Annotated[TokenRepository, Depends(get_token_repo)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> AuthService:
    return AuthService(
        settings=settings,
        db=db,
        email_provider=email_provider,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        category_repo=category_repo,
        token_repo=token_repo,
        audit_service=audit_service,
        office_repo=office_repo,
    )


# ── RBAC Actors (Enforcing Separate Tables) ─────────────────────────────────

_ACTOR_CACHE: dict[tuple[str, str | None, str], tuple[float, ActorProfileResponse]] = {}
_ACTOR_INFLIGHT: dict[tuple[int, str, str | None, str], asyncio.Future[ActorProfileResponse]] = {}
_ACTOR_CACHE_TTL = 60.0


def invalidate_actor_cache(actor_id: str | None = None) -> None:
    """Clear cached RBAC actor profiles after profile or duty status updates."""
    if actor_id is None:
        _ACTOR_CACHE.clear()
        return
    stale_keys = [k for k, (_, profile) in _ACTOR_CACHE.items() if profile.id == actor_id]
    for k in stale_keys:
        _ACTOR_CACHE.pop(k, None)


def invalidate_actor_token(token: str) -> None:
    """Clear cached RBAC actor entries associated with a specific bearer token on logout."""
    if not token:
        return
    tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    stale_keys = [k for k in _ACTOR_CACHE if k[2] == tok_hash]
    for k in stale_keys:
        _ACTOR_CACHE.pop(k, None)


async def _resolve_actor(
    *,
    token: str,
    expected_role: PortalRole | None,
    db: SupabaseGateway,
    auth_service: AuthService,
    user_repo: UserRepository,
    maintenance_repo: MaintenanceRepository,
    admin_repo: AdminRepository,
    office_repo: OfficeRepository,
) -> ActorProfileResponse:
    use_cache = type(db) is SupabaseGateway
    cache_key: tuple[str, str | None, str] | None = None
    inflight_key: tuple[int, str, str | None, str] | None = None
    fut: asyncio.Future[ActorProfileResponse] | None = None
    if use_cache:
        jwt_exp = validate_jwt_token(token)
        tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        cache_key = (db._base_url, expected_role, tok_hash)
        cached = _ACTOR_CACHE.get(cache_key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        loop = asyncio.get_running_loop()
        inflight_key = (id(loop), db._base_url, expected_role, tok_hash)
        existing_fut = _ACTOR_INFLIGHT.get(inflight_key)
        if existing_fut is not None:
            return await existing_fut
        fut = loop.create_future()
        _ACTOR_INFLIGHT[inflight_key] = fut

    try:
        auth_user = await db.get_user_from_token(token)
        user_id = str(auth_user.get("id") or "")
        if not user_id:
            raise AuthenticationError("Invalid authentication token.")

        role_lookups: list[tuple[PortalRole, Any]] = []
        if expected_role is None or expected_role == "user":
            role_lookups.append(("user", user_repo.get_by_id(user_id)))
        if expected_role is None or expected_role == "maintenance":
            role_lookups.append(("maintenance", maintenance_repo.get_by_id(user_id)))
        if expected_role is None or expected_role == "supply_office":
            role_lookups.append(("supply_office", office_repo.get_by_id("supply_office", user_id)))
        if expected_role is None or expected_role == "budget_office":
            role_lookups.append(("budget_office", office_repo.get_by_id("budget_office", user_id)))
        if expected_role is None or expected_role == "admin":
            role_lookups.append(("admin", admin_repo.get_by_id(user_id)))

        rows = (
            await asyncio.gather(*(coro for _, coro in role_lookups))
            if len(role_lookups) > 1
            else [await role_lookups[0][1]]
        )
        candidates = [(role, row) for (role, _), row in zip(role_lookups, rows)]

        for role, row in candidates:
            if row is not None:
                if not row.get("is_active", True):
                    raise AuthorizationError("Account has been deactivated.", code="ACCOUNT_DISABLED")
                profile = await auth_service.build_actor_profile(role, row)
                if use_cache and cache_key is not None:
                    if len(_ACTOR_CACHE) > 512:
                        _ACTOR_CACHE.clear()
                    actor_ttl = _ACTOR_CACHE_TTL
                    if jwt_exp is not None:
                        actor_ttl = min(actor_ttl, max(0.0, jwt_exp - time.time()))
                    _ACTOR_CACHE[cache_key] = (time.monotonic() + actor_ttl, profile)
                if fut is not None and not fut.done():
                    fut.set_result(profile)
                return profile

        if expected_role is not None:
            raise AuthorizationError(
                f"Access restricted: {expected_role} privileges required.",
                code="ROLE_FORBIDDEN",
            )
        raise AuthorizationError("No active CampusCare account record found.")
    except BaseException as exc:
        if fut is not None and not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        if inflight_key is not None:
            _ACTOR_INFLIGHT.pop(inflight_key, None)


async def get_current_any_actor(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role=None,
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


async def get_current_user(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role="user",
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


async def get_current_completed_user(
    user: Annotated[ActorProfileResponse, Depends(get_current_user)],
) -> ActorProfileResponse:
    if not user.profile_completed or not user.school_id:
        raise AuthorizationError(
            "Please enter your School ID number before proceeding.",
            code="SCHOOL_ID_REQUIRED",
        )
    return user


async def get_current_maintenance(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role="maintenance",
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


async def get_current_supply_office(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role="supply_office",
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


async def get_current_budget_office(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role="budget_office",
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


async def get_current_admin(
    token: Annotated[str, Depends(extract_bearer_token)],
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    maintenance_repo: Annotated[MaintenanceRepository, Depends(get_maintenance_repo)],
    admin_repo: Annotated[AdminRepository, Depends(get_admin_repo)],
    office_repo: Annotated[OfficeRepository, Depends(get_office_repo)],
) -> ActorProfileResponse:
    return await _resolve_actor(
        token=token,
        expected_role="admin",
        db=db,
        auth_service=auth_service,
        user_repo=user_repo,
        maintenance_repo=maintenance_repo,
        admin_repo=admin_repo,
        office_repo=office_repo,
    )


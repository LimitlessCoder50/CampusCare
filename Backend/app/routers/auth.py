"""Authentication, OTP signup, Google OAuth sync, invites, and password reset routes."""

from collections import deque
import time
from typing import Annotated
from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response

from app.core.config import Settings, get_settings
from app.core.dependencies import (
    get_auth_service,
    get_current_any_actor,
    get_current_user,
    get_supabase_gateway,
    invalidate_actor_cache,
    invalidate_actor_token,
)
from app.core.exceptions import AuthenticationError, RateLimitError
from app.core.supabase import SupabaseGateway
from app.schemas.auth import (
    ActorProfileResponse,
    AuthSessionResponse,
    ChangePasswordRequest,
    CompleteSchoolIdRequest,
    ForgotPasswordRequest,
    GoogleSyncRequest,
    MaintenanceActivateRequest,
    MaintenanceInviteVerifyResponse,
    OfficeActivateRequest,
    OfficeInviteVerifyResponse,
    PortalLoginRequest,
    PortalRole,
    RefreshSessionRequest,
    RegisterInitRequest,
    RegisterInitResponse,
    RegisterResendOtpRequest,
    RegisterVerifyOtpRequest,
    ResetPasswordConfirmRequest,
    ResetPasswordConfirmResponse,
    ResetPasswordVerifyResponse,
    UserNameUpdateRequest,
)
from app.schemas.common import MessageResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    return forwarded_proto.split(",")[0].strip().lower() == "https"


_AUTH_RATE_WINDOW_SECONDS = 60.0
_AUTH_RATE_BUCKETS: dict[tuple[str, str], deque[float]] = {}


def _enforce_auth_rate_limit(endpoint_key: str, client_ip: str | None, limit_per_minute: int) -> None:
    if limit_per_minute <= 0:
        return
    ip_key = (client_ip or "unknown").strip() or "unknown"
    key = (endpoint_key, ip_key)
    now = time.monotonic()
    cutoff = now - _AUTH_RATE_WINDOW_SECONDS
    if len(_AUTH_RATE_BUCKETS) > 2048:
        _AUTH_RATE_BUCKETS.clear()
    bucket = _AUTH_RATE_BUCKETS.get(key)
    if bucket is None:
        bucket = deque()
        _AUTH_RATE_BUCKETS[key] = bucket
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= limit_per_minute:
        raise RateLimitError(
            "Too many authentication requests. Please wait a moment and try again.",
            code="AUTH_RATE_LIMITED",
        )
    bucket.append(now)


COOKIE_PATH = "/api/v1/auth"
PORTAL_ROLES: tuple[PortalRole, ...] = ("user", "maintenance", "supply_office", "budget_office", "admin")


def _refresh_cookie_name(role: PortalRole) -> str:
    return f"cc_refresh_{role}"


def _remember_cookie_name(role: PortalRole) -> str:
    return f"cc_remember_{role}"


def _set_refresh_cookie(
    response: Response,
    settings: Settings,
    *,
    role: PortalRole,
    refresh_token: str | None,
    remember_me: bool = False,
    request: Request | None = None,
) -> None:
    if not refresh_token:
        return
    secure = settings.app_env.lower() == "production" or (
        request is not None and _is_https_request(request)
    )
    max_age = (
        settings.remember_me_days * 86400
        if remember_me
        else settings.inactivity_timeout_minutes * 60
    )
    response.set_cookie(
        key=_refresh_cookie_name(role),
        value=refresh_token,
        max_age=max_age,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    response.set_cookie(
        key=_remember_cookie_name(role),
        value="1" if remember_me else "0",
        max_age=max_age,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    response.set_cookie(
        key="cc_portal_role",
        value=role,
        max_age=max_age,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )


def _clear_refresh_cookies(
    response: Response,
    *,
    role: PortalRole | None = None,
) -> None:
    targets = (role,) if role else PORTAL_ROLES
    for r in targets:
        response.delete_cookie(key=_refresh_cookie_name(r), path=COOKIE_PATH)
        response.delete_cookie(key=_remember_cookie_name(r), path=COOKIE_PATH)
    if role is None:
        response.delete_cookie(key="cc_portal_role", path=COOKIE_PATH)


@router.post("/login", response_model=AuthSessionResponse)
async def login(
    payload: PortalLoginRequest,
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthSessionResponse:
    ip = _client_ip(request)
    _enforce_auth_rate_limit("login", ip, settings.auth_rate_limit_per_minute)
    session = await auth_service.login(payload, ip_address=ip)
    _set_refresh_cookie(
        response,
        settings,
        role=session.role,
        refresh_token=session.refresh_token,
        remember_me=payload.remember_me,
        request=request,
    )
    return session


@router.post("/refresh", response_model=AuthSessionResponse)
async def refresh_session(
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    portal_role: Annotated[PortalRole | None, Query()] = None,
    payload: Annotated[RefreshSessionRequest | None, Body()] = None,
) -> AuthSessionResponse:
    resolved_role: PortalRole | None = portal_role or (payload.portal_role if payload else None)
    if resolved_role not in PORTAL_ROLES:
        cookie_role = request.cookies.get("cc_portal_role")
        if cookie_role in PORTAL_ROLES:
            resolved_role = cookie_role  # type: ignore[assignment]
        else:
            present = [r for r in PORTAL_ROLES if request.cookies.get(_refresh_cookie_name(r))]
            resolved_role = present[0] if len(present) == 1 else "user"

    cookie_token = request.cookies.get(_refresh_cookie_name(resolved_role))
    body_token = (payload.refresh_token or "").strip() if payload and payload.refresh_token else None
    refresh_token = cookie_token or body_token
    if not refresh_token:
        _clear_refresh_cookies(response, role=resolved_role)
        raise AuthenticationError("Session expired. Please sign in again.")

    try:
        session = await auth_service.refresh_portal_session(refresh_token, resolved_role)
    except Exception:
        _clear_refresh_cookies(response, role=resolved_role)
        raise

    remember_me = request.cookies.get(_remember_cookie_name(resolved_role)) == "1"
    _set_refresh_cookie(
        response,
        settings,
        role=resolved_role,
        refresh_token=session.refresh_token,
        remember_me=remember_me,
        request=request,
    )
    return session


@router.post("/logout", response_model=MessageResponse)
async def logout(
    response: Response,
    db: Annotated[SupabaseGateway, Depends(get_supabase_gateway)],
    portal_role: Annotated[PortalRole | None, Query()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> MessageResponse:
    _clear_refresh_cookies(response, role=portal_role)
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
        if raw_token:
            invalidate_actor_token(raw_token)
            try:
                await db.sign_out(raw_token)
            except Exception:
                pass
    return MessageResponse(message="Signed out successfully.")


@router.get("/me", response_model=ActorProfileResponse)
async def get_me(
    actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
) -> ActorProfileResponse:
    return actor


# ── Student / Faculty Manual OTP Registration ──────────────────────────────


@router.post("/register/initiate", response_model=RegisterInitResponse)
async def register_initiate(
    payload: RegisterInitRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> RegisterInitResponse:
    return await auth_service.initiate_user_registration(payload, ip_address=_client_ip(request))


@router.post("/register/verify-otp", response_model=ActorProfileResponse)
async def register_verify_otp(
    payload: RegisterVerifyOtpRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorProfileResponse:
    return await auth_service.verify_user_registration_otp(payload, ip_address=_client_ip(request))


@router.post("/register/resend-otp", response_model=RegisterInitResponse)
async def register_resend_otp(
    payload: RegisterResendOtpRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> RegisterInitResponse:
    return await auth_service.resend_user_registration_otp(payload)


# ── Student / Faculty Google OAuth + Mandatory School ID ────────────────────


@router.post("/google/sync", response_model=AuthSessionResponse)
async def google_sync(
    payload: GoogleSyncRequest,
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthSessionResponse:
    session = await auth_service.sync_google_user(payload, ip_address=_client_ip(request))
    _set_refresh_cookie(
        response,
        settings,
        role=session.role,
        refresh_token=session.refresh_token,
        remember_me=False,
        request=request,
    )
    return session


@router.post("/users/school-id", response_model=ActorProfileResponse)
async def complete_school_id(
    payload: CompleteSchoolIdRequest,
    request: Request,
    user: Annotated[ActorProfileResponse, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorProfileResponse:
    updated = await auth_service.complete_school_id(
        user_id=user.id,
        school_id=payload.school_id,
        ip_address=_client_ip(request),
    )
    invalidate_actor_cache(user.id)
    return updated


@router.patch("/users/profile", response_model=ActorProfileResponse)
async def update_user_profile(
    payload: UserNameUpdateRequest,
    request: Request,
    user: Annotated[ActorProfileResponse, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorProfileResponse:
    updated = await auth_service.update_user_name(
        user_id=user.id,
        payload=payload,
        ip_address=_client_ip(request),
    )
    invalidate_actor_cache(user.id)
    return updated


# ── Password Recovery & Profile Change Password ─────────────────────────────


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MessageResponse:
    ip = _client_ip(request)
    _enforce_auth_rate_limit("forgot_password", ip, settings.auth_rate_limit_per_minute)
    return await auth_service.forgot_password(payload, ip_address=ip)


@router.post("/profile/request-password-reset", response_model=MessageResponse)
async def profile_request_password_reset(
    request: Request,
    actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> MessageResponse:
    return await auth_service.request_profile_password_reset(
        actor=actor,
        ip_address=_client_ip(request),
    )


@router.post("/profile/change-password", response_model=MessageResponse)
async def profile_change_password(
    payload: ChangePasswordRequest,
    request: Request,
    actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> MessageResponse:
    return await auth_service.change_password(
        actor=actor,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.get("/reset-password/verify", response_model=ResetPasswordVerifyResponse)
async def verify_reset_token(
    token: Annotated[str, Query(min_length=10)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ResetPasswordVerifyResponse:
    return await auth_service.verify_reset_token(token)


@router.post("/reset-password/confirm", response_model=ResetPasswordConfirmResponse)
async def confirm_reset_password(
    payload: ResetPasswordConfirmRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ResetPasswordConfirmResponse:
    return await auth_service.confirm_reset_password(payload, ip_address=_client_ip(request))


# ── Maintenance Personnel Email Invitation Activation ───────────────────────


@router.get("/maintenance/invitation/verify", response_model=MaintenanceInviteVerifyResponse)
async def verify_maintenance_invitation(
    token: Annotated[str, Query(min_length=10)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> MaintenanceInviteVerifyResponse:
    return await auth_service.verify_maintenance_invite(token)


@router.post("/maintenance/invitation/activate", response_model=ActorProfileResponse)
async def activate_maintenance_invitation(
    payload: MaintenanceActivateRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorProfileResponse:
    return await auth_service.activate_maintenance_invite(payload, ip_address=_client_ip(request))


# ── Supply Office & Budget Office Email Invitation Activation ───────────────


@router.get("/office/invitation/verify", response_model=OfficeInviteVerifyResponse)
async def verify_office_invitation(
    token: Annotated[str, Query(min_length=10)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> OfficeInviteVerifyResponse:
    return await auth_service.verify_office_invite(token)


@router.post("/office/invitation/activate", response_model=ActorProfileResponse)
async def activate_office_invitation(
    payload: OfficeActivateRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorProfileResponse:
    return await auth_service.activate_office_invite(payload, ip_address=_client_ip(request))


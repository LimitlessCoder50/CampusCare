"""Authentication, OTP registration, Google OAuth sync, invites, and password recovery."""

from datetime import datetime, timedelta, timezone
import hmac
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from app.core.security import (
    decrypt_secret,
    encrypt_secret,
    generate_otp,
    generate_secure_token,
    hash_token,
    normalize_ph_phone,
    split_google_name,
    validate_email_domain,
)
from app.core.supabase import SupabaseGateway
from app.providers.email.base import EmailProvider
from app.providers.email.templates import (
    build_password_reset_email,
    build_registration_otp_email,
)
from app.repositories.admin_repo import AdminRepository
from app.repositories.category_repo import CategoryRepository
from app.repositories.maintenance_repo import MaintenanceRepository
from app.repositories.office_repo import OfficeRepository
from app.repositories.token_repo import TokenRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import (
    ActorProfileResponse,
    AuthSessionResponse,
    CategoryBadge,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    GoogleSyncRequest,
    MaintenanceActivateRequest,
    MaintenanceInviteVerifyResponse,
    OfficeActivateRequest,
    OfficeInviteVerifyResponse,
    OfficeRole,
    PortalLoginRequest,
    PortalRole,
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
from app.services.audit_service import AuditService

_PORTAL_LABELS: dict[PortalRole, str] = {
    "user": "Student / Faculty Portal",
    "maintenance": "Maintenance Personnel Portal",
    "supply_office": "Supply Office Portal",
    "budget_office": "Budget Office Portal",
    "admin": "Administrator Portal",
}

_PORTAL_LOGIN_PATHS: dict[PortalRole, str] = {
    "user": "/users/login.html",
    "maintenance": "/users/login.html",
    "supply_office": "/users/login.html",
    "budget_office": "/users/login.html",
    "admin": "/admin/login.html",
}


def _parse_iso_dt(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class AuthService:
    """Orchestrates authentication, registration, invitations, and password recovery."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: SupabaseGateway,
        email_provider: EmailProvider,
        user_repo: UserRepository,
        maintenance_repo: MaintenanceRepository,
        admin_repo: AdminRepository,
        category_repo: CategoryRepository,
        token_repo: TokenRepository,
        audit_service: AuditService,
        office_repo: OfficeRepository | None = None,
    ) -> None:
        self._settings = settings
        self._db = db
        self._email = email_provider
        self._users = user_repo
        self._maintenance = maintenance_repo
        self._admins = admin_repo
        self._categories = category_repo
        self._tokens = token_repo
        self._audit = audit_service
        self._offices = office_repo or OfficeRepository(db)

    # ── Shared Helpers ──────────────────────────────────────────────────────

    async def _email_exists_anywhere(self, email: str) -> bool:
        return bool(
            await self._users.get_by_email(email)
            or await self._maintenance.get_by_email(email)
            or await self._offices.find_by_email_any(email)
            or await self._admins.get_by_email(email)
        )

    async def _get_actor_row_by_role(self, user_id: str, role: PortalRole) -> dict[str, Any] | None:
        if role == "user":
            return await self._users.get_by_id(user_id)
        if role == "maintenance":
            return await self._maintenance.get_by_id(user_id)
        if role in ("supply_office", "budget_office"):
            return await self._offices.get_by_id(role, user_id)
        return await self._admins.get_by_id(user_id)

    async def _get_actor_row_by_email(self, email: str, role: PortalRole) -> dict[str, Any] | None:
        if role == "user":
            return await self._users.get_by_email(email)
        if role == "maintenance":
            return await self._maintenance.get_by_email(email)
        if role in ("supply_office", "budget_office"):
            return await self._offices.get_by_email(role, email)
        return await self._admins.get_by_email(email)

    @staticmethod
    def _extract_avatar_url(auth_user: dict[str, Any] | None) -> str | None:
        meta = (auth_user or {}).get("user_metadata") or {}
        raw = meta.get("avatar_url") or meta.get("picture")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        return None

    async def _find_staff_actor(
        self,
        *,
        user_id: str | None = None,
        email: str | None = None,
    ) -> tuple[PortalRole, dict[str, Any]] | None:
        clean_email = email.strip().lower() if email else None
        for role in ("maintenance", "supply_office", "budget_office"):
            if user_id:
                row = await self._get_actor_row_by_role(user_id, role)
                if row:
                    return role, row
            if clean_email:
                row = await self._get_actor_row_by_email(clean_email, role)
                if row:
                    return role, row
        return None

    async def _find_non_admin_actor(
        self,
        *,
        user_id: str | None = None,
        email: str | None = None,
    ) -> tuple[PortalRole, dict[str, Any]] | None:
        staff = await self._find_staff_actor(user_id=user_id, email=email)
        if staff:
            return staff
        if user_id:
            row = await self._users.get_by_id(user_id)
            if row:
                return "user", row
        if email:
            row = await self._users.get_by_email(email.strip().lower())
            if row:
                return "user", row
        return None

    async def _has_pending_staff_invitation(self, email: str) -> bool:
        clean_email = email.strip().lower()
        now = datetime.now(timezone.utc)
        maint_inv = await self._maintenance.get_pending_invitation_by_email(clean_email)
        if maint_inv:
            if _parse_iso_dt(maint_inv["expires_at"]) > now:
                return True
            await self._maintenance.mark_invitation_expired(str(maint_inv["id"]))

        office_inv = await self._offices.get_pending_invitation_by_email(clean_email)
        if office_inv:
            if _parse_iso_dt(office_inv["expires_at"]) > now:
                return True
            await self._offices.mark_invitation_expired(str(office_inv["id"]))
        return False

    async def build_actor_profile(
        self,
        role: PortalRole,
        row: dict[str, Any],
        *,
        avatar_url: str | None = None,
    ) -> ActorProfileResponse:
        if role == "user":
            return ActorProfileResponse(
                id=str(row["id"]),
                role="user",
                email=row["email"],
                first_name=row["first_name"],
                middle_name=row.get("middle_name"),
                last_name=row["last_name"],
                school_id=row.get("school_id"),
                profile_completed=bool(row.get("profile_completed")),
                avatar_url=avatar_url,
                is_active=bool(row.get("is_active", True)),
            )
        if role == "maintenance":
            raw_specs = await self._maintenance.get_specialties(str(row["id"]))
            specs = [CategoryBadge(**spec) for spec in raw_specs]
            return ActorProfileResponse(
                id=str(row["id"]),
                role="maintenance",
                email=row["email"],
                first_name=row["first_name"],
                middle_name=row.get("middle_name"),
                last_name=row["last_name"],
                department=row.get("department"),
                phone_number=row.get("phone_number"),
                avatar_url=avatar_url,
                is_available=bool(row.get("is_available", True)),
                specialties=specs,
                is_active=bool(row.get("is_active", True)),
            )
        if role in ("supply_office", "budget_office"):
            return ActorProfileResponse(
                id=str(row["id"]),
                role=role,
                email=row["email"],
                first_name=row["first_name"],
                middle_name=row.get("middle_name"),
                last_name=row["last_name"],
                phone_number=row.get("phone_number"),
                avatar_url=avatar_url,
                is_active=bool(row.get("is_active", True)),
            )
        return ActorProfileResponse(
            id=str(row["id"]),
            role="admin",
            email=row["email"],
            first_name=row["first_name"],
            middle_name=row.get("middle_name"),
            last_name=row["last_name"],
            avatar_url=avatar_url,
            is_active=bool(row.get("is_active", True)),
        )

    # ── 1. Unified Non-Admin Login & Isolated Admin Login ───────────────────

    async def login(self, payload: PortalLoginRequest, *, ip_address: str | None = None) -> AuthSessionResponse:
        email = payload.email.strip().lower()
        auth_res = await self._db.sign_in_with_password(email, payload.password)
        auth_user = auth_res.get("user") or {}
        user_id = str(auth_user.get("id") or "")
        avatar_url = self._extract_avatar_url(auth_user)

        resolved_role: PortalRole
        row: dict[str, Any] | None = None

        if payload.portal_role == "admin":
            row = await self._admins.get_by_id(user_id)
            if not row:
                # Never disclose that an account belongs to another portal
                raise AuthenticationError("Incorrect email or password.")
            resolved_role = "admin"
        elif payload.portal_role in ("maintenance", "supply_office", "budget_office"):
            row = await self._get_actor_row_by_role(user_id, payload.portal_role)
            if not row:
                raise AuthenticationError("Incorrect email or password.")
            resolved_role = payload.portal_role
        else:
            # Unified login page (users/login.html): strictly block admin accounts
            if await self._admins.get_by_id(user_id) or await self._admins.get_by_email(email):
                raise AuthenticationError("Incorrect email or password.")

            matched = await self._find_non_admin_actor(user_id=user_id, email=email)
            if not matched:
                if await self._has_pending_staff_invitation(email):
                    raise AuthorizationError(
                        "Your staff invitation is still pending activation. "
                        "Please complete your account setup using the invitation link sent to your email.",
                        code="INVITE_PENDING",
                    )
                raise AuthenticationError("Incorrect email or password.")
            resolved_role, row = matched

        if not row.get("is_active", True):
            raise AuthorizationError(
                "Your account has been deactivated. Please contact the system administrator.",
                code="ACCOUNT_DISABLED",
            )

        profile = await self.build_actor_profile(resolved_role, row, avatar_url=avatar_url)
        requires_school_id = (
            resolved_role == "user"
            and (not profile.profile_completed or not profile.school_id)
        )

        await self._audit.record(
            actor_id=user_id,
            actor_role=resolved_role,
            action=f"{resolved_role.upper()}_LOGIN",
            entity_type=resolved_role,
            entity_id=user_id,
            metadata={"email": email},
            ip_address=ip_address,
        )

        return AuthSessionResponse(
            access_token=auth_res["access_token"],
            refresh_token=auth_res.get("refresh_token"),
            expires_in=auth_res.get("expires_in"),
            role=resolved_role,
            requires_school_id=requires_school_id,
            profile=profile,
        )

    async def refresh_portal_session(self, refresh_token: str, portal_role: PortalRole) -> AuthSessionResponse:
        auth_res = await self._db.refresh_session(refresh_token)
        auth_user = auth_res.get("user") or {}
        user_id = str(auth_user.get("id") or "")
        row = await self._get_actor_row_by_role(user_id, portal_role)
        if not row or not row.get("is_active", True):
            raise AuthorizationError("Session is no longer valid for this portal.")
        profile = await self.build_actor_profile(portal_role, row)
        requires_school_id = portal_role == "user" and (not profile.profile_completed or not profile.school_id)
        return AuthSessionResponse(
            access_token=auth_res["access_token"],
            refresh_token=auth_res.get("refresh_token"),
            expires_in=auth_res.get("expires_in"),
            role=portal_role,
            requires_school_id=requires_school_id,
            profile=profile,
        )

    # ── 2. Manual Registration + 6-Digit Email OTP (Users Only) ─────────────

    async def initiate_user_registration(
        self,
        payload: RegisterInitRequest,
        *,
        ip_address: str | None = None,
    ) -> RegisterInitResponse:
        email = validate_email_domain(str(payload.email), self._settings.allowed_email_domain)

        if await self._email_exists_anywhere(email):
            raise ConflictError(
                "A user with this email address has already been registered.",
                code="EMAIL_ALREADY_REGISTERED",
            )

        existing_school_id = await self._users.get_by_school_id(payload.school_id)
        if existing_school_id:
            raise ConflictError(
                "This School ID number is already registered to another account.",
                code="SCHOOL_ID_TAKEN",
            )

        otp_code = generate_otp(6)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=self._settings.otp_expiry_minutes)

        await self._users.upsert_registration_otp(
            {
                "email": email,
                "first_name": payload.first_name,
                "middle_name": payload.middle_name,
                "last_name": payload.last_name,
                "school_id": payload.school_id,
                "password_ciphertext": encrypt_secret(payload.password, self._settings.app_secret_key),
                "otp_hash": hash_token(f"{email}:{otp_code}"),
                "attempts": 0,
                "expires_at": expires_at.isoformat(),
                "last_sent_at": now.isoformat(),
            }
        )

        msg = build_registration_otp_email(
            to_email=email,
            first_name=payload.first_name,
            otp_code=otp_code,
            expiry_minutes=self._settings.otp_expiry_minutes,
        )
        await self._email.send(msg)

        await self._audit.record(
            actor_id=None,
            actor_role="system",
            action="USER_REGISTRATION_OTP_SENT",
            entity_type="auth",
            entity_id=email,
            metadata={"school_id": payload.school_id},
            ip_address=ip_address,
        )

        return RegisterInitResponse(
            message="Verification code sent to your email address.",
            email=email,
            expires_in_seconds=self._settings.otp_expiry_minutes * 60,
            cooldown_seconds=self._settings.otp_resend_cooldown_seconds,
        )

    async def verify_user_registration_otp(
        self,
        payload: RegisterVerifyOtpRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        email = str(payload.email).strip().lower()
        pending = await self._users.get_registration_otp(email)
        if not pending:
            raise NotFoundError("No pending registration found for this email. Please sign up again.")

        now = datetime.now(timezone.utc)
        if _parse_iso_dt(pending["expires_at"]) <= now:
            raise ValidationError(
                "Your verification code has expired. Please request a new code.",
                code="OTP_EXPIRED",
            )

        attempts = int(pending.get("attempts") or 0)
        if attempts >= self._settings.otp_max_attempts:
            raise RateLimitError(
                "Too many invalid attempts. Please resend a new verification code.",
                code="OTP_MAX_ATTEMPTS",
            )

        expected_hash = pending["otp_hash"]
        provided_hash = hash_token(f"{email}:{payload.otp}")
        if not hmac.compare_digest(expected_hash, provided_hash):
            await self._users.increment_otp_attempts(email, attempts + 1)
            raise ValidationError("Invalid verification code. Please check and try again.", code="OTP_INVALID")

        if await self._email_exists_anywhere(email):
            raise ConflictError("This email address is already registered.")
        if await self._users.get_by_school_id(pending["school_id"]):
            raise ConflictError("This School ID number is already registered to another account.")

        raw_password = decrypt_secret(pending["password_ciphertext"], self._settings.app_secret_key)
        created_auth = await self._db.admin_create_user(
            email=email,
            password=raw_password,
            user_metadata={
                "first_name": pending["first_name"],
                "middle_name": pending.get("middle_name"),
                "last_name": pending["last_name"],
            },
            email_confirm=True,
        )
        new_user_id = str(created_auth["id"])

        try:
            user_row = await self._users.create_user_profile(
                user_id=new_user_id,
                email=email,
                first_name=pending["first_name"],
                middle_name=pending.get("middle_name"),
                last_name=pending["last_name"],
                school_id=pending["school_id"],
                profile_completed=True,
            )
        except Exception:
            # Keep Supabase auth and public.users strictly consistent on rollback
            await self._db.admin_delete_user(new_user_id)
            raise

        await self._users.delete_registration_otp(email)

        await self._audit.record(
            actor_id=new_user_id,
            actor_role="user",
            action="USER_REGISTERED_OTP",
            entity_type="user",
            entity_id=new_user_id,
            metadata={"email": email, "school_id": pending["school_id"]},
            ip_address=ip_address,
        )

        return await self.build_actor_profile("user", user_row)

    async def resend_user_registration_otp(self, payload: RegisterResendOtpRequest) -> RegisterInitResponse:
        email = str(payload.email).strip().lower()
        pending = await self._users.get_registration_otp(email)
        if not pending:
            raise NotFoundError("No pending registration found for this email.")

        now = datetime.now(timezone.utc)
        last_sent = _parse_iso_dt(pending["last_sent_at"])
        elapsed = (now - last_sent).total_seconds()
        if elapsed < self._settings.otp_resend_cooldown_seconds:
            remaining = int(self._settings.otp_resend_cooldown_seconds - elapsed) + 1
            raise RateLimitError(
                f"Please wait {remaining}s before requesting another verification code.",
                code="OTP_RESEND_COOLDOWN",
            )

        otp_code = generate_otp(6)
        expires_at = now + timedelta(minutes=self._settings.otp_expiry_minutes)
        await self._users.update_otp_resend(
            email,
            otp_hash=hash_token(f"{email}:{otp_code}"),
            expires_at=expires_at.isoformat(),
            last_sent_at=now.isoformat(),
        )

        msg = build_registration_otp_email(
            to_email=email,
            first_name=pending["first_name"],
            otp_code=otp_code,
            expiry_minutes=self._settings.otp_expiry_minutes,
        )
        await self._email.send(msg)

        return RegisterInitResponse(
            message="A new verification code has been sent to your email.",
            email=email,
            expires_in_seconds=self._settings.otp_expiry_minutes * 60,
            cooldown_seconds=self._settings.otp_resend_cooldown_seconds,
        )

    # ── 3. Google OAuth Sync & Mandatory School ID Completion ───────────────

    async def sync_google_user(
        self,
        payload: GoogleSyncRequest,
        *,
        ip_address: str | None = None,
    ) -> AuthSessionResponse:
        auth_user = await self._db.get_user_from_token(payload.access_token)
        user_id = str(auth_user["id"])
        raw_email = (auth_user.get("email") or "").strip()
        email = validate_email_domain(raw_email, self._settings.allowed_email_domain)
        avatar_url = self._extract_avatar_url(auth_user)

        # 1. Admin accounts remain strictly isolated to /admin/login.html
        if await self._admins.get_by_id(user_id) or await self._admins.get_by_email(email):
            raise AuthenticationError("Incorrect email or password.")

        # 2. Pre-registered staff (maintenance / supply_office / budget_office): route directly
        #    without creating a duplicate public.users row
        staff_match = await self._find_staff_actor(user_id=user_id, email=email)
        if staff_match:
            staff_role, staff_row = staff_match
            if not staff_row.get("is_active", True):
                raise AuthorizationError(
                    "Your account has been deactivated. Please contact the system administrator.",
                    code="ACCOUNT_DISABLED",
                )
            await self._audit.record(
                actor_id=str(staff_row["id"]),
                actor_role=staff_role,
                action=f"{staff_role.upper()}_LOGIN_GOOGLE",
                entity_type=staff_role,
                entity_id=str(staff_row["id"]),
                metadata={"email": email, "has_avatar": bool(avatar_url)},
                ip_address=ip_address,
            )
            profile = await self.build_actor_profile(staff_role, staff_row, avatar_url=avatar_url)
            return AuthSessionResponse(
                access_token=payload.access_token,
                refresh_token=payload.refresh_token,
                role=staff_role,
                requires_school_id=False,
                profile=profile,
            )

        # 3. Block unactivated staff invitations so Google OAuth never spawns a duplicate reporter account
        if await self._has_pending_staff_invitation(email):
            raise AuthorizationError(
                "Your staff invitation is still pending activation. "
                "Please complete your account setup using the invitation link sent to your email.",
                code="INVITE_PENDING",
            )

        # 4. Unknown / reporter emails are strictly handled as campus reporters (role="user")
        user_row = await self._users.get_by_id(user_id) or await self._users.get_by_email(email)
        if not user_row:
            meta = auth_user.get("user_metadata") or {}
            first_name, middle_name, last_name = split_google_name(meta, email)
            user_row = await self._users.create_user_profile(
                user_id=user_id,
                email=email,
                first_name=first_name,
                middle_name=middle_name,
                last_name=last_name,
                school_id=None,
                profile_completed=False,
            )
            await self._audit.record(
                actor_id=user_id,
                actor_role="user",
                action="USER_REGISTERED_GOOGLE",
                entity_type="user",
                entity_id=user_id,
                metadata={"email": email},
                ip_address=ip_address,
            )
        else:
            if not user_row.get("is_active", True):
                raise AuthorizationError(
                    "Your account has been deactivated. Please contact the system administrator.",
                    code="ACCOUNT_DISABLED",
                )
            await self._audit.record(
                actor_id=user_id,
                actor_role="user",
                action="USER_LOGIN_GOOGLE",
                entity_type="user",
                entity_id=user_id,
                metadata={"email": email},
                ip_address=ip_address,
            )

        profile = await self.build_actor_profile("user", user_row, avatar_url=avatar_url)
        requires_school_id = not profile.profile_completed or not profile.school_id

        return AuthSessionResponse(
            access_token=payload.access_token,
            refresh_token=payload.refresh_token,
            role="user",
            requires_school_id=requires_school_id,
            profile=profile,
        )

    async def complete_school_id(
        self,
        *,
        user_id: str,
        school_id: str,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        existing = await self._users.get_by_school_id(school_id)
        if existing and str(existing["id"]) != user_id:
            raise ConflictError(
                "This School ID number is already linked to another account.",
                code="SCHOOL_ID_TAKEN",
            )

        updated = await self._users.set_school_id(user_id, school_id)
        if not updated:
            raise NotFoundError("User account not found.")

        await self._audit.record(
            actor_id=user_id,
            actor_role="user",
            action="USER_SCHOOL_ID_COMPLETED",
            entity_type="user",
            entity_id=user_id,
            metadata={"school_id": school_id},
            ip_address=ip_address,
        )
        return await self.build_actor_profile("user", updated)

    async def update_user_name(
        self,
        *,
        user_id: str,
        payload: UserNameUpdateRequest,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        updated = await self._users.update_name(
            user_id,
            first_name=payload.first_name,
            middle_name=payload.middle_name,
            last_name=payload.last_name,
        )
        if not updated:
            raise NotFoundError("User account not found.")

        await self._audit.record(
            actor_id=user_id,
            actor_role="user",
            action="USER_PROFILE_UPDATED",
            entity_type="user",
            entity_id=user_id,
            metadata={
                "first_name": payload.first_name,
                "middle_name": payload.middle_name,
                "last_name": payload.last_name,
            },
            ip_address=ip_address,
        )
        return await self.build_actor_profile("user", updated)

    # ── 4. Password Reset (Forgot on Login + Profile Change Password) ───────

    async def _issue_password_reset_link(
        self,
        *,
        user_id: str,
        role: PortalRole,
        email: str,
        first_name: str,
        action_name: str,
        ip_address: str | None,
    ) -> None:
        now = datetime.now(timezone.utc)
        await self._tokens.invalidate_active_resets(user_id, role, now.isoformat())

        raw_token = generate_secure_token(32)
        expires_at = now + timedelta(minutes=self._settings.reset_link_expiry_minutes)
        await self._tokens.create_reset_token(
            user_id=user_id,
            role=role,
            email=email,
            token_hash=hash_token(raw_token),
            expires_at_iso=expires_at.isoformat(),
        )

        reset_link = f"{self._settings.frontend_base_url}/reset-password.html?token={raw_token}"
        msg = build_password_reset_email(
            to_email=email,
            first_name=first_name,
            reset_link=reset_link,
            expiry_minutes=self._settings.reset_link_expiry_minutes,
            portal_label=_PORTAL_LABELS[role],
        )
        await self._email.send(msg)

        await self._audit.record(
            actor_id=user_id,
            actor_role=role,
            action=action_name,
            entity_type=role,
            entity_id=user_id,
            metadata={"email": email},
            ip_address=ip_address,
        )

    async def forgot_password(
        self,
        payload: ForgotPasswordRequest,
        *,
        ip_address: str | None = None,
    ) -> MessageResponse:
        if payload.portal_role == "admin":
            raise AuthorizationError(
                "Password recovery is not available on the Administrator login page. "
                "Please sign in and use Change Password inside your Profile.",
                code="FORGOT_PASSWORD_DISABLED_FOR_ADMIN",
            )

        email = str(payload.email).strip().lower()
        resolved_role: PortalRole | None = None
        row: dict[str, Any] | None = None
        if payload.portal_role in (None, "user"):
            matched = await self._find_non_admin_actor(email=email)
            if matched:
                resolved_role, row = matched
        else:
            row = await self._get_actor_row_by_email(email, payload.portal_role)
            if row:
                resolved_role = payload.portal_role

        if row and resolved_role and row.get("is_active", True):
            await self._issue_password_reset_link(
                user_id=str(row["id"]),
                role=resolved_role,
                email=email,
                first_name=row["first_name"],
                action_name="FORGOT_PASSWORD_REQUESTED",
                ip_address=ip_address,
            )

        return MessageResponse(
            message="If an active account matches that email for this portal, a password reset link has been sent."
        )

    async def request_profile_password_reset(
        self,
        *,
        actor: ActorProfileResponse,
        ip_address: str | None = None,
    ) -> MessageResponse:
        await self._issue_password_reset_link(
            user_id=actor.id,
            role=actor.role,
            email=actor.email,
            first_name=actor.first_name,
            action_name="PROFILE_PASSWORD_RESET_REQUESTED",
            ip_address=ip_address,
        )
        return MessageResponse(
            message=f"A time-limited password reset link has been sent to {actor.email}."
        )

    async def change_password(
        self,
        *,
        actor: ActorProfileResponse,
        payload: ChangePasswordRequest,
        ip_address: str | None = None,
    ) -> MessageResponse:
        try:
            await self._db.sign_in_with_password(actor.email, payload.current_password)
        except AuthenticationError as exc:
            raise ValidationError(
                "Current password is incorrect.",
                code="INVALID_CURRENT_PASSWORD",
            ) from exc

        if payload.new_password == payload.current_password:
            raise ValidationError(
                "New password must be different from your current password.",
                code="SAME_PASSWORD",
            )

        await self._db.admin_update_password(actor.id, payload.new_password)
        await self._audit.record(
            actor_id=actor.id,
            actor_role=actor.role,
            action="PASSWORD_CHANGED",
            entity_type="auth",
            entity_id=actor.id,
            ip_address=ip_address,
        )
        return MessageResponse(message="Your password has been updated successfully.")

    async def _validate_reset_token(self, raw_token: str) -> dict[str, Any]:
        record = await self._tokens.get_reset_by_hash(hash_token(raw_token))
        if not record:
            raise ValidationError("Invalid password reset link.", code="RESET_TOKEN_INVALID")
        if record.get("used_at") is not None:
            raise ValidationError("This password reset link has already been used.", code="RESET_TOKEN_USED")
        if _parse_iso_dt(record["expires_at"]) <= datetime.now(timezone.utc):
            raise ValidationError("This password reset link has expired.", code="RESET_TOKEN_EXPIRED")
        return record

    async def verify_reset_token(self, raw_token: str) -> ResetPasswordVerifyResponse:
        record = await self._validate_reset_token(raw_token)
        role: PortalRole = record["role"]
        return ResetPasswordVerifyResponse(
            valid=True,
            email=record["email"],
            role=role,
            redirect_login_path=_PORTAL_LOGIN_PATHS[role],
        )

    async def confirm_reset_password(
        self,
        payload: ResetPasswordConfirmRequest,
        *,
        ip_address: str | None = None,
    ) -> ResetPasswordConfirmResponse:
        record = await self._validate_reset_token(payload.token)
        user_id = str(record["user_id"])
        role: PortalRole = record["role"]

        await self._db.admin_update_password(user_id, payload.new_password)
        await self._tokens.mark_reset_used(str(record["id"]), datetime.now(timezone.utc).isoformat())

        await self._audit.record(
            actor_id=user_id,
            actor_role=role,
            action="PASSWORD_RESET_COMPLETED",
            entity_type=role,
            entity_id=user_id,
            metadata={"email": record["email"]},
            ip_address=ip_address,
        )

        return ResetPasswordConfirmResponse(
            message="Your password has been updated successfully.",
            role=role,
            redirect_login_path=_PORTAL_LOGIN_PATHS[role],
        )

    # ── 5. Maintenance Email Invitation Verification & Activation ───────────

    async def _validate_invitation_token(self, raw_token: str) -> dict[str, Any]:
        inv = await self._maintenance.get_invitation_by_hash(hash_token(raw_token))
        if not inv:
            raise ValidationError("Invitation link is invalid.", code="INVITE_INVALID")
        status = inv.get("status")
        if status == "accepted":
            raise ValidationError("This invitation has already been used.", code="INVITE_USED")
        if status == "revoked":
            raise ValidationError("This invitation has been revoked by an administrator.", code="INVITE_REVOKED")
        if status == "expired" or _parse_iso_dt(inv["expires_at"]) <= datetime.now(timezone.utc):
            if status == "pending":
                await self._maintenance.mark_invitation_expired(str(inv["id"]))
            raise ValidationError("This invitation link has expired.", code="INVITE_EXPIRED")
        return inv

    async def verify_maintenance_invite(self, raw_token: str) -> MaintenanceInviteVerifyResponse:
        inv = await self._validate_invitation_token(raw_token)
        cat_ids = [int(cid) for cid in (inv.get("category_ids") or [])]
        cats = await self._categories.list_by_ids(cat_ids)
        badges = [
            CategoryBadge(id=c["id"], name=c["name"], is_primary=(idx == 0))
            for idx, c in enumerate(cats)
        ]
        return MaintenanceInviteVerifyResponse(
            valid=True,
            email=inv["email"],
            department=inv.get("department"),
            assigned_categories=badges,
        )

    async def activate_maintenance_invite(
        self,
        payload: MaintenanceActivateRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        inv = await self._validate_invitation_token(payload.token)
        email = str(inv["email"]).strip().lower()

        if await self._email_exists_anywhere(email):
            raise ConflictError("An account with this email address already exists.")

        phone_number = normalize_ph_phone(payload.phone_number)
        category_ids = [int(cid) for cid in (inv.get("category_ids") or [])]
        if not category_ids:
            raise ValidationError("Invitation does not have an assigned specialization.")

        created_auth = await self._db.admin_create_user(
            email=email,
            password=payload.password,
            user_metadata={
                "first_name": payload.first_name,
                "middle_name": payload.middle_name,
                "last_name": payload.last_name,
            },
            email_confirm=True,
        )
        personnel_id = str(created_auth["id"])

        try:
            row = await self._maintenance.create_personnel(
                personnel_id=personnel_id,
                email=email,
                first_name=payload.first_name,
                middle_name=payload.middle_name,
                last_name=payload.last_name,
                department=payload.department or inv.get("department"),
                phone_number=phone_number,
            )
            # Specialty strictly enforced from Admin invitation — never from client input
            await self._maintenance.assign_specialties(personnel_id, category_ids)
        except Exception:
            await self._db.admin_delete_user(personnel_id)
            raise

        await self._maintenance.mark_invitation_accepted(
            str(inv["id"]),
            datetime.now(timezone.utc).isoformat(),
        )

        await self._audit.record(
            actor_id=personnel_id,
            actor_role="maintenance",
            action="PERSONNEL_ACTIVATED",
            entity_type="maintenance",
            entity_id=personnel_id,
            metadata={
                "email": email,
                "category_ids": category_ids,
                "has_phone": bool(phone_number),
            },
            ip_address=ip_address,
        )

        return await self.build_actor_profile("maintenance", row)

    # ── 6. Supply Office & Budget Office Invitation Verification/Activation ─

    async def _validate_office_invitation_token(self, raw_token: str) -> dict[str, Any]:
        inv = await self._offices.get_invitation_by_hash(hash_token(raw_token))
        if not inv:
            raise ValidationError("Invitation link is invalid.", code="INVITE_INVALID")
        status = inv.get("status")
        if status == "accepted":
            raise ValidationError("This invitation has already been used.", code="INVITE_USED")
        if status == "revoked":
            raise ValidationError("This invitation has been revoked by an administrator.", code="INVITE_REVOKED")
        if status == "expired" or _parse_iso_dt(inv["expires_at"]) <= datetime.now(timezone.utc):
            if status == "pending":
                await self._offices.mark_invitation_expired(str(inv["id"]))
            raise ValidationError("This invitation link has expired.", code="INVITE_EXPIRED")
        return inv

    async def verify_office_invite(self, raw_token: str) -> OfficeInviteVerifyResponse:
        inv = await self._validate_office_invitation_token(raw_token)
        role: OfficeRole = inv["role"]
        return OfficeInviteVerifyResponse(
            valid=True,
            role=role,
            email=inv["email"],
        )

    async def activate_office_invite(
        self,
        payload: OfficeActivateRequest,
        *,
        ip_address: str | None = None,
    ) -> ActorProfileResponse:
        inv = await self._validate_office_invitation_token(payload.token)
        role: OfficeRole = inv["role"]
        email = str(inv["email"]).strip().lower()

        if await self._email_exists_anywhere(email):
            raise ConflictError("An account with this email address already exists.")

        phone_number = normalize_ph_phone(payload.phone_number)
        created_auth = await self._db.admin_create_user(
            email=email,
            password=payload.password,
            user_metadata={
                "first_name": payload.first_name,
                "middle_name": payload.middle_name,
                "last_name": payload.last_name,
            },
            email_confirm=True,
        )
        personnel_id = str(created_auth["id"])

        try:
            row = await self._offices.create_personnel(
                role=role,
                personnel_id=personnel_id,
                email=email,
                first_name=payload.first_name,
                middle_name=payload.middle_name,
                last_name=payload.last_name,
                phone_number=phone_number,
            )
        except Exception:
            await self._db.admin_delete_user(personnel_id)
            raise

        await self._offices.mark_invitation_accepted(
            str(inv["id"]),
            datetime.now(timezone.utc).isoformat(),
        )
        await self._audit.record(
            actor_id=personnel_id,
            actor_role=role,
            action="OFFICE_PERSONNEL_ACTIVATED",
            entity_type=role,
            entity_id=personnel_id,
            metadata={"email": email, "role": role, "has_phone": bool(phone_number)},
            ip_address=ip_address,
        )
        return await self.build_actor_profile(role, row)


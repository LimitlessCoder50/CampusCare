"""Phase 1 Automated Tests — Auth, 3-Table RBAC, OTP, Google OAuth, Invites & Password Reset."""

from datetime import datetime, timedelta, timezone
import re
import uuid
from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.core.dependencies import (
    get_email_provider,
    get_settings,
    get_supabase_gateway,
)
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import hash_token
from app.main import create_app
from app.providers.email.base import EmailMessage


class FakeEmailProvider:
    name = "fake_email"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)

    @property
    def last_otp(self) -> str:
        assert self.sent, "No email was sent"
        match = re.search(r"verification code is:\s*(\d{6})", self.sent[-1].text_body)
        assert match, f"OTP not found in email text: {self.sent[-1].text_body}"
        return match.group(1)

    @property
    def last_reset_token(self) -> str:
        assert self.sent, "No email was sent"
        match = re.search(r"token=([A-Za-z0-9_\-]+)", self.sent[-1].text_body)
        assert match, f"Reset token not found in email text: {self.sent[-1].text_body}"
        return match.group(1)


class FakeSupabaseGateway:
    """In-memory mock of Supabase PostgREST + GoTrue Auth matching exact Phase 1 contracts."""

    def __init__(self) -> None:
        self.auth_users: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}  # access_token -> user_id
        self.tables: dict[str, list[dict]] = {
            "users": [],
            "maintenance_personnel": [],
            "supply_office_personnel": [],
            "budget_office_personnel": [],
            "admins": [],
            "registration_otps": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Wiring & outlets", "is_active": True},
                {"id": 2, "name": "HVAC / Air Conditioning", "description": "Aircon units", "is_active": True},
                {"id": 3, "name": "IT & Computer Lab", "description": "PCs & projectors", "is_active": True},
            ],
            "maintenance_specialties": [],
            "maintenance_invitations": [],
            "office_invitations": [],
            "password_reset_tokens": [],
            "audit_logs": [],
        }
        self._auto_id = 1

    # ── Filter evaluation mirroring PostgREST syntax used by repositories ──
    @staticmethod
    def _matches(row: dict, filters: dict[str, str] | None) -> bool:
        if not filters:
            return True
        for col, expr in filters.items():
            val = row.get(col)
            if expr == "is.null":
                if val is not None:
                    return False
            elif expr.startswith("eq."):
                target = expr[3:]
                if isinstance(val, bool):
                    if str(val).lower() != target.lower():
                        return False
                elif str(val) != target:
                    return False
            elif expr.startswith("ilike."):
                target = expr[6:].lower()
                if val is None or str(val).lower() != target:
                    return False
            elif expr.startswith("in.(") and expr.endswith(")"):
                allowed = {x.strip() for x in expr[4:-1].split(",") if x.strip()}
                if str(val) not in allowed:
                    return False
        return True

    async def select(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: dict[str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        rows = [dict(r) for r in self.tables.get(table, []) if self._matches(r, filters)]
        if table == "maintenance_specialties" and "categories(" in columns:
            cat_map = {c["id"]: c for c in self.tables["categories"]}
            for r in rows:
                r["categories"] = cat_map.get(r["category_id"])
        if limit is not None:
            rows = rows[:limit]
        return rows

    async def select_one(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: dict[str, str] | None = None,
    ) -> dict | None:
        rows = await self.select(table, columns=columns, filters=filters, limit=1)
        return rows[0] if rows else None

    async def insert(self, table: str, payload: dict) -> dict:
        row = dict(payload)
        if "id" not in row:
            if table in ("categories", "maintenance_specialties", "audit_logs"):
                row["id"] = self._auto_id
                self._auto_id += 1
            else:
                row["id"] = str(uuid.uuid4())
        row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        if table in ("users", "maintenance_personnel", "admins"):
            for existing in self.tables[table]:
                if existing["email"].lower() == row["email"].lower():
                    raise ConflictError("Duplicate email in table.")
        self.tables.setdefault(table, []).append(row)
        return dict(row)

    async def insert_many(self, table: str, payloads: list[dict]) -> list[dict]:
        return [await self.insert(table, p) for p in payloads]

    async def upsert(self, table: str, payload: dict, *, on_conflict: str) -> dict:
        key_val = payload[on_conflict]
        self.tables[table] = [r for r in self.tables.get(table, []) if r.get(on_conflict) != key_val]
        return await self.insert(table, payload)

    async def update(self, table: str, *, filters: dict[str, str], payload: dict) -> list[dict]:
        updated = []
        for r in self.tables.get(table, []):
            if self._matches(r, filters):
                r.update(payload)
                updated.append(dict(r))
        return updated

    async def delete(self, table: str, *, filters: dict[str, str]) -> None:
        self.tables[table] = [r for r in self.tables.get(table, []) if not self._matches(r, filters)]

    # ── GoTrue Auth Mock ───────────────────────────────────────────────────
    async def sign_in_with_password(self, email: str, password: str) -> dict:
        email = email.strip().lower()
        for uid, u in self.auth_users.items():
            if u["email"] == email and u["password"] == password:
                token = f"tok-{uid}-{uuid.uuid4().hex[:8]}"
                ref_token = f"ref-{token}"
                self.tokens[token] = uid
                self.tokens[ref_token] = uid
                return {
                    "access_token": token,
                    "refresh_token": ref_token,
                    "expires_in": 3600,
                    "user": {"id": uid, "email": email, "user_metadata": u["user_metadata"]},
                }
        raise AuthenticationError("Incorrect email or password.")

    async def refresh_session(self, refresh_token: str) -> dict:
        if not refresh_token.startswith("ref-"):
            raise AuthenticationError("Refresh expired")
        uid = self.tokens.pop(refresh_token, None)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Refresh expired")
        u = self.auth_users[uid]
        new_token = f"tok-{uid}-{uuid.uuid4().hex[:8]}"
        new_ref = f"ref-{new_token}"
        self.tokens[new_token] = uid
        self.tokens[new_ref] = uid
        return {
            "access_token": new_token,
            "refresh_token": new_ref,
            "expires_in": 3600,
            "user": {"id": uid, "email": u["email"], "user_metadata": u["user_metadata"]},
        }

    async def get_user_from_token(self, access_token: str) -> dict:
        uid = self.tokens.get(access_token)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Invalid token")
        u = self.auth_users[uid]
        return {"id": uid, "email": u["email"], "user_metadata": u["user_metadata"]}

    async def admin_create_user(
        self,
        *,
        email: str,
        password: str,
        user_metadata: dict | None = None,
        email_confirm: bool = True,
    ) -> dict:
        email = email.strip().lower()
        for u in self.auth_users.values():
            if u["email"] == email:
                raise ConflictError("Already registered")
        uid = str(uuid.uuid4())
        self.auth_users[uid] = {
            "id": uid,
            "email": email,
            "password": password,
            "user_metadata": user_metadata or {},
        }
        return {"id": uid, "email": email}

    async def admin_update_password(self, user_id: str, new_password: str) -> dict:
        self.auth_users[user_id]["password"] = new_password
        return {"id": user_id}

    async def admin_delete_user(self, user_id: str) -> None:
        self.auth_users.pop(user_id, None)

    async def sign_out(self, access_token: str) -> None:
        self.tokens.pop(access_token, None)

    # Seed helper for Google OAuth or Admin fixture
    def seed_auth_user(self, email: str, password: str | None = None, metadata: dict | None = None) -> tuple[str, str]:
        uid = str(uuid.uuid4())
        self.auth_users[uid] = {
            "id": uid,
            "email": email.lower(),
            "password": password or "oauth-only",
            "user_metadata": metadata or {},
        }
        token = f"tok-{uid}"
        self.tokens[token] = uid
        return uid, token


@pytest.fixture
def env():
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        allowed_email_domain="",
        frontend_base_url="http://127.0.0.1:5500",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
        otp_resend_cooldown_seconds=30,
    )
    fake_db = FakeSupabaseGateway()
    fake_email = FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email

    client = TestClient(app)
    return client, fake_db, fake_email, settings, app


def test_health_and_public_config(env):
    client, _, _, _, _ = env
    h = client.get("/api/v1/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"

    c = client.get("/api/v1/config/public")
    assert c.status_code == 200
    assert c.json()["allowed_email_domain"] == ""


def test_manual_registration_otp_and_login_isolation(env):
    client, fake_db, fake_email, _, _ = env

    # 1. Initiate registration (no user_type, no phone_number, separate name parts)
    init_res = client.post(
        "/api/v1/auth/register/initiate",
        json={
            "first_name": "Maria",
            "middle_name": "Santos",
            "last_name": "Reyes",
            "school_id": "2023-01482",
            "email": "maria.reyes@gmail.com",
            "password": "Password123",
        },
    )
    assert init_res.status_code == 200
    otp = fake_email.last_otp

    # 2. Immediate resend hits 429 cooldown
    cooldown_res = client.post(
        "/api/v1/auth/register/resend-otp",
        json={"email": "maria.reyes@gmail.com"},
    )
    assert cooldown_res.status_code == 429

    # 3. Wrong OTP fails with 422
    wrong_res = client.post(
        "/api/v1/auth/register/verify-otp",
        json={"email": "maria.reyes@gmail.com", "otp": "000000" if otp != "000000" else "111111"},
    )
    assert wrong_res.status_code == 422

    # 4. Valid OTP creates record in public.users ONLY (no full_name, no phone_number)
    verify_res = client.post(
        "/api/v1/auth/register/verify-otp",
        json={"email": "maria.reyes@gmail.com", "otp": otp},
    )
    assert verify_res.status_code == 200
    profile = verify_res.json()
    assert profile["first_name"] == "Maria"
    assert profile["middle_name"] == "Santos"
    assert profile["last_name"] == "Reyes"
    assert profile["display_name"] == "Maria Santos Reyes"
    assert profile["school_id"] == "2023-01482"
    assert len(fake_db.tables["users"]) == 1
    db_row = fake_db.tables["users"][0]
    assert "full_name" not in db_row
    assert "phone_number" not in db_row
    assert "user_type" not in db_row

    # 5. User can log into "user" portal; wrong-portal attempts return generic 401 without leaking roles
    ok_login = client.post(
        "/api/v1/auth/login",
        json={"email": "maria.reyes@gmail.com", "password": "Password123", "portal_role": "user"},
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["requires_school_id"] is False

    wrong_maint = client.post(
        "/api/v1/auth/login",
        json={"email": "maria.reyes@gmail.com", "password": "Password123", "portal_role": "maintenance"},
    )
    assert wrong_maint.status_code == 401
    assert wrong_maint.json()["detail"] == "Incorrect email or password."

    wrong_admin = client.post(
        "/api/v1/auth/login",
        json={"email": "maria.reyes@gmail.com", "password": "Password123", "portal_role": "admin"},
    )
    assert wrong_admin.status_code == 401
    assert wrong_admin.json()["detail"] == "Incorrect email or password."

    # Seed an admin account and verify attempting admin login on user portal does NOT leak "admin"/"portal"
    adm_uid, adm_tok = fake_db.seed_auth_user("secret.admin@gmail.com", "AdminPass123!")
    fake_db.tables["admins"].append(
        {
            "id": adm_uid,
            "first_name": "Pol",
            "middle_name": None,
            "last_name": "Miro",
            "email": "secret.admin@gmail.com",
            "is_active": True,
        }
    )
    admin_on_user = client.post(
        "/api/v1/auth/login",
        json={"email": "secret.admin@gmail.com", "password": "AdminPass123!", "portal_role": "user"},
    )
    assert admin_on_user.status_code == 401
    assert admin_on_user.json()["detail"] == "Incorrect email or password."

    admin_google_on_user = client.post(
        "/api/v1/auth/google/sync",
        json={"access_token": adm_tok},
    )
    assert admin_google_on_user.status_code == 401
    assert admin_google_on_user.json()["detail"] == "Incorrect email or password."


def test_google_oauth_sync_and_mandatory_school_id(env):
    client, fake_db, _, _, _ = env
    _, google_tok = fake_db.seed_auth_user(
        "angelo.google@gmail.com",
        metadata={"given_name": "Angelo", "family_name": "Barro"},
    )

    sync_res = client.post(
        "/api/v1/auth/google/sync",
        json={"access_token": google_tok},
    )
    assert sync_res.status_code == 200
    data = sync_res.json()
    assert data["requires_school_id"] is True
    assert data["profile"]["first_name"] == "Angelo"
    assert data["profile"]["last_name"] == "Barro"
    assert data["profile"]["school_id"] is None

    # Complete School ID
    sid_res = client.post(
        "/api/v1/auth/users/school-id",
        headers={"Authorization": f"Bearer {google_tok}"},
        json={"school_id": "2023-99001"},
    )
    assert sid_res.status_code == 200
    assert sid_res.json()["school_id"] == "2023-99001"
    assert sid_res.json()["profile_completed"] is True

    # Blank school_id is rejected
    blank_res = client.post(
        "/api/v1/auth/users/school-id",
        headers={"Authorization": f"Bearer {google_tok}"},
        json={"school_id": "   "},
    )
    assert blank_res.status_code == 422


def test_configurable_allowed_email_domain():
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        allowed_email_domain="evsu.edu.ph",
    )
    fake_db = FakeSupabaseGateway()
    fake_email = FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email
    client = TestClient(app)

    bad = client.post(
        "/api/v1/auth/register/initiate",
        json={
            "first_name": "Test",
            "last_name": "User",
            "school_id": "2023-11111",
            "email": "personal@gmail.com",
            "password": "Password123",
        },
    )
    assert bad.status_code == 422
    assert "evsu.edu.ph" in bad.json()["detail"]


def test_maintenance_invite_read_only_specialty_and_optional_phone(env):
    client, fake_db, _, _, _ = env

    admin_uid, _ = fake_db.seed_auth_user("admin@gmail.com", "AdminPass123!")
    fake_db.tables["admins"].append(
        {
            "id": admin_uid,
            "first_name": "Pol",
            "middle_name": None,
            "last_name": "Miro",
            "email": "admin@gmail.com",
            "is_active": True,
        }
    )

    raw_invite = "invite-token-1234567890"
    fake_db.tables["maintenance_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "tech.elec@gmail.com",
            "token_hash": hash_token(raw_invite),
            "invited_by": admin_uid,
            "category_ids": [1, 2],
            "department": "Facilities",
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )

    # Verify invite exposes admin-assigned specialties
    ver = client.get(f"/api/v1/auth/maintenance/invitation/verify?token={raw_invite}")
    assert ver.status_code == 200
    assert [c["name"] for c in ver.json()["assigned_categories"]] == [
        "Electrical",
        "HVAC / Air Conditioning",
    ]

    # Extra category injection is strictly rejected by extra="forbid"
    tampered = client.post(
        "/api/v1/auth/maintenance/invitation/activate",
        json={
            "token": raw_invite,
            "first_name": "Juan",
            "middle_name": None,
            "last_name": "Dela Cruz",
            "phone_number": None,
            "password": "TechPassword123",
            "category_ids": [3],
        },
    )
    assert tampered.status_code == 422

    # Activate WITHOUT phone_number (optional -> Gmail fallback) using only Admin-assigned specialties
    act = client.post(
        "/api/v1/auth/maintenance/invitation/activate",
        json={
            "token": raw_invite,
            "first_name": "Juan",
            "middle_name": None,
            "last_name": "Dela Cruz",
            "phone_number": None,
            "password": "TechPassword123",
        },
    )
    assert act.status_code == 200
    prof = act.json()
    assert prof["role"] == "maintenance"
    assert prof["phone_number"] is None
    assert [s["id"] for s in prof["specialties"]] == [1, 2]

    # Single-use invite cannot be reused
    reuse = client.get(f"/api/v1/auth/maintenance/invitation/verify?token={raw_invite}")
    assert reuse.status_code == 422


def test_forgot_password_rules_and_profile_reset_all_roles(env):
    client, fake_db, fake_email, _, _ = env

    # Seed 1 user, 1 maintenance, 1 admin
    u_id, u_tok = fake_db.seed_auth_user("student@gmail.com", "OldPass123")
    fake_db.tables["users"].append(
        {
            "id": u_id,
            "first_name": "Ana",
            "middle_name": None,
            "last_name": "Cruz",
            "school_id": "2024-0001",
            "email": "student@gmail.com",
            "profile_completed": True,
            "is_active": True,
        }
    )

    m_id, m_tok = fake_db.seed_auth_user("tech@gmail.com", "OldPass123")
    fake_db.tables["maintenance_personnel"].append(
        {
            "id": m_id,
            "first_name": "Ben",
            "middle_name": None,
            "last_name": "Ramos",
            "email": "tech@gmail.com",
            "phone_number": None,
            "is_available": True,
            "is_active": True,
        }
    )

    a_id, a_tok = fake_db.seed_auth_user("admin@gmail.com", "OldPass123")
    fake_db.tables["admins"].append(
        {
            "id": a_id,
            "first_name": "Pol",
            "middle_name": None,
            "last_name": "Miro",
            "email": "admin@gmail.com",
            "is_active": True,
        }
    )

    # 1. Public Forgot Password REJECTS admin
    admin_forgot = client.post(
        "/api/v1/auth/forgot-password",
        json={"email": "admin@gmail.com", "portal_role": "admin"},
    )
    assert admin_forgot.status_code == 403

    # 2. Public Forgot Password WORKS for user & maintenance
    assert (
        client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "student@gmail.com", "portal_role": "user"},
        ).status_code
        == 200
    )
    user_reset_tok = fake_email.last_reset_token

    assert (
        client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "tech@gmail.com", "portal_role": "maintenance"},
        ).status_code
        == 200
    )
    maint_reset_tok = fake_email.last_reset_token

    # 3. Authenticated Profile Change Password WORKS for ALL 3 roles (including Admin!)
    assert (
        client.post(
            "/api/v1/auth/profile/request-password-reset",
            headers={"Authorization": f"Bearer {a_tok}"},
        ).status_code
        == 200
    )
    admin_reset_tok = fake_email.last_reset_token

    # Verify & confirm Admin reset redirects strictly to /admin/login.html
    ver_a = client.get(f"/api/v1/auth/reset-password/verify?token={admin_reset_tok}")
    assert ver_a.status_code == 200
    assert ver_a.json()["redirect_login_path"] == "/admin/login.html"

    conf_a = client.post(
        "/api/v1/auth/reset-password/confirm",
        json={"token": admin_reset_tok, "new_password": "NewAdminPassword99"},
    )
    assert conf_a.status_code == 200
    assert conf_a.json()["redirect_login_path"] == "/admin/login.html"

    # Admin can sign in with new password
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "admin@gmail.com", "password": "NewAdminPassword99", "portal_role": "admin"},
        ).status_code
        == 200
    )

    # Single-use token cannot be reused
    assert (
        client.post(
            "/api/v1/auth/reset-password/confirm",
            json={"token": admin_reset_tok, "new_password": "AnotherPassword99"},
        ).status_code
        == 422
    )

    # Expired token fails
    expired_raw = "expired-reset-token-12345"
    fake_db.tables["password_reset_tokens"].append(
        {
            "id": str(uuid.uuid4()),
            "user_id": u_id,
            "role": "user",
            "email": "student@gmail.com",
            "token_hash": hash_token(expired_raw),
            "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
            "used_at": None,
        }
    )
    assert client.get(f"/api/v1/auth/reset-password/verify?token={expired_raw}").status_code == 422

    # Confirm user & maintenance tokens route to unified login (/users/login.html)
    assert (
        client.get(f"/api/v1/auth/reset-password/verify?token={user_reset_tok}").json()["redirect_login_path"]
        == "/users/login.html"
    )
    assert (
        client.get(f"/api/v1/auth/reset-password/verify?token={maint_reset_tok}").json()["redirect_login_path"]
        == "/users/login.html"
    )


def test_user_can_edit_display_name(env):
    client, fake_db, _, _, _ = env
    u_id, u_tok = fake_db.seed_auth_user("student@gmail.com", "Pass1234")
    fake_db.tables["users"].append(
        {
            "id": u_id,
            "first_name": "Ana",
            "middle_name": None,
            "last_name": "Cruz",
            "school_id": "2024-0001",
            "email": "student@gmail.com",
            "profile_completed": True,
            "is_active": True,
        }
    )

    _, m_tok = fake_db.seed_auth_user("tech@gmail.com", "Pass1234")
    fake_db.tables["maintenance_personnel"].append(
        {
            "id": fake_db.tokens[m_tok],
            "first_name": "Ben",
            "middle_name": None,
            "last_name": "Ramos",
            "email": "tech@gmail.com",
            "phone_number": None,
            "is_available": True,
            "is_active": True,
        }
    )

    # Blank first/last name rejected
    bad = client.patch(
        "/api/v1/auth/users/profile",
        headers={"Authorization": f"Bearer {u_tok}"},
        json={"first_name": "   ", "last_name": "Cruz"},
    )
    assert bad.status_code == 422

    # Non-user role rejected
    forbidden = client.patch(
        "/api/v1/auth/users/profile",
        headers={"Authorization": f"Bearer {m_tok}"},
        json={"first_name": "Ben", "last_name": "Ramos"},
    )
    assert forbidden.status_code == 403

    # Valid update persists & logs audit entry
    ok = client.patch(
        "/api/v1/auth/users/profile",
        headers={"Authorization": f"Bearer {u_tok}"},
        json={"first_name": "Maria", "middle_name": "S.", "last_name": "Santos"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["first_name"] == "Maria"
    assert body["middle_name"] == "S."
    assert body["last_name"] == "Santos"
    assert body["display_name"] == "Maria S. Santos"
    assert any(a["action"] == "USER_PROFILE_UPDATED" for a in fake_db.tables["audit_logs"])


def test_http_only_refresh_cookie_rotation_and_logout(env):
    client, fake_db, _, _, _ = env
    uid, _ = fake_db.seed_auth_user("idle.user@gmail.com", "Password123!")
    fake_db.tables["users"].append(
        {
            "id": uid,
            "school_id": "2024-88888",
            "first_name": "Idle",
            "middle_name": None,
            "last_name": "User",
            "email": "idle.user@gmail.com",
            "profile_completed": True,
            "is_active": True,
        }
    )

    # 1. Login sets HttpOnly refresh cookie for the portal (90m = 5400s max-age when remember_me=False)
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "email": "idle.user@gmail.com",
            "password": "Password123!",
            "portal_role": "user",
            "remember_me": False,
        },
    )
    assert login_res.status_code == 200
    set_cookie_hdr = "; ".join(login_res.headers.get_list("set-cookie"))
    assert "cc_refresh_user=" in set_cookie_hdr
    assert "HttpOnly" in set_cookie_hdr
    assert "Max-Age=5400" in set_cookie_hdr
    first_access = login_res.json()["access_token"]

    # Simulate 1-hour Supabase access token expiry while HttpOnly refresh cookie is still valid
    fake_db.tokens.pop(first_access, None)
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first_access}"}).status_code
        == 401
    )

    # 2. POST /api/v1/auth/refresh with no body uses HttpOnly cookie & rotates token
    ref_res = client.post("/api/v1/auth/refresh?portal_role=user")
    assert ref_res.status_code == 200
    new_access = ref_res.json()["access_token"]
    assert new_access != first_access
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code
        == 200
    )

    # 3. Logout clears HttpOnly cookie even if access token is omitted/expired; next refresh -> 401
    out_res = client.post("/api/v1/auth/logout?portal_role=user")
    assert out_res.status_code == 200
    expired_ref = client.post("/api/v1/auth/refresh?portal_role=user")
    assert expired_ref.status_code == 401


def test_unified_login_and_preprovisioned_google_oauth_for_invited_staff(env):
    client, fake_db, _, _, _ = env

    admin_uid, _ = fake_db.seed_auth_user("admin@gmail.com", "AdminPass123!")
    fake_db.tables["admins"].append(
        {
            "id": admin_uid,
            "first_name": "Pol",
            "middle_name": None,
            "last_name": "Miro",
            "email": "admin@gmail.com",
            "is_active": True,
        }
    )

    # 1. Pending unactivated maintenance invite is BLOCKED on Google OAuth (never spawns duplicate user)
    pending_maint_tok_raw = "pending-maint-invite-123456"
    fake_db.tables["maintenance_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "pending.tech@gmail.com",
            "token_hash": hash_token(pending_maint_tok_raw),
            "invited_by": admin_uid,
            "category_ids": [1],
            "department": "GSO",
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )
    _, pending_google_tok = fake_db.seed_auth_user(
        "pending.tech@gmail.com",
        metadata={"given_name": "Pending", "family_name": "Tech"},
    )
    pending_res = client.post(
        "/api/v1/auth/google/sync",
        json={"access_token": pending_google_tok},
    )
    assert pending_res.status_code == 403
    assert pending_res.json()["error"]["code"] == "INVITE_PENDING"
    assert len(fake_db.tables["users"]) == 0

    # 2. Pending unactivated office invite is ALSO blocked on Google OAuth
    fake_db.tables["office_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "pending.supply@gmail.com",
            "role": "supply_office",
            "token_hash": hash_token("pending-supply-invite-123456"),
            "invited_by": admin_uid,
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )
    _, pending_sup_tok = fake_db.seed_auth_user("pending.supply@gmail.com")
    pending_sup_res = client.post(
        "/api/v1/auth/google/sync",
        json={"access_token": pending_sup_tok},
    )
    assert pending_sup_res.status_code == 403
    assert pending_sup_res.json()["error"]["code"] == "INVITE_PENDING"
    assert len(fake_db.tables["users"]) == 0

    # 3. Invite & activate Maintenance, Supply Office, and Budget Office staff
    maint_raw = "activate-maint-1234567890"
    fake_db.tables["maintenance_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "staff.maint@gmail.com",
            "token_hash": hash_token(maint_raw),
            "invited_by": admin_uid,
            "category_ids": [1],
            "department": "Facilities",
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )
    maint_act = client.post(
        "/api/v1/auth/maintenance/invitation/activate",
        json={
            "token": maint_raw,
            "first_name": "Hans",
            "middle_name": None,
            "last_name": "Gabor",
            "phone_number": None,
            "password": "StaffPassword123!",
        },
    )
    assert maint_act.status_code == 200
    maint_id = maint_act.json()["id"]

    supply_raw = "activate-supply-1234567890"
    fake_db.tables["office_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "staff.supply@gmail.com",
            "role": "supply_office",
            "token_hash": hash_token(supply_raw),
            "invited_by": admin_uid,
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )
    supply_act = client.post(
        "/api/v1/auth/office/invitation/activate",
        json={
            "token": supply_raw,
            "first_name": "Yuki",
            "middle_name": None,
            "last_name": "Nakano",
            "phone_number": None,
            "password": "StaffPassword123!",
        },
    )
    assert supply_act.status_code == 200
    supply_id = supply_act.json()["id"]

    budget_raw = "activate-budget-1234567890"
    fake_db.tables["office_invitations"].append(
        {
            "id": str(uuid.uuid4()),
            "email": "staff.budget@gmail.com",
            "role": "budget_office",
            "token_hash": hash_token(budget_raw),
            "invited_by": admin_uid,
            "status": "pending",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
        }
    )
    budget_act = client.post(
        "/api/v1/auth/office/invitation/activate",
        json={
            "token": budget_raw,
            "first_name": "Elena",
            "middle_name": None,
            "last_name": "Ramos",
            "phone_number": None,
            "password": "StaffPassword123!",
        },
    )
    assert budget_act.status_code == 200
    budget_id = budget_act.json()["id"]

    # 4. Each activated staff member signs in via unified Email/Password (case-insensitive, Remember Me = 7d)
    #    AND via Continue with Google (same linked auth.users account + avatar_url), landing in exact same account & role!
    for email_mixed, expected_role, expected_id in [
        ("Staff.Maint@GMAIL.com", "maintenance", maint_id),
        ("Staff.Supply@GMAIL.com", "supply_office", supply_id),
        ("Staff.Budget@GMAIL.com", "budget_office", budget_id),
    ]:
        pw_login = client.post(
            "/api/v1/auth/login",
            json={
                "email": email_mixed,
                "password": "StaffPassword123!",
                "portal_role": "user",
                "remember_me": True,
            },
        )
        assert pw_login.status_code == 200
        pw_body = pw_login.json()
        assert pw_body["role"] == expected_role
        assert pw_body["profile"]["id"] == expected_id
        assert pw_body["requires_school_id"] is False
        cookie_hdr = "; ".join(pw_login.headers.get_list("set-cookie"))
        assert f"cc_refresh_{expected_role}=" in cookie_hdr
        assert "HttpOnly" in cookie_hdr
        assert "Max-Age=604800" in cookie_hdr  # 7 days for Remember Me

        # Simulate Supabase automatic Google OAuth identity linking on the same auth.users record
        fake_db.auth_users[expected_id]["user_metadata"]["avatar_url"] = f"https://lh3.googleusercontent.com/{expected_role}.png"
        google_access = f"google-tok-{expected_id}"
        google_refresh = f"ref-google-{expected_id}"
        fake_db.tokens[google_access] = expected_id
        fake_db.tokens[google_refresh] = expected_id

        g_res = client.post(
            "/api/v1/auth/google/sync",
            json={"access_token": google_access, "refresh_token": google_refresh},
        )
        assert g_res.status_code == 200
        g_body = g_res.json()
        assert g_body["role"] == expected_role
        assert g_body["profile"]["id"] == expected_id
        assert g_body["profile"]["avatar_url"] == f"https://lh3.googleusercontent.com/{expected_role}.png"
        assert g_body["requires_school_id"] is False
        g_cookie = "; ".join(g_res.headers.get_list("set-cookie"))
        assert f"cc_refresh_{expected_role}=" in g_cookie
        assert "HttpOnly" in g_cookie

    # Zero duplicate rows created in public.users for any of the staff members
    assert len(fake_db.tables["users"]) == 0

    # 5. Deactivated staff member is blocked on BOTH Email/Password and Google OAuth
    for row in fake_db.tables["maintenance_personnel"]:
        if row["id"] == maint_id:
            row["is_active"] = False

    dis_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "staff.maint@gmail.com", "password": "StaffPassword123!", "portal_role": "user"},
    )
    assert dis_pw.status_code == 403
    assert dis_pw.json()["error"]["code"] == "ACCOUNT_DISABLED"

    dis_g = client.post(
        "/api/v1/auth/google/sync",
        json={"access_token": f"google-tok-{maint_id}"},
    )
    assert dis_g.status_code == 403
    assert dis_g.json()["error"]["code"] == "ACCOUNT_DISABLED"

    # 6. Admin remains strictly blocked on unified login (both portal_role="user" and None) & Google OAuth
    for pr in ("user", None):
        adm_blocked = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@gmail.com", "password": "AdminPass123!", "portal_role": pr},
        )
        assert adm_blocked.status_code == 401
        assert adm_blocked.json()["detail"] == "Incorrect email or password."

    # 7. Unknown Google OAuth email is strictly treated as a reporter (never elevated to staff)
    _, unknown_tok = fake_db.seed_auth_user(
        "random.student@gmail.com",
        metadata={"given_name": "Random", "family_name": "Student"},
    )
    rep_res = client.post("/api/v1/auth/google/sync", json={"access_token": unknown_tok})
    assert rep_res.status_code == 200
    assert rep_res.json()["role"] == "user"
    assert rep_res.json()["requires_school_id"] is True
    assert len(fake_db.tables["users"]) == 1





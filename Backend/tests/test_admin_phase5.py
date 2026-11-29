"""Phase 5 Automated Tests — Admin Portal, Analytics, Invites, Workforce, Users, Categories & Overrides."""

from datetime import datetime, timedelta, timezone
import uuid
from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.core.dependencies import (
    get_email_provider,
    get_settings,
    get_supabase_gateway,
)
from app.core.exceptions import AuthenticationError
from app.main import create_app
from app.providers.email.base import EmailMessage


class Phase5FakeEmailProvider:
    name = "gmail_smtp"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class Phase5FakeSupabaseGateway:
    """In-memory Supabase gateway supporting Phase 5 admin CRUD, invites, delete & insert_many."""

    def __init__(self) -> None:
        self.auth_users: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}
        self.tables: dict[str, list[dict]] = {
            "users": [],
            "maintenance_personnel": [],
            "admins": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Outlets & wiring", "is_active": True},
                {"id": 2, "name": "Plumbing", "description": "Water & sinks", "is_active": True},
                {"id": 3, "name": "HVAC / Aircon", "description": "Cooling units", "is_active": True},
            ],
            "maintenance_specialties": [],
            "maintenance_invitations": [],
            "tickets": [],
            "ticket_updates": [],
            "notification_logs": [],
            "audit_logs": [],
        }
        self._cat_seq = 4
        self._ticket_seq = 0
        self._auto_id = 1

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
                elif val is None or str(val) != target:
                    return False
            elif expr.startswith("gte."):
                target = expr[4:]
                if val is None or str(val) < target:
                    return False
            elif expr.startswith("in.(") and expr.endswith(")"):
                allowed = {x.strip() for x in expr[4:-1].split(",") if x.strip()}
                if val is None or str(val) not in allowed:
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
        if order:
            field, direction = (order.split(".", 1) + ["asc"])[:2]
            rows.sort(key=lambda r: str(r.get(field) or ""), reverse=(direction == "desc"))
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
        now_iso = datetime.now(timezone.utc).isoformat()
        if table == "categories":
            row["id"] = self._cat_seq
            self._cat_seq += 1
            row.setdefault("created_at", now_iso)
        elif table == "tickets":
            row.setdefault("id", str(uuid.uuid4()))
            self._ticket_seq += 1
            row.setdefault("ticket_code", f"EVSU-2026-{self._ticket_seq:04d}")
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        elif table in ("ticket_updates", "audit_logs", "maintenance_specialties", "notification_logs"):
            row["id"] = self._auto_id
            self._auto_id += 1
            row.setdefault("created_at", now_iso)
            row.setdefault("sent_at", now_iso)
        else:
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", now_iso)
        self.tables.setdefault(table, []).append(row)
        return dict(row)

    async def insert_many(self, table: str, payloads: list[dict]) -> list[dict]:
        return [await self.insert(table, p) for p in payloads]

    async def update(self, table: str, *, filters: dict[str, str], payload: dict) -> list[dict]:
        updated = []
        now_iso = datetime.now(timezone.utc).isoformat()
        for r in self.tables.get(table, []):
            if self._matches(r, filters):
                r.update(payload)
                if table in ("tickets", "maintenance_personnel", "users"):
                    r["updated_at"] = now_iso
                updated.append(dict(r))
        return updated

    async def delete(self, table: str, *, filters: dict[str, str]) -> None:
        self.tables[table] = [r for r in self.tables.get(table, []) if not self._matches(r, filters)]

    async def get_user_from_token(self, access_token: str) -> dict:
        uid = self.tokens.get(access_token)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Invalid token")
        u = self.auth_users[uid]
        return {"id": uid, "email": u["email"], "user_metadata": {}}

    async def storage_create_signed_url(self, bucket: str, object_path: str, expires_in: int = 3600) -> str:
        return f"https://example.supabase.co/storage/v1/object/sign/{bucket}/{object_path}?token=signed"

    def seed_admin(self, email: str = "admin@evsu.edu.ph") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["admins"].append(
            {
                "id": uid,
                "first_name": "Pol",
                "middle_name": None,
                "last_name": "Miro",
                "email": email,
                "is_active": True,
            }
        )
        return uid, tok

    def seed_user(self, *, first_name: str = "Lia", last_name: str = "Cruz", email: str = "lia@evsu.edu.ph", school_id: str = "2024-0011") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["users"].append(
            {
                "id": uid,
                "first_name": first_name,
                "middle_name": None,
                "last_name": last_name,
                "school_id": school_id,
                "email": email,
                "profile_completed": True,
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        return uid, tok

    def seed_tech(self, *, first_name: str = "Marco", last_name: str = "Diaz", email: str = "marco@evsu.edu.ph", category_ids: list[int] = [1], phone_number: str | None = "+639171234567") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["maintenance_personnel"].append(
            {
                "id": uid,
                "first_name": first_name,
                "middle_name": None,
                "last_name": last_name,
                "email": email,
                "department": "Facilities",
                "phone_number": phone_number,
                "is_available": True,
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        for idx, cid in enumerate(category_ids):
            self.tables["maintenance_specialties"].append(
                {"id": self._auto_id, "personnel_id": uid, "category_id": cid, "is_primary": idx == 0}
            )
            self._auto_id += 1
        return uid, tok


def _build_env():
    settings = Settings(
        app_env="testing",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon",
        supabase_service_role_key="service",
        otp_encryption_secret="test-secret",
        email_provider="console",
        sms_provider="mock",
    )
    gw = Phase5FakeSupabaseGateway()
    email_prov = Phase5FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: gw
    app.dependency_overrides[get_email_provider] = lambda: email_prov
    return TestClient(app), gw, email_prov


def test_admin_rbac_rejects_non_admin_tokens():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech()

    for tok in (user_tok, tech_tok):
        res = client.get("/api/v1/admin/analytics", headers={"Authorization": f"Bearer {tok}"})
        assert res.status_code == 403


def test_maintenance_invite_lifecycle_and_specialty_replacement():
    client, gw, email_prov = _build_env()
    _, admin_tok = gw.seed_admin()
    gw.seed_user(email="existing@evsu.edu.ph")

    # Existing email rejected (409)
    dup = client.post(
        "/api/v1/admin/maintenance/invite",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": "existing@evsu.edu.ph", "category_ids": [1]},
    )
    assert dup.status_code == 409

    # Create invitation sends email with setup-password link & assigned categories
    inv_res = client.post(
        "/api/v1/admin/maintenance/invite",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": "newtech@evsu.edu.ph", "category_ids": [1, 2], "department": "GSO Electrical"},
    )
    assert inv_res.status_code == 201
    inv_id = inv_res.json()["id"]
    assert inv_res.json()["status"] == "pending"
    assert [c["name"] for c in inv_res.json()["categories"]] == ["Electrical", "Plumbing"]
    assert len(email_prov.sent) == 1
    assert "maintenance/setup-password.html?token=" in email_prov.sent[0].text_body

    # Resend & revoke
    resend_res = client.post(
        f"/api/v1/admin/maintenance/invitations/{inv_id}/resend",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert resend_res.status_code == 200
    assert len(email_prov.sent) == 2

    revoke_res = client.post(
        f"/api/v1/admin/maintenance/invitations/{inv_id}/revoke",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert revoke_res.status_code == 200
    assert revoke_res.json()["status"] == "revoked"

    # Update active maintenance technician's specialties (Admin-only) & contact
    tech_id, _ = gw.seed_tech(category_ids=[1], phone_number=None)
    upd = client.patch(
        f"/api/v1/admin/maintenance/{tech_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"category_ids": [2, 3], "phone_number": "09178889999", "is_available": False},
    )
    assert upd.status_code == 200
    body = upd.json()
    assert [s["id"] for s in body["specialties"]] == [2, 3]
    assert body["phone_number"] == "+639178889999"
    assert body["is_available"] is False


def test_users_categories_ticket_overrides_and_analytics():
    client, gw, _ = _build_env()
    _, admin_tok = gw.seed_admin()
    user_id, _ = gw.seed_user()
    tech_id, _ = gw.seed_tech(category_ids=[1])

    # Toggle user active status
    users_res = client.get("/api/v1/admin/users", headers={"Authorization": f"Bearer {admin_tok}"})
    assert users_res.status_code == 200
    assert len(users_res.json()) == 1

    suspend_res = client.patch(
        f"/api/v1/admin/users/{user_id}/status",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"is_active": False},
    )
    assert suspend_res.status_code == 200
    assert suspend_res.json()["is_active"] is False

    # Category CRUD
    cat_create = client.post(
        "/api/v1/admin/categories",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "IT / Network", "description": "Campus WiFi & switches"},
    )
    assert cat_create.status_code == 201
    new_cat_id = cat_create.json()["id"]

    cat_upd = client.patch(
        f"/api/v1/admin/categories/{new_cat_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"is_active": False},
    )
    assert cat_upd.status_code == 200
    assert cat_upd.json()["is_active"] is False

    # Seed 2 tickets (1 pending, 1 resolved 4h later) + notification logs for analytics
    now = datetime.now(timezone.utc)
    t1_id = str(uuid.uuid4())
    t2_id = str(uuid.uuid4())
    gw.tables["tickets"].extend(
        [
            {
                "id": t1_id,
                "ticket_code": "EVSU-2026-0001",
                "reporter_id": user_id,
                "assigned_to": None,
                "category_id": 1,
                "building": "IT Building",
                "room": "Room 201",
                "asset": "Breaker",
                "description": "Tripping circuit",
                "status": "pending",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            },
            {
                "id": t2_id,
                "ticket_code": "EVSU-2026-0002",
                "reporter_id": user_id,
                "assigned_to": tech_id,
                "category_id": 2,
                "building": "Admin Building",
                "room": "CR 1",
                "asset": "Sink",
                "description": "Pipe leak",
                "status": "resolved",
                "created_at": (now - timedelta(hours=4)).isoformat(),
                "updated_at": now.isoformat(),
                "resolved_at": now.isoformat(),
            },
        ]
    )
    gw.tables["notification_logs"].append(
        {
            "id": 1,
            "ticket_id": t1_id,
            "recipient_id": tech_id,
            "channel": "sms",
            "fallback_reason": None,
            "recipient_address": "+639171234567",
            "message_body": "Alert",
            "provider": "mock",
            "status": "mocked",
            "sent_at": now.isoformat(),
        }
    )

    # Admin ticket oversight is read-only: override endpoint is disabled
    override_res = client.post(
        f"/api/v1/admin/tickets/{t1_id}/override",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"action": "close", "remarks": "Attempted override"},
    )
    assert override_res.status_code in (404, 405)

    # Admin can inspect ticket details & analytics
    det_res = client.get(
        f"/api/v1/admin/tickets/{t1_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert det_res.status_code == 200
    assert det_res.json()["ticket_code"] == "EVSU-2026-0001"

    # Analytics summary
    analytics = client.get("/api/v1/admin/analytics", headers={"Authorization": f"Bearer {admin_tok}"})
    assert analytics.status_code == 200
    a_body = analytics.json()
    assert a_body["kpis"]["total_tickets"] == 2
    assert a_body["kpis"]["pending"] == 1
    assert a_body["kpis"]["resolved"] == 1
    assert a_body["kpis"]["avg_resolution_hours"] == 4.0
    assert a_body["kpis"]["sms_sent_count"] == 1
    assert len(a_body["monthly_trend"]) == 6
    assert any(b["label"] == "IT Building" and b["count"] == 1 for b in a_body["by_building"])


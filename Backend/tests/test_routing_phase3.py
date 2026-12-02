"""Phase 3 Automated Tests — Broadcast Routing, SMS Drivers, Automatic Gmail Failover & Admin Logs."""

from datetime import datetime, timezone
import io
import uuid
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.core.config import Settings
from app.core.dependencies import (
    get_email_provider,
    get_settings,
    get_sms_provider,
    get_supabase_gateway,
)
from app.core.exceptions import AuthenticationError
from app.main import create_app
from app.providers.email.base import EmailMessage
from app.providers.sms.base import SMSResult
from app.providers.sms.factory import build_sms_provider


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color=(122, 18, 40)).save(buf, format="PNG")
    return buf.getvalue()


class Phase3FakeEmailProvider:
    name = "gmail_smtp"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class FailingSMSProvider:
    name = "semaphore"

    async def send_sms(self, phone_number: str, message: str) -> SMSResult:
        return SMSResult(
            success=False,
            provider=self.name,
            status="failed",
            raw_response={"error": "Insufficient SMS credits"},
            error_message="Insufficient SMS credits",
        )


class Phase3FakeSupabaseGateway:
    """In-memory mock supporting Phase 3 routing, notification_logs, and audit_logs."""

    def __init__(self) -> None:
        self.auth_users: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}
        self.storage_objects: dict[str, bytes] = {}
        self.tables: dict[str, list[dict]] = {
            "users": [],
            "maintenance_personnel": [],
            "admins": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Outlets & wiring", "is_active": True},
                {"id": 2, "name": "Plumbing", "description": "Water & sinks", "is_active": True},
                {"id": 3, "name": "Carpentry", "description": "Doors & desks", "is_active": True},
            ],
            "maintenance_specialties": [],
            "tickets": [],
            "ticket_updates": [],
            "notification_logs": [],
            "audit_logs": [],
        }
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
                elif str(val) != target:
                    return False
            elif expr.startswith("gte."):
                target = expr[4:]
                if val is None or str(val) < target:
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
        if table == "tickets":
            row.setdefault("id", str(uuid.uuid4()))
            self._ticket_seq += 1
            row.setdefault("ticket_code", f"EVSU-2026-{self._ticket_seq:04d}")
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        elif table == "notification_logs":
            row["id"] = self._auto_id
            self._auto_id += 1
            row.setdefault("sent_at", now_iso)
        elif table in ("ticket_updates", "audit_logs", "maintenance_specialties"):
            row["id"] = self._auto_id
            self._auto_id += 1
            row.setdefault("created_at", now_iso)
        else:
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", now_iso)
        self.tables.setdefault(table, []).append(row)
        return dict(row)

    async def update(self, table: str, *, filters: dict[str, str], payload: dict) -> list[dict]:
        updated = []
        now_iso = datetime.now(timezone.utc).isoformat()
        for r in self.tables.get(table, []):
            if self._matches(r, filters):
                r.update(payload)
                if table == "tickets":
                    r["updated_at"] = now_iso
                updated.append(dict(r))
        return updated

    async def get_user_from_token(self, access_token: str) -> dict:
        uid = self.tokens.get(access_token)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Invalid token")
        u = self.auth_users[uid]
        return {"id": uid, "email": u["email"], "user_metadata": {}}

    async def storage_upload(self, bucket: str, object_path: str, content: bytes, content_type: str) -> str:
        self.storage_objects[f"{bucket}/{object_path}"] = content
        return object_path

    async def storage_create_signed_url(self, bucket: str, object_path: str, expires_in: int = 3600) -> str:
        return f"https://example.supabase.co/storage/v1/object/sign/{bucket}/{object_path}?token=signed"

    def seed_user(self, email: str) -> str:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["users"].append(
            {
                "id": uid,
                "first_name": "Maria",
                "middle_name": None,
                "last_name": "Reyes",
                "school_id": "2023-0001",
                "email": email,
                "profile_completed": True,
                "is_active": True,
            }
        )
        return tok

    def seed_admin(self, email: str) -> str:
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
        return tok

    def seed_tech(
        self,
        *,
        first_name: str,
        middle_name: str | None = None,
        last_name: str,
        email: str,
        phone_number: str | None,
        category_ids: list[int],
        is_available: bool = True,
        is_active: bool = True,
    ) -> str:
        uid = str(uuid.uuid4())
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tables["maintenance_personnel"].append(
            {
                "id": uid,
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "email": email,
                "phone_number": phone_number,
                "is_available": is_available,
                "is_active": is_active,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        for cid in category_ids:
            self.tables["maintenance_specialties"].append(
                {
                    "id": self._auto_id,
                    "personnel_id": uid,
                    "category_id": cid,
                    "is_primary": True,
                }
            )
            self._auto_id += 1
        return uid


def _build_env(*, sms_override=None):
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
        sms_provider="mock",
        sms_gateway_enabled=False,
    )
    fake_db = Phase3FakeSupabaseGateway()
    fake_email = Phase3FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email
    if sms_override is not None:
        app.dependency_overrides[get_sms_provider] = lambda: sms_override

    return TestClient(app), fake_db, fake_email


def test_sms_provider_factory():
    assert build_sms_provider(Settings(sms_provider="mock")).name == "mock"
    assert build_sms_provider(Settings(sms_provider="semaphore")).name == "semaphore"
    assert build_sms_provider(Settings(sms_provider="philsms")).name == "philsms"
    assert build_sms_provider(Settings(sms_provider="iprog")).name == "iprog"


def test_broadcast_routing_and_gmail_no_phone_fallback():
    client, fake_db, fake_email = _build_env()
    user_tok = fake_db.seed_user("maria@gmail.com")
    admin_tok = fake_db.seed_admin("admin@gmail.com")

    # Tech 1: Electrical, active & available WITH phone -> SMS
    tech1_id = fake_db.seed_tech(
        first_name="Juan",
        middle_name="D.",
        last_name="Cruz",
        email="juan@gmail.com",
        phone_number="+639171112222",
        category_ids=[1],
    )
    # Tech 2: Electrical, active & available WITHOUT phone -> Gmail fallback (no_phone)
    tech2_id = fake_db.seed_tech(
        first_name="Pedro",
        last_name="Santos",
        email="pedro@gmail.com",
        phone_number=None,
        category_ids=[1],
    )
    # Tech 3: Electrical, ON LEAVE (is_available=False) -> skipped
    fake_db.seed_tech(
        first_name="Leave",
        last_name="Tech",
        email="leave@gmail.com",
        phone_number="+639179990000",
        category_ids=[1],
        is_available=False,
    )
    # Tech 4: Plumbing (category 2) -> skipped
    fake_db.seed_tech(
        first_name="Plumb",
        last_name="Tech",
        email="plumb@gmail.com",
        phone_number="+639178880000",
        category_ids=[2],
    )

    res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Projector Breaker",
            "description": "Breaker trips every time projector turns on.",
        },
        files={"photo": ("breaker.png", _make_png(), "image/png")},
    )
    assert res.status_code == 201
    t1_body = res.json()
    ticket_id = t1_body["id"]
    first_assignee = t1_body["assigned_to"]
    assert first_assignee in (tech1_id, tech2_id)
    assert t1_body["status"] == "pending"

    # Only the idle auto-assigned technician is notified on ticket 1
    logs = fake_db.tables["notification_logs"]
    assert len(logs) == 1
    assert logs[0]["recipient_id"] == first_assignee

    # Ticket 2: only the OTHER idle technician has 0 active tickets -> auto-assigned deterministically to them
    res2 = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 202",
            "asset": "Wall Outlet",
            "description": "Outlet sparked when plugging projector.",
        },
        files={"photo": ("outlet.png", _make_png(), "image/png")},
    )
    assert res2.status_code == 201
    second_assignee = res2.json()["assigned_to"]
    expected_second = tech2_id if first_assignee == tech1_id else tech1_id
    assert second_assignee == expected_second

    logs = fake_db.tables["notification_logs"]
    assert len(logs) == 2

    by_rec = {row["recipient_id"]: row for row in logs}
    assert by_rec[tech1_id]["channel"] == "sms"
    assert by_rec[tech1_id]["status"] == "mocked"
    assert by_rec[tech1_id]["fallback_reason"] is None

    assert by_rec[tech2_id]["channel"] == "email_fallback"
    assert by_rec[tech2_id]["status"] == "sent"
    assert by_rec[tech2_id]["fallback_reason"] == "no_phone"

    assert len(fake_email.sent) == 1
    assert fake_email.sent[0].to_email == "pedro@gmail.com"
    assert (
        "IT Building - Room 201" in fake_email.sent[0].text_body
        or "IT Building - Room 202" in fake_email.sent[0].text_body
    )

    # Non-admin blocked from logs
    assert client.get("/api/v1/logs/notifications", headers={"Authorization": f"Bearer {user_tok}"}).status_code == 403

    # Admin reads enriched logs (recipient_name formatted dynamically, ticket_code resolved)
    admin_logs = client.get("/api/v1/logs/notifications", headers={"Authorization": f"Bearer {admin_tok}"})
    assert admin_logs.status_code == 200
    items = admin_logs.json()
    assert len(items) == 2
    names = {item["recipient_id"]: item["recipient_name"] for item in items}
    assert names[tech1_id] == "Juan D. Cruz"
    assert names[tech2_id] == "Pedro Santos"

    # Ticket with no available technicians (Carpentry, category 3) still returns 201 and logs audit event
    no_tech_res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "3",
            "building": "Admin Bldg",
            "room": "Lobby",
            "asset": "Front Door",
            "description": "Door hinge loose.",
        },
        files={"photo": ("door.png", _make_png(), "image/png")},
    )
    assert no_tech_res.status_code == 201
    assert no_tech_res.json()["assigned_to"] is None
    audit_actions = [a["action"] for a in fake_db.tables["audit_logs"]]
    assert "ROUTING_NO_AVAILABLE_PERSONNEL" in audit_actions
    assert any(l["ticket_id"] == ticket_id for l in logs)


def test_sms_failure_automatic_failover_reopen_and_admin_resend():
    client, fake_db, fake_email = _build_env(sms_override=FailingSMSProvider())
    user_tok = fake_db.seed_user("maria@gmail.com")
    admin_tok = fake_db.seed_admin("admin@gmail.com")

    tech_id = fake_db.seed_tech(
        first_name="Elena",
        last_name="Gomez",
        email="elena.tech@gmail.com",
        phone_number="+639175551234",
        category_ids=[1],
    )

    res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "Science Bldg",
            "room": "Lab 102",
            "asset": "Main Panel",
            "description": "Flickering lights.",
        },
        files={"photo": ("panel.png", _make_png(), "image/png")},
    )
    assert res.status_code == 201
    ticket_id = res.json()["id"]

    # Should log failed SMS + immediate automatic Gmail failover (sms_failed)
    logs = fake_db.tables["notification_logs"]
    assert len(logs) == 2
    sms_log = next(l for l in logs if l["channel"] == "sms")
    email_log = next(l for l in logs if l["channel"] == "email_fallback")

    assert sms_log["status"] == "failed"
    assert sms_log["fallback_reason"] is None
    assert email_log["status"] == "sent"
    assert email_log["fallback_reason"] == "sms_failed"
    assert email_log["recipient_address"] == "elena.tech@gmail.com"
    assert len(fake_email.sent) == 1
    assert any(a["action"] == "NOTIFICATION_FAILOVER_EMAIL" for a in fake_db.tables["audit_logs"])

    # Simulate ticket resolved -> user reopens -> triggers fresh re-broadcast alert
    for row in fake_db.tables["tickets"]:
        if row["id"] == ticket_id:
            row["status"] = "resolved"
            row["assigned_to"] = tech_id

    reopen_res = client.post(
        f"/api/v1/tickets/{ticket_id}/reopen",
        headers={"Authorization": f"Bearer {user_tok}"},
        json={"reason": "Lights started flickering again."},
    )
    assert reopen_res.status_code == 200
    assert len(fake_email.sent) == 2
    assert "REOPENED" in fake_email.sent[-1].text_body.upper() or "Reopened" in fake_email.sent[-1].subject

    # Admin can resend a failed SMS log (and failover runs again) + inspect audit logs
    resend_res = client.post(
        f"/api/v1/logs/notifications/{sms_log['id']}/resend",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert resend_res.status_code == 200
    assert resend_res.json()["channel"] == "email_fallback"
    assert resend_res.json()["fallback_reason"] == "sms_failed"

    audit_res = client.get(
        "/api/v1/logs/audit",
        params={"action": "NOTIFICATION_RESENT"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert audit_res.status_code == 200
    assert len(audit_res.json()) == 1


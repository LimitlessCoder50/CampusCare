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
            "supply_office_personnel": [],
            "budget_office_personnel": [],
            "admins": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Outlets & wiring", "is_active": True},
                {"id": 2, "name": "Plumbing", "description": "Water & sinks", "is_active": True},
                {"id": 3, "name": "HVAC / Aircon", "description": "Cooling units", "is_active": True},
            ],
            "buildings": [],
            "rooms": [],
            "assets": [],
            "maintenance_specialties": [],
            "maintenance_invitations": [],
            "tickets": [],
            "ticket_updates": [],
            "notification_logs": [],
            "audit_logs": [],
        }
        self._cat_seq = 4
        self._building_seq = 1
        self._room_seq = 1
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
            elif expr.startswith("neq."):
                target = expr[4:]
                if val is not None and str(val) == target:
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
        elif table == "buildings":
            row["id"] = self._building_seq
            self._building_seq += 1
            row.setdefault("is_active", True)
            row.setdefault("created_at", now_iso)
        elif table == "rooms":
            row["id"] = self._room_seq
            self._room_seq += 1
            row.setdefault("is_active", True)
            row.setdefault("created_at", now_iso)
        elif table == "tickets":
            row.setdefault("id", str(uuid.uuid4()))
            self._ticket_seq += 1
            row.setdefault("ticket_code", f"EVSU-2026-{self._ticket_seq:04d}")
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        elif table in ("ticket_updates", "audit_logs", "maintenance_specialties", "notification_logs", "sms_logs"):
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
        if table == "buildings":
            removed_ids = {
                r["id"] for r in self.tables.get("buildings", []) if self._matches(r, filters)
            }
            self.tables["rooms"] = [
                rm for rm in self.tables.get("rooms", []) if rm.get("building_id") not in removed_ids
            ]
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

    def seed_supply(self, email: str = "supply@evsu.edu.ph") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["supply_office_personnel"].append(
            {
                "id": uid,
                "first_name": "Yuki",
                "middle_name": None,
                "last_name": "Nakano",
                "email": email,
                "phone_number": None,
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        return uid, tok

    def seed_budget(self, email: str = "budget@evsu.edu.ph") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["budget_office_personnel"].append(
            {
                "id": uid,
                "first_name": "Clara",
                "middle_name": None,
                "last_name": "Reyes",
                "email": email,
                "phone_number": None,
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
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
        sms_gateway_enabled=False,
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


def test_admin_buildings_rooms_crud_rbac_and_locations_lookup():
    client, gw, _ = _build_env()
    _, admin_tok = gw.seed_admin()
    _, user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech()
    _, supply_tok = gw.seed_supply()
    _, budget_tok = gw.seed_budget()

    # 1. Admin creates buildings and rooms (verifying automatic sanitization)
    b1_res = client.post(
        "/api/v1/admin/buildings",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "  it   building  ", "code": "itb"},
    )
    assert b1_res.status_code == 201
    b1_id = b1_res.json()["id"]
    assert b1_res.json()["name"] == "IT Building"
    assert b1_res.json()["code"] == "ITB"

    # Case-insensitive duplicate building rejected
    dup_bldg = client.post(
        "/api/v1/admin/buildings",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "  it building  "},
    )
    assert dup_bldg.status_code == 409

    # Create a second building with lowercase text ("engineering office" -> "Engineering Office") and toggle inactive
    b2_res = client.post(
        "/api/v1/admin/buildings",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "engineering office", "code": "eng"},
    )
    assert b2_res.status_code == 201
    assert b2_res.json()["name"] == "Engineering Office"
    assert b2_res.json()["code"] == "ENG"
    b2_id = b2_res.json()["id"]
    assert client.patch(
        f"/api/v1/admin/buildings/{b2_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"is_active": False},
    ).status_code == 200

    # Admin creates rooms under IT Building (sanitizing messy input like "room201" -> "Room 201")
    r1_res = client.post(
        "/api/v1/admin/rooms",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"building_id": b1_id, "name": "room201"},
    )
    assert r1_res.status_code == 201
    assert r1_res.json()["name"] == "Room 201"
    r1_id = r1_res.json()["id"]

    r2_res = client.post(
        "/api/v1/admin/rooms",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"building_id": b1_id, "name": "Storage Vault"},
    )
    assert r2_res.status_code == 201
    r2_id = r2_res.json()["id"]
    assert client.patch(
        f"/api/v1/admin/rooms/{r2_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"is_active": False},
    ).status_code == 200

    # Duplicate room in same building rejected
    dup_room = client.post(
        "/api/v1/admin/rooms",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"building_id": b1_id, "name": "room 201"},
    )
    assert dup_room.status_code == 409

    # Bulk create rooms: sanitizes inputs, creates new rooms, deduplicates in-batch, skips existing gracefully
    bulk_res = client.post(
        "/api/v1/admin/rooms/bulk",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "building_id": b1_id,
            "names": ["room201", "rm.202", "room 202", "computer lab1", "cr1"],
        },
    )
    assert bulk_res.status_code == 201
    bulk_body = bulk_res.json()
    assert [r["name"] for r in bulk_body["created"]] == ["Room 202", "Computer Lab 1", "CR 1"]
    assert bulk_body["skipped"] == ["Room 201"]

    # Bulk create where all already exist returns 409
    bulk_all_dup = client.post(
        "/api/v1/admin/rooms/bulk",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"building_id": b1_id, "names": ["room202", "CR 1"]},
    )
    assert bulk_all_dup.status_code == 409

    # Admin updates building & room
    upd_bldg = client.patch(
        f"/api/v1/admin/buildings/{b1_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"code": "IT-BLDG"},
    )
    assert upd_bldg.status_code == 200
    assert upd_bldg.json()["code"] == "IT-BLDG"

    upd_room = client.patch(
        f"/api/v1/admin/rooms/{r1_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "Room 201-A"},
    )
    assert upd_room.status_code == 200
    assert upd_room.json()["name"] == "Room 201-A"

    # 2. Non-admin roles strictly receive 403 Forbidden on create/edit/delete
    for tok in (user_tok, tech_tok, supply_tok, budget_tok):
        hdr = {"Authorization": f"Bearer {tok}"}
        assert client.post("/api/v1/admin/buildings", headers=hdr, json={"name": "Sneaky Hall"}).status_code == 403
        assert client.patch(f"/api/v1/admin/buildings/{b1_id}", headers=hdr, json={"name": "Hacked"}).status_code == 403
        assert client.delete(f"/api/v1/admin/buildings/{b1_id}", headers=hdr).status_code == 403
        assert client.post("/api/v1/admin/rooms", headers=hdr, json={"building_id": b1_id, "name": "Room 999"}).status_code == 403
        assert client.post("/api/v1/admin/rooms/bulk", headers=hdr, json={"building_id": b1_id, "names": ["Room 998", "Room 999"]}).status_code == 403
        assert client.patch(f"/api/v1/admin/rooms/{r1_id}", headers=hdr, json={"name": "Hacked"}).status_code == 403
        assert client.delete(f"/api/v1/admin/rooms/{r1_id}", headers=hdr).status_code == 403

    # 3. Seed one active asset and one retired asset to verify /locations payload
    gw.tables["assets"].extend(
        [
            {
                "id": str(uuid.uuid4()),
                "asset_tag": "EVSU-AST-001",
                "name": "Carrier Split AC",
                "building": "IT Building",
                "room": "Room 201-A",
                "category_id": 3,
                "status": "active",
            },
            {
                "id": str(uuid.uuid4()),
                "asset_tag": "EVSU-AST-002",
                "name": "Retired Projector",
                "building": "IT Building",
                "room": "Room 201-A",
                "category_id": 1,
                "status": "retired",
            },
        ]
    )

    # 4. Authenticated lookup works on both /api/v1/locations and /api/locations
    for path in ("/api/v1/locations", "/api/locations"):
        for tok in (user_tok, supply_tok, tech_tok, budget_tok, admin_tok):
            loc_res = client.get(path, headers={"Authorization": f"Bearer {tok}"})
            assert loc_res.status_code == 200
            body = loc_res.json()
            assert len(body["buildings"]) == 1
            assert body["buildings"][0]["name"] == "IT Building"
            assert sorted(r["name"] for r in body["buildings"][0]["rooms"]) == [
                "CR 1",
                "Computer Lab 1",
                "Room 201-A",
                "Room 202",
            ]
            assert [a["asset_tag"] for a in body["assets"]] == ["EVSU-AST-001"]

    # 5. Admin can delete rooms and buildings
    assert client.delete(
        f"/api/v1/admin/rooms/{r1_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200
    assert client.delete(
        f"/api/v1/admin/buildings/{b2_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200
    listed = client.get("/api/v1/admin/buildings", headers={"Authorization": f"Bearer {admin_tok}"})
    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()] == [b1_id]



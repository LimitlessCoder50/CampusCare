"""Phase 2 Automated Tests — Categories, Ticket Filing, Pillow Compression, Duplicates & Feedback."""

from datetime import datetime, timedelta, timezone
import io
import uuid
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.core.config import Settings
from app.core.dependencies import (
    get_email_provider,
    get_settings,
    get_supabase_gateway,
)
from app.core.exceptions import AuthenticationError, ConflictError
from app.main import create_app


def _make_png_bytes(width: int = 1600, height: int = 900, color=(122, 18, 40)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


class Phase2FakeEmailProvider:
    name = "fake_email"

    async def send(self, _message) -> None:
        return None


class Phase2FakeSupabaseGateway:
    """In-memory mock of Supabase PostgREST + GoTrue + Storage for Phase 2 tests."""

    def __init__(self) -> None:
        self.auth_users: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}
        self.storage_objects: dict[str, tuple[bytes, str]] = {}
        self.tables: dict[str, list[dict]] = {
            "users": [],
            "maintenance_personnel": [],
            "admins": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Outlets & lighting", "is_active": True},
                {"id": 2, "name": "HVAC / Air Conditioning", "description": "Cooling", "is_active": True},
                {"id": 3, "name": "Inactive Legacy", "description": "Old", "is_active": False},
            ],
            "maintenance_specialties": [],
            "tickets": [],
            "ticket_updates": [],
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
            elif expr.startswith("ilike."):
                target = expr[6:].lower()
                if val is None or str(val).lower() != target:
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
            rows.sort(key=lambda r: r.get(field) or "", reverse=(direction == "desc"))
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
        elif table in ("ticket_updates", "audit_logs"):
            row["id"] = self._auto_id
            self._auto_id += 1
            row.setdefault("created_at", now_iso)
        else:
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", now_iso)
        if table in ("users", "maintenance_personnel", "admins"):
            for existing in self.tables[table]:
                if existing["email"].lower() == row["email"].lower():
                    raise ConflictError("Duplicate email")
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

    async def storage_upload(
        self,
        bucket: str,
        object_path: str,
        content: bytes,
        content_type: str,
    ) -> str:
        self.storage_objects[f"{bucket}/{object_path}"] = (content, content_type)
        return object_path

    async def storage_create_signed_url(
        self,
        bucket: str,
        object_path: str,
        expires_in: int = 3600,
    ) -> str:
        return f"https://example.supabase.co/storage/v1/object/sign/{bucket}/{object_path}?token=signed"

    def seed_user(
        self,
        *,
        email: str,
        first_name: str,
        last_name: str,
        school_id: str | None,
        profile_completed: bool,
    ) -> tuple[str, str]:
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
                "profile_completed": profile_completed,
                "is_active": True,
            }
        )
        return uid, tok

    def seed_maintenance(self, *, first_name: str, middle_name: str | None, last_name: str, email: str) -> str:
        uid = str(uuid.uuid4())
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tables["maintenance_personnel"].append(
            {
                "id": uid,
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "email": email,
                "phone_number": None,
                "is_available": True,
                "is_active": True,
            }
        )
        return uid


@pytest.fixture
def p2_env():
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
        ticket_rate_limit_per_hour=5,
        max_upload_size_mb=5,
        sms_gateway_enabled=False,
    )
    fake_db = Phase2FakeSupabaseGateway()
    fake_email = Phase2FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email

    client = TestClient(app)
    return client, fake_db


def test_categories_and_incomplete_profile_guard(p2_env):
    client, fake_db = p2_env

    # Unauthenticated blocked
    assert client.get("/api/v1/categories").status_code == 401

    # Incomplete Google user cannot file or view tickets
    _, inc_tok = fake_db.seed_user(
        email="google.noids@gmail.com",
        first_name="New",
        last_name="Google",
        school_id=None,
        profile_completed=False,
    )
    cats = client.get("/api/v1/categories", headers={"Authorization": f"Bearer {inc_tok}"})
    assert cats.status_code == 200
    assert [c["name"] for c in cats.json()] == ["Electrical", "HVAC / Air Conditioning"]

    blocked = client.get(
        "/api/v1/tickets/dashboard-feed",
        headers={"Authorization": f"Bearer {inc_tok}"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "SCHOOL_ID_REQUIRED"


def test_create_ticket_validation_compression_and_duplicates(p2_env):
    client, fake_db = p2_env
    uid, tok = fake_db.seed_user(
        email="maria@gmail.com",
        first_name="Maria",
        last_name="Reyes",
        school_id="2023-0001",
        profile_completed=True,
    )
    headers = {"Authorization": f"Bearer {tok}"}

    # 1. Invalid image payload rejected
    bad_img = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Sparking socket near projector.",
        },
        files={"photo": ("fake.jpg", b"not-a-real-image", "image/jpeg")},
    )
    assert bad_img.status_code == 422

    # 2. Oversized image (>5MB) rejected
    too_big = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Sparking socket near projector.",
        },
        files={"photo": ("huge.png", b"\x89PNG" + b"0" * (5 * 1024 * 1024 + 10), "image/png")},
    )
    assert too_big.status_code == 422

    # 3. Blank building rejected
    png_bytes = _make_png_bytes(1600, 900)
    blank_bldg = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "   ",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Sparking socket.",
        },
        files={"photo": ("evidence.png", png_bytes, "image/png")},
    )
    assert blank_bldg.status_code == 422

    # 4. Valid ticket creation compresses photo, stores row + update + audit log
    ok = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Sparking socket near whiteboard.",
        },
        files={"photo": ("evidence.png", png_bytes, "image/png")},
    )
    assert ok.status_code == 201
    body = ok.json()
    assert body["ticket_code"] == "EVSU-2026-0001"
    assert body["building"] == "IT Building"
    assert body["room"] == "Room 201"
    assert body["asset"] == "Wall Outlet"
    assert body["photo_url"].startswith("https://example.supabase.co/storage/v1/object/sign/")
    assert len(body["updates"]) == 1
    assert body["updates"][0]["new_status"] == "pending"

    # Verify Pillow resized to <= 1280px
    assert len(fake_db.storage_objects) == 1
    stored_bytes, stored_mime = next(iter(fake_db.storage_objects.values()))
    assert stored_mime in ("image/webp", "image/jpeg")
    with Image.open(io.BytesIO(stored_bytes)) as saved_img:
        assert max(saved_img.size) <= 1280

    # 5. Duplicate Ticket Awareness matches case-insensitive trimmed building & room
    dup = client.get(
        "/api/v1/tickets/open-duplicates",
        params={"building": "  it   building ", "room": "ROOM 201"},
        headers=headers,
    )
    assert dup.status_code == 200
    assert dup.json()["has_duplicates"] is True
    assert dup.json()["matches"][0]["ticket_code"] == "EVSU-2026-0001"


def test_rate_limit_ownership_and_lifecycle_actions(p2_env):
    client, fake_db = p2_env
    _, tok_a = fake_db.seed_user(
        email="user.a@gmail.com",
        first_name="User",
        last_name="Alpha",
        school_id="2023-1001",
        profile_completed=True,
    )
    _, tok_b = fake_db.seed_user(
        email="user.b@gmail.com",
        first_name="User",
        last_name="Beta",
        school_id="2023-1002",
        profile_completed=True,
    )
    tech_id = fake_db.seed_maintenance(
        first_name="Juan",
        middle_name="M.",
        last_name="Dela Cruz",
        email="juan.tech@gmail.com",
    )

    headers_a = {"Authorization": f"Bearer {tok_a}"}
    headers_b = {"Authorization": f"Bearer {tok_b}"}
    png_bytes = _make_png_bytes(400, 300)

    # Create 5 tickets (limit = 5/hr)
    ticket_ids = []
    for i in range(5):
        res = client.post(
            "/api/v1/tickets",
            headers=headers_a,
            data={
                "category_id": "2",
                "building": "Engineering Bldg",
                "room": f"Room {100 + i}",
                "asset": f"Aircon #{i + 1}",
                "description": "Not cooling properly.",
            },
            files={"photo": ("ac.png", png_bytes, "image/png")},
        )
        assert res.status_code == 201
        ticket_ids.append(res.json()["id"])

    # 6th ticket hits rate limit
    rate_limited = client.post(
        "/api/v1/tickets",
        headers=headers_a,
        data={
            "category_id": "2",
            "building": "Engineering Bldg",
            "room": "Room 109",
            "asset": "Aircon #6",
            "description": "Overflow ticket.",
        },
        files={"photo": ("ac.png", png_bytes, "image/png")},
    )
    assert rate_limited.status_code == 429

    # Ownership isolation: User B cannot view, cancel, rate, or reopen User A's ticket
    t0 = ticket_ids[0]
    assert client.get(f"/api/v1/tickets/{t0}", headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/tickets/{t0}/cancel", headers=headers_b).status_code == 403
    assert (
        client.post(
            f"/api/v1/tickets/{t0}/feedback",
            headers=headers_b,
            json={"rating": 5, "confirm_close": True},
        ).status_code
        == 403
    )

    # User A cancels unclaimed pending ticket t0
    cancelled = client.post(f"/api/v1/tickets/{t0}/cancel", headers=headers_a)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "closed"

    # Simulate maintenance resolving t1 and t2
    t1, t2 = ticket_ids[1], ticket_ids[2]
    for tid in (t1, t2):
        for row in fake_db.tables["tickets"]:
            if row["id"] == tid:
                row["status"] = "resolved"
                row["assigned_to"] = tech_id
                row["resolution_notes"] = "Cleaned condenser coils and refilled freon."
                row["resolved_at"] = datetime.now(timezone.utc).isoformat()

    # Cannot cancel resolved ticket
    assert client.post(f"/api/v1/tickets/{t1}/cancel", headers=headers_a).status_code == 422

    # Rate & confirm t1 -> closed, includes dynamically formatted technician name
    fb = client.post(
        f"/api/v1/tickets/{t1}/feedback",
        headers=headers_a,
        json={"rating": 5, "confirm_close": True, "remarks": "Fast repair!"},
    )
    assert fb.status_code == 200
    assert fb.json()["status"] == "closed"
    assert fb.json()["reporter_rating"] == 5
    assert fb.json()["assigned_to_name"] == "Juan M. Dela Cruz"

    # Reopen t2 -> pending & clears resolved_at
    reopened = client.post(
        f"/api/v1/tickets/{t2}/reopen",
        headers=headers_a,
        json={"reason": "Still blowing warm air after 10 minutes."},
    )
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "pending"
    assert reopened.json()["resolved_at"] is None

    # Dashboard feed stats & search filter
    feed = client.get("/api/v1/tickets/dashboard-feed", headers=headers_a).json()
    assert feed["stats"]["total"] == 5
    assert feed["stats"]["closed"] == 2
    assert feed["stats"]["pending"] == 3

    searched = client.get(
        "/api/v1/tickets/mine",
        params={"status": "pending", "search": "Room 103"},
        headers=headers_a,
    )
    assert searched.status_code == 200
    assert len(searched.json()) == 1
    assert searched.json()[0]["room"] == "Room 103"


def test_user_alerts_filters_maintenance_and_admin_updates(p2_env):
    client, fake_db = p2_env
    _, tok_a = fake_db.seed_user(
        email="alice@gmail.com",
        first_name="Alice",
        last_name="Reyes",
        school_id="2023-2001",
        profile_completed=True,
    )
    _, tok_b = fake_db.seed_user(
        email="bob@gmail.com",
        first_name="Bob",
        last_name="Lim",
        school_id="2023-2002",
        profile_completed=True,
    )
    tech_id = fake_db.seed_maintenance(
        first_name="Carlo",
        middle_name=None,
        last_name="Diaz",
        email="carlo@evsu.edu.ph",
    )
    admin_id = str(uuid.uuid4())
    png = _make_png_bytes(600, 400)

    res_a = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {tok_a}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 202",
            "asset": "Breaker",
            "description": "Lights flickering.",
        },
        files={"photo": ("a.png", png, "image/png")},
    )
    assert res_a.status_code == 201
    t_a = res_a.json()["id"]

    res_b = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {tok_b}"},
        data={
            "category_id": "1",
            "building": "Admin Building",
            "room": "Room 101",
            "asset": "Socket",
            "description": "Loose socket.",
        },
        files={"photo": ("b.png", png, "image/png")},
    )
    assert res_b.status_code == 201
    t_b = res_b.json()["id"]

    # Add Maintenance (claimed & resolved) + Admin updates on t_a, plus a maintenance update on t_b
    fake_db.tables["ticket_updates"].extend(
        [
            {
                "id": 9001,
                "ticket_id": t_a,
                "actor_id": tech_id,
                "actor_role": "maintenance",
                "old_status": "pending",
                "new_status": "in_progress",
                "remarks": "Claimed by Carlo Diaz — work started.",
                "created_at": "2026-11-21T08:10:00+00:00",
            },
            {
                "id": 9002,
                "ticket_id": t_a,
                "actor_id": tech_id,
                "actor_role": "maintenance",
                "old_status": "in_progress",
                "new_status": "resolved",
                "remarks": "Marked Resolved: Replaced loose breaker.",
                "created_at": "2026-11-21T09:10:00+00:00",
            },
            {
                "id": 9003,
                "ticket_id": t_b,
                "actor_id": tech_id,
                "actor_role": "maintenance",
                "old_status": "pending",
                "new_status": "in_progress",
                "remarks": "Working on Bob's socket.",
                "created_at": "2026-11-21T09:30:00+00:00",
            },
            {
                "id": 9004,
                "ticket_id": t_a,
                "actor_id": admin_id,
                "actor_role": "admin",
                "old_status": "in_progress",
                "new_status": "in_progress",
                "remarks": "Administrator assigned ticket to Carlo Diaz.",
                "created_at": "2026-11-21T08:05:00+00:00",
            },
        ]
    )
    for row in fake_db.tables["tickets"]:
        if row["id"] == t_a:
            row["status"] = "resolved"
            row["assigned_to"] = tech_id

    alerts_res = client.get("/api/v1/tickets/alerts", headers={"Authorization": f"Bearer {tok_a}"})
    assert alerts_res.status_code == 200
    alerts = alerts_res.json()
    # Only Alice's Maintenance + Admin updates (excludes Alice's initial user update and Bob's t_b update)
    assert [a["id"] for a in alerts] == [9002, 9001, 9004]
    assert alerts[0]["action_required"] is True
    assert alerts[0]["title"] == "Repair Completed — Please Confirm"
    assert alerts[1]["title"] == "Ticket Claimed — Work Started"
    assert alerts[2]["title"] == "Ticket Updated by Administrator"

    # Once Alice confirms resolution -> closed, action_required becomes False
    close_res = client.post(
        f"/api/v1/tickets/{t_a}/feedback",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"rating": 5, "confirm_close": True},
    )
    assert close_res.status_code == 200
    alerts_after = client.get("/api/v1/tickets/alerts", headers={"Authorization": f"Bearer {tok_a}"}).json()
    resolved_item = next(a for a in alerts_after if a["id"] == 9002)
    assert resolved_item["action_required"] is False
    assert resolved_item["current_ticket_status"] == "closed"


def test_resolved_ticket_auto_confirms_after_3_days(p2_env):
    client, gw = p2_env
    _, tok = gw.seed_user(
        email="student.autoconfirm@gmail.com",
        first_name="Auto",
        last_name="Confirm",
        school_id="2023-44444",
        profile_completed=True,
    )

    png_bytes = _make_png_bytes(100, 100)

    # Create two tickets
    r1 = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {tok}"},
        data={
            "category_id": "1",
            "building": "Engineering Building",
            "room": "Room 301",
            "asset": "Ceiling Light",
            "description": "Ceiling light keeps flickering during evening classes.",
        },
        files={"photo": ("evidence.png", png_bytes, "image/png")},
    )
    assert r1.status_code == 201
    t_recent = r1.json()["id"]

    r2 = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {tok}"},
        data={
            "category_id": "2",
            "building": "Engineering Building",
            "room": "Room 302",
            "asset": "Projector",
            "description": "Projector HDMI port has no signal.",
        },
        files={"photo": ("evidence.png", png_bytes, "image/png")},
    )
    assert r2.status_code == 201
    t_overdue = r2.json()["id"]

    now = datetime.now(timezone.utc)
    for row in gw.tables["tickets"]:
        if row["id"] == t_recent:
            row["status"] = "resolved"
            row["resolved_at"] = (now - timedelta(days=2)).isoformat()
        elif row["id"] == t_overdue:
            row["status"] = "resolved"
            row["resolved_at"] = (now - timedelta(days=3, hours=1)).isoformat()

    # Dashboard feed triggers 3-day auto-confirm on overdue ticket only
    feed = client.get("/api/v1/tickets/dashboard-feed", headers={"Authorization": f"Bearer {tok}"}).json()
    assert feed["stats"]["resolved"] == 1
    assert feed["stats"]["closed"] == 1

    # Recent resolved ticket (< 3 days) stays resolved
    det_recent = client.get(f"/api/v1/tickets/{t_recent}", headers={"Authorization": f"Bearer {tok}"}).json()
    assert det_recent["status"] == "resolved"

    # Overdue resolved ticket (>= 3 days) is auto-confirmed & closed with timeline + audit log
    det_overdue = client.get(f"/api/v1/tickets/{t_overdue}", headers={"Authorization": f"Bearer {tok}"}).json()
    assert det_overdue["status"] == "closed"
    assert any("Auto-confirmed and closed after 3 days" in (u.get("remarks") or "") for u in det_overdue["updates"])
    assert any(
        a["action"] == "TICKET_AUTO_CONFIRMED" and a["entity_id"] == t_overdue
        for a in gw.tables["audit_logs"]
    )



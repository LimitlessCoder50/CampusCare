"""Phase 4 Automated Tests — Maintenance Portal Queue, Atomic First-to-Claim, Repairs & Availability."""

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


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color=(30, 107, 55)).save(buf, format="PNG")
    return buf.getvalue()


class Phase4FakeEmailProvider:
    name = "gmail_smtp"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class Phase4FakeSupabaseGateway:
    """In-memory Supabase gateway supporting Phase 4 maintenance operations & atomic filter updates."""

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
                {"id": 3, "name": "HVAC / Aircon", "description": "Cooling units", "is_active": True},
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
        if table == "tickets":
            row.setdefault("id", str(uuid.uuid4()))
            self._ticket_seq += 1
            row.setdefault("ticket_code", f"EVSU-2026-{self._ticket_seq:04d}")
            row.setdefault("assigned_to", None)
            row.setdefault("resolution_photo_url", None)
            row.setdefault("resolution_notes", None)
            row.setdefault("reporter_rating", None)
            row.setdefault("resolved_at", None)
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
                if table in ("tickets", "maintenance_personnel"):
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

    def seed_user(self, email: str = "student@evsu.edu.ph", school_id: str = "2023-0100") -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email}
        self.tokens[tok] = uid
        self.tables["users"].append(
            {
                "id": uid,
                "first_name": "Elena",
                "middle_name": "M.",
                "last_name": "Santos",
                "school_id": school_id,
                "email": email,
                "profile_completed": True,
                "is_active": True,
            }
        )
        return uid, tok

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

    def seed_tech(
        self,
        *,
        first_name: str,
        last_name: str,
        email: str,
        category_ids: list[int],
        phone_number: str | None = "+639171234567",
        department: str | None = "Physical Plant",
        is_available: bool = True,
    ) -> tuple[str, str]:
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
                "department": department,
                "phone_number": phone_number,
                "is_available": is_available,
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        for idx, cid in enumerate(category_ids):
            self.tables["maintenance_specialties"].append(
                {
                    "id": self._auto_id,
                    "personnel_id": uid,
                    "category_id": cid,
                    "is_primary": idx == 0,
                }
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
        sms_gateway_enabled=False,
    )
    gw = Phase4FakeSupabaseGateway()
    email_prov = Phase4FakeEmailProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: gw
    app.dependency_overrides[get_email_provider] = lambda: email_prov
    return TestClient(app), gw, email_prov


def _create_ticket(client: TestClient, user_tok: str, *, category_id: int, asset: str, room: str) -> dict:
    resp = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": str(category_id),
            "building": "Engineering Building",
            "room": room,
            "asset": asset,
            "description": f"Reported issue on {asset} inside {room}.",
        },
        files={"photo": ("damage.png", _make_png(), "image/png")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_maintenance_routes_enforce_role_guard():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    _, admin_tok = gw.seed_admin()

    for token in (user_tok, admin_tok):
        res = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 403


def test_specialty_scoped_queue_and_atomic_first_to_claim():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    elec1_id, elec1_tok = gw.seed_tech(
        first_name="Juan", last_name="Dela Cruz", email="elec1@evsu.edu.ph", category_ids=[1]
    )
    elec2_id, elec2_tok = gw.seed_tech(
        first_name="Pedro", last_name="Garcia", email="elec2@evsu.edu.ph", category_ids=[1]
    )
    plumb_id, plumb_tok = gw.seed_tech(
        first_name="Carlo", last_name="Reyes", email="plumb@evsu.edu.ph", category_ids=[2]
    )

    tok_by_id = {elec1_id: elec1_tok, elec2_id: elec2_tok}

    # Ticket 1: both Electrical techs have 0 tickets -> randomly auto-assigned to one of them
    elec_ticket_1 = _create_ticket(client, user_tok, category_id=1, asset="Breaker Panel", room="Room 201")
    first_id = elec_ticket_1["assigned_to"]
    second_id = elec2_id if first_id == elec1_id else elec1_id
    assert first_id in (elec1_id, elec2_id)
    assert elec_ticket_1["status"] == "pending"

    # Ticket 2: second tech still has 0 tickets -> automatically assigned to idle second tech
    elec_ticket_2 = _create_ticket(client, user_tok, category_id=1, asset="Ceiling Outlet", room="Room 202")
    assert elec_ticket_2["assigned_to"] == second_id

    # Ticket 3: both Electrical techs now have 1 ticket -> shared unclaimed queue (assigned_to=None)
    elec_ticket_shared = _create_ticket(client, user_tok, category_id=1, asset="Hallway Switch", room="Hall 1")
    assert elec_ticket_shared["assigned_to"] is None

    plumb_ticket = _create_ticket(client, user_tok, category_id=2, asset="CR Faucet", room="CR Ground")
    assert plumb_ticket["assigned_to"] == plumb_id

    # First tech sees only their assigned ticket + shared ticket, never Plumbing ticket
    q_first = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {tok_by_id[first_id]}"})
    assert q_first.status_code == 200
    body = q_first.json()
    assert body["stats"]["available_queue"] == 2
    assert {t["id"] for t in body["tickets"]} == {elec_ticket_1["id"], elec_ticket_shared["id"]}
    assert all(t["can_claim"] is True for t in body["tickets"])

    # Cross-specialty view or claim must be rejected (403)
    forbidden_detail = client.get(
        f"/api/v1/maintenance/tickets/{plumb_ticket['id']}",
        headers={"Authorization": f"Bearer {elec1_tok}"},
    )
    assert forbidden_detail.status_code == 403

    forbidden_claim = client.post(
        f"/api/v1/maintenance/tickets/{elec_ticket_shared['id']}/claim",
        headers={"Authorization": f"Bearer {plumb_tok}"},
    )
    assert forbidden_claim.status_code == 403

    # Assigned tech acknowledges their auto-assigned pending ticket (pending -> in_progress)
    ack = client.post(
        f"/api/v1/maintenance/tickets/{elec_ticket_1['id']}/claim",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "in_progress"
    assert ack.json()["assigned_to"] == first_id

    # Shared queue ticket enforces atomic First-to-Claim (200 vs 409)
    claim1 = client.post(
        f"/api/v1/maintenance/tickets/{elec_ticket_shared['id']}/claim",
        headers={"Authorization": f"Bearer {elec1_tok}"},
    )
    assert claim1.status_code == 200
    claimed_data = claim1.json()
    assert claimed_data["status"] == "in_progress"
    assert claimed_data["assigned_to"] == elec1_id
    assert claimed_data["is_claimed_by_me"] is True
    assert claimed_data["can_claim"] is False

    claim2 = client.post(
        f"/api/v1/maintenance/tickets/{elec_ticket_shared['id']}/claim",
        headers={"Authorization": f"Bearer {elec2_tok}"},
    )
    assert claim2.status_code == 409
    assert claim2.json()["error"]["code"] == "TICKET_ALREADY_CLAIMED"


def test_repair_status_transitions_and_after_repair_proof():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    t1_id, tech1_tok = gw.seed_tech(
        first_name="Juan", last_name="Santos", email="tech1@evsu.edu.ph", category_ids=[1]
    )
    _, tech2_tok = gw.seed_tech(
        first_name="Mark", last_name="Lim", email="tech2@evsu.edu.ph", category_ids=[1]
    )

    ticket = _create_ticket(client, user_tok, category_id=1, asset="Ceiling Fan", room="Room 105")
    tid = ticket["id"]
    assignee_tok = tech1_tok if ticket["assigned_to"] == t1_id else tech2_tok
    other_tok = tech2_tok if assignee_tok == tech1_tok else tech1_tok

    # Acknowledge/claim assigned ticket
    assert client.post(f"/api/v1/maintenance/tickets/{tid}/claim", headers={"Authorization": f"Bearer {assignee_tok}"}).status_code == 200

    # Non-assignee cannot update status
    non_assignee = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {other_tok}"},
        data={"status": "resolved", "resolution_notes": "Tried hijacking repair"},
    )
    assert non_assignee.status_code == 403

    # On Hold requires hold reason (>= 5 chars)
    missing_hold_reason = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={"status": "on_hold", "remarks": "wait"},
    )
    assert missing_hold_reason.status_code == 422

    on_hold = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={"status": "on_hold", "remarks": "Waiting for replacement 220V switch."},
    )
    assert on_hold.status_code == 200
    assert on_hold.json()["status"] == "on_hold"

    # Resume back to In Progress
    resumed = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={"status": "in_progress", "remarks": "Replacement switch arrived."},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "in_progress"

    # Resolve requires resolution_notes and an attached after-repair photo compressed via StorageProvider
    no_notes = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={"status": "resolved", "resolution_notes": "ok"},
    )
    assert no_notes.status_code == 422

    no_photo = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={
            "status": "resolved",
            "resolution_notes": "Replaced rotary switch and tested fan at all speed levels.",
        },
    )
    assert no_photo.status_code == 422
    assert no_photo.json()["error"]["code"] == "RESOLUTION_PHOTO_REQUIRED"

    resolved = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={
            "status": "resolved",
            "resolution_notes": "Replaced rotary switch and tested fan at all speed levels.",
        },
        files={"resolution_photo": ("after_repair.png", _make_png(), "image/png")},
    )
    assert resolved.status_code == 200
    res_body = resolved.json()
    assert res_body["status"] == "resolved"
    assert res_body["resolved_at"] is not None
    assert "resolution/" in (res_body["resolution_photo_url"] or "")
    assert len(res_body["updates"]) == 5  # pending -> in_progress -> on_hold -> in_progress -> resolved

    # Invalid transition after resolved
    invalid_after = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {assignee_tok}"},
        data={"status": "on_hold", "remarks": "Cannot hold resolved ticket."},
    )
    assert invalid_after.status_code == 422


def test_availability_toggle_affects_broadcast_routing_and_profile_edit_keeps_specialties():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    tech_id, tech_tok = gw.seed_tech(
        first_name="Ana",
        last_name="Ramos",
        email="ana@evsu.edu.ph",
        category_ids=[1],
        phone_number=None,
    )

    # Toggle Off Duty -> ticket stays unassigned in queue and logs ROUTING_NO_AVAILABLE_PERSONNEL
    off_res = client.patch(
        "/api/v1/maintenance/availability",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={"is_available": False},
    )
    assert off_res.status_code == 200
    assert off_res.json()["is_available"] is False

    queued_t1 = _create_ticket(client, user_tok, category_id=1, asset="Outlet 1", room="Lab 1")
    assert queued_t1["assigned_to"] is None
    assert len(gw.tables["notification_logs"]) == 0
    assert any(a["action"] == "ROUTING_NO_AVAILABLE_PERSONNEL" for a in gw.tables["audit_logs"])

    # While Off Duty, Ana does NOT see queued tickets on her page and cannot claim them
    off_queue = client.get(
        "/api/v1/maintenance/queue",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).json()
    assert off_queue["is_available"] is False
    assert off_queue["tickets"] == []
    assert off_queue["stats"]["available_queue"] == 0
    assert client.post(
        f"/api/v1/maintenance/tickets/{queued_t1['id']}/claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).status_code == 403

    # Toggle On Duty -> queued ticket is automatically routed to Ana, notified, and visible on her page
    on_res = client.patch(
        "/api/v1/maintenance/availability",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={"is_available": True},
    )
    assert on_res.status_code == 200
    assert on_res.json()["is_available"] is True

    routed_row = next(r for r in gw.tables["tickets"] if r["id"] == queued_t1["id"])
    assert routed_row["assigned_to"] == tech_id
    assert any(a["action"] == "TICKET_AUTO_ROUTED_ON_DUTY" for a in gw.tables["audit_logs"])
    assert len(gw.tables["notification_logs"]) == 1
    assert gw.tables["notification_logs"][0]["recipient_id"] == tech_id
    assert gw.tables["notification_logs"][0]["ticket_id"] == queued_t1["id"]

    on_queue = client.get(
        "/api/v1/maintenance/queue",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).json()
    assert on_queue["is_available"] is True
    assert len(on_queue["tickets"]) == 1
    assert on_queue["tickets"][0]["id"] == queued_t1["id"]
    assert on_queue["tickets"][0]["can_claim"] is True

    # Second ticket while Ana already has 1 open ticket stays in shared queue & broadcasts alert
    queued_t2 = _create_ticket(client, user_tok, category_id=1, asset="Outlet 2", room="Lab 2")
    assert queued_t2["assigned_to"] is None
    assert len(gw.tables["notification_logs"]) == 2
    assert gw.tables["notification_logs"][1]["recipient_id"] == tech_id

    # Invalid PH phone rejected
    bad_phone = client.patch(
        "/api/v1/maintenance/profile",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={"phone_number": "12345"},
    )
    assert bad_phone.status_code == 422

    # Unexpected field tampering (category_ids) is strictly rejected (422)
    tampered = client.patch(
        "/api/v1/maintenance/profile",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "phone_number": "0917 555 1234",
            "department": "EVSU Electrical Unit",
            "category_ids": [2, 3],
        },
    )
    assert tampered.status_code == 422

    # Valid PH phone normalized, department updated, Admin-assigned specialty untouched
    upd = client.patch(
        "/api/v1/maintenance/profile",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "phone_number": "0917 555 1234",
            "department": "EVSU Electrical Unit",
        },
    )
    assert upd.status_code == 200
    prof = upd.json()
    assert prof["phone_number"] == "+639175551234"
    assert prof["department"] == "EVSU Electrical Unit"
    assert [s["id"] for s in prof["specialties"]] == [1]

    # Next broadcast ticket now tries SMS primary first (mocked) since phone was added
    _create_ticket(client, user_tok, category_id=1, asset="Main Switch", room="Lab 3")
    latest_notif = gw.tables["notification_logs"][-1]
    assert latest_notif["channel"] == "sms"
    assert latest_notif["recipient_address"] == "+639175551234"


def test_reopened_ticket_returns_to_claimable_maintenance_queue_and_legacy_rows_work():
    client, gw, _ = _build_env()
    _, user_tok = gw.seed_user()
    tech1_id, tech1_tok = gw.seed_tech(
        first_name="John",
        last_name="Doe",
        email="john.doe@gmail.com",
        category_ids=[1],
    )
    tech2_id, tech2_tok = gw.seed_tech(
        first_name="Mark",
        last_name="Cruz",
        email="mark.cruz@gmail.com",
        category_ids=[1],
    )

    ticket = _create_ticket(client, user_tok, category_id=1, asset="Router 1", room="IT Lab 1")
    tid = ticket["id"]
    tok_by_id = {tech1_id: tech1_tok, tech2_id: tech2_tok}
    first_id = ticket["assigned_to"]
    other_id = tech2_id if first_id == tech1_id else tech1_id

    # Give the other technician an active ticket so only first_id will be idle upon reopen
    other_ticket = _create_ticket(client, user_tok, category_id=1, asset="Access Point", room="Hallway")
    assert other_ticket["assigned_to"] == other_id

    # First tech acknowledges and resolves
    assert client.post(
        f"/api/v1/maintenance/tickets/{tid}/claim",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
        data={"status": "resolved", "resolution_notes": "Replaced faulty Ethernet patch cable."},
        files={"resolution_photo": ("after_repair.png", _make_png(), "image/png")},
    ).status_code == 200

    # Reporter reopens -> auto-assigned to idle tech (first_id, since other_id still has an open ticket)
    reopened = client.post(
        f"/api/v1/tickets/{tid}/reopen",
        headers={"Authorization": f"Bearer {user_tok}"},
        json={"reason": "Connection drops again after 5 minutes."},
    )
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "pending"
    assert reopened.json()["assigned_to"] == first_id

    # Assigned tech sees reopened ticket in My Claimed Work (not Ticket Queue) and receives an alert
    q_reopen = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {tok_by_id[first_id]}"}).json()
    assert q_reopen["stats"]["available_queue"] == 0
    assert q_reopen["stats"]["reopened_count"] == 1
    assert q_reopen["tickets"][0]["can_claim"] is True
    assert q_reopen["tickets"][0]["is_reopened"] is True
    assert q_reopen["tickets"][0]["reopen_reason"] == "Connection drops again after 5 minutes."

    available_scope = client.get(
        "/api/v1/maintenance/queue?scope=available",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    ).json()
    assert all(t["id"] != tid for t in available_scope["tickets"])

    mine_scope = client.get(
        "/api/v1/maintenance/queue?scope=mine",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    ).json()
    assert len(mine_scope["tickets"]) == 1
    assert mine_scope["tickets"][0]["id"] == tid
    assert mine_scope["tickets"][0]["is_reopened"] is True
    assert mine_scope["tickets"][0]["status"] == "pending"
    assert mine_scope["tickets"][0]["reopen_reason"] == "Connection drops again after 5 minutes."

    alerts_res = client.get(
        "/api/v1/maintenance/alerts",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    )
    assert alerts_res.status_code == 200
    reopen_alerts = [a for a in alerts_res.json() if a["ticket_id"] == tid and a["category"] == "reopened"]
    assert len(reopen_alerts) == 1
    assert reopen_alerts[0]["action_required"] is True
    assert "Connection drops again" in reopen_alerts[0]["message"]

    det = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tok_by_id[first_id]}"})
    assert det.status_code == 200
    assert det.json()["status"] == "pending"
    assert det.json()["is_reopened"] is True
    assert det.json()["reopen_reason"] == "Connection drops again after 5 minutes."

    reclaimed = client.post(
        f"/api/v1/maintenance/tickets/{tid}/claim",
        headers={"Authorization": f"Bearer {tok_by_id[first_id]}"},
    )
    assert reclaimed.status_code == 200
    assert reclaimed.json()["status"] == "in_progress"
    assert reclaimed.json()["assigned_to"] == first_id

    # Legacy reopened ticket edge case: status=pending while assigned_to is still tech1_id
    legacy = _create_ticket(client, user_tok, category_id=1, asset="Switch A", room="IT Lab 2")
    legacy_id = legacy["id"]
    for row in gw.tables["tickets"]:
        if row["id"] == legacy_id:
            row["status"] = "pending"
            row["assigned_to"] = tech1_id

    q1 = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {tech1_tok}"}).json()
    legacy_item = next(t for t in q1["tickets"] if t["id"] == legacy_id)
    assert q1["stats"]["available_queue"] >= 1
    assert legacy_item["can_claim"] is True
    assert client.get(
        f"/api/v1/maintenance/tickets/{legacy_id}",
        headers={"Authorization": f"Bearer {tech1_tok}"},
    ).status_code == 200
    legacy_claim = client.post(
        f"/api/v1/maintenance/tickets/{legacy_id}/claim",
        headers={"Authorization": f"Bearer {tech1_tok}"},
    )
    assert legacy_claim.status_code == 200
    assert legacy_claim.json()["status"] == "in_progress"



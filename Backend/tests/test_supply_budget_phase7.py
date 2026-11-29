"""Phase 7 Automated Tests — Supply Office, Budget Office, Inventory, Warranties & Procurement."""

from datetime import datetime, timedelta, timezone
import io
import re
import uuid
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.core.config import Settings
from app.core.dependencies import (
    get_email_provider,
    get_sms_provider,
    get_settings,
    get_supabase_gateway,
)
from app.core.exceptions import AuthenticationError, ConflictError, NotFoundError
from app.providers.email.base import EmailMessage
from app.providers.sms.mock import MockSMSProvider


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (180, 120), color=(15, 76, 129)).save(buf, format="PNG")
    return buf.getvalue()


class Phase7FakeEmailProvider:
    name = "console"

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, msg: EmailMessage) -> None:
        self.sent.append(msg)


class Phase7FakeSupabaseGateway:
    def __init__(self) -> None:
        self.auth_users: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}
        self.storage_objects: dict[str, bytes] = {}
        now = datetime.now(timezone.utc).isoformat()
        self.tables: dict[str, list[dict]] = {
            "users": [],
            "maintenance_personnel": [],
            "supply_office_personnel": [],
            "budget_office_personnel": [],
            "admins": [],
            "categories": [
                {"id": 1, "name": "Electrical", "description": "Wiring & outlets", "is_active": True},
                {"id": 2, "name": "HVAC / Air Conditioning", "description": "AC units", "is_active": True},
            ],
            "departments": [
                {"id": 1, "code": "COE", "name": "College of Engineering", "is_active": True, "created_at": now},
                {"id": 2, "code": "CCS", "name": "College of Computer Studies", "is_active": True, "created_at": now},
            ],
            "department_budgets": [],
            "maintenance_specialties": [],
            "maintenance_invitations": [],
            "office_invitations": [],
            "assets": [],
            "spare_parts": [],
            "parts_requests": [],
            "budget_requests": [],
            "inventory_transactions": [],
            "tickets": [],
            "ticket_updates": [],
            "notification_logs": [],
            "audit_logs": [],
        }
        self._ticket_seq = 0
        self._pr_seq = 0
        self._br_seq = 0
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
                if target in ("true", "false"):
                    if bool(val) is not (target == "true"):
                        return False
                elif str(val) != target:
                    return False
            elif expr.startswith("in.(") and expr.endswith(")"):
                items = [x.strip() for x in expr[4:-1].split(",") if x.strip()]
                if str(val) not in items:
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
        elif table == "parts_requests":
            row.setdefault("id", str(uuid.uuid4()))
            self._pr_seq += 1
            row.setdefault("request_code", f"PR-2026-{self._pr_seq:04d}")
            row.setdefault("handled_by_supply", None)
            row.setdefault("supply_remarks", None)
            row.setdefault("arrived_at", None)
            row.setdefault("issued_at", None)
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        elif table == "budget_requests":
            row.setdefault("id", str(uuid.uuid4()))
            self._br_seq += 1
            row.setdefault("budget_code", f"BR-2026-{self._br_seq:04d}")
            row.setdefault("approved_amount", None)
            row.setdefault("reviewed_by_budget", None)
            row.setdefault("order_reference", None)
            row.setdefault("expected_delivery_date", None)
            row.setdefault("budget_remarks", None)
            row.setdefault("reviewed_at", None)
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        elif table in ("departments", "department_budgets", "ticket_updates", "audit_logs", "maintenance_specialties", "inventory_transactions"):
            row["id"] = self._auto_id
            self._auto_id += 1
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
        else:
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", now_iso)
            row.setdefault("updated_at", now_iso)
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
                r["updated_at"] = now_iso
                updated.append(dict(r))
        return updated

    async def delete(self, table: str, *, filters: dict[str, str]) -> None:
        self.tables[table] = [r for r in self.tables.get(table, []) if not self._matches(r, filters)]

    async def sign_in_with_password(self, email: str, password: str) -> dict:
        email = email.strip().lower()
        for uid, u in self.auth_users.items():
            if u["email"] == email and u["password"] == password:
                tok = f"tok-{uid}-{uuid.uuid4().hex[:8]}"
                ref = f"ref-{tok}"
                self.tokens[tok] = uid
                self.tokens[ref] = uid
                return {
                    "access_token": tok,
                    "refresh_token": ref,
                    "expires_in": 3600,
                    "user": {"id": uid, "email": email, "user_metadata": u.get("user_metadata", {})},
                }
        raise AuthenticationError("Incorrect email or password.")

    async def refresh_session(self, refresh_token: str) -> dict:
        uid = self.tokens.pop(refresh_token, None)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Refresh expired")
        u = self.auth_users[uid]
        new_tok = f"tok-{uid}-{uuid.uuid4().hex[:8]}"
        new_ref = f"ref-{new_tok}"
        self.tokens[new_tok] = uid
        self.tokens[new_ref] = uid
        return {
            "access_token": new_tok,
            "refresh_token": new_ref,
            "expires_in": 3600,
            "user": {"id": uid, "email": u["email"], "user_metadata": u.get("user_metadata", {})},
        }

    async def sign_out(self, access_token: str) -> None:
        self.tokens.pop(access_token, None)

    async def admin_create_user(
        self,
        *,
        email: str,
        password: str,
        user_metadata: dict | None = None,
        email_confirm: bool = True,
    ) -> dict:
        email = email.strip().lower()
        if any(u["email"] == email for u in self.auth_users.values()):
            raise ConflictError("Already registered")
        uid = str(uuid.uuid4())
        self.auth_users[uid] = {
            "id": uid,
            "email": email,
            "password": password,
            "user_metadata": user_metadata or {},
        }
        return {"id": uid, "email": email}

    async def admin_delete_user(self, user_id: str) -> None:
        self.auth_users.pop(user_id, None)

    async def admin_update_password(self, user_id: str, new_password: str) -> dict:
        if user_id not in self.auth_users:
            raise NotFoundError("User not found")
        self.auth_users[user_id]["password"] = new_password
        return {"id": user_id, "email": self.auth_users[user_id]["email"]}

    async def get_user_from_token(self, access_token: str) -> dict:
        uid = self.tokens.get(access_token)
        if not uid or uid not in self.auth_users:
            raise AuthenticationError("Invalid token")
        u = self.auth_users[uid]
        return {"id": uid, "email": u["email"], "user_metadata": u.get("user_metadata", {})}

    async def storage_upload(self, bucket: str, object_path: str, content: bytes, content_type: str) -> str:
        self.storage_objects[f"{bucket}/{object_path}"] = content
        return object_path

    async def storage_create_signed_url(self, bucket: str, object_path: str, expires_in: int = 3600) -> str:
        return f"https://signed.example/{bucket}/{object_path}"

    def seed_admin(self, email: str = "admin@evsu.edu.ph") -> str:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email, "password": "Password123!"}
        self.tokens[tok] = uid
        self.tables["admins"].append(
            {
                "id": uid,
                "first_name": "System",
                "middle_name": None,
                "last_name": "Admin",
                "email": email,
                "is_active": True,
            }
        )
        return tok

    def seed_user(self, email: str = "student@gmail.com") -> str:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email, "password": "Password123!"}
        self.tokens[tok] = uid
        self.tables["users"].append(
            {
                "id": uid,
                "school_id": "2024-0001",
                "first_name": "Ana",
                "middle_name": None,
                "last_name": "Reyes",
                "email": email,
                "profile_completed": True,
                "is_active": True,
            }
        )
        return tok

    def seed_tech(self, email: str = "tech@evsu.edu.ph", category_ids: list[int] | None = None) -> tuple[str, str]:
        uid = str(uuid.uuid4())
        tok = f"tok-{uid}"
        self.auth_users[uid] = {"id": uid, "email": email, "password": "Password123!"}
        self.tokens[tok] = uid
        self.tables["maintenance_personnel"].append(
            {
                "id": uid,
                "first_name": "Juan",
                "middle_name": None,
                "last_name": "Cruz",
                "email": email,
                "department": "General Services",
                "phone_number": None,
                "is_available": True,
                "is_active": True,
            }
        )
        for idx, cid in enumerate(category_ids or [2]):
            self.tables["maintenance_specialties"].append(
                {"id": self._auto_id, "personnel_id": uid, "category_id": cid, "is_primary": idx == 0}
            )
            self._auto_id += 1
        return uid, tok


def _build_env():
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
    )
    gw = Phase7FakeSupabaseGateway()
    email = Phase7FakeEmailProvider()

    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: gw
    app.dependency_overrides[get_email_provider] = lambda: email
    app.dependency_overrides[get_sms_provider] = lambda: MockSMSProvider()
    return TestClient(app), gw, email


def _extract_token(html_or_text: str) -> str:
    m = re.search(r"token=([A-Za-z0-9_\-]+)", html_or_text)
    assert m, f"Could not find invite token in: {html_or_text}"
    return m.group(1)


def _invite_and_activate_office(client: TestClient, email_prov: Phase7FakeEmailProvider, admin_tok: str, role: str, email: str) -> str:
    inv_res = client.post(
        "/api/v1/admin/offices/invite",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": email, "role": role},
    )
    assert inv_res.status_code == 201
    token = _extract_token(email_prov.sent[-1].text_body)

    ver_res = client.get(f"/api/v1/auth/office/invitation/verify?token={token}")
    assert ver_res.status_code == 200
    assert ver_res.json()["role"] == role

    act_res = client.post(
        "/api/v1/auth/office/invitation/activate",
        json={
            "token": token,
            "first_name": "Elena" if role == "supply_office" else "Marco",
            "last_name": "Supply" if role == "supply_office" else "Budget",
            "phone_number": "09171234567",
            "password": "StrongPassword123",
        },
    )
    assert act_res.status_code == 200
    assert act_res.json()["role"] == role

    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": "StrongPassword123",
            "portal_role": role,
            "remember_me": False,
        },
    )
    assert login_res.status_code == 200
    return login_res.json()["access_token"]


def test_office_invites_rbac_inventory_warranties_and_in_stock_issuance():
    client, gw, email_prov = _build_env()
    admin_tok = gw.seed_admin()
    user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech(category_ids=[2])

    supply_tok = _invite_and_activate_office(client, email_prov, admin_tok, "supply_office", "supply@evsu.edu.ph")
    budget_tok = _invite_and_activate_office(client, email_prov, admin_tok, "budget_office", "budget@evsu.edu.ph")

    # Cross-portal RBAC isolation
    assert client.get("/api/v1/supply/dashboard", headers={"Authorization": f"Bearer {budget_tok}"}).status_code == 403
    assert client.get("/api/v1/budget/dashboard", headers={"Authorization": f"Bearer {supply_tok}"}).status_code == 403

    # Supply Office profile: edit name and change password
    prof_res = client.patch(
        "/api/v1/supply/profile",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"first_name": "Elena", "middle_name": "M.", "last_name": "Santos"},
    )
    assert prof_res.status_code == 200
    assert prof_res.json()["display_name"] == "Elena M. Santos"

    bad_pwd = client.post(
        "/api/v1/auth/profile/change-password",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"current_password": "WrongPassword123", "new_password": "NewStrongPassword1"},
    )
    assert bad_pwd.status_code == 422

    same_pwd = client.post(
        "/api/v1/auth/profile/change-password",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"current_password": "StrongPassword123", "new_password": "StrongPassword123"},
    )
    assert same_pwd.status_code == 422

    ok_pwd = client.post(
        "/api/v1/auth/profile/change-password",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"current_password": "StrongPassword123", "new_password": "UpdatedPassword456"},
    )
    assert ok_pwd.status_code == 200

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": "supply@evsu.edu.ph", "password": "UpdatedPassword456", "portal_role": "supply_office"},
    )
    assert relogin.status_code == 200

    # Reject adding spare parts with missing, 0, or negative qty / unit_cost
    for invalid_payload in (
        {"name": "Missing Qty Part", "category_id": 2, "unit": "pcs", "unit_cost": 100.0},
        {"name": "Zero Qty Part", "category_id": 2, "quantity_on_hand": 0, "unit": "pcs", "unit_cost": 100.0},
        {"name": "Neg Qty Part", "category_id": 2, "quantity_on_hand": -2, "unit": "pcs", "unit_cost": 100.0},
        {"name": "Missing Cost Part", "category_id": 2, "quantity_on_hand": 2, "unit": "pcs"},
        {"name": "Null Cost Part", "category_id": 2, "quantity_on_hand": 2, "unit": "pcs", "unit_cost": None},
        {"name": "Zero Cost Part", "category_id": 2, "quantity_on_hand": 2, "unit": "pcs", "unit_cost": 0},
        {"name": "Neg Cost Part", "category_id": 2, "quantity_on_hand": 2, "unit": "pcs", "unit_cost": -50.0},
    ):
        bad_part = client.post(
            "/api/v1/supply/parts",
            headers={"Authorization": f"Bearer {supply_tok}"},
            json=invalid_payload,
        )
        assert bad_part.status_code == 422

    # Supply Office adds spare part (auto-generated category SKU + hardcoded min threshold = 2) & campus assets
    part_res = client.post(
        "/api/v1/supply/parts",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "name": "35uF Run Capacitor",
            "category_id": 2,
            "quantity_on_hand": 3,
            "unit": "pcs",
            "unit_cost": 450.0,
        },
    )
    assert part_res.status_code == 201
    assert part_res.json()["sku"] == "HVAC-0001"
    assert part_res.json()["reorder_level"] == 2
    part_id = part_res.json()["id"]

    # Edit spare part stock & reject invalid edit payloads
    assert (
        client.patch(
            f"/api/v1/supply/parts/{part_id}",
            headers={"Authorization": f"Bearer {supply_tok}"},
            json={"quantity_on_hand": -1},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/supply/parts/{part_id}",
            headers={"Authorization": f"Bearer {supply_tok}"},
            json={"unit_cost": 0},
        ).status_code
        == 422
    )
    edit_res = client.patch(
        f"/api/v1/supply/parts/{part_id}",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"quantity_on_hand": 4, "unit_cost": 460.0},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["quantity_on_hand"] == 4
    assert edit_res.json()["unit_cost"] == 460.0
    assert (
        client.patch(
            f"/api/v1/supply/parts/{part_id}",
            headers={"Authorization": f"Bearer {supply_tok}"},
            json={"quantity_on_hand": 3, "unit_cost": 450.0},
        ).status_code
        == 200
    )

    # Create & delete a temporary spare part
    temp_part = client.post(
        "/api/v1/supply/parts",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "name": "Temp Part To Delete",
            "category_id": 2,
            "quantity_on_hand": 1,
            "unit": "pcs",
            "unit_cost": 25.0,
        },
    )
    assert temp_part.status_code == 201
    temp_part_id = temp_part.json()["id"]
    del_res = client.delete(
        f"/api/v1/supply/parts/{temp_part_id}",
        headers={"Authorization": f"Bearer {supply_tok}"},
    )
    assert del_res.status_code == 200
    assert (
        client.delete(
            f"/api/v1/supply/parts/{temp_part_id}",
            headers={"Authorization": f"Bearer {supply_tok}"},
        ).status_code
        == 404
    )

    future_exp = (datetime.now(timezone.utc).date() + timedelta(days=180)).isoformat()
    past_exp = (datetime.now(timezone.utc).date() - timedelta(days=30)).isoformat()

    asset_active = client.post(
        "/api/v1/supply/assets",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "asset_tag": "EVSU-AC-101",
            "name": "Split Type ACU #1",
            "category_id": 2,
            "department_id": 1,
            "building": "Engineering",
            "room": "Room 201",
            "warranty_expires_at": future_exp,
        },
    )
    assert asset_active.status_code == 201
    assert asset_active.json()["warranty_status"] == "active"

    asset_expired = client.post(
        "/api/v1/supply/assets",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "asset_tag": "EVSU-AC-099",
            "name": "Window ACU #2",
            "category_id": 2,
            "department_id": 1,
            "building": "Engineering",
            "room": "Room 202",
            "warranty_expires_at": past_exp,
        },
    )
    assert asset_expired.status_code == 201
    assert asset_expired.json()["warranty_status"] == "expired"
    asset_id = asset_expired.json()["id"]

    # Student reports broken AC -> Maintenance acknowledges
    t_res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "2",
            "building": "Engineering",
            "room": "Room 202",
            "asset": "Window ACU #2",
            "description": "Fan spins but compressor is not starting.",
        },
        files={"photo": ("damage.png", _make_png(), "image/png")},
    )
    assert t_res.status_code == 201
    tid = t_res.json()["id"]

    assert client.post(f"/api/v1/maintenance/tickets/{tid}/claim", headers={"Authorization": f"Bearer {tech_tok}"}).status_code == 200

    # Maintenance requests spare part from Supply Office -> ticket moves to on_hold
    pr_res = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "spare_part",
            "spare_part_id": part_id,
            "asset_id": asset_id,
            "item_name": "35uF Run Capacitor",
            "quantity": 2,
            "justification": "Existing capacitor bulged and failed multimeter test.",
        },
    )
    assert pr_res.status_code == 201
    req_id = pr_res.json()["id"]
    assert pr_res.json()["status"] == "pending_supply"
    assert pr_res.json()["warranty_status"] == "expired"

    t_detail = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_detail["status"] == "on_hold"
    assert t_detail["procurement_status"] == "pending_supply"

    # Insufficient stock check (trying to adjust -5 fails; stock is 3)
    bad_adj = client.post(
        f"/api/v1/supply/parts/{part_id}/adjust-stock",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"quantity_delta": -5, "remarks": "Invalid negative adjustment"},
    )
    assert bad_adj.status_code == 422

    # Issuing with a non-existent spare_part_id is rejected
    missing_part_issue = client.post(
        f"/api/v1/supply/requests/{req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"spare_part_id": str(uuid.uuid4()), "supply_remarks": "Should fail"},
    )
    assert missing_part_issue.status_code == 404

    # Supply Office approves & issues 2 capacitors from stock -> stock drops 3 -> 1
    issue_res = client.post(
        f"/api/v1/supply/requests/{req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"supply_remarks": "Ready at Supply counter window 2."},
    )
    assert issue_res.status_code == 200
    assert issue_res.json()["status"] == "issued"

    parts_list = client.get("/api/v1/supply/parts", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    assert parts_list[0]["quantity_on_hand"] == 1
    assert parts_list[0]["is_low_stock"] is True

    txs = client.get("/api/v1/supply/transactions", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    assert txs[0]["transaction_type"] == "issued"
    assert txs[0]["quantity_delta"] == -2
    assert txs[0]["balance_after"] == 1

    # Maintenance sees issued badge and resolves ticket with mandatory proof photo
    t_after = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_after["procurement_status"] == "issued"

    resolved = client.post(
        f"/api/v1/maintenance/tickets/{tid}/status",
        headers={"Authorization": f"Bearer {tech_tok}"},
        data={"status": "resolved", "resolution_notes": "Installed new capacitor and tested cooling output."},
        files={"resolution_photo": ("proof.png", _make_png(), "image/png")},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"


def test_out_of_stock_escalation_budget_approval_rejection_and_arrival_flow():
    client, gw, email_prov = _build_env()
    admin_tok = gw.seed_admin()
    user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech(category_ids=[2])

    supply_tok = _invite_and_activate_office(client, email_prov, admin_tok, "supply_office", "sup2@evsu.edu.ph")
    budget_tok = _invite_and_activate_office(client, email_prov, admin_tok, "budget_office", "bud2@evsu.edu.ph")

    # Allocate FY budget of PHP 10,000 for College of Engineering (department_id=1)
    fy = datetime.now(timezone.utc).year
    alloc_res = client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_id": 1, "fiscal_year": fy, "allocated_amount": 10000.0},
    )
    assert alloc_res.status_code == 200
    assert alloc_res.json()["remaining_amount"] == 10000.0

    # Student files AC breakdown ticket -> Maintenance claims -> requests Asset Replacement
    t_res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "2",
            "building": "Engineering",
            "room": "Lab 101",
            "asset": "Compressor Unit",
            "description": "Compressor burnt out and needs full replacement.",
        },
        files={"photo": ("damage.png", _make_png(), "image/png")},
    )
    assert t_res.status_code == 201
    tid = t_res.json()["id"]
    assert client.post(f"/api/v1/maintenance/tickets/{tid}/claim", headers={"Authorization": f"Bearer {tech_tok}"}).status_code == 200

    pr_res = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "asset_replacement",
            "item_name": "2HP Inverter Compressor",
            "quantity": 1,
            "department_id": 1,
            "justification": "Old compressor coil shorted internally.",
        },
    )
    assert pr_res.status_code == 201
    req_id = pr_res.json()["id"]

    # Scenario 1: Supply escalates with quote exceeding budget (PHP 15,000 > PHP 10,000)
    esc1 = client.post(
        f"/api/v1/supply/requests/{req_id}/request-budget",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "department_id": 1,
            "estimated_cost": 15000.0,
            "quotation_notes": "Vendor A OEM compressor assembly quote.",
            "fiscal_year": fy,
        },
    )
    assert esc1.status_code == 200
    assert esc1.json()["status"] == "awaiting_budget"
    breq_id = esc1.json()["budget_request"]["id"]

    # Budget Office cannot approve when estimated cost exceeds remaining budget (422)
    over_budget = client.post(
        f"/api/v1/budget/requests/{breq_id}/approve-order",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"order_reference": "PO-FAIL-001"},
    )
    assert over_budget.status_code == 422
    assert over_budget.json()["error"]["code"] == "INSUFFICIENT_DEPARTMENT_BUDGET"

    # Budget Office declines -> ticket stays On Hold (not rejected/closed)
    rej = client.post(
        f"/api/v1/budget/requests/{breq_id}/reject",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"budget_remarks": "Exceeds remaining Q4 Engineering equipment allocation."},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"

    t_check = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_check["status"] == "on_hold"
    assert t_check["procurement_status"] == "budget_rejected"

    # Scenario 2: Supply re-escalates with lower vendor quote (PHP 8,500) -> Budget approves & orders
    esc2 = client.post(
        f"/api/v1/supply/requests/{req_id}/request-budget",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "department_id": 1,
            "estimated_cost": 8500.0,
            "quotation_notes": "Vendor B compatible compressor quote within budget.",
            "fiscal_year": fy,
        },
    )
    assert esc2.status_code == 200
    assert esc2.json()["status"] == "awaiting_budget"

    appr = client.post(
        f"/api/v1/budget/requests/{breq_id}/approve-order",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={
            "approved_amount": 8500.0,
            "order_reference": "PO-2026-077",
            "expected_delivery_date": "2026-12-01",
            "budget_remarks": "Approved and ordered from Vendor B.",
        },
    )
    assert appr.status_code == 200
    assert appr.json()["status"] == "approved_ordered"
    assert appr.json()["department_remaining_budget"] == 1500.0

    # Supply Office sees ordered status -> marks arrived & issues immediately to Maintenance
    arr = client.post(
        f"/api/v1/supply/requests/{req_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"supply_remarks": "Delivered and inspected; issued to Juan.", "issue_immediately": True},
    )
    assert arr.status_code == 200
    assert arr.json()["status"] == "issued"
    assert arr.json()["arrived_at"] is not None
    assert arr.json()["issued_at"] is not None

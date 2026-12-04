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
            row.setdefault("category_id", None)
            row.setdefault("unit", None)
            row.setdefault("supply_remarks", None)
            row.setdefault("arrived_at", None)
            row.setdefault("issued_at", None)
            row.setdefault("claimed_at", None)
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
        sms_gateway_enabled=False,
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

    # Registering Supply Office stock asset without department, building, or room succeeds as Unassigned
    stock_asset = client.post(
        "/api/v1/supply/assets",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "asset_tag": "EVSU-SP-001",
            "name": "Standby Router",
            "category_id": 2,
        },
    )
    assert stock_asset.status_code == 201
    assert stock_asset.json()["department_id"] is None
    assert stock_asset.json()["department_name"] == "Supply Office (Unassigned)"
    assert stock_asset.json()["building"] is None
    assert stock_asset.json()["room"] is None

    search_assets = client.get("/api/v1/supply/assets?search=Standby", headers={"Authorization": f"Bearer {supply_tok}"})
    assert search_assets.status_code == 200
    assert any(a["id"] == stock_asset.json()["id"] for a in search_assets.json())

    cat_res = client.get("/api/v1/maintenance/supply-catalog", headers={"Authorization": f"Bearer {tech_tok}"})
    assert cat_res.status_code == 200
    assert any(a["id"] == stock_asset.json()["id"] and a["department_id"] is None for a in cat_res.json()["assets"])

    assigned_res = client.patch(
        f"/api/v1/supply/assets/{stock_asset.json()['id']}",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"department_id": 1},
    )
    assert assigned_res.status_code == 200
    assert assigned_res.json()["department_id"] == 1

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

    # Maintenance receives Ready-to-Claim notification, confirms pickup, and ticket auto-resumes to in_progress
    q_after = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {tech_tok}"})
    assert q_after.status_code == 200
    q_data = q_after.json()
    assert q_data["stats"]["ready_to_claim_count"] == 1
    assert len(q_data["ready_to_claim"]) == 1
    assert q_data["ready_to_claim"][0]["id"] == req_id

    t_after = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_after["procurement_status"] == "issued"
    assert t_after["status"] == "on_hold"

    claim_res = client.post(
        f"/api/v1/maintenance/parts-requests/{req_id}/confirm-claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert claim_res.status_code == 200
    assert claim_res.json()["status"] == "claimed"
    assert claim_res.json()["claimed_at"] is not None

    # Double-confirming the same issued item is rejected
    dup_claim = client.post(
        f"/api/v1/maintenance/parts-requests/{req_id}/confirm-claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert dup_claim.status_code == 422

    q_resumed = client.get("/api/v1/maintenance/queue", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert q_resumed["stats"]["ready_to_claim_count"] == 0
    assert q_resumed["ready_to_claim"] == []

    t_resumed = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_resumed["status"] == "in_progress"
    assert t_resumed["procurement_status"] == "claimed"

    #Issuing an unassigned standby asset on a report auto-fills its department, building, and room
    pr_asset = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "spare_part",
            "spare_part_id": part_id,
            "department_id": 1,
            "item_name": "Standby Router",
            "quantity": 1,
            "justification": "Deploying standby unit to Engineering Room 202.",
        },
    )
    assert pr_asset.status_code == 201
    standby_req_id = pr_asset.json()["id"]
    standby_issue = client.post(
        f"/api/v1/supply/requests/{standby_req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"asset_id": stock_asset.json()["id"]},
    )
    assert standby_issue.status_code == 200

    assets_after_issue = client.get("/api/v1/supply/assets?search=Standby", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    issued_stock_asset = next(a for a in assets_after_issue if a["id"] == stock_asset.json()["id"])
    assert issued_stock_asset["department_id"] == 1
    assert issued_stock_asset["building"] == "Engineering"
    assert issued_stock_asset["room"] == "Room 202"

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

    # Free-text department allocation auto-creates new department and reuses it case-insensitively
    free_alloc = client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_name": "College of Technology", "fiscal_year": fy, "allocated_amount": 15000.0},
    )
    assert free_alloc.status_code == 200
    assert free_alloc.json()["department_name"] == "College of Technology"
    assert free_alloc.json()["department_code"] == "COT"
    cot_id = free_alloc.json()["department_id"]

    depts_list = client.get("/api/v1/budget/departments", headers={"Authorization": f"Bearer {budget_tok}"}).json()
    assert any(d["id"] == cot_id and d["name"] == "College of Technology" for d in depts_list)

    free_update = client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_name": "college of technology", "fiscal_year": fy, "allocated_amount": 20000.0},
    )
    assert free_update.status_code == 200
    assert free_update.json()["department_id"] == cot_id
    assert free_update.json()["allocated_amount"] == 20000.0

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

    # Budget Office dashboard includes full ticket, reporter, maintenance, and budget details
    bud_dash = client.get(f"/api/v1/budget/dashboard?fiscal_year={fy}", headers={"Authorization": f"Bearer {budget_tok}"})
    assert bud_dash.status_code == 200
    bud_item = next(r for r in bud_dash.json()["requests"] if r["id"] == breq_id)
    assert bud_item["ticket_asset"] == "Compressor Unit"
    assert bud_item["ticket_building"] == "Engineering"
    assert bud_item["ticket_room"] == "Lab 101"
    assert bud_item["ticket_description"]
    assert bud_item["ticket_photo_url"]
    assert bud_item["reporter_name"] == "Ana Reyes"
    assert bud_item["justification"] == "Old compressor coil shorted internally."
    assert bud_item["maintenance_requester_name"]
    assert bud_item["department_allocated_budget"] == 10000.0
    assert bud_item["department_committed_budget"] == 0.0
    assert bud_item["department_remaining_budget"] == 10000.0
    assert bud_item["parts_request_status"] == "awaiting_budget"

    # Supply Office cannot place order before Budget Office approves (422)
    premature_order = client.post(
        f"/api/v1/supply/requests/{req_id}/place-order",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"order_reference": "PO-EARLY-001"},
    )
    assert premature_order.status_code == 422

    # Budget Office cannot approve when estimated cost exceeds remaining budget (422)
    over_budget = client.post(
        f"/api/v1/budget/requests/{breq_id}/approve",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={},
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

    # Supply Office cannot place order while budget_rejected (422)
    rejected_order = client.post(
        f"/api/v1/supply/requests/{req_id}/place-order",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"order_reference": "PO-REJ-001"},
    )
    assert rejected_order.status_code == 422

    # Scenario 2: Supply re-escalates with lower vendor quote (PHP 8,500) -> Budget approves -> Supply places order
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

    # Custom approved_amount overrides are rejected (422); Budget Office approves the exact Supply estimate
    bad_override = client.post(
        f"/api/v1/budget/requests/{breq_id}/approve",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"approved_amount": 5000.0},
    )
    assert bad_override.status_code == 422

    appr = client.post(
        f"/api/v1/budget/requests/{breq_id}/approve",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"budget_remarks": "Approved within Q4 Engineering budget."},
    )
    assert appr.status_code == 200
    assert appr.json()["status"] == "approved"
    assert appr.json()["approved_amount"] == 8500.0
    assert appr.json()["department_remaining_budget"] == 1500.0

    # Ticket procurement_status reflects budget_approved; cannot mark arrived before Supply orders
    future_exp = (datetime.now(timezone.utc).date() + timedelta(days=365)).isoformat()
    t_approved = client.get(f"/api/v1/maintenance/tickets/{tid}", headers={"Authorization": f"Bearer {tech_tok}"}).json()
    assert t_approved["procurement_status"] == "budget_approved"
    premature_arrive = client.post(
        f"/api/v1/supply/requests/{req_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "brand": "Carrier",
            "supplier": "Vendor B HVAC Supply",
            "supplier_contact": "09171234567",
            "warranty_expires_at": future_exp,
        },
    )
    assert premature_arrive.status_code == 422

    # Supply Office places the order -> status becomes ordered with PO reference & ETA
    ord_res = client.post(
        f"/api/v1/supply/requests/{req_id}/place-order",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "order_reference": "PO-2026-077",
            "expected_delivery_date": "2026-12-01",
            "supply_remarks": "Ordered from Vendor B.",
        },
    )
    assert ord_res.status_code == 200
    assert ord_res.json()["status"] == "ordered"
    assert ord_res.json()["budget_request"]["order_reference"] == "PO-2026-077"
    assert ord_res.json()["budget_request"]["expected_delivery_date"] == "2026-12-01"

    # Marking arrived without required warranty/seller/contact/brand fails (422)
    missing_arrival_fields = client.post(
        f"/api/v1/supply/requests/{req_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={},
    )
    assert missing_arrival_fields.status_code == 422

    # Supply Office marks arrived with brand/seller/contact/warranty -> auto-registers in Assets & Warranty
    arr = client.post(
        f"/api/v1/supply/requests/{req_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "brand": "Carrier",
            "supplier": "Vendor B HVAC Supply",
            "supplier_contact": "09171234567",
            "warranty_expires_at": future_exp,
            "supply_remarks": "Delivered and inspected; issued to Juan.",
            "issue_immediately": True,
        },
    )
    assert arr.status_code == 200
    assert arr.json()["status"] == "issued"
    assert arr.json()["arrived_at"] is not None
    assert arr.json()["issued_at"] is not None
    assert arr.json()["asset_id"] is not None

    assets_list = client.get("/api/v1/supply/assets", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    registered = next(a for a in assets_list if a["id"] == arr.json()["asset_id"])
    assert registered["name"] == "2HP Inverter Compressor"
    assert registered["brand"] == "Carrier"
    assert registered["supplier"] == "Vendor B HVAC Supply"
    assert registered["supplier_contact"] == "09171234567"
    assert registered["warranty_expires_at"] == future_exp
    assert registered["warranty_status"] == "active"


def test_supply_direct_stock_and_asset_requests_without_ticket():
    client, gw, email_prov = _build_env()
    admin_tok = gw.seed_admin()

    supply_tok = _invite_and_activate_office(client, email_prov, admin_tok, "supply_office", "sup3@evsu.edu.ph")
    budget_tok = _invite_and_activate_office(client, email_prov, admin_tok, "budget_office", "bud3@evsu.edu.ph")

    fy = datetime.now(timezone.utc).year
    alloc = client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_name": "Supply Office", "fiscal_year": fy, "allocated_amount": 50000.0},
    )
    assert alloc.status_code == 200
    dept_id = alloc.json()["department_id"]

    # Create an existing spare part with 2 on hand
    part_res = client.post(
        "/api/v1/supply/parts",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"name": "LED Tube 18W", "category_id": 1, "quantity_on_hand": 2, "unit": "pcs", "unit_cost": 250.0},
    )
    assert part_res.status_code == 201
    part_id = part_res.json()["id"]

    # 1) Direct restock of existing spare part (no ticket required)
    restock_req = client.post(
        "/api/v1/supply/requests",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "request_type": "spare_part",
            "spare_part_id": part_id,
            "item_name": "LED Tube 18W",
            "quantity": 10,
            "department_id": dept_id,
            "estimated_cost": 2400.0,
            "quotation_notes": "Bulk stockroom restock for Electrical maintenance.",
            "fiscal_year": fy,
        },
    )
    assert restock_req.status_code == 201
    restock_data = restock_req.json()
    assert restock_data["is_direct_request"] is True
    assert restock_data["ticket_id"] is None
    assert restock_data["status"] == "awaiting_budget"
    restock_id = restock_data["id"]
    restock_bud_id = restock_data["budget_request"]["id"]

    # Budget Office sees direct request cleanly and approves
    bud_dash = client.get(f"/api/v1/budget/dashboard?fiscal_year={fy}", headers={"Authorization": f"Bearer {budget_tok}"}).json()
    bud_row = next(r for r in bud_dash["requests"] if r["id"] == restock_bud_id)
    assert bud_row["is_direct_request"] is True
    assert bud_row["ticket_id"] is None
    assert bud_row["ticket_code"] == "Direct Stock Request"

    assert client.post(
        f"/api/v1/budget/requests/{restock_bud_id}/approve",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"budget_remarks": "Approved for stockroom restock."},
    ).status_code == 200

    assert client.post(
        f"/api/v1/supply/requests/{restock_id}/place-order",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"order_reference": "PO-DIR-001"},
    ).status_code == 200

    # Spare-part direct arrival needs no brand/warranty; auto-adds stock + logs stock_in
    arr_restock = client.post(
        f"/api/v1/supply/requests/{restock_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"supply_remarks": "10 tubes received in good condition."},
    )
    assert arr_restock.status_code == 200
    assert arr_restock.json()["status"] == "stocked"

    # Cannot issue a direct stock request via Maintenance issuance
    assert client.post(
        f"/api/v1/supply/requests/{restock_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={},
    ).status_code == 422

    parts_after_restock = client.get("/api/v1/supply/parts", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    updated_tube = next(p for p in parts_after_restock if p["id"] == part_id)
    assert updated_tube["quantity_on_hand"] == 12

    txs = client.get("/api/v1/supply/transactions", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    assert txs[0]["transaction_type"] == "stock_in"
    assert txs[0]["quantity_delta"] == 10
    assert txs[0]["balance_after"] == 12

    # 2) Direct request for a brand-new spare part -> auto-creates spare part on arrival
    new_part_req = client.post(
        "/api/v1/supply/requests",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "request_type": "spare_part",
            "item_name": "RJ45 Cat6 Connectors",
            "category_id": 1,
            "unit": "boxes",
            "quantity": 4,
            "department_id": dept_id,
            "estimated_cost": 1600.0,
            "quotation_notes": "New LAN crimping connectors for Electrical stock.",
            "fiscal_year": fy,
        },
    )
    assert new_part_req.status_code == 201
    np_id = new_part_req.json()["id"]
    np_bud_id = new_part_req.json()["budget_request"]["id"]
    assert client.post(f"/api/v1/budget/requests/{np_bud_id}/approve", headers={"Authorization": f"Bearer {budget_tok}"}, json={}).status_code == 200
    assert client.post(f"/api/v1/supply/requests/{np_id}/place-order", headers={"Authorization": f"Bearer {supply_tok}"}, json={"order_reference": "PO-DIR-002"}).status_code == 200
    np_arr = client.post(f"/api/v1/supply/requests/{np_id}/mark-arrived", headers={"Authorization": f"Bearer {supply_tok}"}, json={})
    assert np_arr.status_code == 200
    assert np_arr.json()["status"] == "stocked"
    assert np_arr.json()["spare_part_id"] is not None

    parts_all = client.get("/api/v1/supply/parts", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    created_part = next(p for p in parts_all if p["id"] == np_arr.json()["spare_part_id"])
    assert created_part["name"] == "RJ45 Cat6 Connectors"
    assert created_part["quantity_on_hand"] == 4
    assert created_part["unit"] == "boxes"
    assert created_part["unit_cost"] == 400.0

    # 3) Direct standalone Campus Asset request (qty=2) -> declines then resubmits -> registers 1 single bulk asset tag
    asset_req = client.post(
        "/api/v1/supply/requests",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "request_type": "asset_replacement",
            "item_name": "Standby UPS 1500VA",
            "category_id": 2,
            "quantity": 2,
            "department_id": dept_id,
            "estimated_cost": 12000.0,
            "quotation_notes": "Vendor quote for 2 backup UPS units for Supply stockroom.",
            "fiscal_year": fy,
        },
    )
    assert asset_req.status_code == 201
    ar_id = asset_req.json()["id"]
    ar_bud_id = asset_req.json()["budget_request"]["id"]

    # Budget declines once, Supply resubmits lower quote -> Budget approves -> Supply orders
    assert client.post(
        f"/api/v1/budget/requests/{ar_bud_id}/reject",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"budget_remarks": "Request lower supplier quote."},
    ).status_code == 200
    resub = client.post(
        f"/api/v1/supply/requests/{ar_id}/request-budget",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "department_id": dept_id,
            "estimated_cost": 9600.0,
            "quotation_notes": "Updated quote at 4,800 per UPS unit.",
            "fiscal_year": fy,
        },
    )
    assert resub.status_code == 200
    assert resub.json()["status"] == "awaiting_budget"

    assert client.post(f"/api/v1/budget/requests/{ar_bud_id}/approve", headers={"Authorization": f"Bearer {budget_tok}"}, json={}).status_code == 200
    assert client.post(f"/api/v1/supply/requests/{ar_id}/place-order", headers={"Authorization": f"Bearer {supply_tok}"}, json={"order_reference": "PO-DIR-003"}).status_code == 200

    # Standalone asset arrival requires brand/seller/contact/warranty (422 if omitted)
    assert client.post(f"/api/v1/supply/requests/{ar_id}/mark-arrived", headers={"Authorization": f"Bearer {supply_tok}"}, json={}).status_code == 422

    future_exp = (datetime.now(timezone.utc).date() + timedelta(days=730)).isoformat()
    ar_arr = client.post(
        f"/api/v1/supply/requests/{ar_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "brand": "APC",
            "supplier": "PowerTech PH",
            "supplier_contact": "09181234567",
            "warranty_expires_at": future_exp,
            "supply_remarks": "2 UPS units received into stockroom.",
        },
    )
    assert ar_arr.status_code == 200
    assert ar_arr.json()["status"] == "stocked"
    assert ar_arr.json()["asset_id"] is not None

    ups_assets = [
        a for a in client.get("/api/v1/supply/assets", headers={"Authorization": f"Bearer {supply_tok}"}).json()
        if a["name"] == "Standby UPS 1500VA"
    ]
    assert len(ups_assets) == 1
    assert all(a["department_id"] is None and a["department_name"] == "Supply Office (Unassigned)" for a in ups_assets)
    assert all(a["brand"] == "APC" and a["warranty_expires_at"] == future_exp for a in ups_assets)


def test_supply_can_decline_maintenance_request_with_optional_note_and_tech_can_request_again():
    """Supply Office can decline a Maintenance parts request (optional note), notify tech, and allow re-requesting."""
    client, fake_db, fake_email = _build_env()

    admin_tok = fake_db.seed_admin()
    supply_tok = _invite_and_activate_office(
        client,
        fake_email,
        admin_tok,
        "supply_office",
        "supply.decl@evsu.edu.ph",
    )
    _tech_id, tech_tok = fake_db.seed_tech(email="tech.decl@evsu.edu.ph", category_ids=[1])
    user_tok = fake_db.seed_user(email="user.decl@gmail.com")

    # User files a ticket -> Maintenance claims -> requests a wrong part
    t_resp = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "Engineering Building",
            "room": "Room 302",
            "asset": "Ceiling Light",
            "description": "Flickering tube light in Room 302.",
        },
        files={"photo": ("lamp.png", _make_png(), "image/png")},
    )
    assert t_resp.status_code == 201
    ticket_id = t_resp.json()["id"]

    assert client.post(
        f"/api/v1/maintenance/tickets/{ticket_id}/claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).status_code == 200

    req1 = client.post(
        f"/api/v1/maintenance/tickets/{ticket_id}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "spare_part",
            "item_name": "Wrong Wattage Bulb 500W",
            "quantity": 10,
            "justification": "Need replacement bulb for Room 302.",
        },
    )
    assert req1.status_code == 201
    pr1_id = req1.json()["id"]
    pr1_code = req1.json()["request_code"]

    # Supply Office declines with an optional note explaining the wrong info
    email_count_before = len(fake_email.sent)
    decl1 = client.post(
        f"/api/v1/supply/requests/{pr1_id}/decline",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"supply_remarks": "Incorrect wattage and quantity — Room 302 uses 18W LED tubes (qty 2)."},
    )
    assert decl1.status_code == 200
    d1_data = decl1.json()
    assert d1_data["status"] == "supply_rejected"
    assert "18W LED tubes" in (d1_data["supply_remarks"] or "")

    # Cannot decline an already-declined request (422)
    assert client.post(
        f"/api/v1/supply/requests/{pr1_id}/decline",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={},
    ).status_code == 422

    # Technician receives email notification containing the Supply Office note
    assert len(fake_email.sent) == email_count_before + 1
    sent_msg = fake_email.sent[-1]
    assert sent_msg.to_email == "tech.decl@evsu.edu.ph"
    assert pr1_code in sent_msg.subject
    assert "18W LED tubes" in sent_msg.text_body

    # Maintenance queue surfaces the declined request & badge so technician gets in-app notification
    q_after_decline = client.get(
        "/api/v1/maintenance/queue",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert q_after_decline.status_code == 200
    q_json = q_after_decline.json()
    assert any(item["id"] == pr1_id and "18W LED tubes" in (item["supply_remarks"] or "") for item in q_json["declined_requests"])
    t_row = next(t for t in q_json["tickets"] if t["id"] == ticket_id)
    assert t_row["procurement_status"] == "supply_rejected"
    assert t_row["procurement_label"] == "Declined by Supply"

    # Maintenance technician can submit a corrected request again on the same ticket
    req2 = client.post(
        f"/api/v1/maintenance/tickets/{ticket_id}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "spare_part",
            "item_name": "LED Tube 18W",
            "quantity": 2,
            "justification": "Corrected wattage and quantity for Room 302.",
        },
    )
    assert req2.status_code == 201
    pr2_id = req2.json()["id"]

    # Queue immediately reflects pending_supply again and clears the active declined_requests alert
    q_after_re = client.get(
        "/api/v1/maintenance/queue",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).json()
    assert not any(item["ticket_id"] == ticket_id for item in q_after_re["declined_requests"])
    t_row2 = next(t for t in q_after_re["tickets"] if t["id"] == ticket_id)
    assert t_row2["procurement_status"] == "pending_supply"

    # Supply Office can also decline WITHOUT a note (note is optional)
    decl2 = client.post(
        f"/api/v1/supply/requests/{pr2_id}/decline",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={},
    )
    assert decl2.status_code == 200
    assert decl2.json()["status"] == "supply_rejected"
    assert decl2.json()["supply_remarks"] is None


def test_multi_item_batch_request_independent_fulfillment_and_smart_resume():
    """Maintenance can request multiple items (RJ45 + UTP Cable) in one go; ticket stays On Hold until all are claimed."""
    client, fake_db, fake_email = _build_env()

    admin_tok = fake_db.seed_admin()
    supply_tok = _invite_and_activate_office(
        client, fake_email, admin_tok, "supply_office", "supply.batch@evsu.edu.ph"
    )
    budget_tok = _invite_and_activate_office(
        client, fake_email, admin_tok, "budget_office", "budget.batch@evsu.edu.ph"
    )
    _tech_id, tech_tok = fake_db.seed_tech(email="tech.batch@evsu.edu.ph", category_ids=[1])
    user_tok = fake_db.seed_user(email="user.batch@gmail.com")

    # Seed department budget & in-stock RJ45 spare part
    assert client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_id": 2, "fiscal_year": 2026, "allocated_amount": 25000.0},
    ).status_code == 200

    part_res = client.post(
        "/api/v1/supply/parts",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "name": "RJ45 Connector",
            "category_id": 1,
            "quantity_on_hand": 50,
            "unit": "pcs",
            "unit_cost": 15.0,
        },
    )
    assert part_res.status_code == 201
    rj45_part_id = part_res.json()["id"]

    # Reporter submits ticket -> Maintenance claims
    t_resp = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "room201",
            "asset": "Network Port #3",
            "description": "Damaged LAN cable and connector in Room 201.",
        },
        files={"photo": ("lan.png", _make_png(), "image/png")},
    )
    assert t_resp.status_code == 201
    ticket_id = t_resp.json()["id"]
    assert t_resp.json()["room"] == "Room 201"

    assert client.post(
        f"/api/v1/maintenance/tickets/{ticket_id}/claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    ).status_code == 200

    # Maintenance submits 2 items in one batch request
    email_before = len(fake_email.sent)
    batch_res = client.post(
        f"/api/v1/maintenance/tickets/{ticket_id}/parts-requests/batch",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "items": [
                {"request_type": "spare_part", "item_name": "rj45 connector", "quantity": 10},
                {"request_type": "spare_part", "item_name": "utp cable", "quantity": 1},
            ],
            "department_id": 2,
            "justification": "Need RJ45 connectors and UTP cable to re-terminate Room 201 LAN line.",
        },
    )
    assert batch_res.status_code == 201
    batch_items = batch_res.json()
    assert len(batch_items) == 2
    assert {r["item_name"] for r in batch_items} == {"RJ45 Connector", "UTP Cable"}
    # Only ONE combined email sent to Supply Office
    assert len(fake_email.sent) == email_before + 1

    rj45_req = next(r for r in batch_items if r["item_name"] == "RJ45 Connector")
    utp_req = next(r for r in batch_items if r["item_name"] == "UTP Cable")

    # Supply issues RJ45 from stock, and escalates out-of-stock UTP Cable to Budget Office
    issue_rj45 = client.post(
        f"/api/v1/supply/requests/{rj45_req['id']}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"spare_part_id": rj45_part_id, "supply_remarks": "Issued 10 pcs from stockroom."},
    )
    assert issue_rj45.status_code == 200
    assert issue_rj45.json()["status"] == "issued"

    esc_utp = client.post(
        f"/api/v1/supply/requests/{utp_req['id']}/request-budget",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "department_id": 2,
            "estimated_cost": 3500.0,
            "quotation_notes": "1 box Cat6 UTP cable out of stock.",
            "fiscal_year": 2026,
        },
    )
    assert esc_utp.status_code == 200
    assert esc_utp.json()["status"] == "awaiting_budget"
    utp_br_id = esc_utp.json()["budget_request"]["id"]

    # Maintenance confirms claiming RJ45 -> ticket MUST stay on_hold because UTP Cable is still open
    claim_rj45 = client.post(
        f"/api/v1/maintenance/parts-requests/{rj45_req['id']}/confirm-claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert claim_rj45.status_code == 200
    assert claim_rj45.json()["status"] == "claimed"

    det_mid = client.get(
        f"/api/v1/maintenance/tickets/{ticket_id}",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert det_mid.status_code == 200
    assert det_mid.json()["status"] == "on_hold"

    # Budget approves UTP -> Supply places order -> marks arrived & issues -> Maintenance claims UTP
    assert client.post(
        f"/api/v1/budget/requests/{utp_br_id}/approve",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"budget_remarks": "Approved for CCS."},
    ).status_code == 200

    assert client.post(
        f"/api/v1/supply/requests/{utp_req['id']}/place-order",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"order_reference": "PO-2026-0099"},
    ).status_code == 200

    arrive_utp = client.post(
        f"/api/v1/supply/requests/{utp_req['id']}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "brand": "Belden",
            "supplier": "NetWorks Supply PH",
            "supplier_contact": "09171234567",
            "issue_immediately": True,
            "supply_remarks": "Delivered and ready for pickup.",
        },
    )
    assert arrive_utp.status_code == 200
    assert arrive_utp.json()["status"] == "issued"

    # Maintenance confirms claiming the final item (UTP Cable) -> ticket now auto-resumes to in_progress!
    claim_utp = client.post(
        f"/api/v1/maintenance/parts-requests/{utp_req['id']}/confirm-claim",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert claim_utp.status_code == 200
    assert claim_utp.json()["status"] == "claimed"

    det_final = client.get(
        f"/api/v1/maintenance/tickets/{ticket_id}",
        headers={"Authorization": f"Bearer {tech_tok}"},
    )
    assert det_final.status_code == 200
    assert det_final.json()["status"] == "in_progress"


def test_issue_pending_supply_request_with_asset_only_without_spare_part():
    client, gw, email_prov = _build_env()
    admin_tok = gw.seed_admin()
    user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech(category_ids=[1])
    supply_tok = _invite_and_activate_office(client, email_prov, admin_tok, "supply_office", "sup.asset@evsu.edu.ph")

    # Register an unassigned LED Bulb in Stockroom
    asset_res = client.post(
        "/api/v1/supply/assets",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "asset_tag": "EVSU-AST-0002",
            "name": "LED Bulb",
            "brand": "FireFly",
            "category_id": 1,
            "supplier": "Octagon",
            "supplier_contact": "092716273627",
        },
    )
    assert asset_res.status_code == 201
    asset_id = asset_res.json()["id"]

    # Reporter files ticket -> Maintenance claims -> requests Asset Replacement (no spare part)
    t_res = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {user_tok}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Bulb",
            "description": "Bulb burned out completely.",
        },
        files={"photo": ("bulb.png", _make_png(), "image/png")},
    )
    assert t_res.status_code == 201
    tid = t_res.json()["id"]
    assert client.post(f"/api/v1/maintenance/tickets/{tid}/claim", headers={"Authorization": f"Bearer {tech_tok}"}).status_code == 200

    pr_res = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "asset_replacement",
            "item_name": "Bulb",
            "quantity": 1,
            "justification": "Needs direct bulb replacement from stockroom.",
        },
    )
    assert pr_res.status_code == 201
    req_id = pr_res.json()["id"]

    # Issuing with neither spare_part_id nor asset_id fails with ASSET_REQUIRED
    empty_issue = client.post(
        f"/api/v1/supply/requests/{req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={},
    )
    assert empty_issue.status_code == 422
    assert empty_issue.json()["error"]["code"] == "ASSET_REQUIRED"

    # Issuing with a nonexistent asset_id fails cleanly (404)
    missing_asset = client.post(
        f"/api/v1/supply/requests/{req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"asset_id": "nonexistent-asset-id"},
    )
    assert missing_asset.status_code == 404
    assert missing_asset.json()["error"]["code"] == "ASSET_NOT_FOUND"

    # Issuing with ONLY asset_id (no spare_part_id) succeeds and moves asset to ticket location
    ok_issue = client.post(
        f"/api/v1/supply/requests/{req_id}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"asset_id": asset_id, "supply_remarks": "Issued LED Bulb from stockroom."},
    )
    assert ok_issue.status_code == 200
    assert ok_issue.json()["status"] == "issued"
    assert ok_issue.json()["asset_id"] == asset_id
    assert ok_issue.json()["spare_part_id"] is None

    updated_assets = client.get("/api/v1/supply/assets", headers={"Authorization": f"Bearer {supply_tok}"}).json()
    moved = next(a for a in updated_assets if a["id"] == asset_id)
    assert moved["building"] == "IT Building"
    assert moved["room"] == "Room 201"

    # Bulk direct asset order (qty=20) creates 1 tag with quantity=20, and issuing qty=3 leaves 17 in Stockroom
    budget_tok = _invite_and_activate_office(client, email_prov, admin_tok, "budget_office", "bud.asset@evsu.edu.ph")
    fy = datetime.now(timezone.utc).year
    client.put(
        "/api/v1/budget/allocations",
        headers={"Authorization": f"Bearer {budget_tok}"},
        json={"department_id": 1, "fiscal_year": fy, "allocated_amount": 50000.0},
    )
    bulk_req = client.post(
        "/api/v1/supply/requests",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={
            "request_type": "asset_replacement",
            "item_name": "Tube Light",
            "category_id": 1,
            "quantity": 20,
            "department_id": 1,
            "estimated_cost": 4000.0,
            "quotation_notes": "Bulk order of 20 tube lights.",
            "fiscal_year": fy,
        },
    )
    assert bulk_req.status_code == 201
    b_req_id = bulk_req.json()["id"]
    b_bud_id = bulk_req.json()["budget_request"]["id"]
    assert client.post(f"/api/v1/budget/requests/{b_bud_id}/approve", headers={"Authorization": f"Bearer {budget_tok}"}, json={}).status_code == 200
    assert client.post(f"/api/v1/supply/requests/{b_req_id}/place-order", headers={"Authorization": f"Bearer {supply_tok}"}, json={"order_reference": "PO-BULK-20"}).status_code == 200
    arr_bulk = client.post(
        f"/api/v1/supply/requests/{b_req_id}/mark-arrived",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"brand": "Omni", "supplier": "Octagon", "supplier_contact": "092716273627"},
    )
    assert arr_bulk.status_code == 200
    bulk_asset_id = arr_bulk.json()["asset_id"]

    stock_tubes = [
        a for a in client.get("/api/v1/supply/assets", headers={"Authorization": f"Bearer {supply_tok}"}).json()
        if a["name"] == "Tube Light"
    ]
    assert len(stock_tubes) == 1
    assert stock_tubes[0]["quantity"] == 20
    assert stock_tubes[0]["serial_number"] is None

    # Maintenance requests 3x Tube Light (even as spare_part) -> Supply issues from bulk asset -> 17 left in Stockroom, 3 deployed
    pr_3 = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "spare_part",
            "item_name": "Tube Light",
            "quantity": 3,
            "justification": "Replacing 3 flickering tube lights in Room 201.",
        },
    )
    assert pr_3.status_code == 201

    issue_3 = client.post(
        f"/api/v1/supply/requests/{pr_3.json()['id']}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"asset_id": bulk_asset_id},
    )
    assert issue_3.status_code == 200

    after_tubes = [
        a for a in client.get("/api/v1/supply/assets", headers={"Authorization": f"Bearer {supply_tok}"}).json()
        if a["name"] == "Tube Light"
    ]
    stock_left = next(a for a in after_tubes if a["building"] == "Supply Office" and a["room"] == "Stockroom")
    deployed = next(a for a in after_tubes if a["building"] == "IT Building" and a["room"] == "Room 201")
    assert stock_left["quantity"] == 17
    assert deployed["quantity"] == 3

    # Requesting 25 (> 17 remaining) is rejected with 422 INSUFFICIENT_STOCK
    pr_25 = client.post(
        f"/api/v1/maintenance/tickets/{tid}/parts-requests",
        headers={"Authorization": f"Bearer {tech_tok}"},
        json={
            "request_type": "asset_replacement",
            "item_name": "Tube Light",
            "quantity": 25,
            "justification": "Over-requesting beyond stock.",
        },
    )
    assert pr_25.status_code == 201
    over_issue = client.post(
        f"/api/v1/supply/requests/{pr_25.json()['id']}/issue",
        headers={"Authorization": f"Bearer {supply_tok}"},
        json={"asset_id": bulk_asset_id},
    )
    assert over_issue.status_code == 422
    assert over_issue.json()["error"]["code"] == "INSUFFICIENT_STOCK"



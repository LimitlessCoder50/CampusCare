"""Unit & API tests for the hardened local Android SMS Gateway integration."""

import asyncio
import logging
import uuid
import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.dependencies import (
    get_settings,
    get_sms_gateway_service,
    get_supabase_gateway,
)
from app.core.exceptions import ConflictError, ValidationError
from app.main import create_app
from app.repositories.log_repo import LogRepository
from app.services.sms import (
    AndroidSMSGatewayService,
    build_ticket_assigned_message,
    mask_phone_number,
    normalize_ph_number,
    sanitize_sms_field,
    sanitize_sms_message,
    validate_gateway_url,
)
from tests.test_admin_phase5 import Phase5FakeSupabaseGateway


class FakeSMSLogDB:
    """Minimal in-memory gateway supporting public.sms_logs with unique idempotency_key."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self._seq = 1

    async def select_one(self, table: str, *, columns: str = "*", filters: dict[str, str] | None = None):
        assert table == "sms_logs"
        key = (filters or {}).get("idempotency_key", "").removeprefix("eq.")
        for r in self.rows:
            if r["idempotency_key"] == key:
                return dict(r)
        return None

    async def insert(self, table: str, payload: dict):
        assert table == "sms_logs"
        if any(r["idempotency_key"] == payload["idempotency_key"] for r in self.rows):
            raise ConflictError("duplicate key value violates unique constraint")
        row = dict(payload)
        row["id"] = self._seq
        self._seq += 1
        self.rows.append(row)
        return dict(row)

    async def update(self, table: str, *, filters: dict[str, str], payload: dict):
        assert table == "sms_logs"
        rid = int((filters or {}).get("id", "eq.0").removeprefix("eq."))
        updated = []
        for r in self.rows:
            if int(r["id"]) == rid:
                r.update(payload)
                updated.append(dict(r))
        return updated


def _make_settings(**overrides) -> Settings:
    base = dict(
        app_env="testing",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon",
        supabase_service_role_key="service",
        sms_gateway_enabled=True,
        sms_gateway_url="http://192.168.1.50:8080",
        sms_gateway_user="secret_sms_user",
        sms_gateway_pass="super_secret_pass_999",
        sms_sim_number=2,
        sms_max_retries=3,
    )
    base.update(overrides)
    return Settings(**base)


def test_phone_normalization_masking_ssrf_and_sanitization():
    # 1. Philippine phone normalization
    assert normalize_ph_number("09071234134") == "+639071234134"
    assert normalize_ph_number("9071234134") == "+639071234134"
    assert normalize_ph_number("639071234134") == "+639071234134"
    assert normalize_ph_number("+63 907-123-4134") == "+639071234134"

    for bad in ("", "12345", "+14155550100", "08171234567", "091712345678"):
        with pytest.raises(ValidationError):
            normalize_ph_number(bad)

    # 2. Phone masking
    assert mask_phone_number("+639071234134") == "+63907****134"

    # 3. SSRF protection: allow localhost & RFC1918 private IPs only
    assert validate_gateway_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert validate_gateway_url("http://localhost:8080") == "http://localhost:8080"
    assert validate_gateway_url("http://10.0.0.25:8080") == "http://10.0.0.25:8080"
    assert validate_gateway_url("https://172.16.4.12:8443") == "https://172.16.4.12:8443"
    assert validate_gateway_url("http://192.168.1.100:8080") == "http://192.168.1.100:8080"
    assert validate_gateway_url("https://api.sms-gate.app/3rdparty/v1/") == "https://api.sms-gate.app/3rdparty/v1"

    for blocked in (
        "",
        "ftp://192.168.1.100:8080",
        "http://user:pass@192.168.1.100:8080",
        "http://api.sms-gate.app/3rdparty/v1",
        "https://evil.example.com/message",
        "http://8.8.8.8:8080",
        "http://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(ValidationError):
            validate_gateway_url(blocked)

    # 4. Payload & field sanitization + 160-char cap
    assert sanitize_sms_field("=CMD|<b>IT Building</b>\r\nRoom 101") == "CMD|IT Building Room 101"
    assert sanitize_sms_field("+-@<script>alert(1)</script>Aircon") == "alert(1)Aircon"

    long_msg = sanitize_sms_message("=<b>Hello</b>\n" + ("A" * 250))
    assert len(long_msg) == 160
    assert not long_msg.startswith("=")
    assert "<" not in long_msg and "\n" not in long_msg

    built = build_ticket_assigned_message(
        ticket_code="EVSU-2026-0010",
        building="<b>IT Building</b>",
        room="=Room 201\nFloor 2",
        asset="AC Unit " + ("X" * 180),
        category_name="HVAC",
        priority="High",
    )
    assert len(built) <= 160
    assert "Ticket Reported" in built
    assert "<b>" not in built and "\n" not in built


def test_duplicate_prevention_sequential_and_concurrent(monkeypatch, caplog):
    calls: list[dict] = []

    class MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, auth=None):
            calls.append({"url": url, "json": json, "auth": auth})
            await asyncio.sleep(0.02)
            return httpx.Response(202, json={"id": "gw-msg-123"})

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    db = FakeSMSLogDB()
    svc = AndroidSMSGatewayService(
        settings=_make_settings(),
        log_repo=LogRepository(db),  # type: ignore[arg-type]
        backoff_base_seconds=0.0,
    )
    ticket = {
        "id": str(uuid.uuid4()),
        "ticket_code": "EVSU-2026-0042",
        "building": "IT Building",
        "room": "Room 201",
        "asset": "Wall Outlet",
    }
    tech = {"id": str(uuid.uuid4()), "phone_number": "09071234134"}

    async def _run():
        # Concurrent double-click
        r1, r2 = await asyncio.gather(
            svc.send_ticket_assigned_sms(ticket=ticket, technician=tech, category_name="Electrical"),
            svc.send_ticket_assigned_sms(ticket=ticket, technician=tech, category_name="Electrical"),
        )
        # Sequential replay after sent
        r3 = await svc.send_ticket_assigned_sms(ticket=ticket, technician=tech, category_name="Electrical")
        return r1, r2, r3

    with caplog.at_level(logging.INFO, logger="campuscare.sms_gateway"):
        r1, r2, r3 = asyncio.run(_run())

    assert len(calls) == 1
    assert calls[0]["url"] == "http://192.168.1.50:8080/message"
    assert calls[0]["json"]["phoneNumbers"] == ["+639071234134"]
    assert calls[0]["json"]["simNumber"] == 2
    assert calls[0]["auth"] == ("secret_sms_user", "super_secret_pass_999")

    statuses = sorted([r1.status, r2.status])
    assert statuses == ["sent", "skipped"]
    assert r3.status == "skipped"
    assert len(db.rows) == 1
    assert db.rows[0]["status"] == "sent"
    assert db.rows[0]["gateway_message_id"] == "gw-msg-123"
    assert db.rows[0]["recipient_masked"] == "+63907****134"

    # Verify logs never leak credentials or full phone number
    log_blob = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "secret_sms_user" not in log_blob
    assert "super_secret_pass_999" not in log_blob
    assert "09071234134" not in log_blob
    assert "+63907****134" in log_blob


@pytest.mark.parametrize("failure_mode", ["http_500", "timeout"])
def test_retry_cap_stops_at_three_attempts(monkeypatch, failure_mode):
    attempts = {"count": 0}

    class FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, auth=None):
            attempts["count"] += 1
            if failure_mode == "timeout":
                raise httpx.ReadTimeout("Gateway phone timed out")
            return httpx.Response(503, text="Service Unavailable")

    monkeypatch.setattr(httpx, "AsyncClient", FailingAsyncClient)

    db = FakeSMSLogDB()
    svc = AndroidSMSGatewayService(
        settings=_make_settings(sms_max_retries=3),
        log_repo=LogRepository(db),  # type: ignore[arg-type]
        backoff_base_seconds=0.0,
    )

    outcome = asyncio.run(
        svc.send_sms(
            phone_number="9071234134",
            message="Retry test message",
            idempotency_key=f"retry:{failure_mode}",
            event_type="ticket_assigned",
            ticket_id=str(uuid.uuid4()),
        )
    )

    assert attempts["count"] == 3
    assert outcome.success is False
    assert outcome.status == "failed_permanent"
    assert outcome.attempt_count == 3
    assert db.rows[0]["status"] == "failed_permanent"
    assert db.rows[0]["attempt_count"] == 3


@pytest.mark.parametrize("status_code", [400, 401])
def test_permanent_4xx_aborts_immediately_without_retries(monkeypatch, status_code):
    attempts = {"count": 0}

    class RejectingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, auth=None):
            attempts["count"] += 1
            return httpx.Response(status_code, text="Unauthorized / Bad Request")

    monkeypatch.setattr(httpx, "AsyncClient", RejectingAsyncClient)

    db = FakeSMSLogDB()
    svc = AndroidSMSGatewayService(
        settings=_make_settings(sms_max_retries=3),
        log_repo=LogRepository(db),  # type: ignore[arg-type]
        backoff_base_seconds=0.0,
    )

    outcome = asyncio.run(
        svc.send_sms(
            phone_number="09071234134",
            message="Permanent failure test",
            idempotency_key=f"perm:{status_code}",
            event_type="ticket_resolved",
            ticket_id=str(uuid.uuid4()),
        )
    )

    assert attempts["count"] == 1
    assert outcome.success is False
    assert outcome.status == "failed_permanent"
    assert outcome.attempt_count == 1
    assert db.rows[0]["status"] == "failed_permanent"
    assert db.rows[0]["attempt_count"] == 1


def test_admin_sms_test_endpoint_rbac_and_dispatch(monkeypatch):
    sent_payloads: list[dict] = []

    class OKAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, auth=None):
            sent_payloads.append({"url": url, "json": json})
            return httpx.Response(200, json={"id": "admin-test-42"})

    monkeypatch.setattr(httpx, "AsyncClient", OKAsyncClient)

    settings = _make_settings()
    gw = Phase5FakeSupabaseGateway()
    gw.tables["sms_logs"] = []
    _, admin_tok = gw.seed_admin()
    _, user_tok = gw.seed_user()
    _, tech_tok = gw.seed_tech()

    sms_svc = AndroidSMSGatewayService(
        settings=settings,
        log_repo=LogRepository(gw),  # type: ignore[arg-type]
        backoff_base_seconds=0.0,
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: gw
    app.dependency_overrides[get_sms_gateway_service] = lambda: sms_svc
    client = TestClient(app)

    # Non-admin roles strictly receive 403
    for tok in (user_tok, tech_tok):
        res = client.post(
            "/api/v1/admin/sms/test",
            headers={"Authorization": f"Bearer {tok}"},
            json={"phone_number": "09071234134"},
        )
        assert res.status_code == 403

    # Admin sends test SMS
    ok_res = client.post(
        "/api/v1/admin/sms/test",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"phone_number": "09071234134", "message": "<b>Hello</b> from Admin"},
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["success"] is True
    assert body["status"] == "sent"
    assert body["recipient_masked"] == "+63907****134"
    assert body["gateway_message_id"] == "admin-test-42"
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["json"]["textMessage"]["text"] == "Hello from Admin"
    assert sent_payloads[0]["json"]["phoneNumbers"] == ["+63907****134".replace("****", "1234")]
    assert sent_payloads[0]["json"]["simNumber"] == 2

    # Newly sent Admin Test SMS must appear in Admin Notification Dispatch Logs
    notif_res = client.get(
        "/api/v1/logs/notifications",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert notif_res.status_code == 200
    items = notif_res.json()
    assert len(items) == 1
    assert items[0]["channel"] == "sms"
    assert items[0]["status"] == "sent"
    assert items[0]["event_label"] == "Admin Test SMS"
    assert items[0]["recipient_address"] == "+63907****134"
    assert items[0]["can_resend"] is False


def test_admin_notification_logs_merge_sms_and_transactional_gmail_without_duplicates():
    from app.providers.email.base import EmailMessage
    from app.providers.email.factory import LoggingEmailProvider

    gw = Phase5FakeSupabaseGateway()
    gw.tables["sms_logs"] = []
    _, admin_tok = gw.seed_admin()

    class _StubGmail:
        name = "gmail_smtp"

        async def send(self, _message: EmailMessage) -> None:
            return None

    log_repo = LogRepository(gw)  # type: ignore[arg-type]
    email_provider = LoggingEmailProvider(_StubGmail(), log_repo)

    # 1. Transactional Gmail email (e.g. Supply/Budget alert) is recorded
    asyncio.run(
        email_provider.send(
            EmailMessage(
                to_email="supply@evsu.edu.ph",
                subject="New Parts Request PR-2026-0099",
                html_body="<p>Alert</p>",
                text_body="Alert",
            )
        )
    )
    # 2. Failover email (log_dispatch=False) is NOT double-logged as EMAIL_DISPATCHED
    asyncio.run(
        email_provider.send(
            EmailMessage(
                to_email="tech@evsu.edu.ph",
                subject="Failover Alert",
                html_body="<p>Failover</p>",
                text_body="Failover",
                log_dispatch=False,
            )
        )
    )
    # 3. Duplicate ticket_assigned SMS already in notification_logs must not appear twice
    dup_key = "ticket:t-dup:assigned:m-1"
    gw.tables["notification_logs"].append(
        {
            "id": 50,
            "ticket_id": "t-dup",
            "recipient_id": "m-1",
            "channel": "sms",
            "fallback_reason": None,
            "recipient_address": "+63907****134",
            "message_body": "Ticket reported",
            "provider": "android_sms_gateway",
            "status": "sent",
            "provider_response": {"idempotency_key": dup_key},
            "sent_at": "2026-12-04T00:01:00+00:00",
        }
    )
    gw.tables["sms_logs"].append(
        {
            "id": 99,
            "idempotency_key": dup_key,
            "ticket_id": "t-dup",
            "event_type": "ticket_assigned",
            "recipient_masked": "+63907****134",
            "status": "sent",
            "attempt_count": 1,
            "gateway_message_id": "gw-dup",
            "last_error": None,
            "created_at": "2026-12-04T00:01:00+00:00",
        }
    )

    app = create_app()
    app.dependency_overrides[get_supabase_gateway] = lambda: gw
    client = TestClient(app)

    all_logs = client.get(
        "/api/v1/logs/notifications",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert all_logs.status_code == 200
    rows = all_logs.json()
    sms_rows = [r for r in rows if r["channel"] == "sms"]
    email_rows = [r for r in rows if r["channel"] == "email"]
    assert len(sms_rows) == 1
    assert sms_rows[0]["id"] == 50
    assert len(email_rows) == 1
    assert email_rows[0]["recipient_address"] == "supply@evsu.edu.ph"
    assert email_rows[0]["event_label"] == "New Parts Request PR-2026-0099"
    assert email_rows[0]["status"] == "sent"
    assert email_rows[0]["provider"] == "gmail_smtp"
    assert email_rows[0]["can_resend"] is False

    # Channel filter ?channel=email returns only transactional Gmail logs
    only_email = client.get(
        "/api/v1/logs/notifications?channel=email",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert only_email.status_code == 200
    assert len(only_email.json()) == 1
    assert only_email.json()[0]["channel"] == "email"

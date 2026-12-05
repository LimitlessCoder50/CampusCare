"""Input validation, sanitization, upload magic-bytes, FK checks, and SMS phone normalization tests."""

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
from app.providers.sms.base import SMSResult
from app.providers.sms.mock import MockSMSProvider
from app.providers.sms.semaphore import SemaphoreSMSProvider
from app.services.notification_service import NotificationService
from tests.test_tickets_phase2 import Phase2FakeEmailProvider, Phase2FakeSupabaseGateway


def _make_image_bytes(fmt: str, width: int = 320, height: int = 240) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=(122, 18, 40))
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def hardened_env():
    settings = Settings(
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
        ticket_rate_limit_per_hour=20,
        max_upload_size_mb=5,
        sms_gateway_enabled=False,
    )
    fake_db = Phase2FakeSupabaseGateway()
    fake_email = Phase2FakeEmailProvider()

    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email

    client = TestClient(app)
    _, user_tok = fake_db.seed_user(
        email="hardened.user@evsu.edu.ph",
        first_name="Alex",
        last_name="Reyes",
        school_id="2024-0099",
        profile_completed=True,
    )
    return client, fake_db, user_tok, settings


def test_whitespace_only_and_length_bounds_rejected(hardened_env):
    client, _, tok, _ = hardened_env
    headers = {"Authorization": f"Bearer {tok}"}
    png = _make_image_bytes("PNG")

    # Whitespace-only building / room / asset / description rejected (422)
    for field in ("building", "room", "asset", "description"):
        data = {
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
        }
        data[field] = "     "
        res = client.post(
            "/api/v1/tickets",
            headers=headers,
            data=data,
            files={"photo": ("evidence.png", png, "image/png")},
        )
        assert res.status_code == 422, f"Expected 422 for whitespace-only {field}"

    # Too-short (< 3 chars after strip) rejected (422)
    too_short = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": " IT ",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
        },
        files={"photo": ("evidence.png", png, "image/png")},
    )
    assert too_short.status_code == 422

    # Oversized location (> 150 chars) rejected (422)
    oversized_loc = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "B" * 151,
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
        },
        files={"photo": ("evidence.png", png, "image/png")},
    )
    assert oversized_loc.status_code == 422

    # Oversized description (> 1000 chars) rejected (422)
    oversized_desc = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "D" * 1001,
        },
        files={"photo": ("evidence.png", png, "image/png")},
    )
    assert oversized_desc.status_code == 422

    # Unexpected extra fields rejected (422) on both multipart and JSON routes
    extra_form = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
            "unexpected_field": "tampered",
        },
        files={"photo": ("evidence.png", png, "image/png")},
    )
    assert extra_form.status_code == 422

    extra_json = client.patch(
        "/api/v1/auth/users/profile",
        headers=headers,
        json={"first_name": "Alex", "last_name": "Reyes", "role": "admin"},
    )
    assert extra_json.status_code == 422


def test_foreign_key_category_validation_and_sanitized_ticket_creation(hardened_env):
    client, fake_db, tok, _ = hardened_env
    headers = {"Authorization": f"Bearer {tok}"}
    jpeg = _make_image_bytes("JPEG")

    # Non-existent category_id returns clean 422 instead of raw DB exception
    missing_cat = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "9999",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
        },
        files={"photo": ("evidence.jpg", jpeg, "image/jpeg")},
    )
    assert missing_cat.status_code == 422
    assert missing_cat.json()["error"]["code"] == "INVALID_CATEGORY"

    # Inactive category_id (id=3 in Phase2FakeSupabaseGateway) returns clean 422
    inactive_cat = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "3",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Wall Outlet",
            "description": "Outlet sparked near whiteboard.",
        },
        files={"photo": ("evidence.jpg", jpeg, "image/jpeg")},
    )
    assert inactive_cat.status_code == 422
    assert inactive_cat.json()["error"]["code"] == "INVALID_CATEGORY"

    # Valid ticket creation trims leading/trailing whitespace cleanly
    ok = client.post(
        "/api/v1/tickets",
        headers=headers,
        data={
            "category_id": "1",
            "building": "  IT Building  ",
            "room": "  Room 204 \t",
            "asset": "  Projector HDMI Port  ",
            "description": "  No video output when connected to laptop.  ",
        },
        files={"photo": ("evidence.jpg", jpeg, "image/jpeg")},
    )
    assert ok.status_code == 201
    body = ok.json()
    assert body["building"] == "IT Building"
    assert body["room"] == "Room 204"
    assert body["asset"] == "Projector HDMI Port"
    assert body["description"] == "No video output when connected to laptop."
    assert len(fake_db.tables["tickets"]) == 1
    assert fake_db.tables["tickets"][0]["building"] == "IT Building"


def test_fake_and_oversized_image_uploads_rejected(hardened_env):
    client, fake_db, tok, _ = hardened_env
    headers = {"Authorization": f"Bearer {tok}"}
    base_data = {
        "category_id": "1",
        "building": "IT Building",
        "room": "Room 201",
        "asset": "Wall Outlet",
        "description": "Outlet sparked near whiteboard.",
    }

    fake_payloads = [
        ("malware.jpg", b"MZ\x90\x00\x03\x00\x00\x00PE\x00\x00", "image/jpeg"),  # Windows PE executable
        ("script.png", b"<script>alert('xss')</script>", "image/png"),  # JS/HTML script
        ("shell.webp", b"#!/bin/bash\nrm -rf /\n", "image/webp"),  # Shell script
        ("short_png.png", b"\x89PNGnotreal", "image/png"),  # Truncated PNG magic header
        ("gif_disguised.jpg", b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;", "image/jpeg"),
        ("polyglot.png", b"\x89PNG\r\n\x1a\n<script>alert(1)</script>", "image/png"),  # PNG magic + script garbage
    ]
    for filename, content, mime in fake_payloads:
        res = client.post(
            "/api/v1/tickets",
            headers=headers,
            data=base_data,
            files={"photo": (filename, content, mime)},
        )
        assert res.status_code == 422, f"Expected 422 for fake image {filename}, got {res.status_code}"

    # > 5 MB file rejected by counting actual read bytes
    oversized_bytes = b"\xff\xd8\xff\xe0" + (b"A" * (5 * 1024 * 1024 + 1))
    too_big = client.post(
        "/api/v1/tickets",
        headers=headers,
        data=base_data,
        files={"photo": ("huge.jpg", oversized_bytes, "image/jpeg")},
    )
    assert too_big.status_code == 422
    assert too_big.json()["error"]["code"] == "PHOTO_TOO_LARGE"
    assert len(fake_db.storage_objects) == 0

    # Real WebP image is accepted and stored
    webp = _make_image_bytes("WEBP")
    ok_webp = client.post(
        "/api/v1/tickets",
        headers=headers,
        data=base_data,
        files={"photo": ("evidence.webp", webp, "image/webp")},
    )
    assert ok_webp.status_code == 201
    assert len(fake_db.storage_objects) == 1


@pytest.mark.anyio
async def test_sms_gateway_and_notification_normalize_ph_phone():
    mock_sms = MockSMSProvider()
    ok_res = await mock_sms.send_sms("0917-555-1234", "Test alert")
    assert ok_res.success is True
    assert ok_res.raw_response["to"] == "+639175551234"

    bad_res = await mock_sms.send_sms("not-a-phone", "Test alert")
    assert bad_res.success is False
    assert bad_res.status == "failed"

    sem = SemaphoreSMSProvider(Settings(sms_provider="semaphore", sms_api_key="key-123"))
    sem_bad = await sem.send_sms("12345", "Test alert")
    assert sem_bad.success is False
    assert "valid Philippine mobile number" in (sem_bad.error_message or "")


def test_security_headers_and_sensitive_path_probes(hardened_env):
    client, _, _, _ = hardened_env

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.headers.get("X-Content-Type-Options") == "nosniff"
    assert health.headers.get("X-Frame-Options") == "DENY"
    assert health.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    for probe_path in (
        "/.env",
        "/Backend/.env",
        "/static/../.env",
        "/.git/config",
        "/migrations/01_init.sql",
        "/tests/test_hardening.py",
    ):
        res = client.get(probe_path)
        assert res.status_code == 404, f"Expected 404 for {probe_path}, got {res.status_code}"


def test_unhandled_exception_returns_generic_500_without_traceback():
    from app.main import create_app

    app = create_app()

    @app.get("/api/v1/_test_crash")
    async def _crash_route():
        raise RuntimeError("sensitive /secret/db/path/credentials.py failure")

    safe_client = TestClient(app, raise_server_exceptions=False)
    res = safe_client.get("/api/v1/_test_crash")
    assert res.status_code == 500
    body = res.json()
    assert body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "Traceback" not in res.text
    assert "credentials.py" not in res.text
    assert "RuntimeError" not in res.text


def test_jwt_alg_none_expired_and_forged_tokens_rejected(hardened_env):
    import base64
    import json
    import time
    import jwt
    from app.core.exceptions import AuthenticationError
    from app.core.security import validate_jwt_token

    client, _, _, _ = hardened_env

    def _b64url(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    future_exp = int(time.time()) + 3600
    past_exp = int(time.time()) - 120

    alg_none_empty_sig = f"{_b64url({'alg': 'none', 'typ': 'JWT'})}.{_b64url({'sub': 'u1', 'exp': future_exp})}."
    alg_none_fake_sig = f"{_b64url({'alg': 'none', 'typ': 'JWT'})}.{_b64url({'sub': 'u1', 'exp': future_exp})}.sig"
    disallowed_alg = jwt.encode({"sub": "u1", "exp": future_exp}, "secret-key-at-least-48-bytes-long-for-hs384-test!!", algorithm="HS384")
    expired_hs256 = jwt.encode({"sub": "u1", "exp": past_exp}, "secret-key-at-least-32-bytes-long!!", algorithm="HS256")
    missing_exp = jwt.encode({"sub": "u1"}, "secret-key-at-least-32-bytes-long!!", algorithm="HS256")

    for bad_token in (alg_none_empty_sig, alg_none_fake_sig, disallowed_alg, expired_hs256, missing_exp):
        res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad_token}"})
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "AUTHENTICATION_FAILED"

    valid_hs256 = jwt.encode({"sub": "u1", "exp": future_exp}, "correct-jwt-secret-32-bytes-minimum!", algorithm="HS256")
    assert validate_jwt_token(valid_hs256, jwt_secret="correct-jwt-secret-32-bytes-minimum!") == float(future_exp)
    with pytest.raises(AuthenticationError):
        validate_jwt_token(valid_hs256, jwt_secret="wrong-jwt-secret-32-bytes-minimum!!!")


def test_bola_idor_rbac_and_filter_injection_guards(hardened_env):
    client, fake_db, tok_a, _ = hardened_env
    _, tok_b = fake_db.seed_user(
        email="second.user@evsu.edu.ph",
        first_name="Bea",
        last_name="Cruz",
        school_id="2024-0100",
        profile_completed=True,
    )
    png = _make_image_bytes("PNG")

    created = client.post(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {tok_a}"},
        data={
            "category_id": "1",
            "building": "IT Building",
            "room": "Room 201",
            "asset": "Ceiling Fan",
            "description": "Fan blades wobbling loudly.",
        },
        files={"photo": ("fan.png", png, "image/png")},
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    # BOLA / IDOR: Reporter B cannot view, cancel, reopen, or rate Reporter A's ticket
    headers_b = {"Authorization": f"Bearer {tok_b}"}
    assert client.get(f"/api/v1/tickets/{ticket_id}", headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/tickets/{ticket_id}/cancel", headers=headers_b, json={}).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{ticket_id}/reopen",
        headers=headers_b,
        json={"reason": "Trying unauthorized reopen"},
    ).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{ticket_id}/feedback",
        headers=headers_b,
        json={"rating": 5, "confirm_close": True},
    ).status_code == 403

    # RBAC: Reporter cannot manage buildings/rooms, run SMS test, or read audit logs
    assert client.post(
        "/api/v1/admin/buildings",
        headers=headers_b,
        json={"name": "Unauthorized Bldg", "code": "UB"},
    ).status_code == 403
    assert client.post(
        "/api/v1/admin/rooms",
        headers=headers_b,
        json={"building_id": 1, "name": "Room 101"},
    ).status_code == 403
    assert client.post(
        "/api/v1/admin/sms/test",
        headers=headers_b,
        json={"phone_number": "09171234567"},
    ).status_code == 403
    assert client.get("/api/v1/logs/audit", headers=headers_b).status_code == 403

    # Wildcard / PostgREST filter injection in school_id rejected (422)
    wildcard_sid = client.post(
        "/api/v1/auth/users/school-id",
        headers=headers_b,
        json={"school_id": "2024*"},
    )
    assert wildcard_sid.status_code == 422


def test_https_cookie_secure_flag_and_auth_rate_limiting():
    from app.main import create_app
    from app.routers.auth import _AUTH_RATE_BUCKETS
    from tests.test_auth_phase1 import FakeEmailProvider, FakeSupabaseGateway

    _AUTH_RATE_BUCKETS.clear()
    settings = Settings(
        app_env="development",
        app_secret_key="test-secret-key-for-fernet-derivation-123456",
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon-test",
        supabase_service_role_key="service-test",
        auth_rate_limit_per_minute=3,
    )
    fake_db = FakeSupabaseGateway()
    fake_email = FakeEmailProvider()
    uid, _ = fake_db.seed_auth_user("student.https@evsu.edu.ph", "SecretPass123!")
    fake_db.tables["users"].append(
        {
            "id": uid,
            "email": "student.https@evsu.edu.ph",
            "first_name": "Juan",
            "middle_name": None,
            "last_name": "Dela Cruz",
            "school_id": "2024-7777",
            "profile_completed": True,
            "is_active": True,
        }
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_supabase_gateway] = lambda: fake_db
    app.dependency_overrides[get_email_provider] = lambda: fake_email
    client = TestClient(app)

    # HTTPS via reverse proxy sets Secure, HttpOnly, SameSite=lax
    https_login = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "10.0.0.50"},
        json={"email": "student.https@evsu.edu.ph", "password": "SecretPass123!"},
    )
    assert https_login.status_code == 200
    set_cookies = https_login.headers.get_list("set-cookie")
    assert any("cc_refresh_user=" in c and "HttpOnly" in c and "Secure" in c and "SameSite=lax" in c for c in set_cookies)

    # Burst login attempts from one IP trigger 429 on 4th attempt (limit=3/min)
    for _ in range(2):
        client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "10.0.0.50"},
            json={"email": "student.https@evsu.edu.ph", "password": "wrong"},
        )
    throttled = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "10.0.0.50"},
        json={"email": "student.https@evsu.edu.ph", "password": "wrong"},
    )
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "AUTH_RATE_LIMITED"
    _AUTH_RATE_BUCKETS.clear()


def test_complete_school_id_and_logout_invalidate_actor_cache(hardened_env):
    import hashlib
    import time
    from app.core.dependencies import _ACTOR_CACHE
    from app.schemas.auth import ActorProfileResponse

    client, fake_db, _, _ = hardened_env
    uid, tok = fake_db.seed_user(
        email="new.google.user@evsu.edu.ph",
        first_name="New",
        last_name="GoogleUser",
        school_id=None,
        profile_completed=False,
    )
    tok_hash = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    stale_profile = ActorProfileResponse(
        id=uid,
        role="user",
        email="new.google.user@evsu.edu.ph",
        first_name="New",
        last_name="GoogleUser",
        school_id=None,
        profile_completed=False,
        is_active=True,
    )
    cache_key = ("https://example.supabase.co", "user", tok_hash)
    _ACTOR_CACHE[cache_key] = (time.monotonic() + 60.0, stale_profile)

    try:
        # Completing School ID must immediately evict stale profile_completed=False entry
        res = client.post(
            "/api/v1/auth/users/school-id",
            headers={"Authorization": f"Bearer {tok}"},
            json={"school_id": "2024-8888"},
        )
        assert res.status_code == 200
        assert res.json()["profile_completed"] is True
        assert res.json()["school_id"] == "2024-8888"
        assert cache_key not in _ACTOR_CACHE

        # Dashboard feed immediately works after School ID completion (no stale 403 SCHOOL_ID_REQUIRED)
        feed = client.get(
            "/api/v1/tickets/dashboard-feed",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert feed.status_code == 200

        # Logout must also evict token entries from _ACTOR_CACHE
        _ACTOR_CACHE[cache_key] = (time.monotonic() + 60.0, stale_profile)
        out = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok}"})
        assert out.status_code == 200
        assert cache_key not in _ACTOR_CACHE
    finally:
        _ACTOR_CACHE.pop(cache_key, None)


def test_smtp_provider_supports_brevo_port_2525_smtp_pass_and_mail_from(monkeypatch, caplog):
    import asyncio
    import logging
    import smtplib
    from app.core.exceptions import ExternalServiceError
    from app.providers.email.base import EmailMessage
    from app.providers.email.factory import build_email_provider

    calls: list[dict] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append({"mode": "SMTP", "init": (host, port, timeout)})

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            calls.append({"ehlo": True})

        def starttls(self):
            calls.append({"starttls": True})

        def login(self, user, password):
            calls.append({"login": (user, password)})

        def send_message(self, mime, from_addr=None):
            calls.append({
                "from": mime["From"],
                "from_addr": from_addr,
                "to": mime["To"],
                "subject": mime["Subject"],
            })

    class FakeSMTPSSL(FakeSMTP):
        def __init__(self, host, port, timeout=None):
            calls.append({"mode": "SMTP_SSL", "init": (host, port, timeout)})

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)

    # 1. Port 2525 (Brevo) uses smtplib.SMTP + STARTTLS + MAIL_FROM in From header and envelope
    brevo_settings = Settings(
        email_provider="brevo",
        smtp_host="smtp-relay.brevo.com",
        smtp_port=2525,
        smtp_user="9abc123@smtp-brevo.com",
        smtp_pass="xsmtpsib-secret-test-key",
        mail_from="michealangelo715@gmail.com",
        smtp_from_name="CampusCare EVSU-OC",
    )
    provider = build_email_provider(brevo_settings)
    asyncio.run(
        provider.send(
            EmailMessage(
                to_email="student@evsu.edu.ph",
                subject="Test Brevo SMTP",
                html_body="<p>Hi</p>",
                text_body="Hi",
            )
        )
    )
    assert calls[0] == {"mode": "SMTP", "init": ("smtp-relay.brevo.com", 2525, 15)}
    assert {"starttls": True} in calls
    assert {"login": ("9abc123@smtp-brevo.com", "xsmtpsib-secret-test-key")} in calls
    sent = next(c for c in calls if "from" in c)
    assert sent["from"] == "CampusCare EVSU-OC <michealangelo715@gmail.com>"
    assert sent["from_addr"] == "michealangelo715@gmail.com"
    assert sent["to"] == "student@evsu.edu.ph"

    # 2. Port 465 uses smtplib.SMTP_SSL without starttls()
    calls.clear()
    ssl_provider = build_email_provider(
        Settings(
            email_provider="smtp",
            smtp_host="smtp.gmail.com",
            smtp_port=465,
            smtp_user="u@gmail.com",
            smtp_pass="secret-465",
            mail_from="michealangelo715@gmail.com",
        )
    )
    asyncio.run(
        ssl_provider.send(
            EmailMessage(
                to_email="student@evsu.edu.ph",
                subject="SSL Test",
                html_body="<p>SSL</p>",
                text_body="SSL",
            )
        )
    )
    assert calls[0] == {"mode": "SMTP_SSL", "init": ("smtp.gmail.com", 465, 15)}
    assert {"starttls": True} not in calls

    # 3. Failure logs clear error details without leaking SMTP_PASS
    class FailingSMTP(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, f"Auth failed for {password}".encode())

    monkeypatch.setattr(smtplib, "SMTP", FailingSMTP)
    with caplog.at_level(logging.ERROR, logger="campuscare.smtp"):
        with pytest.raises(ExternalServiceError) as exc_info:
            asyncio.run(
                provider.send(
                    EmailMessage(
                        to_email="student@evsu.edu.ph",
                        subject="Fail Test",
                        html_body="<p>Fail</p>",
                        text_body="Fail",
                    )
                )
            )
    assert "xsmtpsib-secret-test-key" not in str(exc_info.value)
    assert "xsmtpsib-secret-test-key" not in caplog.text
    assert "smtp-relay.brevo.com" in caplog.text

    # 4. Fallback order: MAIL_FROM -> SMTP_FROM -> SMTP_USER
    assert Settings(smtp_user="u@smtp-brevo.com", smtp_from="alt@gmail.com").resolved_mail_from == "alt@gmail.com"
    assert Settings(smtp_user="u@gmail.com").resolved_mail_from == "u@gmail.com"

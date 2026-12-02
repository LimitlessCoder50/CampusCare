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

"""Cryptographic utilities, input sanitizers, and token extraction helpers."""

import base64
import hashlib
import re
import secrets
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header

from app.core.exceptions import AuthenticationError, ValidationError

_PH_PHONE_RE = re.compile(r"^(?:\+639|639|09|9)\d{9}$")


def generate_otp(length: int = 6) -> str:
    """Generate a cryptographically random numeric OTP string."""
    upper = 10**length
    return f"{secrets.randbelow(upper):0{length}d}"


def generate_secure_token(nbytes: int = 32) -> str:
    """Generate a URL-safe random token for invite and password-reset links."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_value: str) -> str:
    """Return SHA-256 hex digest of an OTP or URL token for database storage."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def _derive_fernet(secret_key: str) -> Fernet:
    digest = hashlib.sha256(secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str, secret_key: str) -> str:
    """Encrypt temporary registration password prior to OTP completion."""
    return _derive_fernet(secret_key).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, secret_key: str) -> str:
    """Decrypt temporary registration password after OTP verification."""
    try:
        return _derive_fernet(secret_key).decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise AuthenticationError("Pending registration data is invalid or corrupted.") from exc


def validate_email_domain(email: str, allowed_domain: str) -> str:
    """Normalize email and optionally enforce institutional domain (e.g., evsu.edu.ph)."""
    normalized = email.strip().lower()
    if allowed_domain:
        suffix = f"@{allowed_domain.lower()}"
        if not normalized.endswith(suffix):
            raise ValidationError(
                f"Only @{allowed_domain} email addresses are currently permitted.",
                code="EMAIL_DOMAIN_NOT_ALLOWED",
            )
    return normalized


def normalize_ph_phone(phone: str | None) -> str | None:
    """Validate and normalize an optional Philippine mobile number to +639XXXXXXXXX."""
    if phone is None:
        return None
    cleaned = re.sub(r"[\s\-()]", "", phone.strip())
    if not cleaned:
        return None
    if not _PH_PHONE_RE.match(cleaned):
        raise ValidationError(
            "Please enter a valid Philippine mobile number (e.g., 09123456789 or +639123456789).",
            code="INVALID_PHONE_NUMBER",
        )
    if cleaned.startswith("09"):
        return "+63" + cleaned[1:]
    if cleaned.startswith("9") and len(cleaned) == 10:
        return "+63" + cleaned
    if cleaned.startswith("639"):
        return "+" + cleaned
    return cleaned


def split_google_name(user_meta: dict, email: str) -> tuple[str, str | None, str]:
    """Extract separate first_name, middle_name, last_name from Google OAuth metadata."""
    given = (user_meta.get("given_name") or user_meta.get("first_name") or "").strip()
    family = (user_meta.get("family_name") or user_meta.get("last_name") or "").strip()

    if not given:
        raw_name = (user_meta.get("full_name") or user_meta.get("name") or "").strip()
        parts = [p for p in raw_name.split() if p]
        if len(parts) >= 2:
            given = parts[0]
            family = family or parts[-1]
        elif len(parts) == 1:
            given = parts[0]

    if not given:
        given = email.split("@")[0] or "CampusCare"
    if not family:
        family = "User"

    return given, None, family


def extract_bearer_token(authorization: str | None = Header(default=None)) -> str:
    """Extract JWT bearer token from Authorization header."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("Missing or invalid authorization token.")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise AuthenticationError("Missing authorization token.")
    return token


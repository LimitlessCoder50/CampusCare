"""Cryptographic utilities, input sanitizers, and token extraction helpers."""

import base64
import hashlib
import re
import secrets
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header
import jwt

from app.core.exceptions import AuthenticationError, ValidationError

_PH_PHONE_RE = re.compile(r"^(?:\+639|639|09|9)\d{9}$")
_ALLOWED_JWT_ALGORITHMS: tuple[str, ...] = ("HS256", "ES256", "RS256")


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


def validate_jwt_token(
    token: str,
    *,
    jwt_secret: str = "",
    require_jwt_shape: bool = False,
) -> float | None:
    """Validate JWT structure, pinned algorithms, signature (when secret set), and exp claim."""
    if "." not in token:
        if require_jwt_shape:
            raise AuthenticationError("Invalid authorization token.")
        return None

    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise AuthenticationError("Invalid or unsigned authorization token.")

    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Malformed authorization token.") from exc

    alg = str(header.get("alg") or "").strip()
    if not alg or alg.lower() == "none" or alg not in _ALLOWED_JWT_ALGORITHMS:
        raise AuthenticationError("Unsupported or insecure token algorithm.")

    try:
        if jwt_secret:
            claims = jwt.decode(
                token,
                jwt_secret,
                algorithms=["HS256"],
                options={"require": ["exp"], "verify_aud": False},
            )
        else:
            claims = jwt.decode(
                token,
                options={"verify_signature": False, "verify_exp": True, "require": ["exp"]},
                algorithms=list(_ALLOWED_JWT_ALGORITHMS),
            )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Session expired. Please sign in again.") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid authorization token.") from exc

    exp_val = claims.get("exp")
    return float(exp_val) if isinstance(exp_val, (int, float)) else None


def extract_bearer_token(authorization: str | None = Header(default=None)) -> str:
    """Extract JWT bearer token from Authorization header."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("Missing or invalid authorization token.")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise AuthenticationError("Missing authorization token.")
    validate_jwt_token(token)
    return token


"""Shared schema helpers, strict request config, and generic responses."""

import re
from pydantic import BaseModel, ConfigDict

from app.core.exceptions import ValidationError as AppValidationError
from app.core.security import normalize_ph_phone

REQUEST_MODEL_CONFIG = ConfigDict(str_strip_whitespace=True, extra="forbid")


class StrictRequestModel(BaseModel):
    """Base request model that strips string whitespace and rejects unexpected fields."""

    model_config = REQUEST_MODEL_CONFIG


_CTRL_CHARS_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]+")
_CTRL_CHARS_MULTI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


def sanitize_text(value: str, *, multiline: bool = False) -> str:
    """Strip control characters and collapse redundant whitespace."""
    raw = str(value or "")
    if multiline:
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        raw = _CTRL_CHARS_MULTI_RE.sub("", raw)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
        cleaned = "\n".join(lines).strip()
        return re.sub(r"\n{3,}", "\n\n", cleaned)
    raw = _CTRL_CHARS_SINGLE_RE.sub(" ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def clean_required_text(
    value: str,
    *,
    min_length: int = 1,
    label: str = "This field",
    multiline: bool = False,
) -> str:
    cleaned = sanitize_text(value, multiline=multiline)
    if not cleaned:
        raise ValueError(f"{label} cannot be blank.")
    if len(cleaned) < min_length:
        raise ValueError(f"{label} must be at least {min_length} characters.")
    return cleaned


def clean_optional_text(value: str | None, *, multiline: bool = False) -> str | None:
    if value is None:
        return None
    cleaned = sanitize_text(value, multiline=multiline)
    return cleaned or None


_KNOWN_ACRONYMS = {
    "IT", "CR", "AVR", "HR", "ICT", "CS", "CE", "EE", "ME", "PE",
    "EVSU", "AC", "ACU", "PC", "HVAC", "NSTP", "ROTC", "OSAS", "MIS",
    "DRRM", "TVET", "VIP", "LED", "UTP", "UPS", "LAN", "PVC", "USB",
    "HDMI", "CCTV", "LCD", "CPU", "RAM", "SSD", "PSU", "GSO", "PH",
    "APC", "COE", "CCS", "COT", "OC", "PO", "PR", "BR", "RJ45",
}
_SMALL_WORDS = {"of", "and", "in", "at", "on", "to", "for", "the", "de", "del", "la", "da"}
_ORDINAL_RE = re.compile(r"^(\d+)(st|nd|rd|th)$", re.IGNORECASE)
_ALNUM_SUFFIX_RE = re.compile(r"^(\d+)([A-Za-z]+)$")
_EDGE_PUNCT_RE = re.compile(r"^([(\[#\"']*)(.+?)([)\].,;:!?\"']*)$")


def _format_word_part(part: str, *, is_first: bool) -> str:
    if not part:
        return ""
    m = _EDGE_PUNCT_RE.match(part)
    if not m:
        return part
    lead, core, trail = m.groups()
    if not core:
        return part

    ord_m = _ORDINAL_RE.match(core)
    if ord_m:
        return f"{lead}{ord_m.group(1)}{ord_m.group(2).lower()}{trail}"

    alnum_m = _ALNUM_SUFFIX_RE.match(core)
    if alnum_m:
        suffix = alnum_m.group(2)
        if not suffix.islower() and not suffix.isupper():
            return f"{lead}{core}{trail}"
        return f"{lead}{alnum_m.group(1)}{suffix.upper()}{trail}"

    upper = core.upper()
    if upper in _KNOWN_ACRONYMS:
        return f"{lead}{upper}{trail}"

    # Preserve intentional mixed-case tokens (e.g., PowerTech, MacBook, Cat6, 35uF)
    has_upper = any(ch.isupper() for ch in core)
    has_lower = any(ch.islower() for ch in core)
    if has_upper and has_lower:
        # Still normalize simple Title-Case? Already Title-Case stays untouched.
        return f"{lead}{core}{trail}"

    # Preserve intentional short all-uppercase abbreviations / codes (2-4 chars or containing digits)
    if core.isupper() and (len(core) <= 4 or any(ch.isdigit() for ch in core)):
        return f"{lead}{core}{trail}"

    lower = core.lower()
    if not is_first and lower in _SMALL_WORDS and (core.islower() or core.isupper()):
        return f"{lead}{lower}{trail}"

    if len(core) == 1 and core.isalpha():
        return f"{lead}{upper}{trail}"

    if "'" in core:
        before, after = core.split("'", 1)
        if len(before) == 1 and before.isalpha() and after:
            return f"{lead}{before.upper()}'{after[0].upper()}{after[1:].lower()}{trail}"

    return f"{lead}{core[0].upper()}{core[1:].lower()}{trail}"


def _format_compound_token(token: str, *, is_first_token: bool) -> str:
    if "/" in token:
        parts = token.split("/")
        return "/".join(
            _format_compound_token(p, is_first_token=(is_first_token and i == 0))
            for i, p in enumerate(parts)
        )
    if "-" in token:
        parts = token.split("-")
        return "-".join(
            _format_word_part(p, is_first=(is_first_token and i == 0))
            for i, p in enumerate(parts)
        )
    return _format_word_part(token, is_first=is_first_token)


def normalize_title_text(value: str) -> str:
    """Sanitize and title-normalize names/labels (e.g., 'engineering office' -> 'Engineering Office')."""
    text = sanitize_text(value)
    if not text:
        return ""
    tokens = text.split(" ")
    return " ".join(
        _format_compound_token(tok, is_first_token=(idx == 0))
        for idx, tok in enumerate(tokens)
    )


def normalize_code_text(value: str) -> str:
    """Sanitize and uppercase structured codes, tags, SKUs, and reference IDs."""
    return sanitize_text(value).upper()


def normalize_room_name(value: str) -> str:
    """Sanitize and standardize room/area names (e.g., 'room201' -> 'Room 201')."""
    text = sanitize_text(value)
    if not text:
        return ""
    text = re.sub(r"^(?:rm\.?|room)(?=\s*\d)", "Room ", text, flags=re.IGNORECASE)
    text = re.sub(r"([A-Za-z])(\d)", r"\1 \2", text)
    text = re.sub(r"\s*-\s*", "-", text)
    text = re.sub(r"\s+", " ", text).strip()

    tokens = text.split(" ")
    return " ".join(
        _format_compound_token(tok, is_first_token=(idx == 0))
        for idx, tok in enumerate(tokens)
    )


def validate_optional_ph_phone(value: str | None) -> str | None:
    cleaned = clean_optional_text(value)
    if cleaned is None:
        return None
    try:
        return normalize_ph_phone(cleaned)
    except AppValidationError as exc:
        raise ValueError(exc.message) from exc


def format_display_name(
    first_name: str,
    middle_name: str | None,
    last_name: str,
) -> str:
    """Format separate name columns dynamically without storing full_name in the DB."""
    parts = [first_name.strip()]
    if middle_name and middle_name.strip():
        parts.append(middle_name.strip())
    parts.append(last_name.strip())
    return " ".join(p for p in parts if p)


class MessageResponse(BaseModel):
    message: str


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


class PublicConfigResponse(BaseModel):
    supabase_url: str
    supabase_anon_key: str
    allowed_email_domain: str

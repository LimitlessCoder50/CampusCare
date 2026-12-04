"""Typed application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Centralized settings for CampusCare V1 backend."""

    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # App
    app_name: str = "CampusCare V1 API"
    app_env: str = "development"
    app_debug: bool = False
    app_secret_key: str = "dev-secret-change-in-production-min-32-chars"
    frontend_base_url: str = "http://127.0.0.1:5500"
    cors_origins: str = (
        "http://127.0.0.1:5500,http://localhost:5500,"
        "http://127.0.0.1:3000,http://localhost:3000,"
        "http://127.0.0.1:8000,http://localhost:8000"
    )

    # Configurable institutional domain ("" during testing allows personal Gmail/Google)
    allowed_email_domain: str = ""

    # Supabase
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""

    # Email / SMTP
    email_provider: str = "console"  # console | gmail_smtp | smtp | brevo
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_app_password: str = ""
    mail_from: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "CampusCare EVSU-OC"

    # SMS (pluggable for Phase 3 + Local Android SMS Gateway)
    sms_provider: str = "mock"  # mock | semaphore | philsms | iprog | android_gateway
    sms_api_key: str = ""
    sms_sender_name: str = "CampusCare"
    sms_gateway_enabled: bool = False
    sms_gateway_url: str = ""
    sms_gateway_user: str = ""
    sms_gateway_pass: str = ""
    sms_sim_number: int = 1
    sms_max_retries: int = 3

    # Security / Expiry
    otp_expiry_minutes: int = 5
    otp_resend_cooldown_seconds: int = 30
    otp_max_attempts: int = 5
    reset_link_expiry_minutes: int = 15
    invite_expiry_hours: int = 48
    inactivity_timeout_minutes: int = 90
    remember_me_days: int = 7
    auth_rate_limit_per_minute: int = 20

    # Ticketing & Media Storage
    storage_bucket: str = "ticket-photos"
    max_upload_size_mb: int = 5
    ticket_rate_limit_per_hour: int = 5
    auto_confirm_days: int = 3
    signed_url_expiry_seconds: int = 3600

    @field_validator("allowed_email_domain", mode="before")
    @classmethod
    def _clean_domain(cls, value: str | None) -> str:
        return (value or "").strip().lstrip("@").lower()

    @field_validator("frontend_base_url", mode="before")
    @classmethod
    def _clean_frontend_url(cls, value: str | None) -> str:
        return (value or "http://127.0.0.1:5500").strip().rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_smtp_password(self) -> str:
        return (self.smtp_pass or self.smtp_app_password or "").strip()

    @property
    def resolved_mail_from(self) -> str:
        return (self.mail_from or self.smtp_from or self.smtp_user or "").strip()


def _env_file_signature() -> tuple[int, int]:
    """Return (mtime_ns, size) of Backend/.env so live .env edits auto-refresh settings."""
    try:
        st = _BACKEND_ENV_FILE.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


@lru_cache(maxsize=2)
def _load_settings(_sig: tuple[int, int]) -> Settings:
    return Settings()


def get_settings() -> Settings:
    """Return cached settings instance, auto-reloading whenever Backend/.env changes."""
    return _load_settings(_env_file_signature())


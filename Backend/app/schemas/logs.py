"""Schemas for SMS/Gmail failover notification logs, dispatch summary, and audit logs."""

from typing import Any, Literal
from pydantic import BaseModel, Field

NotificationChannel = Literal["sms", "email_fallback", "email"]
FallbackReason = Literal["no_phone", "sms_failed"]
NotificationStatus = Literal["sent", "failed", "mocked"]


class NotificationLogResponse(BaseModel):
    id: int
    ticket_id: str | None = None
    ticket_code: str | None = None
    event_label: str | None = None
    recipient_id: str | None = None
    recipient_name: str | None = None
    channel: NotificationChannel
    fallback_reason: FallbackReason | None = None
    recipient_address: str
    message_body: str
    provider: str
    status: NotificationStatus
    provider_response: dict[str, Any] | None = None
    can_resend: bool = True
    sent_at: str


class DispatchSummaryResponse(BaseModel):
    ticket_id: str
    ticket_code: str
    matched_personnel_count: int = 0
    sms_sent_count: int = 0
    email_fallback_count: int = 0
    failed_count: int = 0


class AuditLogResponse(BaseModel):
    id: int
    actor_id: str | None = None
    actor_role: str
    action: str
    entity_type: str
    entity_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    ip_address: str | None = None
    created_at: str


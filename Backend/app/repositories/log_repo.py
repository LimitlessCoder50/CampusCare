"""Repository for public.notification_logs and public.audit_logs tables."""

from typing import Any
from app.core.supabase import SupabaseGateway


class LogRepository:
    """Data access for SMS/Gmail delivery logs and immutable audit logs."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    # ── Audit Logs (Append & Read Only) ─────────────────────────────────────

    async def insert_audit_log(
        self,
        *,
        actor_id: str | None,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: str | None,
        metadata: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "audit_logs",
            {
                "actor_id": actor_id,
                "actor_role": actor_role,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "metadata": metadata or {},
                "ip_address": ip_address,
            },
        )

    async def list_audit_logs(
        self,
        *,
        action: str | None = None,
        actor_role: str | None = None,
        entity_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {}
        if action:
            filters["action"] = f"eq.{action.strip()}"
        if actor_role:
            filters["actor_role"] = f"eq.{actor_role.strip()}"
        if entity_type:
            filters["entity_type"] = f"eq.{entity_type.strip()}"
        return await self._db.select(
            "audit_logs",
            filters=filters or None,
            order="created_at.desc",
            limit=limit,
        )

    # ── Notification Logs (SMS + Automatic Gmail Failover) ──────────────────

    async def insert_notification_log(
        self,
        *,
        ticket_id: str,
        recipient_id: str,
        channel: str,
        fallback_reason: str | None,
        recipient_address: str,
        message_body: str,
        provider: str,
        status: str,
        provider_response: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "notification_logs",
            {
                "ticket_id": ticket_id,
                "recipient_id": recipient_id,
                "channel": channel,
                "fallback_reason": fallback_reason,
                "recipient_address": recipient_address,
                "message_body": message_body,
                "provider": provider,
                "status": status,
                "provider_response": provider_response,
            },
        )

    async def get_notification_log_by_id(self, log_id: int) -> dict[str, Any] | None:
        return await self._db.select_one(
            "notification_logs",
            filters={"id": f"eq.{int(log_id)}"},
        )

    async def list_notification_logs(
        self,
        *,
        ticket_id: str | None = None,
        channel: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {}
        if ticket_id:
            filters["ticket_id"] = f"eq.{ticket_id}"
        if channel:
            filters["channel"] = f"eq.{channel}"
        if status:
            filters["status"] = f"eq.{status}"
        return await self._db.select(
            "notification_logs",
            filters=filters or None,
            order="sent_at.desc",
            limit=limit,
        )

    # ── Android SMS Gateway Idempotency & Retry Logs (public.sms_logs) ──────

    async def get_sms_log_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "sms_logs",
            filters={"idempotency_key": f"eq.{idempotency_key}"},
        )

    async def insert_sms_log(
        self,
        *,
        idempotency_key: str,
        ticket_id: str | None,
        event_type: str,
        recipient_masked: str,
        status: str = "pending",
        attempt_count: int = 0,
        gateway_message_id: str | None = None,
        last_error: str | None = None,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "sms_logs",
            {
                "idempotency_key": idempotency_key,
                "ticket_id": ticket_id,
                "event_type": event_type,
                "recipient_masked": recipient_masked,
                "status": status,
                "attempt_count": int(attempt_count),
                "gateway_message_id": gateway_message_id,
                "last_error": last_error,
            },
        )

    async def update_sms_log(self, log_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "sms_logs",
            filters={"id": f"eq.{int(log_id)}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def list_sms_logs(
        self,
        *,
        ticket_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] = {}
        if ticket_id:
            filters["ticket_id"] = f"eq.{ticket_id}"
        return await self._db.select(
            "sms_logs",
            filters=filters or None,
            order="created_at.desc",
            limit=limit,
        )

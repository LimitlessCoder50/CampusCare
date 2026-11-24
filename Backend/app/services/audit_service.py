"""Centralized append-only audit trail writer."""

import logging
from typing import Any

from app.repositories.log_repo import LogRepository

logger = logging.getLogger("campuscare.audit")


class AuditService:
    """Records immutable audit events without breaking primary workflows if logging warns."""

    def __init__(self, log_repo: LogRepository) -> None:
        self._log_repo = log_repo

    async def record(
        self,
        *,
        actor_id: str | None,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> None:
        try:
            await self._log_repo.insert_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata=metadata,
                ip_address=ip_address,
            )
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.warning("Failed to persist audit event %s: %s", action, exc)


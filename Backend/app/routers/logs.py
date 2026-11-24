"""Admin monitoring routes for SMS/Gmail notification logs and immutable audit logs."""

from typing import Annotated
from fastapi import APIRouter, Depends, Query, Request

from app.core.dependencies import get_current_admin, get_notification_service
from app.schemas.auth import ActorProfileResponse
from app.schemas.logs import (
    AuditLogResponse,
    NotificationChannel,
    NotificationLogResponse,
    NotificationStatus,
)
from app.services.notification_service import NotificationService

router = APIRouter(prefix="/logs", tags=["Logs"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/notifications", response_model=list[NotificationLogResponse])
async def list_notification_logs(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    notification_service: Annotated[NotificationService, Depends(get_notification_service)],
    ticket_id: Annotated[str | None, Query()] = None,
    channel: Annotated[NotificationChannel | None, Query()] = None,
    status: Annotated[NotificationStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[NotificationLogResponse]:
    return await notification_service.list_notification_logs(
        ticket_id=ticket_id,
        channel=channel,
        status=status,
        limit=limit,
    )


@router.post("/notifications/{log_id}/resend", response_model=NotificationLogResponse)
async def resend_notification(
    log_id: int,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    notification_service: Annotated[NotificationService, Depends(get_notification_service)],
) -> NotificationLogResponse:
    return await notification_service.resend_notification(
        log_id,
        admin_id=admin.id,
        ip_address=_client_ip(request),
    )


@router.get("/audit", response_model=list[AuditLogResponse])
async def list_audit_logs(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    notification_service: Annotated[NotificationService, Depends(get_notification_service)],
    action: Annotated[str | None, Query(max_length=100)] = None,
    actor_role: Annotated[str | None, Query(max_length=30)] = None,
    entity_type: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[AuditLogResponse]:
    return await notification_service.list_audit_logs(
        action=action,
        actor_role=actor_role,
        entity_type=entity_type,
        limit=limit,
    )


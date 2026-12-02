"""Maintenance personnel ticket queue, First-to-Claim, repair workflow & duty routes."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError as PydanticValidationError

from app.core.config import Settings, get_settings
from app.core.dependencies import (
    get_current_maintenance,
    get_maintenance_service,
    get_notification_service,
    get_routing_service,
    get_supply_service,
    invalidate_actor_cache,
)
from app.providers.storage.image_processor import read_upload_bytes_limited
from app.schemas.auth import ActorProfileResponse
from app.schemas.maintenance import (
    MaintenanceAlertItem,
    MaintenanceAvailabilityRequest,
    MaintenanceAvailabilityResponse,
    MaintenanceProfileUpdateRequest,
    MaintenanceQueueResponse,
    MaintenanceScope,
    MaintenanceStatusUpdateRequest,
    MaintenanceTargetStatus,
    MaintenanceTicketDetail,
)
from app.schemas.supply import (
    PartsRequestBatchCreateRequest,
    PartsRequestCreateRequest,
    PartsRequestSummary,
)
from app.schemas.ticket import TicketStatus
from app.services.maintenance_service import MaintenanceService
from app.services.notification_service import NotificationService
from app.services.routing_service import RoutingService
from app.services.supply_service import SupplyService

router = APIRouter(prefix="/maintenance", tags=["Maintenance"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/queue", response_model=MaintenanceQueueResponse)
async def get_maintenance_queue(
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
    scope: Annotated[MaintenanceScope, Query()] = "all",
    status: Annotated[TicketStatus | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> MaintenanceQueueResponse:
    return await maintenance_service.get_queue(
        personnel,
        scope=scope,
        status=status,
        search=search,
    )


@router.get("/alerts", response_model=list[MaintenanceAlertItem])
async def list_maintenance_alerts(
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[MaintenanceAlertItem]:
    return await maintenance_service.list_alerts(personnel, limit=limit)


@router.get("/tickets/{ticket_id}", response_model=MaintenanceTicketDetail)
async def get_maintenance_ticket_detail(
    ticket_id: str,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
) -> MaintenanceTicketDetail:
    return await maintenance_service.get_ticket_detail(personnel, ticket_id)


@router.post("/tickets/{ticket_id}/claim", response_model=MaintenanceTicketDetail)
async def claim_ticket(
    ticket_id: str,
    request: Request,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
) -> MaintenanceTicketDetail:
    return await maintenance_service.claim_ticket(
        personnel,
        ticket_id,
        ip_address=_client_ip(request),
    )


@router.post("/tickets/{ticket_id}/status", response_model=MaintenanceTicketDetail)
async def update_ticket_status(
    ticket_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
    notification_service: Annotated[NotificationService, Depends(get_notification_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    status: Annotated[MaintenanceTargetStatus, Form(...)],
    remarks: Annotated[str | None, Form()] = None,
    resolution_notes: Annotated[str | None, Form()] = None,
    resolution_photo: UploadFile | None = File(default=None),
) -> MaintenanceTicketDetail:
    form = await request.form()
    allowed_keys = {"status", "remarks", "resolution_notes", "resolution_photo"}
    extra_fields = {k: form[k] for k in form.keys() if k not in allowed_keys}

    try:
        payload = MaintenanceStatusUpdateRequest(
            status=status,
            remarks=remarks,
            resolution_notes=resolution_notes,
            **extra_fields,
        )
    except PydanticValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    photo_bytes = (
        await read_upload_bytes_limited(resolution_photo, max_bytes=max_bytes)
        if resolution_photo
        else None
    )
    photo_filename = resolution_photo.filename if resolution_photo else None
    detail = await maintenance_service.update_ticket_status(
        personnel,
        ticket_id,
        new_status=payload.status,
        remarks=payload.remarks,
        resolution_notes=payload.resolution_notes,
        photo_bytes=photo_bytes if photo_bytes else None,
        photo_filename=photo_filename,
        ip_address=_client_ip(request),
    )
    if payload.status == "resolved":
        background_tasks.add_task(notification_service.notify_ticket_resolved_sms, ticket_id)
    return detail


@router.patch("/availability", response_model=MaintenanceAvailabilityResponse)
async def toggle_availability(
    payload: MaintenanceAvailabilityRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
    routing_service: Annotated[RoutingService, Depends(get_routing_service)],
) -> MaintenanceAvailabilityResponse:
    ip = _client_ip(request)
    result = await maintenance_service.toggle_availability(
        personnel,
        payload.is_available,
        ip_address=ip,
    )
    invalidate_actor_cache(personnel.id)
    if payload.is_available:
        routed = await routing_service.assign_queued_tickets_for_personnel(
            personnel.id,
            actor_id=personnel.id,
            actor_role="maintenance",
            ip_address=ip,
        )
        for ticket in routed:
            background_tasks.add_task(routing_service.broadcast_ticket_alert, ticket)
    return result


@router.patch("/profile", response_model=ActorProfileResponse)
async def update_maintenance_profile(
    payload: MaintenanceProfileUpdateRequest,
    request: Request,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
) -> ActorProfileResponse:
    result = await maintenance_service.update_profile(
        personnel,
        payload,
        ip_address=_client_ip(request),
    )
    invalidate_actor_cache(personnel.id)
    return result


@router.get("/supply-catalog")
async def get_supply_catalog_for_maintenance(
    _personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
) -> dict:
    return await maintenance_service.get_supply_catalog()


@router.post("/tickets/{ticket_id}/parts-requests", response_model=PartsRequestSummary, status_code=201)
async def request_parts_or_replacement(
    ticket_id: str,
    payload: PartsRequestCreateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.create_parts_request_from_maintenance(
        personnel,
        ticket_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post(
    "/tickets/{ticket_id}/parts-requests/batch",
    response_model=list[PartsRequestSummary],
    status_code=201,
)
async def request_parts_or_replacement_batch(
    ticket_id: str,
    payload: PartsRequestBatchCreateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> list[PartsRequestSummary]:
    return await supply_service.create_parts_requests_batch_from_maintenance(
        personnel,
        ticket_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/parts-requests/{request_id}/confirm-claim", response_model=PartsRequestSummary)
async def confirm_parts_claim(
    request_id: str,
    request: Request,
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.confirm_parts_claim(
        personnel,
        request_id,
        ip_address=_client_ip(request),
    )

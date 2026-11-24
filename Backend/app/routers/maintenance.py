"""Maintenance personnel ticket queue, First-to-Claim, repair workflow & duty routes."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile

from app.core.dependencies import (
    get_current_maintenance,
    get_maintenance_service,
    get_routing_service,
    invalidate_actor_cache,
)
from app.schemas.auth import ActorProfileResponse
from app.schemas.maintenance import (
    MaintenanceAvailabilityRequest,
    MaintenanceAvailabilityResponse,
    MaintenanceProfileUpdateRequest,
    MaintenanceQueueResponse,
    MaintenanceScope,
    MaintenanceTargetStatus,
    MaintenanceTicketDetail,
)
from app.schemas.ticket import TicketStatus
from app.services.maintenance_service import MaintenanceService
from app.services.routing_service import RoutingService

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
    personnel: Annotated[ActorProfileResponse, Depends(get_current_maintenance)],
    maintenance_service: Annotated[MaintenanceService, Depends(get_maintenance_service)],
    status: Annotated[MaintenanceTargetStatus, Form(...)],
    remarks: Annotated[str | None, Form()] = None,
    resolution_notes: Annotated[str | None, Form()] = None,
    resolution_photo: UploadFile | None = File(default=None),
) -> MaintenanceTicketDetail:
    photo_bytes = await resolution_photo.read() if resolution_photo else None
    photo_filename = resolution_photo.filename if resolution_photo else None
    return await maintenance_service.update_ticket_status(
        personnel,
        ticket_id,
        new_status=status,
        remarks=remarks,
        resolution_notes=resolution_notes,
        photo_bytes=photo_bytes if photo_bytes else None,
        photo_filename=photo_filename,
        ip_address=_client_ip(request),
    )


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


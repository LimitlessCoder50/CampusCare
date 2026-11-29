"""Student / Faculty ticket filing, duplicate checking, tracking, and feedback routes."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError as PydanticValidationError

from app.core.config import Settings, get_settings
from app.core.dependencies import (
    get_current_completed_user,
    get_routing_service,
    get_ticket_service,
)
from app.providers.storage.image_processor import read_upload_bytes_limited
from app.schemas.auth import ActorProfileResponse
from app.schemas.ticket import (
    DuplicateCheckResponse,
    TicketCancelRequest,
    TicketCreateRequest,
    TicketDetailResponse,
    TicketFeedbackRequest,
    TicketReopenRequest,
    TicketStatus,
    TicketSummaryResponse,
    UserAlertItem,
    UserDashboardFeedResponse,
)
from app.services.routing_service import RoutingService
from app.services.ticket_service import TicketService

router = APIRouter(prefix="/tickets", tags=["Tickets"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/dashboard-feed", response_model=UserDashboardFeedResponse)
async def get_dashboard_feed(
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> UserDashboardFeedResponse:
    return await ticket_service.get_user_dashboard_feed(user.id, limit=limit)


@router.get("/open-duplicates", response_model=DuplicateCheckResponse)
async def check_open_duplicates(
    building: Annotated[str, Query(min_length=2, max_length=150)],
    room: Annotated[str, Query(min_length=2, max_length=150)],
    _user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
) -> DuplicateCheckResponse:
    return await ticket_service.check_open_duplicates(building, room)


@router.get("/mine", response_model=list[TicketSummaryResponse])
async def list_my_tickets(
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    status: Annotated[TicketStatus | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[TicketSummaryResponse]:
    return await ticket_service.list_user_tickets(user.id, status=status, search=search)


@router.get("/alerts", response_model=list[UserAlertItem])
async def list_my_alerts(
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[UserAlertItem]:
    return await ticket_service.list_user_alerts(user.id, limit=limit)


@router.post("", response_model=TicketDetailResponse, status_code=201)
async def create_ticket(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    routing_service: Annotated[RoutingService, Depends(get_routing_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    category_id: Annotated[int, Form(...)],
    building: Annotated[str, Form(...)],
    room: Annotated[str, Form(...)],
    asset: Annotated[str, Form(...)],
    description: Annotated[str, Form(...)],
    photo: UploadFile = File(...),
) -> TicketDetailResponse:
    form = await request.form()
    allowed_keys = {"category_id", "building", "room", "asset", "description", "photo"}
    extra_fields = {k: form[k] for k in form.keys() if k not in allowed_keys}

    try:
        payload = TicketCreateRequest(
            category_id=category_id,
            building=building,
            room=room,
            asset=asset,
            description=description,
            **extra_fields,
        )
    except PydanticValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    raw_bytes = await read_upload_bytes_limited(photo, max_bytes=max_bytes)

    detail = await ticket_service.create_ticket(
        reporter_id=user.id,
        category_id=payload.category_id,
        building=payload.building,
        room=payload.room,
        asset=payload.asset,
        description=payload.description,
        photo_bytes=raw_bytes,
        photo_filename=photo.filename,
        ip_address=_client_ip(request),
    )
    background_tasks.add_task(
        routing_service.broadcast_ticket_alert,
        detail.model_dump(),
        is_reopened=False,
    )
    return detail


@router.get("/{ticket_id}", response_model=TicketDetailResponse)
async def get_ticket_detail(
    ticket_id: str,
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
) -> TicketDetailResponse:
    return await ticket_service.get_user_ticket_detail(user.id, ticket_id)


@router.post("/{ticket_id}/feedback", response_model=TicketDetailResponse)
async def submit_ticket_feedback(
    ticket_id: str,
    payload: TicketFeedbackRequest,
    request: Request,
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
) -> TicketDetailResponse:
    return await ticket_service.submit_feedback(
        reporter_id=user.id,
        ticket_id=ticket_id,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post("/{ticket_id}/reopen", response_model=TicketDetailResponse)
async def reopen_ticket(
    ticket_id: str,
    payload: TicketReopenRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    routing_service: Annotated[RoutingService, Depends(get_routing_service)],
) -> TicketDetailResponse:
    detail = await ticket_service.reopen_ticket(
        reporter_id=user.id,
        ticket_id=ticket_id,
        payload=payload,
        ip_address=_client_ip(request),
    )
    background_tasks.add_task(
        routing_service.broadcast_ticket_alert,
        detail.model_dump(),
        is_reopened=True,
    )
    return detail


@router.post("/{ticket_id}/cancel", response_model=TicketDetailResponse)
async def cancel_ticket(
    ticket_id: str,
    request: Request,
    user: Annotated[ActorProfileResponse, Depends(get_current_completed_user)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
    payload: TicketCancelRequest | None = None,
) -> TicketDetailResponse:
    return await ticket_service.cancel_ticket(
        reporter_id=user.id,
        ticket_id=ticket_id,
        payload=payload or TicketCancelRequest(),
        ip_address=_client_ip(request),
    )

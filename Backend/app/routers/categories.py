"""Problem category lookup routes."""

from typing import Annotated
from fastapi import APIRouter, Depends

from app.core.dependencies import get_current_any_actor, get_ticket_service
from app.schemas.auth import ActorProfileResponse
from app.schemas.category import CategoryResponse
from app.services.ticket_service import TicketService

router = APIRouter(prefix="/categories", tags=["Categories"])


@router.get("", response_model=list[CategoryResponse])
async def list_categories(
    _actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
) -> list[CategoryResponse]:
    return await ticket_service.list_active_categories()


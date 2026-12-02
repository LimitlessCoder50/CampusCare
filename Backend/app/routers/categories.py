"""Problem category and campus location lookup routes."""

import asyncio
from typing import Annotated
from fastapi import APIRouter, Depends

from app.core.dependencies import (
    get_category_repo,
    get_current_any_actor,
    get_supply_repo,
    get_ticket_service,
)
from app.repositories.category_repo import CategoryRepository
from app.repositories.supply_repo import SupplyRepository
from app.schemas.auth import ActorProfileResponse
from app.schemas.category import (
    BuildingItem,
    CategoryResponse,
    LocationAssetItem,
    LocationsLookupResponse,
    RoomItem,
)
from app.services.ticket_service import TicketService

router = APIRouter(prefix="/categories", tags=["Categories"])
locations_router = APIRouter(prefix="/locations", tags=["Locations"])


@router.get("", response_model=list[CategoryResponse])
async def list_categories(
    _actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
    ticket_service: Annotated[TicketService, Depends(get_ticket_service)],
) -> list[CategoryResponse]:
    return await ticket_service.list_active_categories()


@locations_router.get("", response_model=LocationsLookupResponse)
async def list_locations(
    _actor: Annotated[ActorProfileResponse, Depends(get_current_any_actor)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
    supply_repo: Annotated[SupplyRepository, Depends(get_supply_repo)],
) -> LocationsLookupResponse:
    buildings_raw, rooms_raw, assets_raw = await asyncio.gather(
        category_repo.list_buildings(),
        category_repo.list_rooms(),
        supply_repo.list_assets(),
    )

    rooms_by_bldg: dict[int, list[RoomItem]] = {}
    for r in rooms_raw:
        if not r.get("is_active", True):
            continue
        bid = int(r["building_id"])
        rooms_by_bldg.setdefault(bid, []).append(
            RoomItem(
                id=int(r["id"]),
                building_id=bid,
                name=r["name"],
                is_active=True,
                created_at=str(r["created_at"]) if r.get("created_at") else None,
            )
        )

    active_buildings = [
        BuildingItem(
            id=int(b["id"]),
            name=b["name"],
            code=b.get("code"),
            is_active=True,
            created_at=str(b["created_at"]) if b.get("created_at") else None,
            rooms=rooms_by_bldg.get(int(b["id"]), []),
        )
        for b in buildings_raw
        if b.get("is_active", True)
    ]

    active_assets = [
        LocationAssetItem(
            id=str(a["id"]),
            asset_tag=str(a["asset_tag"]),
            name=str(a["name"]),
            building=a.get("building"),
            room=a.get("room"),
            category_id=int(a["category_id"]),
        )
        for a in assets_raw
        if a.get("status") != "retired"
    ]

    return LocationsLookupResponse(buildings=active_buildings, assets=active_assets)


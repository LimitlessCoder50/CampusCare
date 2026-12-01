"""Supply Office REST API routes: requests workflow, inventory, assets & warranties."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from app.core.dependencies import (
    get_budget_repo,
    get_category_repo,
    get_current_supply_office,
    get_supply_service,
    invalidate_actor_cache,
)
from app.repositories.budget_repo import BudgetRepository
from app.repositories.category_repo import CategoryRepository
from app.schemas.auth import ActorProfileResponse, UserNameUpdateRequest
from app.schemas.category import CategoryResponse
from app.schemas.common import MessageResponse
from app.schemas.supply import (
    AssetCreateRequest,
    AssetResponse,
    AssetUpdateRequest,
    InventoryTransactionResponse,
    PartsRequestArriveRequest,
    PartsRequestDeclineRequest,
    PartsRequestEscalateBudgetRequest,
    PartsRequestIssueRequest,
    PartsRequestPlaceOrderRequest,
    PartsRequestSummary,
    SparePartCreateRequest,
    SparePartResponse,
    SparePartUpdateRequest,
    StockAdjustRequest,
    SupplyDashboardResponse,
    SupplyDirectRequestCreate,
    WarrantyStatus,
)
from app.services.supply_service import SupplyService

router = APIRouter(prefix="/supply", tags=["Supply Office"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/dashboard", response_model=SupplyDashboardResponse)
async def get_supply_dashboard(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
    status: Annotated[str | None, Query(max_length=40)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> SupplyDashboardResponse:
    return await supply_service.get_dashboard(status=status, search=search)


@router.get("/categories", response_model=list[CategoryResponse])
async def list_supply_categories(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    category_repo: Annotated[CategoryRepository, Depends(get_category_repo)],
) -> list[CategoryResponse]:
    rows = await category_repo.list_active()
    return [CategoryResponse(**r) for r in rows]


@router.get("/departments")
async def list_supply_departments(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
) -> list[dict]:
    return await budget_repo.list_departments(active_only=True)


# ── Spare Parts Inventory ───────────────────────────────────────────────────


@router.get("/parts", response_model=list[SparePartResponse])
async def list_spare_parts(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
    category_id: Annotated[int | None, Query(ge=1)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    low_stock_only: bool = False,
) -> list[SparePartResponse]:
    return await supply_service.list_spare_parts(
        category_id=category_id,
        search=search,
        low_stock_only=low_stock_only,
    )


@router.post("/parts", response_model=SparePartResponse, status_code=201)
async def create_spare_part(
    payload: SparePartCreateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> SparePartResponse:
    return await supply_service.create_spare_part(staff, payload, ip_address=_client_ip(request))


@router.patch("/parts/{part_id}", response_model=SparePartResponse)
async def update_spare_part(
    part_id: str,
    payload: SparePartUpdateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> SparePartResponse:
    return await supply_service.update_spare_part(staff, part_id, payload, ip_address=_client_ip(request))


@router.delete("/parts/{part_id}", response_model=MessageResponse)
async def delete_spare_part(
    part_id: str,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> MessageResponse:
    return await supply_service.delete_spare_part(staff, part_id, ip_address=_client_ip(request))


@router.post("/parts/{part_id}/adjust-stock", response_model=SparePartResponse)
async def adjust_spare_part_stock(
    part_id: str,
    payload: StockAdjustRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> SparePartResponse:
    return await supply_service.adjust_stock(staff, part_id, payload, ip_address=_client_ip(request))


@router.get("/transactions", response_model=list[InventoryTransactionResponse])
async def list_inventory_transactions(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> list[InventoryTransactionResponse]:
    return await supply_service.list_transactions()


# ── Campus Assets & Warranties ──────────────────────────────────────────────


@router.get("/assets", response_model=list[AssetResponse])
async def list_assets(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
    department_id: Annotated[int | None, Query(ge=1)] = None,
    warranty_status: WarrantyStatus | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[AssetResponse]:
    return await supply_service.list_assets(
        department_id=department_id,
        warranty_status=warranty_status,
        search=search,
    )


@router.post("/assets", response_model=AssetResponse, status_code=201)
async def create_asset(
    payload: AssetCreateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> AssetResponse:
    return await supply_service.create_asset(staff, payload, ip_address=_client_ip(request))


@router.patch("/assets/{asset_id}", response_model=AssetResponse)
async def update_asset(
    asset_id: str,
    payload: AssetUpdateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> AssetResponse:
    return await supply_service.update_asset(staff, asset_id, payload, ip_address=_client_ip(request))


# ── Parts Requests Processing ───────────────────────────────────────────────


@router.post("/requests", response_model=PartsRequestSummary, status_code=201)
async def create_direct_supply_request(
    payload: SupplyDirectRequestCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.create_direct_request(
        staff,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/requests/{request_id}/issue", response_model=PartsRequestSummary)
async def issue_parts_request(
    request_id: str,
    payload: PartsRequestIssueRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.issue_parts_request(
        staff,
        request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/requests/{request_id}/decline", response_model=PartsRequestSummary)
async def decline_parts_request(
    request_id: str,
    payload: PartsRequestDeclineRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.decline_parts_request(
        staff,
        request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/requests/{request_id}/request-budget", response_model=PartsRequestSummary)
async def request_budget_for_parts(
    request_id: str,
    payload: PartsRequestEscalateBudgetRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.escalate_to_budget(
        staff,
        request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/requests/{request_id}/place-order", response_model=PartsRequestSummary)
async def place_parts_order(
    request_id: str,
    payload: PartsRequestPlaceOrderRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.place_order(staff, request_id, payload, ip_address=_client_ip(request))


@router.post("/requests/{request_id}/mark-arrived", response_model=PartsRequestSummary)
async def mark_parts_arrived(
    request_id: str,
    payload: PartsRequestArriveRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> PartsRequestSummary:
    return await supply_service.mark_request_arrived(
        staff,
        request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.patch("/profile", response_model=ActorProfileResponse)
async def update_supply_profile(
    payload: UserNameUpdateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_supply_office)],
    supply_service: Annotated[SupplyService, Depends(get_supply_service)],
) -> ActorProfileResponse:
    result = await supply_service.update_profile(staff, payload, ip_address=_client_ip(request))
    invalidate_actor_cache(staff.id)
    return result

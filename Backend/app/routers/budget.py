"""Budget Office REST API routes: department asset budget allocations & procurement approvals."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from app.core.dependencies import (
    get_budget_repo,
    get_budget_service,
    get_current_budget_office,
    invalidate_actor_cache,
)
from app.repositories.budget_repo import BudgetRepository
from app.schemas.auth import ActorProfileResponse
from app.schemas.budget import (
    BudgetApproveRequest,
    BudgetDashboardResponse,
    BudgetRejectRequest,
    BudgetRequestResponse,
    DepartmentBudgetResponse,
    DepartmentBudgetUpsertRequest,
)
from app.schemas.supply import OfficeProfileUpdateRequest
from app.services.budget_service import BudgetService

router = APIRouter(prefix="/budget", tags=["Budget Office"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/dashboard", response_model=BudgetDashboardResponse)
async def get_budget_dashboard(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
    fiscal_year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    status: Annotated[str | None, Query(max_length=40)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> BudgetDashboardResponse:
    return await budget_service.get_dashboard(fiscal_year=fiscal_year, status=status, search=search)


@router.get("/departments")
async def list_budget_departments(
    _staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_repo: Annotated[BudgetRepository, Depends(get_budget_repo)],
) -> list[dict]:
    return await budget_repo.list_departments(active_only=True)


@router.put("/allocations", response_model=DepartmentBudgetResponse)
async def upsert_department_allocation(
    payload: DepartmentBudgetUpsertRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> DepartmentBudgetResponse:
    return await budget_service.upsert_department_budget(staff, payload, ip_address=_client_ip(request))


@router.post("/requests/{budget_request_id}/approve", response_model=BudgetRequestResponse)
async def approve_budget_request(
    budget_request_id: str,
    payload: BudgetApproveRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> BudgetRequestResponse:
    return await budget_service.approve_request(
        staff,
        budget_request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.post("/requests/{budget_request_id}/reject", response_model=BudgetRequestResponse)
async def reject_budget_request(
    budget_request_id: str,
    payload: BudgetRejectRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> BudgetRequestResponse:
    return await budget_service.reject_request(
        staff,
        budget_request_id,
        payload,
        ip_address=_client_ip(request),
        background_tasks=background_tasks,
    )


@router.patch("/profile", response_model=ActorProfileResponse)
async def update_budget_profile(
    payload: OfficeProfileUpdateRequest,
    request: Request,
    staff: Annotated[ActorProfileResponse, Depends(get_current_budget_office)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> ActorProfileResponse:
    result = await budget_service.update_profile(staff, payload, ip_address=_client_ip(request))
    invalidate_actor_cache(staff.id)
    return result

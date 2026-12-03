"""Administrator portal routes: analytics, invites, accounts, categories & ticket oversight."""

from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from app.core.dependencies import (
    get_admin_service,
    get_audit_service,
    get_current_admin,
    get_routing_service,
    get_sms_gateway_service,
    invalidate_actor_cache,
)
from app.schemas.admin import (
    AdminAnalyticsResponse,
    AdminCategoryCreateRequest,
    AdminCategoryUpdateRequest,
    AdminMaintenanceItem,
    AdminMaintenanceUpdateRequest,
    AdminOfficePersonnelItem,
    AdminOfficePersonnelUpdateRequest,
    AdminSMSTestRequest,
    AdminSMSTestResponse,
    AdminTicketDetail,
    AdminTicketSummary,
    AdminToggleActiveRequest,
    AdminUserItem,
    BuildingCreateRequest,
    BuildingUpdateRequest,
    DepartmentCreateRequest,
    DepartmentResponse,
    DepartmentUpdateRequest,
    MaintenanceInvitationResponse,
    MaintenanceInviteCreateRequest,
    OfficeInvitationResponse,
    OfficeInviteCreateRequest,
    RoomBulkCreateRequest,
    RoomBulkCreateResponse,
    RoomCreateRequest,
    RoomUpdateRequest,
)
from app.schemas.auth import ActorProfileResponse, OfficeRole
from app.schemas.category import BuildingItem, CategoryResponse, RoomItem
from app.schemas.common import MessageResponse
from app.schemas.ticket import TicketStatus
from app.services.admin_service import AdminService
from app.services.audit_service import AuditService
from app.services.routing_service import RoutingService
from app.services.sms import AndroidSMSGatewayService

router = APIRouter(prefix="/admin", tags=["Admin"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/analytics", response_model=AdminAnalyticsResponse)
async def get_admin_analytics(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminAnalyticsResponse:
    return await admin_service.get_analytics()


@router.get("/tickets", response_model=list[AdminTicketSummary])
async def list_all_tickets(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    status: Annotated[TicketStatus | None, Query()] = None,
    category_id: Annotated[int | None, Query(ge=1)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[AdminTicketSummary]:
    return await admin_service.list_tickets(status=status, category_id=category_id, search=search)


@router.get("/tickets/{ticket_id}", response_model=AdminTicketDetail)
async def get_admin_ticket_detail(
    ticket_id: str,
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminTicketDetail:
    return await admin_service.get_ticket_detail(ticket_id)


@router.get("/maintenance/invitations", response_model=list[MaintenanceInvitationResponse])
async def list_maintenance_invitations(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> list[MaintenanceInvitationResponse]:
    return await admin_service.list_invitations()


@router.post("/maintenance/invite", response_model=MaintenanceInvitationResponse, status_code=201)
async def invite_maintenance_personnel(
    payload: MaintenanceInviteCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> MaintenanceInvitationResponse:
    return await admin_service.invite_maintenance(
        admin,
        payload,
        ip_address=_client_ip(request),
    )


@router.post("/maintenance/invitations/{invitation_id}/resend", response_model=MaintenanceInvitationResponse)
async def resend_maintenance_invitation(
    invitation_id: str,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> MaintenanceInvitationResponse:
    return await admin_service.resend_invitation(
        admin,
        invitation_id,
        ip_address=_client_ip(request),
    )


@router.post("/maintenance/invitations/{invitation_id}/revoke", response_model=MaintenanceInvitationResponse)
async def revoke_maintenance_invitation(
    invitation_id: str,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> MaintenanceInvitationResponse:
    return await admin_service.revoke_invitation(
        admin,
        invitation_id,
        ip_address=_client_ip(request),
    )


@router.get("/maintenance", response_model=list[AdminMaintenanceItem])
async def list_maintenance_personnel(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[AdminMaintenanceItem]:
    return await admin_service.list_maintenance(search=search)


@router.patch("/maintenance/{personnel_id}", response_model=AdminMaintenanceItem)
async def update_maintenance_personnel(
    personnel_id: str,
    payload: AdminMaintenanceUpdateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    routing_service: Annotated[RoutingService, Depends(get_routing_service)],
) -> AdminMaintenanceItem:
    ip = _client_ip(request)
    result = await admin_service.update_maintenance(
        admin,
        personnel_id,
        payload,
        ip_address=ip,
    )
    invalidate_actor_cache(personnel_id)
    if (
        result.is_active
        and result.is_available
        and (
            "is_available" in payload.model_fields_set
            or "is_active" in payload.model_fields_set
            or "category_ids" in payload.model_fields_set
        )
    ):
        routed = await routing_service.assign_queued_tickets_for_personnel(
            personnel_id,
            actor_id=admin.id,
            actor_role="admin",
            ip_address=ip,
        )
        for ticket in routed:
            background_tasks.add_task(routing_service.broadcast_ticket_alert, ticket)
    return result


@router.get("/users", response_model=list[AdminUserItem])
async def list_users(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[AdminUserItem]:
    return await admin_service.list_users(search=search)


@router.patch("/users/{user_id}/status", response_model=AdminUserItem)
async def toggle_user_status(
    user_id: str,
    payload: AdminToggleActiveRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminUserItem:
    result = await admin_service.set_user_active(
        admin,
        user_id,
        payload.is_active,
        ip_address=_client_ip(request),
    )
    invalidate_actor_cache(user_id)
    return result


@router.get("/categories", response_model=list[CategoryResponse])
async def list_all_categories(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> list[CategoryResponse]:
    return await admin_service.list_categories()


@router.post("/categories", response_model=CategoryResponse, status_code=201)
async def create_category(
    payload: AdminCategoryCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> CategoryResponse:
    return await admin_service.create_category(
        admin,
        payload,
        ip_address=_client_ip(request),
    )


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
async def update_category(
    category_id: int,
    payload: AdminCategoryUpdateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> CategoryResponse:
    return await admin_service.update_category(
        admin,
        category_id,
        payload,
        ip_address=_client_ip(request),
    )


# ── Supply Office & Budget Office Invites, Personnel & Departments ──────────


@router.post("/offices/invite", response_model=OfficeInvitationResponse, status_code=201)
async def invite_office_personnel(
    payload: OfficeInviteCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> OfficeInvitationResponse:
    return await admin_service.invite_office_personnel(admin, payload, ip_address=_client_ip(request))


@router.get("/offices/invitations", response_model=list[OfficeInvitationResponse])
async def list_office_invitations(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    role: OfficeRole | None = None,
) -> list[OfficeInvitationResponse]:
    return await admin_service.list_office_invitations(role=role)


@router.post("/offices/invitations/{invitation_id}/resend", response_model=OfficeInvitationResponse)
async def resend_office_invitation(
    invitation_id: str,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> OfficeInvitationResponse:
    return await admin_service.resend_office_invitation(admin, invitation_id, ip_address=_client_ip(request))


@router.post("/offices/invitations/{invitation_id}/revoke", response_model=OfficeInvitationResponse)
async def revoke_office_invitation(
    invitation_id: str,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> OfficeInvitationResponse:
    return await admin_service.revoke_office_invitation(admin, invitation_id, ip_address=_client_ip(request))


@router.get("/offices/personnel", response_model=list[AdminOfficePersonnelItem])
async def list_office_personnel(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
    role: OfficeRole | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> list[AdminOfficePersonnelItem]:
    return await admin_service.list_office_personnel(role=role, search=search)


@router.patch("/offices/personnel/{role}/{personnel_id}", response_model=AdminOfficePersonnelItem)
async def update_office_personnel(
    role: OfficeRole,
    personnel_id: str,
    payload: AdminOfficePersonnelUpdateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminOfficePersonnelItem:
    result = await admin_service.update_office_personnel(
        admin,
        role,
        personnel_id,
        payload,
        ip_address=_client_ip(request),
    )
    invalidate_actor_cache(personnel_id)
    return result


@router.get("/departments", response_model=list[DepartmentResponse])
async def list_departments(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> list[DepartmentResponse]:
    return await admin_service.list_departments()


@router.post("/departments", response_model=DepartmentResponse, status_code=201)
async def create_department(
    payload: DepartmentCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> DepartmentResponse:
    return await admin_service.create_department(admin, payload, ip_address=_client_ip(request))


@router.patch("/departments/{department_id}", response_model=DepartmentResponse)
async def update_department(
    department_id: int,
    payload: DepartmentUpdateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> DepartmentResponse:
    return await admin_service.update_department(admin, department_id, payload, ip_address=_client_ip(request))


# ── Campus Buildings & Rooms (Admin-Only CRUD) ──────────────────────────────


@router.get("/buildings", response_model=list[BuildingItem])
async def list_buildings(
    _admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> list[BuildingItem]:
    return await admin_service.list_buildings()


@router.post("/buildings", response_model=BuildingItem, status_code=201)
async def create_building(
    payload: BuildingCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> BuildingItem:
    return await admin_service.create_building(admin, payload, ip_address=_client_ip(request))


@router.patch("/buildings/{building_id}", response_model=BuildingItem)
async def update_building(
    building_id: int,
    payload: BuildingUpdateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> BuildingItem:
    return await admin_service.update_building(admin, building_id, payload, ip_address=_client_ip(request))


@router.delete("/buildings/{building_id}", response_model=MessageResponse)
async def delete_building(
    building_id: int,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> MessageResponse:
    res = await admin_service.delete_building(admin, building_id, ip_address=_client_ip(request))
    return MessageResponse(**res)


@router.post("/rooms", response_model=RoomItem, status_code=201)
async def create_room(
    payload: RoomCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> RoomItem:
    return await admin_service.create_room(admin, payload, ip_address=_client_ip(request))


@router.post("/rooms/bulk", response_model=RoomBulkCreateResponse, status_code=201)
async def bulk_create_rooms(
    payload: RoomBulkCreateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> RoomBulkCreateResponse:
    return await admin_service.bulk_create_rooms(admin, payload, ip_address=_client_ip(request))


@router.patch("/rooms/{room_id}", response_model=RoomItem)
async def update_room(
    room_id: int,
    payload: RoomUpdateRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> RoomItem:
    return await admin_service.update_room(admin, room_id, payload, ip_address=_client_ip(request))


@router.delete("/rooms/{room_id}", response_model=MessageResponse)
async def delete_room(
    room_id: int,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    admin_service: Annotated[AdminService, Depends(get_admin_service)],
) -> MessageResponse:
    res = await admin_service.delete_room(admin, room_id, ip_address=_client_ip(request))
    return MessageResponse(**res)


@router.post("/sms/test", response_model=AdminSMSTestResponse)
async def send_admin_test_sms(
    payload: AdminSMSTestRequest,
    request: Request,
    admin: Annotated[ActorProfileResponse, Depends(get_current_admin)],
    sms_gateway: Annotated[AndroidSMSGatewayService, Depends(get_sms_gateway_service)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> AdminSMSTestResponse:
    outcome = await sms_gateway.send_test_sms(
        phone_number=payload.phone_number,
        message=payload.message,
        admin_id=admin.id,
    )
    await audit_service.record(
        actor_id=admin.id,
        actor_role="admin",
        action="ADMIN_SMS_TEST",
        entity_type="notification",
        entity_id=outcome.gateway_message_id or outcome.idempotency_key,
        metadata={
            "recipient_masked": outcome.recipient_masked,
            "status": outcome.status,
            "attempt_count": outcome.attempt_count,
        },
        ip_address=_client_ip(request),
    )
    if outcome.success:
        detail = f"Test SMS sent to {outcome.recipient_masked}."
    else:
        detail = outcome.error or f"SMS dispatch ended with status '{outcome.status}'."
    return AdminSMSTestResponse(
        success=outcome.success,
        status=outcome.status,
        recipient_masked=outcome.recipient_masked,
        attempt_count=outcome.attempt_count,
        gateway_message_id=outcome.gateway_message_id,
        detail=detail,
    )


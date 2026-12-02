"""Budget Office schemas: department allocations, approval & rejection."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import clean_optional_text, clean_required_text, normalize_title_text
from app.schemas.supply import WarrantyStatus

BudgetRequestStatus = Literal["pending", "approved", "rejected"]


class DepartmentBudgetUpsertRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    department_id: int | None = Field(default=None, ge=1)
    department_name: str | None = Field(default=None, min_length=2, max_length=120)
    fiscal_year: int = Field(ge=2020, le=2100)
    allocated_amount: float = Field(ge=0, le=100000000)

    @field_validator("department_name")
    @classmethod
    def _clean_dept_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_title_text(clean_required_text(value, min_length=2, label="Department name"))

    @model_validator(mode="after")
    def _require_department(self) -> "DepartmentBudgetUpsertRequest":
        if self.department_id is None and not self.department_name:
            raise ValueError("Either department_id or department_name is required.")
        return self


class DepartmentBudgetResponse(BaseModel):
    id: int
    department_id: int
    department_code: str
    department_name: str
    fiscal_year: int
    allocated_amount: float
    committed_amount: float
    remaining_amount: float
    utilization_pct: float
    updated_at: str


class BudgetApproveRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    budget_remarks: str | None = Field(default=None, max_length=500)

    @field_validator("budget_remarks")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


class BudgetRejectRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    budget_remarks: str = Field(min_length=5, max_length=1000)

    @field_validator("budget_remarks")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Rejection reason", multiline=True)


class BudgetRequestResponse(BaseModel):
    id: str
    budget_code: str
    parts_request_id: str
    request_code: str
    is_direct_request: bool = False
    ticket_id: str | None = None
    ticket_code: str
    item_name: str
    quantity: int
    request_type: str
    department_id: int
    department_code: str
    department_name: str
    fiscal_year: int
    estimated_cost: float
    approved_amount: float | None = None
    department_remaining_budget: float = 0.0
    quotation_notes: str
    status: BudgetRequestStatus
    requested_by_name: str
    reviewed_by_name: str | None = None
    order_reference: str | None = None
    expected_delivery_date: str | None = None
    budget_remarks: str | None = None
    reviewed_at: str | None = None
    created_at: str
    # Ticket & reporter context
    ticket_asset: str | None = None
    ticket_building: str | None = None
    ticket_room: str | None = None
    ticket_category_name: str | None = None
    ticket_description: str | None = None
    ticket_photo_url: str | None = None
    ticket_created_at: str | None = None
    reporter_name: str | None = None
    reporter_school_id: str | None = None
    reporter_email: str | None = None
    # Maintenance & inventory/warranty context
    maintenance_requester_name: str | None = None
    maintenance_requester_email: str | None = None
    maintenance_requester_department: str | None = None
    justification: str | None = None
    parts_request_status: str | None = None
    supply_remarks: str | None = None
    asset_tag: str | None = None
    warranty_status: WarrantyStatus = "none"
    warranty_expires_at: str | None = None
    spare_part_name: str | None = None
    spare_part_stock: int | None = None
    # Department budget breakdown & Supply Office contact
    department_allocated_budget: float = 0.0
    department_committed_budget: float = 0.0
    requested_by_email: str | None = None


class BudgetDashboardKPIs(BaseModel):
    total_allocated: float = 0.0
    total_committed: float = 0.0
    total_remaining: float = 0.0
    pending_requests: int = 0
    approved_count: int = 0
    rejected_count: int = 0


class BudgetDashboardResponse(BaseModel):
    fiscal_year: int
    kpis: BudgetDashboardKPIs
    budgets: list[DepartmentBudgetResponse] = Field(default_factory=list)
    requests: list[BudgetRequestResponse] = Field(default_factory=list)

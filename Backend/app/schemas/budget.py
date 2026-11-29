"""Budget Office schemas: department allocations, approval & order tracking."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import clean_optional_text, clean_required_text

BudgetRequestStatus = Literal["pending", "approved_ordered", "rejected"]


class DepartmentBudgetUpsertRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    department_id: int = Field(ge=1)
    fiscal_year: int = Field(ge=2020, le=2100)
    allocated_amount: float = Field(ge=0, le=100000000)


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


class BudgetApproveOrderRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    approved_amount: float | None = Field(default=None, gt=0, le=10000000)
    order_reference: str = Field(min_length=2, max_length=100)
    expected_delivery_date: str | None = Field(default=None, max_length=30)
    budget_remarks: str | None = Field(default=None, max_length=500)

    @field_validator("order_reference")
    @classmethod
    def _clean_ref(cls, value: str) -> str:
        return clean_required_text(value, min_length=2, label="Order / PO reference")

    @field_validator("expected_delivery_date", "budget_remarks")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class BudgetRejectRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    budget_remarks: str = Field(min_length=5, max_length=1000)

    @field_validator("budget_remarks")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Rejection reason")


class BudgetRequestResponse(BaseModel):
    id: str
    budget_code: str
    parts_request_id: str
    request_code: str
    ticket_id: str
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


class BudgetDashboardKPIs(BaseModel):
    total_allocated: float = 0.0
    total_committed: float = 0.0
    total_remaining: float = 0.0
    pending_requests: int = 0
    approved_ordered_count: int = 0
    rejected_count: int = 0


class BudgetDashboardResponse(BaseModel):
    fiscal_year: int
    kpis: BudgetDashboardKPIs
    budgets: list[DepartmentBudgetResponse] = Field(default_factory=list)
    requests: list[BudgetRequestResponse] = Field(default_factory=list)

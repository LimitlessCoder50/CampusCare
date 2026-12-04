"""Supply Office schemas: spare parts inventory, assets & warranties, and parts requests."""

from datetime import date
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SAFE_RECORD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _clean_safe_record_id(value: str | None) -> str | None:
    cleaned = clean_optional_text(value)
    if cleaned is None:
        return None
    if not _SAFE_RECORD_ID_RE.match(cleaned):
        raise ValueError("Invalid record identifier format.")
    return cleaned

from app.schemas.common import (
    clean_optional_text,
    clean_required_text,
    normalize_code_text,
    normalize_room_name,
    normalize_title_text,
    validate_optional_ph_phone,
)

WarrantyStatus = Literal["active", "expired", "none"]
AssetStatus = Literal["active", "under_repair", "replaced", "retired"]
PartsRequestType = Literal["spare_part", "asset_replacement"]
PartsRequestStatus = Literal[
    "pending_supply",
    "awaiting_budget",
    "budget_approved",
    "ordered",
    "arrived",
    "issued",
    "claimed",
    "stocked",
    "supply_rejected",
    "budget_rejected",
    "cancelled",
]


class SparePartCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    sku: str | None = Field(default=None, max_length=60)
    name: str = Field(min_length=2, max_length=150)
    category_id: int = Field(ge=1)
    quantity_on_hand: int = Field(le=100000)
    unit: str = Field(default="pcs", min_length=1, max_length=30)
    unit_cost: float

    @field_validator("quantity_on_hand")
    @classmethod
    def _positive_qty(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Initial quantity must be greater than 0.")
        return value

    @field_validator("unit_cost")
    @classmethod
    def _positive_unit_cost(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("Unit cost must be greater than 0.")
        return value

    @field_validator("sku")
    @classmethod
    def _clean_sku(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_code_text(cleaned) if cleaned else None

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Part name"))

    @field_validator("unit")
    @classmethod
    def _clean_unit(cls, value: str) -> str:
        return clean_required_text(value, min_length=1, label="Unit").lower()


class SparePartUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    category_id: int | None = Field(default=None, ge=1)
    unit: str | None = Field(default=None, min_length=1, max_length=30)
    quantity_on_hand: int | None = Field(default=None, le=100000)
    unit_cost: float | None = Field(default=None)
    is_active: bool | None = None

    @field_validator("quantity_on_hand")
    @classmethod
    def _non_negative_opt_qty(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("Stock quantity cannot be negative.")
        return value

    @field_validator("unit_cost")
    @classmethod
    def _positive_opt_unit_cost(cls, value: float | None) -> float | None:
        if value is not None and value <= 0:
            raise ValueError("Unit cost must be greater than 0.")
        return value

    @model_validator(mode="after")
    def _require_non_null_unit_cost_when_set(self) -> "SparePartUpdateRequest":
        if "unit_cost" in self.model_fields_set and self.unit_cost is None:
            raise ValueError("Unit cost is required and must be greater than 0.")
        if "quantity_on_hand" in self.model_fields_set and self.quantity_on_hand is None:
            raise ValueError("Stock quantity is required and cannot be negative.")
        return self

    @field_validator("name")
    @classmethod
    def _clean_opt_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_title_text(clean_required_text(value, min_length=2, label="Part name"))

    @field_validator("unit")
    @classmethod
    def _clean_opt_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return clean_required_text(value, min_length=1, label="Unit").lower()


class StockAdjustRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    quantity_delta: int = Field(..., ge=-10000, le=10000)
    remarks: str = Field(min_length=3, max_length=300)

    @field_validator("quantity_delta")
    @classmethod
    def _non_zero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Quantity adjustment cannot be zero.")
        return value

    @field_validator("remarks")
    @classmethod
    def _clean_remarks(cls, value: str) -> str:
        return clean_required_text(value, min_length=3, label="Adjustment remarks")


class SparePartResponse(BaseModel):
    id: str
    sku: str
    name: str
    category_id: int
    category_name: str
    quantity_on_hand: int = 0
    reorder_level: int = 2
    is_low_stock: bool = False
    unit: str = "pcs"
    unit_cost: float | None = None
    is_active: bool = True
    updated_at: str


class InventoryTransactionResponse(BaseModel):
    id: int
    spare_part_id: str
    spare_part_name: str
    sku: str
    parts_request_id: str | None = None
    transaction_type: str
    quantity_delta: int
    balance_after: int
    remarks: str | None = None
    created_at: str


class AssetCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    asset_tag: str = Field(min_length=2, max_length=60)
    name: str = Field(min_length=2, max_length=150)
    brand: str | None = Field(default=None, max_length=100)
    category_id: int = Field(ge=1)
    department_id: int | None = Field(default=None, ge=1)
    building: str | None = Field(default=None, max_length=120)
    room: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=100)
    supplier: str | None = Field(default=None, max_length=150)
    supplier_contact: str | None = Field(default=None, max_length=40)
    purchase_date: str | None = Field(default=None, max_length=30)
    warranty_expires_at: str | None = Field(default=None, max_length=30)
    status: AssetStatus = "active"

    @field_validator("asset_tag")
    @classmethod
    def _clean_tag(cls, value: str) -> str:
        return normalize_code_text(clean_required_text(value, min_length=2, label="Asset tag"))

    @field_validator("name")
    @classmethod
    def _clean_req(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Asset name"))

    @field_validator("building", "brand", "supplier")
    @classmethod
    def _clean_opt_title(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None

    @field_validator("serial_number")
    @classmethod
    def _clean_opt_serial(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_code_text(cleaned) if cleaned else None

    @field_validator("supplier_contact", "purchase_date", "warranty_expires_at")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)

    @field_validator("room")
    @classmethod
    def _clean_opt_room(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_room_name(cleaned) if cleaned else None


class AssetUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    brand: str | None = Field(default=None, max_length=100)
    category_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)
    building: str | None = Field(default=None, max_length=120)
    room: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=100)
    supplier: str | None = Field(default=None, max_length=150)
    supplier_contact: str | None = Field(default=None, max_length=40)
    purchase_date: str | None = Field(default=None, max_length=30)
    warranty_expires_at: str | None = Field(default=None, max_length=30)
    status: AssetStatus | None = None

    @field_validator("name", "building", "brand", "supplier")
    @classmethod
    def _clean_opt_title(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_title_text(cleaned) if cleaned else None

    @field_validator("serial_number")
    @classmethod
    def _clean_opt_serial(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_code_text(cleaned) if cleaned else None

    @field_validator("supplier_contact", "purchase_date", "warranty_expires_at")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)

    @field_validator("room")
    @classmethod
    def _clean_opt_room(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        return normalize_room_name(cleaned) if cleaned else None


class AssetResponse(BaseModel):
    id: str
    asset_tag: str
    name: str
    brand: str | None = None
    category_id: int
    category_name: str
    department_id: int | None = None
    department_name: str = "Supply Office (Unassigned)"
    building: str | None = None
    room: str | None = None
    serial_number: str | None = None
    quantity: int = 1
    supplier: str | None = None
    supplier_contact: str | None = None
    purchase_date: str | None = None
    warranty_expires_at: str | None = None
    warranty_status: WarrantyStatus = "none"
    status: AssetStatus = "active"
    created_at: str


class PartsRequestCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    request_type: PartsRequestType = "spare_part"
    item_name: str = Field(min_length=2, max_length=160)
    quantity: int = Field(default=1, ge=1, le=500)
    justification: str = Field(min_length=5, max_length=1000)
    spare_part_id: str | None = None
    asset_id: str | None = None
    department_id: int | None = Field(default=None, ge=1)

    @field_validator("item_name")
    @classmethod
    def _clean_item(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Requested item"))

    @field_validator("justification")
    @classmethod
    def _clean_just(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Justification", multiline=True)

    @field_validator("spare_part_id", "asset_id")
    @classmethod
    def _clean_id(cls, value: str | None) -> str | None:
        return _clean_safe_record_id(value)


class PartsRequestLineItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    request_type: PartsRequestType = "spare_part"
    item_name: str = Field(min_length=2, max_length=160)
    quantity: int = Field(default=1, ge=1, le=500)
    spare_part_id: str | None = None
    asset_id: str | None = None

    @field_validator("item_name")
    @classmethod
    def _clean_line_item(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Requested item"))

    @field_validator("spare_part_id", "asset_id")
    @classmethod
    def _clean_line_id(cls, value: str | None) -> str | None:
        return _clean_safe_record_id(value)


class PartsRequestBatchCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    items: list[PartsRequestLineItem] = Field(min_length=1, max_length=10)
    justification: str = Field(min_length=5, max_length=1000)
    department_id: int | None = Field(default=None, ge=1)

    @field_validator("justification")
    @classmethod
    def _clean_batch_just(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Justification", multiline=True)


class PartsRequestIssueRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    spare_part_id: str | None = None
    asset_id: str | None = None
    supply_remarks: str | None = Field(default=None, max_length=500)

    @field_validator("spare_part_id", "asset_id")
    @classmethod
    def _clean_opt_ids(cls, value: str | None) -> str | None:
        return _clean_safe_record_id(value)

    @field_validator("supply_remarks")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class PartsRequestDeclineRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    supply_remarks: str | None = Field(default=None, max_length=500)

    @field_validator("supply_remarks")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class PartsRequestEscalateBudgetRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    department_id: int = Field(ge=1)
    estimated_cost: float = Field(gt=0, le=10000000)
    quotation_notes: str = Field(min_length=5, max_length=1000)
    asset_id: str | None = None
    fiscal_year: int | None = Field(default=None, ge=2020, le=2100)

    @field_validator("quotation_notes")
    @classmethod
    def _clean_quote(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Quotation notes")

    @field_validator("asset_id")
    @classmethod
    def _clean_asset(cls, value: str | None) -> str | None:
        return _clean_safe_record_id(value)


class PartsRequestPlaceOrderRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    order_reference: str = Field(min_length=2, max_length=100)
    expected_delivery_date: str | None = Field(default=None, max_length=30)
    supply_remarks: str | None = Field(default=None, max_length=500)

    @field_validator("order_reference")
    @classmethod
    def _clean_ref(cls, value: str) -> str:
        return normalize_code_text(clean_required_text(value, min_length=2, label="Order / PO reference"))

    @field_validator("expected_delivery_date")
    @classmethod
    def _clean_opt_eta(cls, value: str | None) -> str | None:
        return clean_optional_text(value)

    @field_validator("supply_remarks")
    @classmethod
    def _clean_opt_rem(cls, value: str | None) -> str | None:
        return clean_optional_text(value, multiline=True)


class SupplyDirectRequestCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    request_type: PartsRequestType = "spare_part"
    spare_part_id: str | None = None
    item_name: str = Field(min_length=2, max_length=160)
    category_id: int | None = Field(default=None, ge=1)
    unit: str = Field(default="pcs", min_length=1, max_length=30)
    quantity: int = Field(default=1, ge=1, le=500)
    department_id: int = Field(ge=1)
    estimated_cost: float = Field(gt=0, le=10000000)
    quotation_notes: str = Field(min_length=5, max_length=1000)
    fiscal_year: int | None = Field(default=None, ge=2020, le=2100)

    @field_validator("item_name")
    @classmethod
    def _clean_item(cls, value: str) -> str:
        return normalize_title_text(clean_required_text(value, min_length=2, label="Requested item"))

    @field_validator("unit")
    @classmethod
    def _clean_unit(cls, value: str) -> str:
        return clean_required_text(value, min_length=1, label="Unit").lower()

    @field_validator("quotation_notes")
    @classmethod
    def _clean_quote(cls, value: str) -> str:
        return clean_required_text(value, min_length=5, label="Quotation / justification notes", multiline=True)

    @field_validator("spare_part_id")
    @classmethod
    def _clean_part_id(cls, value: str | None) -> str | None:
        return _clean_safe_record_id(value)


class PartsRequestArriveRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    brand: str | None = Field(default=None, max_length=100)
    supplier: str | None = Field(default=None, max_length=150)
    supplier_contact: str | None = Field(default=None, max_length=40)
    warranty_expires_at: str | None = Field(default=None, max_length=30)
    supply_remarks: str | None = Field(default=None, max_length=500)
    issue_immediately: bool = False

    @field_validator("brand")
    @classmethod
    def _clean_brand(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        if cleaned is not None and len(cleaned) < 1:
            raise ValueError("Brand is required.")
        return normalize_title_text(cleaned) if cleaned else None

    @field_validator("supplier")
    @classmethod
    def _clean_supplier(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        if cleaned is not None and len(cleaned) < 2:
            raise ValueError("Seller / Supplier must be at least 2 characters.")
        return normalize_title_text(cleaned) if cleaned else None

    @field_validator("supplier_contact")
    @classmethod
    def _clean_contact(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        if cleaned is not None and len(cleaned) < 5:
            raise ValueError("Contact number must be at least 5 characters.")
        return cleaned

    @field_validator("warranty_expires_at")
    @classmethod
    def _clean_warranty_date(cls, value: str | None) -> str | None:
        cleaned = clean_optional_text(value)
        if cleaned is None:
            return None
        try:
            return date.fromisoformat(cleaned[:10]).isoformat()
        except ValueError as exc:
            raise ValueError("Warranty expiration date must be a valid YYYY-MM-DD date.") from exc

    @field_validator("supply_remarks")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return clean_optional_text(value)


class LinkedBudgetSummary(BaseModel):
    id: str
    budget_code: str
    department_id: int
    department_name: str
    fiscal_year: int
    estimated_cost: float
    approved_amount: float | None = None
    status: str
    order_reference: str | None = None
    expected_delivery_date: str | None = None
    budget_remarks: str | None = None
    reviewed_at: str | None = None


class PartsRequestSummary(BaseModel):
    id: str
    request_code: str
    is_direct_request: bool = False
    ticket_id: str | None = None
    ticket_code: str
    ticket_asset: str
    ticket_building: str
    ticket_room: str
    ticket_category_name: str | None = None
    ticket_description: str | None = None
    ticket_photo_url: str | None = None
    ticket_created_at: str | None = None
    reporter_name: str | None = None
    reporter_school_id: str | None = None
    reporter_email: str | None = None
    requester_name: str
    requester_email: str | None = None
    requester_department: str | None = None
    asset_id: str | None = None
    asset_tag: str | None = None
    warranty_status: WarrantyStatus = "none"
    warranty_expires_at: str | None = None
    spare_part_id: str | None = None
    spare_part_name: str | None = None
    spare_part_stock: int | None = None
    department_id: int | None = None
    department_name: str | None = None
    category_id: int | None = None
    unit: str | None = None
    request_type: PartsRequestType
    item_name: str
    quantity: int
    justification: str
    status: PartsRequestStatus
    supply_remarks: str | None = None
    arrived_at: str | None = None
    issued_at: str | None = None
    claimed_at: str | None = None
    created_at: str
    budget_request: LinkedBudgetSummary | None = None


class SupplyDashboardStats(BaseModel):
    pending_supply: int = 0
    awaiting_budget: int = 0
    budget_approved: int = 0
    ordered: int = 0
    arrived: int = 0
    issued: int = 0
    stocked: int = 0
    low_stock_parts: int = 0
    total_assets: int = 0


class SupplyDashboardResponse(BaseModel):
    stats: SupplyDashboardStats
    requests: list[PartsRequestSummary] = Field(default_factory=list)


class OfficeProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    phone_number: str | None = Field(default=None, max_length=25)

    @field_validator("phone_number")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        return validate_optional_ph_phone(value)

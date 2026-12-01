"""Repository for departments, department_budgets, and budget_requests."""

import time
from typing import Any
from app.core.exceptions import ExternalServiceError
from app.core.supabase import SupabaseGateway

_DEPT_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_DEPT_CACHE_TTL = 60.0

_DEPT_COLS = "id,code,name,is_active"
_DEPT_BUDGET_COLS = "id,department_id,fiscal_year,allocated_amount,committed_amount,updated_at"
_BUDGET_REQ_COLS = (
    "id,budget_code,parts_request_id,department_id,fiscal_year,requested_by_supply,"
    "estimated_cost,approved_amount,quotation_notes,status,reviewed_by_budget,"
    "order_reference,expected_delivery_date,budget_remarks,reviewed_at,created_at"
)
_BUDGET_REQ_EMBED_COLS = (
    f"{_BUDGET_REQ_COLS},"
    "supply_office_personnel(id,first_name,middle_name,last_name,email),"
    "budget_office_personnel(id,first_name,middle_name,last_name,email),"
    "parts_requests(id,request_code,ticket_id,requested_by,asset_id,spare_part_id,department_id,"
    "category_id,request_type,item_name,quantity,justification,status,supply_remarks,"
    "tickets(id,ticket_code,asset,building,room,category_id,description,photo_url,status,created_at,reporter_id,"
    "users(id,first_name,middle_name,last_name,school_id,email)),"
    "maintenance_personnel(id,first_name,middle_name,last_name,email,department),"
    "assets(id,asset_tag,warranty_expires_at),"
    "spare_parts(id,name,quantity_on_hand))"
)


class BudgetRepository:
    """Data access for campus departments, yearly asset budget allocations, and budget requests."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    def _cache_key(self) -> str | None:
        return getattr(self._db, "_base_url", None) if type(self._db) is SupabaseGateway else None

    def _invalidate_dept_cache(self) -> None:
        key = self._cache_key()
        if key:
            _DEPT_CACHE.pop(key, None)

    # ── Departments ─────────────────────────────────────────────────────────

    async def list_departments(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        key = self._cache_key()
        now = time.monotonic()
        rows: list[dict[str, Any]] | None = None
        if key:
            cached = _DEPT_CACHE.get(key)
            if cached and cached[0] > now:
                rows = [dict(r) for r in cached[1]]
        if rows is None:
            rows = await self._db.select("departments", columns=_DEPT_COLS, order="name.asc", limit=200)
            if key:
                _DEPT_CACHE[key] = (now + _DEPT_CACHE_TTL, [dict(r) for r in rows])
        if active_only:
            return [r for r in rows if r.get("is_active", True)]
        return rows

    async def get_department_by_id(self, department_id: int) -> dict[str, Any] | None:
        did = int(department_id)
        for d in await self.list_departments():
            if int(d["id"]) == did:
                return d
        return None

    async def get_departments_map(self) -> dict[int, dict[str, Any]]:
        rows = await self.list_departments()
        return {int(r["id"]): r for r in rows}

    async def create_department(self, *, code: str, name: str) -> dict[str, Any]:
        created = await self._db.insert(
            "departments",
            {"code": code.upper(), "name": name, "is_active": True},
        )
        self._invalidate_dept_cache()
        return created

    async def update_department(self, department_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "departments",
            filters={"id": f"eq.{int(department_id)}"},
            payload=payload,
        )
        self._invalidate_dept_cache()
        return rows[0] if rows else None

    # ── Department Budgets ──────────────────────────────────────────────────

    async def list_budgets(self, *, fiscal_year: int | None = None) -> list[dict[str, Any]]:
        filters = {"fiscal_year": f"eq.{int(fiscal_year)}"} if fiscal_year else None
        return await self._db.select(
            "department_budgets",
            columns=_DEPT_BUDGET_COLS,
            filters=filters,
            order="department_id.asc",
            limit=300,
        )

    async def list_budgets_by_years(self, fiscal_years: list[int]) -> list[dict[str, Any]]:
        unique = [int(y) for y in dict.fromkeys(fiscal_years) if y]
        if not unique:
            return []
        return await self._db.select(
            "department_budgets",
            columns=_DEPT_BUDGET_COLS,
            filters={"fiscal_year": f"in.({','.join(str(y) for y in unique)})"},
            limit=500,
        )

    async def get_budget_for_dept_year(
        self,
        department_id: int,
        fiscal_year: int,
    ) -> dict[str, Any] | None:
        return await self._db.select_one(
            "department_budgets",
            columns=_DEPT_BUDGET_COLS,
            filters={
                "department_id": f"eq.{int(department_id)}",
                "fiscal_year": f"eq.{int(fiscal_year)}",
            },
        )

    async def create_budget(
        self,
        *,
        department_id: int,
        fiscal_year: int,
        allocated_amount: float,
    ) -> dict[str, Any]:
        return await self._db.insert(
            "department_budgets",
            {
                "department_id": int(department_id),
                "fiscal_year": int(fiscal_year),
                "allocated_amount": round(float(allocated_amount), 2),
                "committed_amount": 0.0,
            },
        )

    async def update_budget(self, budget_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "department_budgets",
            filters={"id": f"eq.{int(budget_id)}"},
            payload=payload,
        )
        return rows[0] if rows else None

    async def commit_budget_atomic(
        self,
        budget_id: int,
        amount: float,
        *,
        current_row: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically commit approved funds if remaining department budget is sufficient."""
        row = current_row or await self._db.select_one(
            "department_budgets",
            columns=_DEPT_BUDGET_COLS,
            filters={"id": f"eq.{int(budget_id)}"},
        )
        if not row:
            return None
        allocated = float(row.get("allocated_amount") or 0)
        committed = float(row.get("committed_amount") or 0)
        amt = round(float(amount), 2)
        if allocated - committed + 1e-9 < amt:
            return None
        new_committed = round(committed + amt, 2)
        rows = await self._db.update(
            "department_budgets",
            filters={
                "id": f"eq.{int(budget_id)}",
                "committed_amount": f"eq.{row.get('committed_amount')}",
            },
            payload={"committed_amount": new_committed},
        )
        return rows[0] if rows else None

    # ── Budget Requests ─────────────────────────────────────────────────────

    async def create_budget_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._db.insert("budget_requests", payload)

    async def get_budget_request_by_id(self, budget_request_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "budget_requests",
            columns=_BUDGET_REQ_COLS,
            filters={"id": f"eq.{budget_request_id}"},
        )

    async def get_budget_request_enriched(self, budget_request_id: str) -> dict[str, Any] | None:
        try:
            return await self._db.select_one(
                "budget_requests",
                columns=_BUDGET_REQ_EMBED_COLS,
                filters={"id": f"eq.{budget_request_id}"},
            )
        except ExternalServiceError:
            return await self.get_budget_request_by_id(budget_request_id)

    async def get_budget_request_by_parts_id(self, parts_request_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "budget_requests",
            columns=_BUDGET_REQ_COLS,
            filters={"parts_request_id": f"eq.{parts_request_id}"},
        )

    async def list_budget_requests(
        self,
        *,
        status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] | None = None
        if status and status != "all":
            filters = {"status": f"eq.{status}"}
        return await self._db.select(
            "budget_requests",
            columns=_BUDGET_REQ_COLS,
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )

    async def list_budget_requests_enriched(
        self,
        *,
        status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        filters: dict[str, str] | None = None
        if status and status != "all":
            filters = {"status": f"eq.{status}"}
        try:
            return await self._db.select(
                "budget_requests",
                columns=_BUDGET_REQ_EMBED_COLS,
                filters=filters,
                order="created_at.desc",
                limit=limit,
            )
        except ExternalServiceError:
            return await self.list_budget_requests(status=status, limit=limit)

    async def list_budget_requests_by_parts_ids(self, parts_request_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [pid for pid in dict.fromkeys(parts_request_ids) if pid]
        if not unique:
            return {}
        rows = await self._db.select(
            "budget_requests",
            columns=_BUDGET_REQ_COLS,
            filters={"parts_request_id": f"in.({','.join(unique)})"},
        )
        return {str(r["parts_request_id"]): r for r in rows}

    async def update_budget_request(
        self,
        budget_request_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            "budget_requests",
            filters={"id": f"eq.{budget_request_id}"},
            payload=payload,
        )
        return rows[0] if rows else None

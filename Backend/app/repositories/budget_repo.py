"""Repository for departments, department_budgets, and budget_requests."""

from typing import Any
from app.core.supabase import SupabaseGateway


class BudgetRepository:
    """Data access for campus departments, yearly asset budget allocations, and budget requests."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    # ── Departments ─────────────────────────────────────────────────────────

    async def list_departments(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        filters = {"is_active": "eq.true"} if active_only else None
        return await self._db.select("departments", filters=filters, order="name.asc", limit=200)

    async def get_department_by_id(self, department_id: int) -> dict[str, Any] | None:
        return await self._db.select_one("departments", filters={"id": f"eq.{int(department_id)}"})

    async def get_departments_map(self) -> dict[int, dict[str, Any]]:
        rows = await self.list_departments()
        return {int(r["id"]): r for r in rows}

    async def create_department(self, *, code: str, name: str) -> dict[str, Any]:
        return await self._db.insert(
            "departments",
            {"code": code.upper(), "name": name, "is_active": True},
        )

    async def update_department(self, department_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "departments",
            filters={"id": f"eq.{int(department_id)}"},
            payload=payload,
        )
        return rows[0] if rows else None

    # ── Department Budgets ──────────────────────────────────────────────────

    async def list_budgets(self, *, fiscal_year: int | None = None) -> list[dict[str, Any]]:
        filters = {"fiscal_year": f"eq.{int(fiscal_year)}"} if fiscal_year else None
        return await self._db.select(
            "department_budgets",
            filters=filters,
            order="department_id.asc",
            limit=300,
        )

    async def get_budget_for_dept_year(
        self,
        department_id: int,
        fiscal_year: int,
    ) -> dict[str, Any] | None:
        return await self._db.select_one(
            "department_budgets",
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

    async def commit_budget_atomic(self, budget_id: int, amount: float) -> dict[str, Any] | None:
        """Atomically commit approved funds if remaining department budget is sufficient."""
        row = await self._db.select_one("department_budgets", filters={"id": f"eq.{int(budget_id)}"})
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
        return await self._db.select_one("budget_requests", filters={"id": f"eq.{budget_request_id}"})

    async def get_budget_request_by_parts_id(self, parts_request_id: str) -> dict[str, Any] | None:
        return await self._db.select_one(
            "budget_requests",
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
            filters=filters,
            order="created_at.desc",
            limit=limit,
        )

    async def list_budget_requests_by_parts_ids(self, parts_request_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique = [pid for pid in dict.fromkeys(parts_request_ids) if pid]
        if not unique:
            return {}
        rows = await self._db.select(
            "budget_requests",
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

"""Repository for public.categories table."""

import time
from typing import Any
from app.core.supabase import SupabaseGateway

_CATEGORY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CATEGORY_CACHE_TTL = 60.0


class CategoryRepository:
    """Data access for maintenance problem categories."""

    def __init__(self, db: SupabaseGateway) -> None:
        self._db = db

    def _cache_key(self) -> str | None:
        return getattr(self._db, "_base_url", None) if isinstance(self._db, SupabaseGateway) else None

    def _invalidate_cache(self) -> None:
        key = self._cache_key()
        if key:
            _CATEGORY_CACHE.pop(key, None)

    async def list_all(self) -> list[dict[str, Any]]:
        key = self._cache_key()
        now = time.monotonic()
        if key:
            cached = _CATEGORY_CACHE.get(key)
            if cached and cached[0] > now:
                return [dict(r) for r in cached[1]]
        rows = await self._db.select(
            "categories",
            columns="id,name,description,is_active",
            order="id.asc",
        )
        if key:
            _CATEGORY_CACHE[key] = (now + _CATEGORY_CACHE_TTL, rows)
        return rows

    async def list_by_ids(self, category_ids: list[int]) -> list[dict[str, Any]]:
        if not category_ids:
            return []
        target = {int(cid) for cid in category_ids}
        all_rows = await self.list_all()
        return [r for r in all_rows if int(r["id"]) in target]

    async def get_by_id(self, category_id: int, *, bypass_cache: bool = False) -> dict[str, Any] | None:
        cid = int(category_id)
        if bypass_cache and self._cache_key():
            return await self._db.select_one(
                "categories",
                columns="id,name,description,is_active",
                filters={"id": f"eq.{cid}"},
            )
        for r in await self.list_all():
            if int(r["id"]) == cid:
                return r
        return None

    async def list_all_map(self) -> dict[int, dict[str, Any]]:
        rows = await self.list_all()
        return {int(r["id"]): r for r in rows}

    async def list_active(self) -> list[dict[str, Any]]:
        rows = await self.list_all()
        return [r for r in rows if r.get("is_active", True)]

    async def create_category(self, *, name: str, description: str | None) -> dict[str, Any]:
        created = await self._db.insert(
            "categories",
            {
                "name": name,
                "description": description,
                "is_active": True,
            },
        )
        self._invalidate_cache()
        return created

    async def update_category(
        self,
        category_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = await self._db.update(
            "categories",
            filters={"id": f"eq.{int(category_id)}"},
            payload=payload,
        )
        self._invalidate_cache()
        return rows[0] if rows else None


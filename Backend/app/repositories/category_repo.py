"""Repository for public.categories table."""

import time
from typing import Any
from app.core.supabase import SupabaseGateway

_CATEGORY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_BUILDINGS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_ROOMS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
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

    # ── Buildings & Rooms (Admin-Managed Campus Locations) ──────────────────

    def _invalidate_location_cache(self) -> None:
        key = self._cache_key()
        if key:
            _BUILDINGS_CACHE.pop(key, None)
            _ROOMS_CACHE.pop(key, None)

    async def list_buildings(self) -> list[dict[str, Any]]:
        key = self._cache_key()
        now = time.monotonic()
        if key:
            cached = _BUILDINGS_CACHE.get(key)
            if cached and cached[0] > now:
                return [dict(r) for r in cached[1]]
        rows = await self._db.select(
            "buildings",
            columns="id,name,code,is_active,created_at",
            order="name.asc",
        )
        if key:
            _BUILDINGS_CACHE[key] = (now + _CATEGORY_CACHE_TTL, rows)
        return rows

    async def get_building_by_id(self, building_id: int) -> dict[str, Any] | None:
        bid = int(building_id)
        for r in await self.list_buildings():
            if int(r["id"]) == bid:
                return r
        return None

    async def create_building(self, *, name: str, code: str | None) -> dict[str, Any]:
        created = await self._db.insert(
            "buildings",
            {"name": name, "code": code, "is_active": True},
        )
        self._invalidate_location_cache()
        return created

    async def update_building(self, building_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "buildings",
            filters={"id": f"eq.{int(building_id)}"},
            payload=payload,
        )
        self._invalidate_location_cache()
        return rows[0] if rows else None

    async def delete_building(self, building_id: int) -> None:
        bid = int(building_id)
        await self._db.delete("rooms", filters={"building_id": f"eq.{bid}"})
        await self._db.delete("buildings", filters={"id": f"eq.{bid}"})
        self._invalidate_location_cache()

    async def list_rooms(self, *, building_id: int | None = None) -> list[dict[str, Any]]:
        key = self._cache_key()
        now = time.monotonic()
        rows: list[dict[str, Any]] | None = None
        if key:
            cached = _ROOMS_CACHE.get(key)
            if cached and cached[0] > now:
                rows = [dict(r) for r in cached[1]]
        if rows is None:
            rows = await self._db.select(
                "rooms",
                columns="id,building_id,name,is_active,created_at",
                order="name.asc",
            )
            if key:
                _ROOMS_CACHE[key] = (now + _CATEGORY_CACHE_TTL, rows)
        if building_id is not None:
            bid = int(building_id)
            return [r for r in rows if int(r["building_id"]) == bid]
        return rows

    async def get_room_by_id(self, room_id: int) -> dict[str, Any] | None:
        rid = int(room_id)
        for r in await self.list_rooms():
            if int(r["id"]) == rid:
                return r
        return None

    async def create_room(self, *, building_id: int, name: str) -> dict[str, Any]:
        created = await self._db.insert(
            "rooms",
            {"building_id": int(building_id), "name": name, "is_active": True},
        )
        self._invalidate_location_cache()
        return created

    async def create_rooms_bulk(self, *, building_id: int, names: list[str]) -> list[dict[str, Any]]:
        bid = int(building_id)
        payloads = [{"building_id": bid, "name": n, "is_active": True} for n in names]
        created = await self._db.insert_many("rooms", payloads)
        self._invalidate_location_cache()
        return created

    async def update_room(self, room_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._db.update(
            "rooms",
            filters={"id": f"eq.{int(room_id)}"},
            payload=payload,
        )
        self._invalidate_location_cache()
        return rows[0] if rows else None

    async def delete_room(self, room_id: int) -> None:
        await self._db.delete("rooms", filters={"id": f"eq.{int(room_id)}"})
        self._invalidate_location_cache()


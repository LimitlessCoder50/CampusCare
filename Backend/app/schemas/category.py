"""Problem category and campus location response schemas."""

from pydantic import BaseModel, Field


class CategoryResponse(BaseModel):
    id: int
    name: str
    description: str | None = None
    is_active: bool = True


class RoomItem(BaseModel):
    id: int
    building_id: int
    name: str
    is_active: bool = True
    created_at: str | None = None


class BuildingItem(BaseModel):
    id: int
    name: str
    code: str | None = None
    is_active: bool = True
    created_at: str | None = None
    rooms: list[RoomItem] = Field(default_factory=list)


class LocationAssetItem(BaseModel):
    id: str
    asset_tag: str
    name: str
    building: str | None = None
    room: str | None = None
    category_id: int


class LocationsLookupResponse(BaseModel):
    buildings: list[BuildingItem] = Field(default_factory=list)
    assets: list[LocationAssetItem] = Field(default_factory=list)


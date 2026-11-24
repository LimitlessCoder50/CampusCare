"""Problem category response schemas."""

from pydantic import BaseModel


class CategoryResponse(BaseModel):
    id: int
    name: str
    description: str | None = None
    is_active: bool = True


from __future__ import annotations

from pydantic import BaseModel, Field


class SearchParams(BaseModel):
    query: str = Field(..., description="Search query")
    page: int = Field(1, ge=1)
    size: int = Field(30, ge=1, le=100)


class Listing(BaseModel):
    id: str
    title: str
    price: str | None = None
    url: str | None = None

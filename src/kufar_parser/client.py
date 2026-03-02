from __future__ import annotations

import asyncio
from typing import Iterable

import httpx

from .models import Listing, SearchParams


class KufarClient:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def _fetch_page(self, client: httpx.AsyncClient, params: SearchParams) -> list[Listing]:
        # Placeholder endpoint path; update once actual API endpoints are chosen.
        url = f"{self.base_url}/search"
        resp = await client.get(url, params=params.model_dump())
        resp.raise_for_status()
        data = resp.json()

        # Expecting items list in response; adjust mapping later.
        items = data.get("items", []) if isinstance(data, dict) else []
        listings: list[Listing] = []
        for item in items:
            listing = Listing(
                id=str(item.get("id")),
                title=str(item.get("title", "")),
                price=item.get("price"),
                url=item.get("url"),
            )
            listings.append(listing)
        return listings

    async def search(self, params: SearchParams, pages: int = 1) -> list[Listing]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            tasks = []
            for page in range(params.page, params.page + pages):
                page_params = params.model_copy(update={"page": page})
                tasks.append(self._fetch_page(client, page_params))
            results = await asyncio.gather(*tasks)

        # Flatten list of lists
        flattened: list[Listing] = []
        for chunk in results:
            flattened.extend(chunk)
        return flattened

    async def search_many(self, params_list: Iterable[SearchParams], pages: int = 1) -> list[Listing]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            tasks = []
            for params in params_list:
                for page in range(params.page, params.page + pages):
                    page_params = params.model_copy(update={"page": page})
                    tasks.append(self._fetch_page(client, page_params))
            results = await asyncio.gather(*tasks)

        flattened: list[Listing] = []
        for chunk in results:
            flattened.extend(chunk)
        return flattened

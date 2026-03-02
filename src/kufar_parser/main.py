from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv

from .client import KufarClient
from .models import SearchParams


def _get_env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None:
        return default
    return value


def main() -> None:
    load_dotenv()
    base_url = _get_env("KUFAR_BASE_URL", "https://example.com")
    query = _get_env("KUFAR_QUERY", "apartment")
    pages = int(_get_env("KUFAR_PAGES", "1") or "1")

    client = KufarClient(base_url=base_url)
    params = SearchParams(query=query)

    listings = asyncio.run(client.search(params, pages=pages))
    for item in listings:
        print(f"{item.id} | {item.title} | {item.price} | {item.url}")


if __name__ == "__main__":
    main()

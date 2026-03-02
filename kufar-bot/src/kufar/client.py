# src/kufar/client.py
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, Optional

import httpx

LOGGER = logging.getLogger("kufar")

SEARCH_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
MAP_URL = "https://api.kufar.by/search-api/v2/search/map/over"
IMAGE_BASE_URL = "https://rms4.kufar.by/v1/gallery/adim1/adim1"


def _next_page_token(data: dict) -> Optional[str]:
    """Extract cursor token for the next page from search response."""
    pages = (data or {}).get("pagination", {}).get("pages") or []
    for p in pages:
        if isinstance(p, dict) and p.get("label") == "next":
            token = p.get("token")
            if token:
                return token
    return None


def normalize_rms_input(rms_input: str | None) -> str | None:
    """Normalize user-friendly rms input to API format.

    Examples:
      "1" -> "v.or:1"
      "1,2" -> "v.or:1,2"
      "1-3" or "1..3" -> "v.range:1-3"
    """
    if rms_input is None:
        return None
    cleaned = rms_input.strip()
    if not cleaned:
        return None
    if "v.or" in cleaned or "v.range" in cleaned:
        return cleaned

    cleaned = cleaned.replace(" ", "")
    if "," in cleaned:
        return f"v.or:{cleaned}"
    if ".." in cleaned:
        cleaned = cleaned.replace("..", "-")
    if "-" in cleaned:
        return f"v.range:{cleaned}"
    return f"v.or:{cleaned}"


def build_image_url(path: str) -> str:
    """Build a full image URL from a path or return the URL unchanged."""
    if path.startswith("http://") or path.startswith("https://"):
        return path
    safe_path = path.lstrip("/")
    return f"{IMAGE_BASE_URL}/{safe_path}"


class KufarClient:
    """Async client wrapper for Kufar endpoints."""

    def __init__(self, timeout: float = 10, max_retries: int = 3, user_agent: Optional[str] = None) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.user_agent = user_agent or (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0 Safari/537.36"
        )
        self._detail_cache: dict[int, tuple[dict, float]] = {}
        self._cache_ttl = 300  # 5 минут в секундах

    async def _request_json(self, client: httpx.AsyncClient, url: str, params: dict) -> dict:
        """GET JSON with retry/backoff on transient errors."""
        backoff_base = 1.0  # 1 секунда базовая задержка для соответствия backoff_delay = 2 ** attempt
        for attempt in range(1, self.max_retries + 2):
            try:
                LOGGER.info(
                    "request",
                    extra={"event": "request", "url": url, "params": params, "attempt": attempt},
                )
                response = await client.get(url, params=params)
                if response.status_code == 422:
                    LOGGER.error(
                        "request_unprocessable",
                        extra={
                            "event": "request_unprocessable",
                            "url": url,
                            "params": params,
                            "status_code": response.status_code,
                            "error": response.text,
                        },
                    )
                    response.raise_for_status()
                if response.status_code in {429, 500, 502, 503}:
                    raise httpx.HTTPStatusError("retryable status", request=response.request, response=response)
                response.raise_for_status()
                return response.json()
            except (httpx.RequestError, httpx.HTTPStatusError) as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                # Для 429 ошибок логируем как WARNING с дополнительной информацией
                log_level = LOGGER.warning
                if status_code == 429:
                    log_level = LOGGER.warning
                log_level(
                    "request_failed",
                    extra={
                        "event": "request_failed",
                        "url": url,
                        "params": params,
                        "attempt": attempt,
                        "status_code": status_code,
                        "error": str(exc),
                    },
                )
                if attempt > self.max_retries:
                    raise
                await asyncio.sleep(backoff_base * (2 ** (attempt - 1)))
        return {}

    async def search(
        self,
        location_id: Optional[str] = None,
        page: int = 1,
        size: int = 30,
        rms: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Search rendered-paginated endpoint and return raw JSON.

        API uses cursor-based pagination (no 'from'/'page' params). Page 1 = no cursor;
        page 2+ = cursor from previous response (effective offset (page-1)*size).
        """
        base_params = {
            "cat": 1010,
            "typ": "sell",
            "lang": "ru",
            "cur": "USD",
            "size": size,
        }
        if location_id and location_id.strip():
            base_params["rgn"] = location_id.strip()
        base_params.update(kwargs)

        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": self.user_agent}) as client:
            cursor: Optional[str] = None
            for p in range(1, page):
                params = dict(base_params)
                if cursor is not None:
                    params["cursor"] = cursor
                data = await self._request_json(client, SEARCH_URL, params)
                cursor = _next_page_token(data)
                if cursor is None:
                    return data
            params = dict(base_params)
            if cursor is not None:
                params["cursor"] = cursor
            return await self._request_json(client, SEARCH_URL, params)

    async def map_search(
        self,
        location_id: Optional[str] = None,
        rms: Optional[str] = None,
        size: int = 900,
        **kwargs,
    ) -> Dict[str, Any]:
        """Call map/over endpoint and return raw JSON."""
        params = {
            "cat": 1010,
            "typ": "sell",
            "lang": "ru",
            "cur": "USD",
            "size": size,
        }
        if location_id and location_id.strip():
            params["rgn"] = location_id.strip()
        normalized_rms = normalize_rms_input(rms)
        if normalized_rms:
            params["rms"] = normalized_rms
        params.update(kwargs)

        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": self.user_agent}) as client:
            return await self._request_json(client, MAP_URL, params)

    async def fetch_map_ids(self, gbx: str) -> set[int]:
        """Fetch ad IDs from map/over endpoint using GBX parameter.

        Args:
            gbx: GBX polygon string (e.g., "53.123,27.456,53.789,27.012").
                Can be plain coordinates or prefixed with "b:" (bbox) or "p:" (polygon).
                If no prefix is given, "b:" is added automatically.

        Returns:
            Set of ad IDs (field "i" from response).

        Raises:
            httpx.RequestError: On network or timeout errors.
            httpx.HTTPStatusError: On non‑2xx HTTP responses.
        """
        # Ensure GBX has a prefix (default b: for bounding box)
        if gbx and ":" not in gbx:
            gbx = f"b:{gbx}"
        params = {
            "cat": 1010,
            "typ": "sell",
            "lang": "ru",
            "cur": "USD",
            "gbx": gbx,
            "size": 900,
        }
        headers = {"User-Agent": self.user_agent, "Referer": "https://re.kufar.by/"}
        async with httpx.AsyncClient(timeout=self.timeout, headers=headers) as client:
            try:
                LOGGER.info(
                    "fetch_map_ids",
                    extra={"event": "fetch_map_ids", "gbx": gbx, "params": params},
                )
                data = await self._request_json(client, MAP_URL, params)
            except (httpx.RequestError, httpx.HTTPStatusError) as exc:
                LOGGER.error(
                    "fetch_map_ids_failed",
                    extra={
                        "event": "fetch_map_ids_failed",
                        "gbx": gbx,
                        "error": str(exc),
                    },
                )
                raise

        ads = data.get("ads") or []
        ids = set()
        for ad in ads:
            if isinstance(ad, dict):
                ad_id = ad.get("i")
                if isinstance(ad_id, int):
                    ids.add(ad_id)
        LOGGER.info(
            "fetch_map_ids_result",
            extra={"event": "fetch_map_ids_result", "gbx": gbx, "count": len(ids)},
        )
        return ids

    async def fetch_ad_detail(self, ad_id: int) -> dict:
        """Fetch ad detail by ad_id from HTML page with retry and exponential backoff for 429 errors.

        Args:
            ad_id: Kufar ad identifier.

        Returns:
            Dictionary with keys:
                - ad_id: int (same as input)
                - list_time: datetime (UTC) or None if missing
                - title: str or None
                - price: str or None
                - url: str (full URL to ad)

        Raises:
            httpx.RequestError: On network or timeout errors after max retries.
            httpx.HTTPStatusError: On non‑2xx HTTP responses after max retries.
            ValueError: If HTML parsing fails.
        """
        # Проверка кэша
        now = time.time()
        cached = self._detail_cache.get(ad_id)
        if cached:
            data, timestamp = cached
            if now - timestamp < self._cache_ttl:
                LOGGER.info(
                    "fetch_ad_detail_cache_hit",
                    extra={"event": "fetch_ad_detail_cache_hit", "ad_id": ad_id},
                )
                return data
            else:
                # Удаляем устаревшую запись
                del self._detail_cache[ad_id]

        url = f"https://re.kufar.by/vi/{ad_id}"
        headers = {"User-Agent": self.user_agent, "Referer": "https://re.kufar.by/"}
        
        for attempt in range(1, self.max_retries + 2):
            try:
                LOGGER.info(
                    "fetch_ad_detail_request",
                    extra={"event": "fetch_ad_detail_request", "ad_id": ad_id, "url": url, "attempt": attempt},
                )
                async with httpx.AsyncClient(timeout=self.timeout, headers=headers, follow_redirects=True) as client:
                    response = await client.get(url)
                    response.raise_for_status()
                    html_text = response.text
                # Если запрос успешен, выходим из цикла retry
                break
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response else None
                # Для 429 ошибок применяем экспоненциальный backoff и логируем как WARNING
                if status_code == 429:
                    backoff_delay = 2 ** attempt  # 1, 2, 4, 8 секунд
                    LOGGER.warning(
                        "fetch_ad_detail_rate_limited",
                        extra={
                            "event": "fetch_ad_detail_rate_limited",
                            "ad_id": ad_id,
                            "attempt": attempt,
                            "status_code": 429,
                            "retry_after": backoff_delay,
                        },
                    )
                    if attempt > self.max_retries:
                        LOGGER.error(
                            "fetch_ad_detail_failed_after_retries",
                            extra={"event": "fetch_ad_detail_failed_after_retries", "ad_id": ad_id, "error": str(exc)},
                        )
                        raise
                    await asyncio.sleep(backoff_delay)
                    continue
                # Для других HTTP ошибок логируем как ERROR и прерываем
                LOGGER.error(
                    "fetch_ad_detail_failed",
                    extra={"event": "fetch_ad_detail_failed", "ad_id": ad_id, "error": str(exc)},
                )
                raise
            except httpx.RequestError as exc:
                # Сетевые ошибки, таймауты - также retry
                LOGGER.warning(
                    "fetch_ad_detail_network_error",
                    extra={
                        "event": "fetch_ad_detail_network_error",
                        "ad_id": ad_id,
                        "attempt": attempt,
                        "error": str(exc),
                    },
                )
                if attempt > self.max_retries:
                    LOGGER.error(
                        "fetch_ad_detail_failed_after_retries",
                        extra={"event": "fetch_ad_detail_failed_after_retries", "ad_id": ad_id, "error": str(exc)},
                    )
                    raise
                backoff_delay = 2 ** attempt
                await asyncio.sleep(backoff_delay)
                continue

        # Try to extract __NEXT_DATA__ JSON
        list_time = None
        title = None
        price = None
        for script_body in _iter_script_bodies(html_text):
            if "__NEXT_DATA__" not in script_body:
                continue
            data = _extract_json_from_script(script_body)
            if not isinstance(data, dict):
                continue
            # Extract list_time
            list_time = _extract_list_time_from_data(data)
            # Extract title and price from adView data
            ad_data = _extract_ad_view(data)
            if ad_data:
                title = ad_data.get("title")
                price = ad_data.get("price")
                break

        if list_time is None:
            LOGGER.warning(
                "list_time_missing",
                extra={"event": "list_time_missing", "ad_id": ad_id},
            )
            # Fallback to meta tags
            title = title or _meta_content(html_text, "og:title")
            price = price or None  # price from meta not available

        # Convert list_time string to datetime
        from datetime import datetime
        dt = None
        if list_time:
            try:
                dt = datetime.fromisoformat(list_time.replace("Z", "+00:00"))
            except ValueError:
                LOGGER.warning(
                    "list_time_parse_error",
                    extra={"event": "list_time_parse_error", "ad_id": ad_id, "list_time": list_time},
                )

        LOGGER.info(
            "fetch_ad_detail_result",
            extra={"event": "fetch_ad_detail_result", "ad_id": ad_id, "has_list_time": list_time is not None},
        )
        result = {
            "ad_id": ad_id,
            "list_time": dt,
            "title": title,
            "price": price,
            "url": url,
        }
        # Сохраняем в кэш
        self._detail_cache[ad_id] = (result, time.time())
        LOGGER.debug(
            "fetch_ad_detail_cached",
            extra={"event": "fetch_ad_detail_cached", "ad_id": ad_id},
        )
        return result

    async def fetch_detail(self, ad_url: str) -> Dict[str, Any]:
        """Fetch ad detail HTML and extract embedded JSON state."""
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": self.user_agent}) as client:
            response = await client.get(ad_url)
            response.raise_for_status()
            html_text = response.text

        detail = _parse_detail_from_html(html_text)
        if detail:
            return detail

        # Fallback: basic meta tags if embedded JSON is missing.
        title = _meta_content(html_text, "og:title")
        image = _meta_content(html_text, "og:image")
        return {
            "id": None,
            "title": title,
            "price": None,
            "address": None,
            "images_gallery": [image] if image else [],
            "phones": None,
            "coords": None,
        }


def parse_map_ads(raw_json: dict) -> dict:
    """Parse compact map/over JSON into mapping keyed by ad_id."""
    ads = []
    if isinstance(raw_json, dict):
        candidate = raw_json.get("ads") or raw_json.get("items") or raw_json.get("results")
        if isinstance(candidate, list):
            ads = candidate
    mapping: dict[str, dict] = {}
    for entry in ads:
        if not isinstance(entry, dict):
            continue
        ad_id = entry.get("ad_id") or entry.get("id") or entry.get("i")
        if ad_id is None:
            continue
        coords = entry.get("coords") or entry.get("c")
        price = entry.get("price") or entry.get("p")
        mapping[str(ad_id)] = {"coords": coords, "price": price}
    return mapping


def _meta_content(html_text: str, prop: str) -> str | None:
    pattern = rf"<meta[^>]+property=[\"']{re.escape(prop)}[\"'][^>]+content=[\"']([^\"']+)[\"']"
    match = re.search(pattern, html_text, re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip()


def _parse_detail_from_html(html_text: str) -> Dict[str, Any] | None:
    for script_body in _iter_script_bodies(html_text):
        if "initialState" not in script_body and "adView" not in script_body:
            continue
        data = _extract_json_from_script(script_body)
        if not isinstance(data, dict):
            continue
        ad_data = _extract_ad_view(data)
        if ad_data:
            return _normalize_ad_data(ad_data)
    return None


def _iter_script_bodies(html_text: str) -> list[str]:
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html_text, re.DOTALL | re.IGNORECASE)
    return [script.strip() for script in scripts if script.strip()]


def _extract_json_from_script(script_text: str) -> Dict[str, Any] | None:
    text = script_text.strip()
    if not text:
        return None
    # Try direct JSON first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Extract JSON object by brace matching
    in_string = False
    escape = False
    depth = 0
    start = None
    for idx, ch in enumerate(text):
        if ch == "\\" and in_string:
            escape = not escape
            continue
        if ch == '"' and not escape:
            in_string = not in_string
        escape = False
        if in_string:
            continue
        if ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                candidate = text[start : idx + 1]
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    return None
    return None


def _extract_ad_view(data: Dict[str, Any]) -> Dict[str, Any] | None:
    initial_state = data.get("initialState") if isinstance(data, dict) else None
    if isinstance(initial_state, dict):
        ad_view = initial_state.get("adView")
        if isinstance(ad_view, dict):
            ad_data = ad_view.get("data")
            if isinstance(ad_data, dict):
                return ad_data
    if "adView" in data and isinstance(data["adView"], dict):
        ad_data = data["adView"].get("data")
        if isinstance(ad_data, dict):
            return ad_data
    return None


def _extract_list_time_from_data(data: Dict[str, Any]) -> str | None:
    """Extract list_time from __NEXT_DATA__ JSON.

    Path: .props.initialState.adView.data.initial.list_time
    """
    try:
        initial_state = data.get("props", {}).get("initialState", {})
        ad_view = initial_state.get("adView", {})
        ad_data = ad_view.get("data", {})
        initial = ad_data.get("initial", {})
        list_time = initial.get("list_time")
        if isinstance(list_time, str):
            return list_time
    except (AttributeError, KeyError):
        pass
    return None


def _normalize_ad_data(ad_data: Dict[str, Any]) -> Dict[str, Any]:
    images = ad_data.get("images") or {}
    gallery = images.get("gallery") if isinstance(images, dict) else None
    images_gallery: list[str] = []
    if isinstance(gallery, list):
        for item in gallery:
            if isinstance(item, str):
                images_gallery.append(build_image_url(item))
            elif isinstance(item, dict):
                path = item.get("path") or item.get("p")
                if path:
                    images_gallery.append(build_image_url(str(path)))
    return {
        "id": ad_data.get("id"),
        "title": ad_data.get("title"),
        "price": ad_data.get("price"),
        "address": ad_data.get("address"),
        "images_gallery": images_gallery,
        "phones": ad_data.get("phones"),
        "coords": ad_data.get("coords"),
    }

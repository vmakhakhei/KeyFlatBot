# src/kufar/parser.py
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Set, TYPE_CHECKING

if TYPE_CHECKING:
    from .client import KufarClient

LOGGER = logging.getLogger("kufar")


def parse_list_ads(raw_json: Any) -> List[Dict[str, Any]]:
    """Parse search endpoint JSON into a list of canonical ad dicts."""
    ads = _extract_ads_list(raw_json)
    results: List[Dict[str, Any]] = []

    for entry in ads:
        if not isinstance(entry, dict):
            continue

        ad_id = entry.get("ad_id") or entry.get("id") or entry.get("i")
        title = entry.get("subject") or entry.get("title") or entry.get("t")
        link = entry.get("ad_link") or entry.get("link") or entry.get("url") or entry.get("l")
        price_raw = entry.get("price") or entry.get("p") or entry.get("price_raw")
        price_num = (
            format_price(entry.get("price_byn"))
            or format_price(entry.get("price_usd"))
            or format_price(entry.get("p"))
            or format_price(price_raw)
        )
        list_time = entry.get("list_time") or entry.get("lt") or entry.get("time")
        coords = entry.get("coords") or entry.get("c")

        images_paths: List[str] = []
        images = entry.get("images") or entry.get("imgs") or entry.get("gallery")
        if isinstance(images, list):
            for item in images:
                if isinstance(item, dict):
                    path = item.get("path") or item.get("p")
                    if path:
                        images_paths.append(path)
                elif isinstance(item, str):
                    images_paths.append(item)

        results.append(
            {
                "site": "kufar",
                "ad_id": str(ad_id) if ad_id is not None else None,
                "ad_link": link,
                "subject": title,
                "price_raw": price_raw,
                "price_num": price_num,
                "images_paths": images_paths,
                "list_time": list_time,
                "coords": coords,
            }
        )

    return results


def format_price(value: Any) -> Optional[int]:
    """Normalize a price string or number into int (or None)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        digits = re.sub(r"\D+", "", value)
        if not digits:
            return None
        return int(digits)
    return None


def parse_detail_from_html(html_text: str) -> Dict[str, Any]:
    """Extract detail JSON from ad HTML and return canonical dict."""
    for script_body in _iter_script_bodies(html_text):
        if "initialState" not in script_body and "adView" not in script_body:
            continue
        data = _extract_json_from_script(script_body)
        if not isinstance(data, dict):
            continue
        ad_data = _extract_ad_view(data)
        if ad_data:
            return _normalize_ad_data(ad_data)

    LOGGER.warning(
        "detail_json_not_found",
        extra={"event": "detail_json_not_found", "error": "CHECK HAR if structure changes"},
    )
    return {
        "id": None,
        "title": None,
        "price": None,
        "address": None,
        "images_gallery": [],
        "phones": None,
        "coords": None,
    }


def parse_rooms_input(s: str) -> Set[int]:
    """Parse room filters like '1', '1,2', '1-3', '1..3', '1 2' into a set.

    Examples:
      parse_rooms_input("1,2") -> {1, 2}
      parse_rooms_input("1-3") -> {1, 2, 3}
    """
    cleaned = s.strip()
    if not cleaned:
        return set()
    cleaned = cleaned.replace(",", " ").replace("..", "-")
    tokens = [t for t in re.split(r"\s+", cleaned) if t]
    result: Set[int] = set()
    for token in tokens:
        token = token.replace(" ", "")
        if "-" in token:
            parts = token.split("-", 1)
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                start, end = int(parts[0]), int(parts[1])
                if start <= end:
                    result.update(range(start, end + 1))
                else:
                    result.update(range(end, start + 1))
            continue
        if token.isdigit():
            result.add(int(token))
    return result


def detect_rooms_in_text(text: str) -> Set[int]:
    """Detect room counts in text using RU/EN patterns."""
    if not text:
        return set()
    t = text.lower()
    found: Set[int] = set()

    patterns = [
        r"(\d)\s*[-]?\s*[кk]\b",
        r"(\d)\s*[-]?\s*комн",
        r"(\d)\s*[-]?\s*комнат",
        r"(\d)\s*bed\b",
        r"(\d)\s*bedroom\b",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, t):
            if isinstance(match, tuple):
                match = match[0]
            if str(match).isdigit():
                found.add(int(match))

    word_map = {
        "однокомнат": 1,
        "двухкомнат": 2,
        "трехкомнат": 3,
        "трёхкомнат": 3,
        "четырехкомнат": 4,
        "четырёхкомнат": 4,
        "пятикомнат": 5,
    }
    for word, value in word_map.items():
        if word in t:
            found.add(value)

    return found


def filter_ads_by_rooms(
    ads: List[Dict[str, Any]],
    rooms: Set[int],
    fetch_detail: bool = False,
    client: Optional["KufarClient"] = None,
    keep_on_ambiguous: bool = False,
) -> List[Dict[str, Any]]:
    """Filter ads by room count using subject, attributes, or optional detail fetch."""
    if not rooms:
        return ads
    filtered: List[Dict[str, Any]] = []

    for ad in ads:
        ad_id = ad.get("ad_id")
        matched_by = None
        detected_rooms: Set[int] = set()

        subject = ad.get("subject") or ""
        detected_rooms = detect_rooms_in_text(subject)
        if detected_rooms & rooms:
            matched_by = "subject"
            filtered.append(ad)
            LOGGER.info(
                "filter_result",
                extra={"ad_id": ad_id, "matched_by": matched_by, "rooms": sorted(detected_rooms)},
            )
            continue

        # Check known numeric keys
        room_value = ad.get("rooms")
        if room_value is None and isinstance(ad.get("attributes"), dict):
            room_value = ad["attributes"].get("rooms")
        if room_value is not None:
            detected_rooms = parse_rooms_input(str(room_value))
            if detected_rooms & rooms:
                matched_by = "fields"
                filtered.append(ad)
                LOGGER.info(
                    "filter_result",
                    extra={"ad_id": ad_id, "matched_by": matched_by, "rooms": sorted(detected_rooms)},
                )
                continue

        # Optional detail fetch
        if fetch_detail and client and ad.get("ad_link"):
            try:
                detail = _run_async(client.fetch_detail(ad["ad_link"]))
            except Exception:
                detail = {}
            text_parts = [
                str(detail.get("title") or ""),
                str(detail.get("description") or ""),
            ]
            detected_rooms = detect_rooms_in_text(" ".join(text_parts))
            detail_rooms = detail.get("rooms")
            if detail_rooms is not None:
                detected_rooms |= parse_rooms_input(str(detail_rooms))
            if detected_rooms & rooms:
                matched_by = "detail"
                filtered.append(ad)
                LOGGER.info(
                    "filter_result",
                    extra={"ad_id": ad_id, "matched_by": matched_by, "rooms": sorted(detected_rooms)},
                )
                continue

        if keep_on_ambiguous:
            matched_by = "ambiguous"
            filtered.append(ad)

        LOGGER.info(
            "filter_result",
            extra={"ad_id": ad_id, "matched_by": matched_by, "rooms": sorted(detected_rooms)},
        )

    return filtered


def _run_async(coro):
    return asyncio.run(coro)


def _extract_ads_list(raw_json: Any) -> list:
    if isinstance(raw_json, list):
        return raw_json
    if isinstance(raw_json, dict):
        for key in ("ads", "items", "results"):
            if isinstance(raw_json.get(key), list):
                return raw_json[key]
    return []


def _iter_script_bodies(html_text: str) -> List[str]:
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html_text, re.DOTALL | re.IGNORECASE)
    return [script.strip() for script in scripts if script.strip()]


def _extract_json_from_script(script_text: str) -> Dict[str, Any] | None:
    text = script_text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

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


def _normalize_ad_data(ad_data: Dict[str, Any]) -> Dict[str, Any]:
    images = ad_data.get("images") or {}
    gallery = images.get("gallery") if isinstance(images, dict) else None
    images_gallery: List[str] = []
    if isinstance(gallery, list):
        for item in gallery:
            if isinstance(item, str):
                images_gallery.append(item)
            elif isinstance(item, dict):
                path = item.get("path") or item.get("p")
                if path:
                    images_gallery.append(str(path))
    return {
        "id": ad_data.get("id"),
        "title": ad_data.get("title"),
        "price": ad_data.get("price"),
        "address": ad_data.get("address"),
        "images_gallery": images_gallery,
        "phones": ad_data.get("phones"),
        "coords": ad_data.get("coords"),
    }

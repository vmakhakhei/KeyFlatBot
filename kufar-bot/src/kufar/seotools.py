from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

import httpx

LOCATIONS_URL = "https://api.kufar.by/yandex-geocoder/static/regions"


def _candidate_locations_paths() -> list[Path]:
    here = Path(__file__).resolve()
    return [
        Path.cwd() / "locations.json",
        here.parents[2] / "locations.json",  # .../kufar-bot/locations.json
        here.parents[3] / "locations.json",  # .../KeyFlatNew/locations.json
    ]


def resolve_locations_path(path: str | None, must_exist: bool = True) -> Path:
    if path:
        candidate = Path(path)
        if not must_exist or candidate.exists():
            return candidate

    env_path = os.getenv("KUFAR_LOCATIONS_PATH")
    if env_path:
        candidate = Path(env_path)
        if not must_exist or candidate.exists():
            return candidate

    candidates = _candidate_locations_paths()
    if must_exist:
        for candidate in candidates:
            if candidate.exists():
                return candidate
        raise FileNotFoundError("locations.json not found. Set KUFAR_LOCATIONS_PATH or place file in project root.")
    return candidates[0]


def should_refresh_locations(path: Path, max_age_days: int = 30) -> bool:
    if not path.exists():
        return True
    max_age_seconds = max_age_days * 24 * 60 * 60
    age_seconds = time() - path.stat().st_mtime
    return age_seconds >= max_age_seconds


def _build_location_map(items: list[dict]) -> dict[str, str]:
    location_map: dict[str, str] = {}
    for location in items:
        if location.get("type") == "country":
            continue
        name = (location.get("labels", {}).get("ru") or "").strip().lower()
        location_id = str(location.get("id") or "").strip()
        if name and location_id:
            location_map[name] = location_id
    return location_map


async def refresh_locations_file(path: Path, timeout: float = 20) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(LOCATIONS_URL)
        response.raise_for_status()
        data = response.json()
    location_map = _build_location_map(data)

    # Atomic replace to avoid partial writes.
    with NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent), delete=False) as tmp:
        json.dump(location_map, tmp, ensure_ascii=False, indent=4)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)
    return len(location_map)


class SeoTools:
    """Resolve location names to Kufar location IDs from local JSON."""

    def __init__(self, path: str | None = None) -> None:
        resolved_path = self._resolve_locations_path(path)
        with resolved_path.open("r", encoding="utf-8") as f:
            self.locations: dict[str, str] = json.load(f)
        # Create reverse mapping for ID -> name lookup
        self._reverse_locations: dict[str, str] = {}
        for name, loc_id in self.locations.items():
            self._reverse_locations[loc_id] = name

    def resolve_id(self, city_name: str) -> str | None:
        if not city_name:
            return None
        return self.locations.get(city_name.lower().strip())

    def resolve_name(self, location_id: str) -> str | None:
        """Get human-readable location name by ID."""
        if not location_id:
            return None
        return self._reverse_locations.get(str(location_id).strip())

    @staticmethod
    def _resolve_locations_path(path: str | None) -> Path:
        return resolve_locations_path(path, must_exist=True)


def title_case_ru(s: str) -> str:
    """Title case for Russian text (каждое слово с заглавной буквы)."""
    return " ".join(word.capitalize() for word in s.strip().split())


def get_location_name(location_id: str) -> str:
    """
    Вернуть человекочитаемое название локации по id.
    Источник: data/locations.json или вызов существующего API.
    Название возвращается в Title Case (каждое слово с заглавной буквы).
    """
    resolver = SeoTools()
    name = resolver.resolve_name(location_id)
    if not name:
        # fallback: return the ID itself
        return str(location_id)
    # Apply title case for Russian text
    return title_case_ru(name)

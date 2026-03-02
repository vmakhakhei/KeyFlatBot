import httpx
import json
import asyncio

# Актуальный эндпоинт локаций Kufar
LOCATIONS_URL = "https://api.kufar.by/yandex-geocoder/static/regions"


async def fetch_all_locations():
    async with httpx.AsyncClient() as client:
        response = await client.get(LOCATIONS_URL)
        response.raise_for_status()
        data = response.json()

        # Словарь для маппинга: {"название": "gtsy_id"}
        location_map = {}

        for location in data:
            # Пропускаем только страну, остальное (регионы/области/города/районы) сохраняем
            if location.get("type") == "country":
                continue

            name = (location.get("labels", {}).get("ru") or "").strip().lower()
            location_id = location.get("id")
            if name and location_id:
                location_map[name] = location_id

        # Сохраняем результат в файл
        with open("locations.json", "w", encoding="utf-8") as f:
            json.dump(location_map, f, ensure_ascii=False, indent=4)

        print(f"Готово! Собрано {len(location_map)} локаций.")


if __name__ == "__main__":
    asyncio.run(fetch_all_locations())

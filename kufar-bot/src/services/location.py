"""
Модуль для работы с локациями (городами) Kufar.

Предоставляет функции для получения геометки (параметр rgn) и списка городов
на основе файла locations.json через SeoTools.
"""

import logging
import os
from typing import List, Optional

from kufar.seotools import SeoTools

logger = logging.getLogger(__name__)


def get_geo_for_city(city_name: str) -> str:
    """
    Возвращает строку параметров (геометку) для подстановки в URL Kufar.

    Использует SeoTools.resolve_id(city_name) для получения location_id.
    Если город не найден, возвращает пустую строку и логирует предупреждение.

    Args:
        city_name: название города (например, "Минск")

    Returns:
        Строка вида "rgn=1000" или пустая строка в случае ошибки.
    """
    try:
        seo = SeoTools()
    except Exception as e:
        logger.warning(
            f"Не удалось инициализировать SeoTools для города '{city_name}': {e}",
            exc_info=True,
        )
        return ""

    location_id = seo.resolve_id(city_name)
    if location_id is None:
        logger.warning(f"Город '{city_name}' не найден в locations.json")
        return ""

    return f"rgn={location_id}"


def get_all_cities() -> List[str]:
    """
    Возвращает список всех доступных названий городов из locations.json.

    Возвращает отсортированный по алфавиту список названий.
    Если файл locations.json отсутствует или повреждён, возвращает пустой список.

    Returns:
        Список строк с названиями городов.
    """
    try:
        seo = SeoTools()
    except Exception as e:
        logger.error(f"Не удалось инициализировать SeoTools: {e}", exc_info=True)
        return []

    cities = list(seo.locations.keys())
    cities.sort()
    return cities


raw = os.getenv('DEFAULT_LOCATION_ID')
DEFAULT_LOCATION_ID: Optional[str] = raw if raw and raw.strip() else None
"""Конфигурируемое значение по умолчанию, если не удалось определить location_id.
Может быть установлено через переменную окружения DEFAULT_LOCATION_ID."""


async def get_location_id_for_user(user_id: int) -> Optional[str]:
    """
    Определить location_id для пользователя по приоритету:
    1. default_location_id из user_settings
    2. геолокация (last_known_lat/lon) -> город -> location_id
    3. fallback (None)
    """
    logger = logging.getLogger(__name__)

    # 1. Проверяем ручной выбор
    from storage import get_user_settings
    settings = await get_user_settings(user_id)
    default_location_id = settings.get('default_location_id')
    if default_location_id and default_location_id.strip():
        logger.info(f"Используем ручной выбор location_id для user {user_id}: {default_location_id}")
        return default_location_id.strip()

    # 2. Геолокация
    from storage import get_user_geo
    from services.geo import get_city_from_coordinates
    from kufar.seotools import SeoTools

    coords = await get_user_geo(user_id)
    if coords:
        lat, lon = coords
        city = await get_city_from_coordinates(lat, lon)
        if city:
            seo = SeoTools()
            location_id = seo.resolve_id(city)
            if location_id:
                logger.info(f"Определён город {city} по геолокации для user {user_id}, location_id: {location_id}")
                return location_id
            else:
                logger.warning(f"Город {city} не найден в locations.json для user {user_id}")
        else:
            logger.info(f"Не удалось определить город по координатам для user {user_id}")

    # 3. Fallback
    logger.info(f"Не удалось определить location_id для user {user_id}, используется fallback")
    return DEFAULT_LOCATION_ID


if __name__ == "__main__":
    # Пример использования для тестирования
    import sys

    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) > 1:
        city = sys.argv[1]
        geo = get_geo_for_city(city)
        print(f"Геометка для '{city}': {geo}")
    else:
        cities = get_all_cities()
        print(f"Всего городов: {len(cities)}")
        print("Первые 10:", cities[:10])
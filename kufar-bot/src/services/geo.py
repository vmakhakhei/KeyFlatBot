"""
Модуль для получения GBX bounding box из OSM Nominatim.
"""

import asyncio
import logging
from typing import Optional, Dict, List
import httpx
import json
import difflib
from kufar.seotools import SeoTools, title_case_ru

logger = logging.getLogger(__name__)

# Кэш в памяти для повторных запросов
_CACHE: dict[str, str] = {}
# Кэш для обратного геокодирования (координаты -> город)
_REVERSE_CACHE: dict[tuple[float, float], str] = {}


async def get_city_gbx(city_name: str) -> str:
    """
    Получить GBX bounding box для города Беларуси через OSM Nominatim.
    
    Формат GBX: "b:{lon_min},{lat_min},{lon_max},{lat_max}"
    
    Args:
        city_name: Название города (например, "Минск")
        
    Returns:
        Строка GBX bounding box
        
    Raises:
        ValueError: Если город не найден или данные некорректны
        httpx.HTTPError: При ошибках HTTP-запроса
        asyncio.TimeoutError: При превышении таймаута
    """
    # Проверка входных данных
    if not city_name or not city_name.strip():
        raise ValueError("Название города не может быть пустым")
    
    # Проверка кэша
    cache_key = city_name.lower().strip()
    if cache_key in _CACHE:
        logger.debug(f"Кэш найден для города '{city_name}'")
        return _CACHE[cache_key]
    
    # Формирование URL для поиска в Беларуси
    url = f"https://nominatim.openstreetmap.org/search?q={city_name},Belarus&format=json&limit=1"
    
    # Заголовки с User-Agent (требование OSM)
    headers = {
        "User-Agent": "KufarBot/1.0"
    }
    
    try:
        # Асинхронный HTTP-клиент с таймаутом
        async with httpx.AsyncClient(timeout=10.0) as client:
            logger.info(f"Запрос к OSM Nominatim для города '{city_name}'")
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            
            data = response.json()
            
            if not data:
                raise ValueError(f"Город '{city_name}' не найден в OSM Nominatim")
            
            # Извлечение boundingbox
            first_result = data[0]
            boundingbox = first_result.get("boundingbox")
            
            if not boundingbox or len(boundingbox) != 4:
                raise ValueError(f"Некорректный boundingbox для города '{city_name}': {boundingbox}")
            
            # boundingbox формат: [lat_min, lat_max, lon_min, lon_max]
            lat_min, lat_max, lon_min, lon_max = boundingbox
            
            # Преобразование в float для проверки
            try:
                lat_min_f = float(lat_min)
                lat_max_f = float(lat_max)
                lon_min_f = float(lon_min)
                lon_max_f = float(lon_max)
            except (ValueError, TypeError) as e:
                raise ValueError(f"Некорректные координаты в boundingbox: {boundingbox}") from e
            
            # Формирование GBX строки: b:{lon_min},{lat_min},{lon_max},{lat_max}
            gbx = f"b:{lon_min_f},{lat_min_f},{lon_max_f},{lat_max_f}"
            
            # Сохранение в кэш
            _CACHE[cache_key] = gbx
            logger.info(f"Получен GBX для города '{city_name}': {gbx}")
            
            return gbx
            
    except httpx.TimeoutException as e:
        logger.error(f"Таймаут при запросе к OSM Nominatim для города '{city_name}': {e}")
        raise asyncio.TimeoutError(f"Таймаут при запросе к OSM Nominatim") from e
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP ошибка при запросе к OSM Nominatim для города '{city_name}': {e}")
        raise
    except httpx.RequestError as e:
        logger.error(f"Ошибка сети при запросе к OSM Nominatim для города '{city_name}': {e}")
        raise
    except json.JSONDecodeError as e:
        logger.error(f"Ошибка парсинга JSON от OSM Nominatim для города '{city_name}': {e}")
        raise ValueError(f"Некорректный JSON-ответ от OSM Nominatim") from e
    except Exception as e:
        logger.error(f"Неожиданная ошибка при получении GBX для города '{city_name}': {e}")
        raise


async def get_city_from_coordinates(lat: float, lon: float) -> Optional[str]:
    """
    Определить город Беларуси по координатам с помощью OSM Nominatim.

    Использует обратное геокодирование (reverse geocoding) для получения названия
    населённого пункта, затем сравнивает его с ключами locations.json.

    Args:
        lat: широта (десятичные градусы)
        lon: долгота (десятичные градусы)

    Returns:
        Название города на русском языке (точный ключ из locations.json) или None,
        если город не найден, координаты за пределами Беларуси или произошла ошибка.
    """
    # Проверка кэша
    cache_key = (round(lat, 6), round(lon, 6))  # округление для группировки близких координат
    if cache_key in _REVERSE_CACHE:
        logger.debug(f"Кэш обратного геокодирования найден для координат {lat}, {lon}")
        return _REVERSE_CACHE[cache_key]

    url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json&accept-language=ru"
    headers = {"User-Agent": "KufarBot/1.0"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            logger.info(f"Запрос обратного геокодирования для координат {lat}, {lon}")
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            data = response.json()

        # Извлечение названия города из ответа
        address = data.get("address", {})
        city_name = (
            address.get("city")
            or address.get("town")
            or address.get("village")
            or address.get("municipality")
            or address.get("county")
        )
        if not city_name:
            logger.warning(f"Название населённого пункта не найдено в ответе Nominatim для координат {lat}, {lon}")
            _REVERSE_CACHE[cache_key] = None
            return None

        # Нормализация: приведение к нижнему регистру и удаление лишних пробелов
        city_name_normalized = city_name.strip().lower()

        # Попытка найти точное совпадение в locations.json
        seo = SeoTools()
        if seo.resolve_id(city_name_normalized) is not None:
            # Возвращаем точный ключ (как он записан в locations.json)
            exact_key = next(key for key in seo.locations if key.lower() == city_name_normalized)
            normalized_name = title_case_ru(exact_key)
            _REVERSE_CACHE[cache_key] = normalized_name
            logger.info(f"Город определён по координатам {lat}, {lon}: {normalized_name}")
            return normalized_name

        # Если точного совпадения нет, попробуем нечёткий поиск
        fuzzy_result = fuzzy_find_city(city_name_normalized)
        if fuzzy_result:
            _REVERSE_CACHE[cache_key] = fuzzy_result
            logger.info(f"Город определён через нечёткий поиск по координатам {lat}, {lon}: {fuzzy_result}")
            return fuzzy_result

        logger.warning(
            f"Название '{city_name}' (нормализовано: '{city_name_normalized}') "
            f"не соответствует ни одному городу из locations.json"
        )
        _REVERSE_CACHE[cache_key] = None
        return None

    except httpx.TimeoutException as e:
        logger.error(f"Таймаут при обратном геокодировании координат {lat}, {lon}: {e}")
        return None
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP ошибка при обратном геокодировании координат {lat}, {lon}: {e}")
        return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка сети при обратном геокодировании координат {lat}, {lon}: {e}")
        return None
    except json.JSONDecodeError as e:
        logger.error(f"Ошибка парсинга JSON при обратном геокодировании координат {lat}, {lon}: {e}")
        return None
    except Exception as e:
        logger.error(f"Неожиданная ошибка при обратном геокодировании координат {lat}, {lon}: {e}", exc_info=True)
        return None


def fuzzy_find_city(city_name: str) -> Optional[str]:
    """
    Нечёткий поиск города по названию среди ключей locations.json.

    Использует difflib.get_close_matches для поиска похожих строк.
    Порог схожести установлен на 0.6.

    Args:
        city_name: название города (в любом регистре, возможны опечатки)

    Returns:
        Название города в нормализованном регистре (каждое слово с заглавной буквы)
        или None, если совпадение не найдено.
    """
    if not city_name or not city_name.strip():
        return None

    input_normalized = city_name.strip().lower()
    seo = SeoTools()
    location_keys = list(seo.locations.keys())

    # Если есть точное совпадение (с учётом регистра) — возвращаем его
    if input_normalized in (key.lower() for key in location_keys):
        # Возвращаем оригинальный ключ (с сохранением регистра и символов)
        for key in location_keys:
            if key.lower() == input_normalized:
                return title_case_ru(key)

    # Нечёткий поиск
    matches = difflib.get_close_matches(input_normalized, [key.lower() for key in location_keys], n=1, cutoff=0.6)
    if not matches:
        return None

    matched_lower = matches[0]
    # Находим оригинальный ключ
    for key in location_keys:
        if key.lower() == matched_lower:
            return title_case_ru(key)

    # На всякий случай
    return None


def clear_cache() -> None:
    """Очистить кэш геоданных."""
    global _CACHE, _REVERSE_CACHE
    _CACHE.clear()
    _REVERSE_CACHE.clear()
    logger.debug("Кэш геоданных очищен")


def get_cache_stats() -> dict:
    """Получить статистику кэша."""
    return {
        "size": len(_CACHE),                     # обратная совместимость
        "keys": list(_CACHE.keys()),             # обратная совместимость
        "gbx_cache_size": len(_CACHE),
        "gbx_cache_keys": list(_CACHE.keys()),
        "reverse_cache_size": len(_REVERSE_CACHE),
        "reverse_cache_keys": list(_REVERSE_CACHE.keys())
    }


# Пример использования (для тестирования)
async def _example() -> None:
    """Пример использования модуля."""
    import sys
    
    # Настройка логирования для примера
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    
    cities = ["Минск", "Брест", "Гродно", "Витебск", "Гомель", "Могилев"]
    
    for city in cities:
        try:
            gbx = await get_city_gbx(city)
            print(f"{city}: {gbx}")
        except Exception as e:
            print(f"{city}: ОШИБКА - {e}")
    
    print(f"\nСтатистика кэша: {get_cache_stats()}")


if __name__ == "__main__":
    asyncio.run(_example())
"""
Модуль опроса городов на основе GBX + list_time.

Содержит класс CityPoller для фонового опроса объявлений в городе.
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional, Set, Dict, Any, List
import aiosqlite
from pathlib import Path

import httpx
from aiogram import Bot
from kufar.client import KufarClient
from services.geo import get_city_gbx
from notifier import NotifyConfig

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "db.sqlite"


class PollerRepository:
    """Репозиторий для работы с таблицами seen_ads и city_poll_state."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path

    async def get_last_poll_timestamp(self, city: str) -> Optional[datetime]:
        """Получить последний timestamp опроса для города."""
        async with aiosqlite.connect(str(self.db_path)) as db:
            cursor = await db.execute(
                "SELECT last_poll_timestamp FROM city_poll_state WHERE city = ?",
                (city,),
            )
            row = await cursor.fetchone()
            await cursor.close()
            if row and row[0]:
                # SQLite хранит timestamp как строку в формате ISO
                return datetime.fromisoformat(row[0]).replace(tzinfo=timezone.utc)
        return None

    async def update_last_poll_timestamp(self, city: str, timestamp: datetime) -> None:
        """Обновить timestamp опроса для города."""
        ts_str = timestamp.isoformat()
        async with aiosqlite.connect(str(self.db_path)) as db:
            await db.execute(
                """
                INSERT INTO city_poll_state (city, last_poll_timestamp)
                VALUES (?, ?)
                ON CONFLICT(city) DO UPDATE SET last_poll_timestamp = ?
                """,
                (city, ts_str, ts_str),
            )
            await db.commit()

    async def get_seen_ids(self, city: str) -> Set[int]:
        """Получить множество уже обработанных ID объявлений для города."""
        async with aiosqlite.connect(str(self.db_path)) as db:
            cursor = await db.execute(
                "SELECT ad_id FROM seen_ads WHERE city = ?",
                (city,),
            )
            rows = await cursor.fetchall()
            await cursor.close()
            return {row[0] for row in rows}

    async def add_seen_ad(self, city: str, ad_id: int, list_time: datetime) -> None:
        """Добавить объявление в таблицу seen_ads."""
        list_time_str = list_time.isoformat()
        async with aiosqlite.connect(str(self.db_path)) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO seen_ads (ad_id, city, list_time)
                VALUES (?, ?, ?)
                """,
                (ad_id, city, list_time_str),
            )
            await db.commit()


class DummyNotifier:
    """Заглушка для отправки уведомлений. Логирует события."""

    async def send(self, city: str, ad_id: int, ad_detail: Dict[str, Any]) -> None:
        """Логировать уведомление."""
        logger.info(
            "Уведомление отправлено",
            extra={
                "event": "notification_sent",
                "city": city,
                "ad_id": ad_id,
                "title": ad_detail.get("title"),
                "list_time": ad_detail.get("list_time"),
            },
        )


class RealNotifier:
    """Реальный notifier, использующий бота для отправки уведомлений подписанным пользователям."""

    def __init__(self, bot: Bot, config: NotifyConfig):
        self.bot = bot
        self.config = config

    async def send(self, city: str, ad_id: int, ad_detail: Dict[str, Any]) -> None:
        """Отправить уведомление всем пользователям, подписанным на город."""
        from datetime import datetime, timezone
        from storage import get_subscribers_by_location
        from notifier import _format_ad_message
        from kufar.seotools import SeoTools
        from services.location import get_location_id_for_user
        
        # Преобразуем название города в location_id
        seo = SeoTools()
        location_id = seo.resolve_id(city)
        if location_id is None:
            logger.warning(
                "Город не найден в locations.json",
                extra={"event": "city_not_found", "city": city, "ad_id": ad_id}
            )
            return
        
        subscribers = await get_subscribers_by_location(location_id)
        if not subscribers:
            logger.debug(
                "Нет подписчиков для города",
                extra={"event": "no_subscribers", "city": city, "ad_id": ad_id}
            )
            return
        
        text = _format_ad_message(ad_detail)
        for telegram_id in subscribers:
            user_location_id = await get_location_id_for_user(telegram_id)
            try:
                await self.bot.send_message(chat_id=telegram_id, text=text)
                delivery_delay = None
                list_time_str = ad_detail.get("list_time")
                if list_time_str:
                    try:
                        list_time = datetime.fromisoformat(list_time_str.replace('Z', '+00:00'))
                        now = datetime.now(timezone.utc)
                        delivery_delay = int((now - list_time).total_seconds())
                    except Exception:
                        pass
                logger.info(
                    "Уведомление отправлено пользователю",
                    extra={
                        "event": "notification_sent_to_user",
                        "city": city,
                        "ad_id": ad_id,
                        "telegram_id": telegram_id,
                        "user_location_id": user_location_id,
                        "delivery_delay": delivery_delay,
                    },
                )
            except Exception as e:
                logger.error(
                    "Ошибка отправки уведомления",
                    extra={
                        "event": "notification_send_error",
                        "city": city,
                        "ad_id": ad_id,
                        "telegram_id": telegram_id,
                        "error": str(e),
                    },
                )


class CityPoller:
    """Пуллер для опроса города по GBX."""

    def __init__(
        self,
        city: str,
        interval: int,
        client: KufarClient,
        repository: PollerRepository,
        notifier: DummyNotifier,
        max_concurrent: int = 2,
        request_delay: float = 2.0,
    ):
        self.city = city
        self.interval = interval
        self.client = client
        self.repository = repository
        self.notifier = notifier
        self.max_concurrent = max_concurrent
        self.request_delay = request_delay
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self._gbx: Optional[str] = None

    async def get_gbx(self) -> str:
        """Получить GBX для города (с кэшированием)."""
        if self._gbx is None:
            self._gbx = await get_city_gbx(self.city)
        return self._gbx

    async def process_ad(self, ad_id: int, last_poll: datetime) -> None:
        """Обработать одно объявление: получить детали, проверить list_time, отправить уведомление."""
        async with self.semaphore:
            try:
                detail = await self.client.fetch_ad_detail(ad_id)
                # Задержка между запросами для снижения нагрузки на API
                await asyncio.sleep(self.request_delay)
                list_time = detail.get("list_time")
                if not list_time:
                    logger.warning(
                        "Пропущено объявление без list_time",
                        extra={"event": "ad_skipped_no_list_time", "ad_id": ad_id},
                    )
                    return

                # Проверяем, что объявление новое (list_time > last_poll - 5 секунд)
                threshold = last_poll - timedelta(seconds=5)
                if list_time > threshold:
                    await self.notifier.send(self.city, ad_id, detail)
                    await self.repository.add_seen_ad(self.city, ad_id, list_time)
                else:
                    logger.debug(
                        "Объявление слишком старое",
                        extra={
                            "event": "ad_too_old",
                            "ad_id": ad_id,
                            "list_time": list_time,
                            "threshold": threshold,
                        },
                    )
            except httpx.HTTPStatusError as e:
                status_code = e.response.status_code if e.response else None
                if status_code == 429:
                    logger.warning(
                        "Rate limit при обработке объявления",
                        extra={"event": "ad_rate_limited", "ad_id": ad_id, "status_code": 429, "error": str(e)},
                    )
                else:
                    logger.error(
                        "HTTP ошибка при обработке объявления",
                        extra={"event": "ad_http_error", "ad_id": ad_id, "status_code": status_code, "error": str(e)},
                    )
            except Exception as e:
                logger.error(
                    "Ошибка обработки объявления",
                    extra={"event": "ad_processing_error", "ad_id": ad_id, "error": str(e)},
                )

    async def run_once(self) -> None:
        """Выполнить один цикл опроса."""
        logger.info("Начало опроса", extra={"event": "poll_start", "city": self.city})

        # Получаем GBX
        gbx = await self.get_gbx()
        logger.debug("GBX получен", extra={"event": "gbx_ready", "city": self.city, "gbx": gbx})

        # Получаем последний timestamp опроса
        last_poll = await self.repository.get_last_poll_timestamp(self.city)
        if last_poll is None:
            last_poll = datetime.now(timezone.utc) - timedelta(minutes=5)
            logger.info(
                "Первый опрос, используем дефолтный timestamp",
                extra={"event": "first_poll", "city": self.city, "last_poll": last_poll},
            )

        current_ids: Set[int] = set()
        new_ids: Set[int] = set()
        try:
            # Получаем текущие ID объявлений
            current_ids = await self.client.fetch_map_ids(gbx)
            logger.info(
                "ID объявлений получены",
                extra={"event": "ids_received", "city": self.city, "count": len(current_ids)},
            )

            # Получаем уже обработанные ID
            seen_ids = await self.repository.get_seen_ids(self.city)

            # Определяем новые ID
            new_ids = current_ids - seen_ids
            logger.info(
                "Новые ID обнаружены",
                extra={"event": "new_ids_detected", "city": self.city, "count": len(new_ids)},
            )

            if not new_ids:
                logger.debug("Нет новых объявлений", extra={"event": "no_new_ads", "city": self.city})
            else:
                # Параллельно обрабатываем новые объявления
                tasks = [self.process_ad(ad_id, last_poll) for ad_id in new_ids]
                await asyncio.gather(*tasks, return_exceptions=True)

        except Exception as e:
            logger.error(
                "Ошибка в цикле опроса",
                extra={"event": "poll_cycle_error", "city": self.city, "error": str(e)},
            )
        finally:
            # Гарантируем обновление timestamp даже при ошибках
            new_timestamp = datetime.now(timezone.utc)
            await self.repository.update_last_poll_timestamp(self.city, new_timestamp)
            logger.info(
                "Опрос завершён",
                extra={
                    "event": "poll_completed",
                    "city": self.city,
                    "new_timestamp": new_timestamp,
                    "new_ads_processed": len(new_ids),
                },
            )

    async def run(self) -> None:
        """Основной бесконечный цикл опроса."""
        logger.info("Запуск пуллера", extra={"event": "poller_started", "city": self.city})
        while True:
            try:
                await self.run_once()
            except Exception as e:
                logger.error(
                    "Критическая ошибка в цикле опроса",
                    extra={"event": "poll_cycle_error", "city": self.city, "error": str(e)},
                )
            await asyncio.sleep(self.interval)


class SubscriptionCityPoller(CityPoller):
    """CityPoller с поддержкой фильтрации по подпискам."""
    
    def __init__(
        self,
        city: str,
        interval: int,
        client: KufarClient,
        repository: PollerRepository,
        notifier: Any,
        subscriptions: List[Dict[str, Any]],
        max_concurrent: int = 2,
        request_delay: float = 2.0,
    ):
        super().__init__(city, interval, client, repository, notifier, max_concurrent, request_delay)
        self.subscriptions = subscriptions
    
    async def process_ad(self, ad_id: int, last_poll: datetime) -> None:
        """Обработать одно объявление с учётом фильтров подписок."""
        async with self.semaphore:
            try:
                detail = await self.client.fetch_ad_detail(ad_id)
                # Задержка между запросами для снижения нагрузки на API
                await asyncio.sleep(self.request_delay)
                list_time = detail.get("list_time")
                if not list_time:
                    logger.warning(
                        "Пропущено объявление без list_time",
                        extra={"event": "ad_skipped_no_list_time", "ad_id": ad_id},
                    )
                    return

                # Проверяем, что объявление новое (list_time > last_poll - 5 секунд)
                threshold = last_poll - timedelta(seconds=5)
                if list_time > threshold:
                    # Если notifier поддерживает фильтрацию (имеет метод send_with_subscriptions)
                    if hasattr(self.notifier, 'send_with_subscriptions'):
                        await self.notifier.send_with_subscriptions(self.city, ad_id, detail, self.subscriptions)
                    else:
                        # Иначе используем стандартный send (без фильтрации)
                        await self.notifier.send(self.city, ad_id, detail)
                    await self.repository.add_seen_ad(self.city, ad_id, list_time)
                else:
                    logger.debug(
                        "Объявление слишком старое",
                        extra={
                            "event": "ad_too_old",
                            "ad_id": ad_id,
                            "list_time": list_time,
                            "threshold": threshold,
                        },
                    )
            except httpx.HTTPStatusError as e:
                status_code = e.response.status_code if e.response else None
                if status_code == 429:
                    logger.warning(
                        "Rate limit при обработке объявления",
                        extra={"event": "ad_rate_limited", "ad_id": ad_id, "status_code": 429, "error": str(e)},
                    )
                else:
                    logger.error(
                        "HTTP ошибка при обработке объявления",
                        extra={"event": "ad_http_error", "ad_id": ad_id, "status_code": status_code, "error": str(e)},
                    )
            except Exception as e:
                logger.error(
                    "Ошибка обработки объявления",
                    extra={"event": "ad_processing_error", "ad_id": ad_id, "error": str(e)},
                )


async def start_gbx_poller(bot: Bot, notify_config: NotifyConfig, notifications_enabled: bool) -> None:
    """
    Инициализировать и запустить GBX‑based систему опроса городов.
    
    Args:
        bot: экземпляр aiogram.Bot для отправки уведомлений
        notify_config: конфигурация уведомлений
        notifications_enabled: включены ли уведомления (True для polling, False для webhook)
    """
    from kufar.client import KufarClient
    from storage import init_db
    
    # Инициализация БД (миграции применяются автоматически)
    await init_db()
    
    # Создаём клиент Kufar
    client = KufarClient()
    
    # Репозиторий для хранения состояния опроса
    repository = PollerRepository()
    
    # Выбираем notifier в зависимости от настроек
    if notifications_enabled:
        notifier = RealNotifier(bot, notify_config)
    else:
        notifier = DummyNotifier()
    
    # Города для опроса (можно взять из POPULAR_CITIES или locations.json)
    # Пока что используем список популярных городов из main.py
    popular_cities = [
        "минск", "брест", "витебск", "гомель", "гродно", "могилёв",
        "минская область", "брестская область", "витебская область",
        "гомельская область", "гродненская область", "могилёвская область"
    ]
    
    # Интервал опроса (секунды) - можно сделать настраиваемым через переменные окружения
    interval = int(os.getenv("GBX_POLL_INTERVAL", "60"))
    
    # Запускаем CityPoller для каждого города
    pollers = []
    for city in popular_cities:
        poller = CityPoller(
            city=city,
            interval=interval,
            client=client,
            repository=repository,
            notifier=notifier,
            max_concurrent=2,
        )
        # Запускаем poller как фоновую задачу
        task = asyncio.create_task(poller.run())
        pollers.append(task)
        logger.info(
            "Poller запущен для города",
            extra={"event": "poller_started", "city": city, "interval": interval}
        )
    
    # Ждём завершения всех задач (никогда не произойдёт, пока работает приложение)
    # В реальности нужно управлять жизненным циклом, но для простоты оставляем так.
    await asyncio.gather(*pollers, return_exceptions=True)


class FilteredNotifier:
    """Notifier, который отправляет уведомления только подписчикам, чьи фильтры подходят."""

    def __init__(self, bot: Bot, config: NotifyConfig):
        self.bot = bot
        self.config = config

    async def send(self, city: str, ad_id: int, ad_detail: Dict[str, Any], subscriptions: List[Dict[str, Any]]) -> None:
        """
        Отправить уведомление только тем подписчикам, чьи фильтры соответствуют объявлению.
        
        Args:
            city: название города (location_id)
            ad_id: ID объявления
            ad_detail: детали объявления (содержит rooms, price_usd)
            subscriptions: список подписок для этого города, каждая подписка содержит:
                - telegram_id
                - rooms (строка, например "1,2")
                - price_min (int или None)
                - price_max (int или None)
        """
        from notifier import _format_ad_message
        from kufar.parser import parse_rooms_input
        
        if not subscriptions:
            return
        
        # Извлекаем данные объявления
        ad_rooms = ad_detail.get("rooms")
        ad_price = ad_detail.get("price_usd")
        
        # Преобразуем rooms объявления в множество чисел (если есть)
        ad_rooms_set = set()
        if ad_rooms is not None:
            try:
                # ad_rooms может быть строкой "1" или числом
                if isinstance(ad_rooms, str):
                    ad_rooms_set = set(int(r.strip()) for r in ad_rooms.split(",") if r.strip().isdigit())
                elif isinstance(ad_rooms, int):
                    ad_rooms_set = {ad_rooms}
                elif isinstance(ad_rooms, list):
                    ad_rooms_set = set(int(r) for r in ad_rooms if isinstance(r, (int, str)))
            except (ValueError, TypeError):
                pass
        
        for sub in subscriptions:
            telegram_id = sub["telegram_id"]
            rooms_filter = sub["rooms"]
            price_min = sub["price_min"]
            price_max = sub["price_max"]
            
            # Проверка по комнатам
            if rooms_filter:
                try:
                    allowed_rooms = parse_rooms_input(rooms_filter)
                    if ad_rooms_set and not ad_rooms_set.intersection(allowed_rooms):
                        continue  # комнаты не подходят
                except Exception:
                    # Если не удалось распарсить, пропускаем проверку комнат
                    pass
            
            # Проверка по цене
            if ad_price is not None:
                if price_min is not None and ad_price < price_min:
                    continue
                if price_max is not None and ad_price > price_max:
                    continue
            
            # Все проверки пройдены, отправляем уведомление
            text = _format_ad_message(ad_detail)
            try:
                await self.bot.send_message(chat_id=telegram_id, text=text)
                logger.info(
                    "Уведомление отправлено пользователю",
                    extra={
                        "event": "notification_sent_to_user",
                        "city": city,
                        "ad_id": ad_id,
                        "telegram_id": telegram_id,
                    },
                )
            except Exception as e:
                logger.error(
                    "Ошибка отправки уведомления",
                    extra={
                        "event": "notification_send_error",
                        "city": city,
                        "ad_id": ad_id,
                        "telegram_id": telegram_id,
                        "error": str(e),
                    },
                )
    
    async def send_with_subscriptions(self, city: str, ad_id: int, ad_detail: Dict[str, Any], subscriptions: List[Dict[str, Any]]) -> None:
        """Алиас для send (для совместимости с SubscriptionCityPoller)."""
        await self.send(city, ad_id, ad_detail, subscriptions)


async def start_subscription_based_poller(bot: Bot, notify_config: NotifyConfig, notifications_enabled: bool) -> None:
    """
    Инициализировать и запустить GBX‑based систему опроса городов на основе активных подписок.
    
    Args:
        bot: экземпляр aiogram.Bot для отправки уведомлений
        notify_config: конфигурация уведомлений
        notifications_enabled: включены ли уведомления (True для polling, False для webhook)
    """
    from kufar.client import KufarClient
    from storage import init_db, get_active_subscriptions_by_location
    
    # Инициализация БД (миграции применяются автоматически)
    await init_db()
    
    # Создаём клиент Kufar
    client = KufarClient()
    
    # Репозиторий для хранения состояния опроса
    repository = PollerRepository()
    
    # Выбираем notifier в зависимости от настроек
    if notifications_enabled:
        notifier = FilteredNotifier(bot, notify_config)
    else:
        notifier = DummyNotifier()
    
    # Получаем активные подписки, сгруппированные по location_id
    subscriptions_by_location = await get_active_subscriptions_by_location()
    
    if not subscriptions_by_location:
        logger.info("Нет активных подписок, poller не запускается")
        return
    
    # Интервал опроса (секунды) - можно сделать настраиваемым через переменные окружения
    interval = int(os.getenv("GBX_POLL_INTERVAL", "60"))
    
    # Запускаем SubscriptionCityPoller для каждого location_id с активными подписками
    pollers = []
    for location_id, subscriptions in subscriptions_by_location.items():
        # location_id это числовой ID, но CityPoller ожидает название города (строка).
        # Нужно преобразовать location_id в название города через geo.py или seotools.
        # Пока что используем location_id как строку.
        city = location_id  # TODO: преобразовать в человекочитаемое название
        
        poller = SubscriptionCityPoller(
            city=city,
            interval=interval,
            client=client,
            repository=repository,
            notifier=notifier,
            subscriptions=subscriptions,
            max_concurrent=2,
        )
        
        # Запускаем poller как фоновую задачу
        task = asyncio.create_task(poller.run())
        pollers.append(task)
        logger.info(
            "SubscriptionCityPoller запущен для location_id",
            extra={"event": "poller_started", "location_id": location_id, "interval": interval, "subscriptions_count": len(subscriptions)}
        )
    
    # Ждём завершения всех задач (никогда не произойдёт, пока работает приложение)
    # В реальности нужно управлять жизненным циклом, но для простоты оставляем так.
    await asyncio.gather(*pollers, return_exceptions=True)
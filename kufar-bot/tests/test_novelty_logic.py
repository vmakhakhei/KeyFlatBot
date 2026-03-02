#!/usr/bin/env python3
"""
Тесты для проверки логики новизны объявлений в GBX‑based системе.

Проверяет:
- bumped объявление не проходит (list_time старый, но объявление поднято)
- старое объявление не проходит (list_time старый)
- новое объявление проходит (list_time свежий)
- обработка ошибок при получении деталей
- работа PollerRepository с БД
"""

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import pytest_asyncio
import aiosqlite
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from services.poller import CityPoller, PollerRepository, DummyNotifier
from kufar.client import KufarClient


# Фикстуры
@pytest.fixture
def mock_client():
    """Mock клиента Kufar."""
    client = AsyncMock(spec=KufarClient)
    client.fetch_map_ids = AsyncMock()
    client.fetch_ad_detail = AsyncMock()
    return client


@pytest.fixture
def mock_notifier():
    """Mock notifier."""
    notifier = AsyncMock(spec=DummyNotifier)
    notifier.send = AsyncMock()
    return notifier


@pytest_asyncio.fixture
async def in_memory_db():
    """Создать БД в памяти для тестов и вернуть путь."""
    # Используем временный файл вместо :memory:, чтобы соединения могли переиспользоваться
    import tempfile
    import os
    fd, db_path = tempfile.mkstemp(suffix='.sqlite')
    os.close(fd)
    
    # Создаём таблицы
    async with aiosqlite.connect(db_path) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS city_poll_state (
                city TEXT PRIMARY KEY,
                last_poll_timestamp TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS seen_ads (
                ad_id INTEGER,
                city TEXT,
                list_time TEXT,
                PRIMARY KEY (ad_id, city)
            )
        """)
        await db.commit()
    
    yield db_path
    
    # Очистка после тестов
    try:
        os.unlink(db_path)
    except:
        pass


@pytest_asyncio.fixture
async def repository(in_memory_db):
    """Репозиторий с БД в памяти."""
    repo = PollerRepository(db_path=Path(in_memory_db))
    # Убедимся, что таблицы существуют (они уже созданы)
    async with aiosqlite.connect(in_memory_db) as db:
        # Просто проверяем соединение
        await db.execute("SELECT 1")
    return repo


@pytest.fixture
def city_poller(mock_client, repository, mock_notifier):
    """Экземпляр CityPoller с моками."""
    # repository - это async фикстура, но она возвращает объект, не корутину
    # В pytest_asyncio фикстуры автоматически ожидаются
    return CityPoller(
        city="Минск",
        interval=60,
        client=mock_client,
        repository=repository,
        notifier=mock_notifier,
        max_concurrent=2,
    )


# Тесты логики новизны
class TestNoveltyLogic:
    """Тесты проверки новизны объявлений по list_time."""
    
    @pytest.mark.asyncio
    async def test_new_ad_passes(self, city_poller, mock_client, mock_notifier, repository):
        """Новое объявление (list_time свежий) должно пройти и отправить уведомление."""
        # Устанавливаем last_poll как 10 секунд назад
        last_poll = datetime.now(timezone.utc) - timedelta(seconds=10)
        
        # Мокаем fetch_ad_detail возвращать свежий list_time (на 5 секунд после last_poll)
        fresh_time = last_poll + timedelta(seconds=5)
        mock_client.fetch_ad_detail.return_value = {
            "list_time": fresh_time,
            "title": "Новая квартира",
            "price": 100000,
        }
        
        # Вызываем process_ad напрямую
        await city_poller.process_ad(ad_id=123, last_poll=last_poll)
        
        # Проверяем, что notifier.send был вызван
        mock_notifier.send.assert_called_once_with(
            "Минск", 123, mock_client.fetch_ad_detail.return_value
        )
        
        # Проверяем, что объявление добавлено в seen_ads
        seen_ids = await repository.get_seen_ids("Минск")
        assert 123 in seen_ids
    
    @pytest.mark.asyncio
    async def test_old_ad_ignored(self, city_poller, mock_client, mock_notifier):
        """Старое объявление (list_time старый) должно быть проигнорировано."""
        last_poll = datetime.now(timezone.utc) - timedelta(seconds=10)
        
        # list_time на 10 секунд ДО порога (last_poll - 5 секунд)
        old_time = last_poll - timedelta(seconds=15)  # порог = last_poll - 5 = -5, old_time = -15
        mock_client.fetch_ad_detail.return_value = {
            "list_time": old_time,
            "title": "Старая квартира",
        }
        
        await city_poller.process_ad(ad_id=456, last_poll=last_poll)
        
        # notifier.send НЕ должен быть вызван
        mock_notifier.send.assert_not_called()
        
        # Логирование должно быть, но мы не проверяем
    
    @pytest.mark.asyncio
    async def test_bumped_ad_ignored(self, city_poller, mock_client, mock_notifier):
        """
        Bumped объявление (list_time старый, но объявление поднято в поиске).
        
        В GBX системе bumped объявления могут иметь старый list_time,
        но появляться в текущих результатах map_ids.
        Они должны быть отфильтрованы по list_time.
        """
        last_poll = datetime.now(timezone.utc) - timedelta(seconds=10)
        
        # list_time очень старый (неделю назад), но объявление поднято
        bumped_time = last_poll - timedelta(days=7)
        mock_client.fetch_ad_detail.return_value = {
            "list_time": bumped_time,
            "title": "Поднятое объявление",
        }
        
        await city_poller.process_ad(ad_id=789, last_poll=last_poll)
        
        # notifier.send НЕ должен быть вызван
        mock_notifier.send.assert_not_called()
    
    @pytest.mark.asyncio
    async def test_ad_without_list_time_skipped(self, city_poller, mock_client, mock_notifier):
        """Объявление без list_time должно быть пропущено с логированием."""
        mock_client.fetch_ad_detail.return_value = {
            "title": "Объявление без времени",
            # нет list_time
        }
        
        await city_poller.process_ad(ad_id=999, last_poll=datetime.now(timezone.utc))
        
        # notifier.send НЕ должен быть вызван
        mock_notifier.send.assert_not_called()
        # fetch_ad_detail был вызван
        mock_client.fetch_ad_detail.assert_called_once_with(999)
    
    @pytest.mark.asyncio
    async def test_error_in_fetch_detail_does_not_break(self, city_poller, mock_client):
        """Ошибка при получении деталей объявления не должна прерывать весь процесс."""
        mock_client.fetch_ad_detail.side_effect = Exception("Network error")
        
        # Должно логировать ошибку, но не падать
        await city_poller.process_ad(ad_id=111, last_poll=datetime.now(timezone.utc))
        
        # Убедимся, что исключение не проброшено
        assert mock_client.fetch_ad_detail.called


# Тесты PollerRepository
class TestPollerRepository:
    """Тесты работы репозитория с БД."""
    
    @pytest.mark.asyncio
    async def test_get_last_poll_timestamp(self, repository):
        """Получение timestamp опроса."""
        # Изначально нет записи
        ts = await repository.get_last_poll_timestamp("Минск")
        assert ts is None
        
        # Добавляем запись
        now = datetime.now(timezone.utc)
        await repository.update_last_poll_timestamp("Минск", now)
        
        # Получаем обратно
        retrieved = await repository.get_last_poll_timestamp("Минск")
        assert retrieved is not None
        # Сравниваем с точностью до секунд (SQLite хранит без микросекунд)
        assert retrieved.replace(microsecond=0) == now.replace(microsecond=0)
    
    @pytest.mark.asyncio
    async def test_seen_ads_operations(self, repository):
        """Добавление и получение seen ads."""
        city = "Минск"
        ad_id = 12345
        list_time = datetime.now(timezone.utc)
        
        # Изначально пусто
        seen = await repository.get_seen_ids(city)
        assert ad_id not in seen
        
        # Добавляем
        await repository.add_seen_ad(city, ad_id, list_time)
        
        # Проверяем, что добавилось
        seen = await repository.get_seen_ids(city)
        assert ad_id in seen
        
        # Добавление дубликата не должно вызывать ошибку
        await repository.add_seen_ad(city, ad_id, list_time + timedelta(hours=1))
        
        # Проверяем, что остался один ID
        seen = await repository.get_seen_ids(city)
        assert len(seen) == 1
        assert ad_id in seen
    
    @pytest.mark.asyncio
    async def test_multiple_cities_seen_ads(self, repository):
        """Объявления для разных городов хранятся независимо."""
        await repository.add_seen_ad("Минск", 1, datetime.now(timezone.utc))
        await repository.add_seen_ad("Брест", 2, datetime.now(timezone.utc))
        
        minsk_seen = await repository.get_seen_ids("Минск")
        brest_seen = await repository.get_seen_ids("Брест")
        
        assert 1 in minsk_seen
        assert 2 not in minsk_seen
        assert 2 in brest_seen
        assert 1 not in brest_seen


# Тесты интеграции CityPoller
class TestCityPollerIntegration:
    """Интеграционные тесты CityPoller с моками."""
    
    @pytest.mark.asyncio
    async def test_run_once_with_new_ads(self, city_poller, mock_client, mock_notifier, repository):
        """Полный цикл run_once с новыми объявлениями."""
        # Мокаем данные
        mock_client.fetch_map_ids.return_value = {100, 200, 300}
        
        # Устанавливаем last_poll
        last_poll = datetime.now(timezone.utc) - timedelta(minutes=5)
        await repository.update_last_poll_timestamp("Минск", last_poll)
        
        # Мокаем fetch_ad_detail для каждого ID
        def detail_side_effect(ad_id):
            # Для 100 - новое объявление
            if ad_id == 100:
                return {"list_time": last_poll + timedelta(seconds=10), "title": "Новое"}
            # Для 200 - старое
            elif ad_id == 200:
                return {"list_time": last_poll - timedelta(seconds=20), "title": "Старое"}
            # Для 300 - новое
            else:
                return {"list_time": last_poll + timedelta(seconds=5), "title": "Ещё новое"}
        
        mock_client.fetch_ad_detail.side_effect = detail_side_effect
        
        # Запускаем run_once
        await city_poller.run_once()
        
        # Проверяем, что fetch_map_ids вызван с правильным GBX
        # (GBX будет мокнут через get_gbx)
        
        # Проверяем, что notifier.send вызван только для новых объявлений (100 и 300)
        assert mock_notifier.send.call_count == 2
        
        # Проверяем, что seen_ads содержат 100 и 300
        seen = await repository.get_seen_ids("Минск")
        assert 100 in seen
        assert 300 in seen
        assert 200 not in seen  # старое не должно быть добавлено
    
    @pytest.mark.asyncio
    async def test_run_once_no_new_ads(self, city_poller, mock_client, mock_notifier, repository):
        """run_once когда нет новых объявлений."""
        # Устанавливаем seen_ads
        await repository.add_seen_ad("Минск", 100, datetime.now(timezone.utc))
        
        # Мокаем fetch_map_ids возвращать только уже seen ID
        mock_client.fetch_map_ids.return_value = {100}
        
        await city_poller.run_once()
        
        # fetch_ad_detail не должен вызываться
        mock_client.fetch_ad_detail.assert_not_called()
        # notifier.send не должен вызываться
        mock_notifier.send.assert_not_called()
    
    @pytest.mark.asyncio
    async def test_error_in_map_ids_handled(self, city_poller, mock_client):
        """Ошибка при получении map_ids обрабатывается, timestamp обновляется."""
        mock_client.fetch_map_ids.side_effect = Exception("API error")
        
        # run_once не должен падать
        await city_poller.run_once()
        
        # Должно быть логирование ошибки, но мы проверяем только что не упало


if __name__ == "__main__":
    # Запуск тестов напрямую (для отладки)
    pytest.main([__file__, "-v"])
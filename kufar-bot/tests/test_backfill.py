"""
Тесты для backfill‑логики (режим all с ограничением количества отправляемых объявлений).
"""
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
import pytest

from src.notifier import NotifyConfig, send_catchup_for_user_subscription
from src.storage import list_subscriptions, mark_ad_sent, was_ad_sent
from src.kufar.client import KufarClient


@pytest.mark.asyncio
async def test_backfill_limit_respected():
    """Backfill должен отправлять не более BACKFILL_LIMIT_PER_SUBSCRIPTION объявлений."""
    mock_bot = AsyncMock()
    mock_subscription = {
        "id": 1,
        "city": "Минск",
        "rooms": "1",
        "price_min": None,
        "price_max": None,
    }
    config = NotifyConfig(backfill_limit=5)
    # Мокаем клиент, чтобы возвращать 10 объявлений
    mock_client = AsyncMock(spec=KufarClient)
    mock_client.fetch_map_ids.return_value = list(range(100, 110))
    mock_client.fetch_ad_detail.side_effect = lambda ad_id: {
        "ad_id": str(ad_id),
        "subject": f"Объявление {ad_id}",
        "price_raw": "100 $",
        "ad_link": f"https://kufar.by/item/{ad_id}",
        "list_time": "2026-01-01T12:00:00Z"
    }
    with patch("src.notifier.KufarClient", return_value=mock_client):
        with patch("src.notifier._fetch_filtered_ads_for_subscription") as mock_fetch:
            # Пусть _fetch_filtered_ads_for_subscription возвращает 10 объявлений
            mock_fetch.return_value = [
                {"ad_id": str(i), "subject": f"Test {i}"} for i in range(10)
            ]
            sent = await send_catchup_for_user_subscription(
                bot=mock_bot,
                telegram_id=123,
                subscription=mock_subscription,
                config=config,
            )
            # Должно быть отправлено не более backfill_limit (5)
            assert sent <= config.backfill_limit
            # Проверяем, что отправлено ровно 5 (если нет дубликатов)
            assert sent == 5


@pytest.mark.asyncio
async def test_backfill_skips_already_sent():
    """Backfill не должен отправлять объявления, уже отправленные пользователю."""
    mock_bot = AsyncMock()
    mock_subscription = {"id": 1, "city": "Минск"}
    config = NotifyConfig(backfill_limit=10)
    # Предположим, что объявление с ad_id=100 уже отправлено
    with patch("src.notifier.was_ad_sent", AsyncMock(side_effect=lambda tid, aid, sid: aid == "100")):
        with patch("src.notifier._fetch_filtered_ads_for_subscription") as mock_fetch:
            mock_fetch.return_value = [
                {"ad_id": "100", "subject": "Already sent"},
                {"ad_id": "200", "subject": "New"},
                {"ad_id": "300", "subject": "New2"},
            ]
            sent = await send_catchup_for_user_subscription(
                bot=mock_bot,
                telegram_id=123,
                subscription=mock_subscription,
                config=config,
            )
            # Должны быть отправлены только два новых объявления
            assert sent == 2
            # Проверяем, что бот вызван только для новых
            assert mock_bot.send_message.call_count == 2


@pytest.mark.asyncio
async def test_backfill_zero_when_no_new_ads():
    """Если новых объявлений нет, backfill ничего не отправляет."""
    mock_bot = AsyncMock()
    mock_subscription = {"id": 1, "city": "Минск"}
    config = NotifyConfig(backfill_limit=10)
    with patch("src.notifier._fetch_filtered_ads_for_subscription", AsyncMock(return_value=[])):
        sent = await send_catchup_for_user_subscription(
            bot=mock_bot,
            telegram_id=123,
            subscription=mock_subscription,
            config=config,
        )
        assert sent == 0
        mock_bot.send_message.assert_not_called()
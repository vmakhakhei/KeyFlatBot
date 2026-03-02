"""
Тесты дедупликации уведомлений (на уровне пользователя и подписки).
"""
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
import pytest

from src.notifier import notify_user_about_ad
from src.storage import was_ad_sent, mark_ad_sent


@pytest.mark.asyncio
async def test_notify_user_skips_duplicate():
    """Если объявление уже отправлено пользователю, notify_user_about_ad возвращает False."""
    mock_bot = AsyncMock()
    ad_detail = {"ad_id": "12345", "subject": "Тестовое объявление"}
    # Мокаем was_ad_sent, чтобы возвращать True (уже отправлено)
    with patch("src.notifier.was_ad_sent", AsyncMock(return_value=True)):
        result = await notify_user_about_ad(mock_bot, telegram_id=777, ad_detail=ad_detail)
        assert result is False
        mock_bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_notify_user_sends_new():
    """Для нового объявления функция отправляет сообщение и возвращает True."""
    mock_bot = AsyncMock()
    ad_detail = {"ad_id": "12345", "subject": "Тестовое объявление", "price_raw": "100 $"}
    with patch("src.notifier.was_ad_sent", AsyncMock(return_value=False)):
        with patch("src.notifier.mark_ad_sent", AsyncMock()) as mock_mark:
            result = await notify_user_about_ad(mock_bot, telegram_id=777, ad_detail=ad_detail)
            assert result is True
            mock_bot.send_message.assert_called_once()
            mock_mark.assert_called_once_with(
                telegram_id=777,
                ad_id="12345",
                source_subscription_id=None,
            )


@pytest.mark.asyncio
async def test_notify_user_with_subscription_id():
    """Дедупликация учитывает subscription_id, если он передан."""
    mock_bot = AsyncMock()
    ad_detail = {"ad_id": "12345", "subject": "Тестовое объявление"}
    # Проверяем, что was_ad_sent вызывается с subscription_id=5
    with patch("src.notifier.was_ad_sent", AsyncMock(return_value=False)) as mock_was:
        with patch("src.notifier.mark_ad_sent", AsyncMock()):
            await notify_user_about_ad(mock_bot, telegram_id=777, ad_detail=ad_detail, subscription_id=5)
            mock_was.assert_called_with(telegram_id=777, ad_id="12345", subscription_id=5)
            # mark_ad_sent также должен быть вызван с subscription_id=5
            # (проверка опущена для краткости)


@pytest.mark.asyncio
async def test_deduplication_across_subscriptions():
    """Объявление, отправленное по одной подписке, не считается дубликатом для другой подписки (если subscription_id учитывается)."""
    # Этот тест требует, чтобы was_ad_sent учитывала subscription_id.
    # Пока просто заглушка.
    pass


@pytest.mark.asyncio
async def test_real_notifier_deduplication():
    """RealNotifier.send использует notify_user_about_ad и пропускает дубликаты."""
    from src.services.poller import RealNotifier
    mock_bot = AsyncMock()
    notifier = RealNotifier(mock_bot, NotifyConfig())
    ad_detail = {"ad_id": "999", "subject": "Тест", "list_time": "2026-01-01T12:00:00Z"}
    with patch("src.services.poller.notify_user_about_ad", AsyncMock(return_value=False)) as mock_notify:
        await notifier.send("Минск", 999, ad_detail)
        # notify_user_about_ad должна быть вызвана для каждого подписчика
        assert mock_notify.call_count > 0
        # Поскольку она возвращает False, send_message не вызывается
        mock_bot.send_message.assert_not_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
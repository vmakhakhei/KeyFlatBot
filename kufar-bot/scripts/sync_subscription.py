#!/usr/bin/env python3
"""
Скрипт для ручной синхронизации подписки (вызов из CLI или webhook).
"""

import asyncio
import logging
import os
import sys

from aiogram import Bot
from notifier import send_catchup_for_user_subscription, get_notify_config_from_env
from storage import list_subscriptions

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def sync_subscription(telegram_id: int, subscription_id: int | None = None) -> int:
    """Отправить backfill для указанной подписки (или всех подписок пользователя)."""
    bot = Bot(token=os.getenv("TELEGRAM_BOT_TOKEN"))
    config = get_notify_config_from_env()
    subs = await list_subscriptions(telegram_id)
    if subscription_id:
        subs = [s for s in subs if s["id"] == subscription_id]
    if not subs:
        logger.warning("У пользователя %d нет подписок", telegram_id)
        return 0
    sent_total = 0
    for sub in subs:
        sent = await send_catchup_for_user_subscription(bot, telegram_id, sub, config)
        sent_total += sent
        logger.info("Подписка %d: отправлено %d объявлений", sub["id"], sent)
    await bot.session.close()
    return sent_total


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Использование: python -m scripts.sync_subscription <telegram_id> [subscription_id]")
        sys.exit(1)
    telegram_id = int(sys.argv[1])
    subscription_id = int(sys.argv[2]) if len(sys.argv) > 2 else None
    asyncio.run(sync_subscription(telegram_id, subscription_id))
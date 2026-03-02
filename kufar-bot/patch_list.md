# Патч‑лист изменений для Kufar Bot

## Цель изменений
1. Реализовать команду `/sync_my_subscription` для ручной синхронизации подписки.
2. Усилить дедупликацию на уровне Notifier.
3. Добавить конфигурируемый лимит backfill (`BACKFILL_LIMIT_PER_SUBSCRIPTION`).
4. Внедрить структурированное логирование ключевых событий.
5. Добавить unit‑ и integration‑тесты для backfill и переключения режимов.

---

## 1. Новые файлы

### 1.1 `scripts/sync_subscription.py`
```python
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
```

### 1.2 `tests/test_backfill.py`
```python
"""
Тесты backfill поведения и переключения режимов.
"""

import pytest
from unittest.mock import AsyncMock, patch
from notifier import send_catchup_for_user_subscription, get_notify_config_from_env
from storage import DELIVERY_MODE_ALL, DELIVERY_MODE_ONLY_NEW


@pytest.mark.asyncio
async def test_backfill_sent_in_mode_all():
    """В режиме ALL backfill отправляется."""
    bot = AsyncMock()
    subscription = {
        "id": 1,
        "location_id": "240",
        "rooms": "1,2",
        "price_min": 30000,
        "price_max": 50000,
    }
    config = get_notify_config_from_env()
    with patch("notifier._fetch_filtered_ads_for_subscription") as fetch_mock:
        fetch_mock.return_value = [
            {"ad_id": "100", "subject": "Test ad", "price_raw": "30 000 ₽"},
            {"ad_id": "101", "subject": "Test ad 2", "price_raw": "40 000 ₽"},
        ]
        sent = await send_catchup_for_user_subscription(bot, 123456, subscription, config)
        assert sent == 2
        assert bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_no_backfill_in_mode_only_new():
    """В режиме ONLY_NEW backfill не отправляется."""
    bot = AsyncMock()
    subscription = {...}  # аналогично
    config = get_notify_config_from_env()
    with patch("storage.get_user_delivery_mode", return_value=DELIVERY_MODE_ONLY_NEW):
        sent = await send_catchup_for_user_subscription(bot, 123456, subscription, config)
        assert sent == 0
        bot.send_message.assert_not_awaited()
```

### 1.3 `tests/test_deduplication.py`
```python
"""
Тесты дедупликации на уровне Notifier.
"""

import pytest
from unittest.mock import AsyncMock, patch
from notifier import notify_user_about_ad
from storage import ensure_seen_ad, mark_ad_sent


@pytest.mark.asyncio
async def test_duplicate_skipped():
    """Если объявление уже отправлено, повторная отправка не происходит."""
    with patch("storage.was_ad_sent", AsyncMock(return_value=True)):
        sent = await notify_user_about_ad(bot, 123456, ad_id="999", ad_detail={})
        assert sent is False


@pytest.mark.asyncio
async def test_new_ad_sent_and_recorded():
    """Новое объявление отправляется и записывается в seen_ads."""
    with patch("storage.was_ad_sent", AsyncMock(return_value=False)):
        with patch("storage.mark_ad_sent", AsyncMock()) as mark_mock:
            with patch("bot.send_message", AsyncMock()):
                sent = await notify_user_about_ad(bot, 123456, ad_id="999", ad_detail={})
                assert sent is True
                mark_mock.assert_awaited_once()
```

---

## 2. Изменения в существующих файлах

### 2.1 `src/main.py`
**Добавить команду `/sync_my_subscription`:**

```python
@router.message(Command("sync_my_subscription"))
async def handle_sync(message: Message, command: CommandObject) -> None:
    """Ручная синхронизация подписки."""
    await add_user(message.from_user.id)
    subscription_id = None
    if command.args and command.args.strip().isdigit():
        subscription_id = int(command.args.strip())
    # Используем DummyNotifier в DEV, реальный в PROD
    notifier = DummyNotifier() if os.getenv("USE_DUMMY_NOTIFIER") == "1" else RealNotifier(bot, notify_config)
    sent = await sync_subscription(message.from_user.id, subscription_id, notifier)
    if sent > 0:
        await message.answer(f"Синхронизация завершена. Отправлено {sent} объявлений.")
    else:
        await message.answer("Новых объявлений не найдено.")
```

**Добавить функцию `sync_subscription` в том же файле (или импортировать из scripts).**

### 2.2 `src/notifier.py`
**Добавить проверку дедупликации перед отправкой:**

```python
async def notify_user_about_ad(
    bot: Bot,
    telegram_id: int,
    ad_id: str,
    ad_detail: dict[str, Any],
    subscription_id: int | None = None,
) -> bool:
    """Отправить уведомление пользователю, если ещё не отправлялось.
    Возвращает True, если отправлено, False если пропущено (дубликат)."""
    if await was_ad_sent(telegram_id, ad_id, subscription_id):
        LOGGER.info(
            "duplicate_skipped",
            extra={
                "event": "duplicate_skipped",
                "telegram_id": telegram_id,
                "ad_id": ad_id,
                "subscription_id": subscription_id,
            },
        )
        return False
    text = _format_ad_message(ad_detail)
    try:
        await bot.send_message(chat_id=telegram_id, text=text)
        await mark_ad_sent(telegram_id, ad_id, subscription_id)
        LOGGER.info(
            "notification_sent",
            extra={
                "event": "notification_sent",
                "telegram_id": telegram_id,
                "ad_id": ad_id,
                "subscription_id": subscription_id,
            },
        )
        return True
    except Exception as e:
        LOGGER.error(
            "notification_failed",
            extra={
                "event": "notification_failed",
                "telegram_id": telegram_id,
                "ad_id": ad_id,
                "error": str(e),
            },
        )
        return False
```

**Добавить конфиг `BACKFILL_LIMIT_PER_SUBSCRIPTION`:**

```python
def get_notify_config_from_env() -> NotifyConfig:
    return NotifyConfig(
        batch_limit=_get_int_env("NOTIFY_BATCH_LIMIT", 20),
        scan_pages=_get_int_env("NOTIFY_SCAN_PAGES", 3),
        page_size=_get_int_env("NOTIFY_PAGE_SIZE", 30),
        backfill_limit=_get_int_env("BACKFILL_LIMIT_PER_SUBSCRIPTION", 20),  # новое поле
    )
```

И добавить поле `backfill_limit` в `NotifyConfig`:

```python
@dataclass(frozen=True)
class NotifyConfig:
    batch_limit: int = 20
    scan_pages: int = 3
    page_size: int = 30
    backfill_limit: int = 20  # макс. количество объявлений в backfill
```

**В `send_catchup_for_user_subscription` использовать `backfill_limit` вместо жёсткого `batch_limit`.**

### 2.3 `src/storage.py`
**Добавить функцию `was_ad_sent` с учётом subscription_id (если ещё нет):**

```python
async def was_ad_sent(
    telegram_id: int,
    ad_id: str,
    subscription_id: int | None = None,
    db_path: Path | str = DB_PATH,
) -> bool:
    """Проверить, отправлялось ли объявление пользователю (с учётом подписки)."""
    async with aiosqlite.connect(db_path) as db:
        if subscription_id is not None:
            cursor = await db.execute(
                """
                SELECT 1 FROM user_seen_ads
                WHERE telegram_id = ? AND ad_id = ? AND source_subscription_id = ?
                LIMIT 1
                """,
                (telegram_id, ad_id, subscription_id),
            )
        else:
            cursor = await db.execute(
                """
                SELECT 1 FROM user_seen_ads
                WHERE telegram_id = ? AND ad_id = ?
                LIMIT 1
                """,
                (telegram_id, ad_id),
            )
        row = await cursor.fetchone()
        return row is not None
```

**Добавить функцию `mark_ad_sent` с subscription_id.**

### 2.4 `src/keyboards.py`
**Добавить кнопки для ручной синхронизации и переключения режима:**

```python
def get_inline_sync_button(subscription_id: int) -> InlineKeyboardMarkup:
    """Кнопка 'Проверить сейчас' для подписки."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Проверить сейчас",
                    callback_data=f"sync_sub:{subscription_id}",
                )
            ]
        ]
    )

def get_inline_mode_switch(subscription_id: int, current_mode: str) -> InlineKeyboardMarkup:
    """Кнопки переключения режима."""
    buttons = []
    if current_mode == "all":
        buttons.append(
            InlineKeyboardButton(
                text="🅱️ Переключить на 'Только новые'",
                callback_data=f"switch_mode:{subscription_id}:only_new",
            )
        )
    else:
        buttons.append(
            InlineKeyboardButton(
                text="🅰️ Переключить на 'Существующие + новые'",
                callback_data=f"switch_mode:{subscription_id}:all",
            )
        )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])
```

### 2.5 `src/services/poller.py`
**Добавить логирование событий `ids_received`, `new_ids_detected`, `notifications_sent`:**

В `run_once()` уже есть логирование, но можно добавить более детальное:

```python
logger.info(
    "ids_received",
    extra={
        "event": "ids_received",
        "city": self.city,
        "count": len(current_ids),
        "sample": list(current_ids)[:5] if current_ids else [],
    },
)
```

**В `process_ad` добавить замер времени доставки:**

```python
delivery_delay = (datetime.now(timezone.utc) - list_time).total_seconds()
logger.debug(
    "delivery_delay",
    extra={
        "event": "delivery_delay",
        "ad_id": ad_id,
        "city": self.city,
        "delay_seconds": delivery_delay,
    },
)
```

---

## 3. Новые переменные окружения

Добавить в `.env.example`:

```env
# Лимит backfill‑объявлений на одну подписку
BACKFILL_LIMIT_PER_SUBSCRIPTION=20

# Включить подробное логирование (DEBUG/INFO/WARNING/ERROR)
LOG_LEVEL=INFO

# Использовать DummyNotifier для разработки (1 – да, 0 – нет)
USE_DUMMY_NOTIFIER=1
```

---

## 4. Миграции БД

### 4.1 Миграция 006: добавить колонку `source_subscription_id` в `user_seen_ads`
**Файл `migrations/006_add_subscription_id_to_seen_ads.sql`:**

```sql
-- Добавляем колонку source_subscription_id, если её ещё нет
ALTER TABLE user_seen_ads ADD COLUMN source_subscription_id INTEGER REFERENCES subscriptions(id);
-- Создаём индекс для ускорения поиска по подписке
CREATE INDEX IF NOT EXISTS idx_user_seen_ads_subscription ON user_seen_ads(source_subscription_id);
```

### 4.2 Применение миграций
Добавить вызов этой миграции в `src/storage.py` в функцию `init_db` после создания таблиц.

---

## 5. Примеры коммитов

### Коммит 1: Базовая дедупликация
```
feat: добавить проверку was_ad_sent перед отправкой уведомления

- Добавлена функция was_ad_sent с поддержкой subscription_id
- В notifier.notify_user_about_ad пропускаем дубликаты
- Логирование события duplicate_skipped
```

### Коммит 2: Ручная синхронизация
```
feat: команда /sync_my_subscription для ручного backfill

- Новая команда в main.py
- Скрипт scripts/sync_subscription.py
- Кнопка "Проверить сейчас" в keyboards.py
```

### Коммит 3: Конфигурируемый backfill лимит
```
feat: конфиг BACKFILL_LIMIT_PER_SUBSCRIPTION

- Добавлено поле backfill_limit в NotifyConfig
- Использование лимита в send_catchup_for_user_subscription
- Обновлён .env.example
```

### Коммит 4: Логирование метрик
```
feat: структурированные логи для poller и notifier

- Логирование ids_received, new_ids_detected, notifications_sent
- Замер delivery_delay
- Обновлён debug_guide.md
```

### Коммит 5: Тесты backfill и дедупликации
```
test: добавить unit‑ и integration‑тесты

- tests/test_backfill.py
- tests/test_deduplication.py
- Обновлён testing_plan.md
```

---

## 6. Обратная совместимость
- Все изменения additive: не ломают существующий функционал.
- Новые колонки в БД допускают NULL, старые записи остаются валидными.
- Команда `/sync_my_subscription` опциональна, её отсутствие не влияет на работу бота.
- Конфиг `BACKFILL_LIMIT_PER_SUBSCRIPTION` по умолчанию равен 20 (как раньше).

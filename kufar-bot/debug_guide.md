# Инструкция по отладке Kufar Bot

## 1. Локальный запуск poller в режиме DEV

### 1.1 Требуемые переменные окружения
Создайте файл `.env` в корне проекта:

```env
USE_POLLING=1
USE_DUMMY_NOTIFIER=1
LOG_LEVEL=DEBUG
GBX_POLL_INTERVAL=60
BACKFILL_LIMIT_PER_SUBSCRIPTION=20
LOCATIONS_AUTO_REFRESH=0
DB_PATH=./data/db.sqlite
```

### 1.2 Запуск poller
```bash
cd kufar-bot
python -m src.main
```

Или напрямую через модуль `services.poller`:

```bash
python -c "
import asyncio
from services.poller import CityPoller, PollerRepository, DummyNotifier
from kufar.client import KufarClient

async def debug():
    repo = PollerRepository()
    client = KufarClient()
    notifier = DummyNotifier()
    poller = CityPoller('Минск', 60, client, repo, notifier)
    await poller.run_once()

asyncio.run(debug())
"
```

### 1.3 Запуск с подробным логированием
```bash
LOG_LEVEL=DEBUG python -m src.main 2>&1 | grep -E 'poll_start|ids_received|new_ids_detected|notification_sent'
```

---

## 2. Логирование

### 2.1 Уровни логирования
- `DEBUG` – детальная информация (запросы, ответы, промежуточные состояния).
- `INFO` – ключевые события (начало/конец опроса, отправка уведомлений).
- `WARNING` – нештатные ситуации, но не ошибки (например, город не найден).
- `ERROR` – ошибки, требующие внимания (падение API, исключения БД).

### 2.2 Примеры grep‑запросов для анализа логов

**Все события опроса для города Минск:**
```bash
grep -E 'poll_start|poll_completed' kufar-bot.log | grep -i minsk
```

**Получение ID объявлений:**
```bash
grep 'ids_received' kufar-bot.log | jq '.count, .city'
```

**Обнаружение новых ID:**
```bash
grep 'new_ids_detected' kufar-bot.log | jq '.count, .city'
```

**Отправленные уведомления:**
```bash
grep 'notification_sent' kufar-bot.log | jq '.ad_id, .city, .telegram_id'
```

**Ошибки обработки объявлений:**
```bash
grep 'ad_processing_error' kufar-bot.log
```

### 2.3 Структурированные логи (JSON)
При `LOG_LEVEL=DEBUG` логи выводятся в формате JSON (если настроено). Пример события:

```json
{
  "event": "poll_start",
  "city": "Минск",
  "timestamp": "2025-02-28T14:30:00Z"
}
```

Для фильтрации по полю `event` используйте `jq`:

```bash
cat kufar-bot.log | jq 'select(.event == "poll_start")'
```

---

## 3. SQL‑запросы для проверки состояния

### 3.1 Проверка таблицы `seen_ads`
**Сколько всего объявлений видел бот:**
```sql
SELECT city, COUNT(*) as seen_count
FROM seen_ads
GROUP BY city
ORDER BY seen_count DESC;
```

**Проверить, видел ли бот конкретное объявление в городе:**
```sql
SELECT COUNT(*) FROM seen_ads WHERE city='Минск' AND ad_id = 12345;
```

**Последние добавленные объявления:**
```sql
SELECT ad_id, city, list_time, detected_at
FROM seen_ads
ORDER BY detected_at DESC
LIMIT 10;
```

### 3.2 Проверка состояния опроса (`city_poll_state`)
**Последний timestamp опроса для каждого города:**
```sql
SELECT city, last_poll_timestamp
FROM city_poll_state
ORDER BY last_poll_timestamp DESC;
```

**Обновить timestamp вручную (для принудительного backfill):**
```sql
UPDATE city_poll_state
SET last_poll_timestamp = '2025-01-01T00:00:00Z'
WHERE city = 'Минск';
```

### 3.3 Проверка подписок пользователей
**Список всех подписок:**
```sql
SELECT s.id, s.telegram_id, s.location_id, s.rooms, s.price_min, s.price_max, s.created_at,
       us.delivery_mode, ss.anchor_ad_id, ss.last_scan_at
FROM subscriptions s
LEFT JOIN user_settings us ON s.telegram_id = us.telegram_id
LEFT JOIN subscription_state ss ON s.id = ss.subscription_id
ORDER BY s.created_at DESC;
```

**Подписки конкретного пользователя:**
```sql
SELECT * FROM subscriptions WHERE telegram_id = 123456789;
```

### 3.4 Проверка дедупликации (`user_seen_ads`)
**Уже отправленные пользователю объявления:**
```sql
SELECT ad_id, first_seen_at, first_sent_at, source_subscription_id
FROM user_seen_ads
WHERE telegram_id = 123456789
ORDER BY first_seen_at DESC;
```

**Проверить, отправлялось ли объявление пользователю:**
```sql
SELECT COUNT(*) FROM user_seen_ads
WHERE telegram_id = 123456789 AND ad_id = 987654321;
```

---

## 4. Имитация падения `fetch_ad_detail`

### 4.1 Через мок в тестах
Используйте `pytest‑httpx` или `unittest.mock`:

```python
import pytest
from unittest.mock import AsyncMock, patch

@pytest.mark.asyncio
async def test_fetch_ad_detail_failure():
    with patch('kufar.client.KufarClient.fetch_ad_detail',
               side_effect=httpx.HTTPStatusError("500", request=None, response=None)):
        client = KufarClient()
        with pytest.raises(httpx.HTTPStatusError):
            await client.fetch_ad_detail(12345)
```

### 4.2 Через прокси‑сервер (реальный сбой)
Запустите локальный прокси, который возвращает 500 на запросы к Kufar:

```bash
# Используйте mitmproxy или mock‑сервер
python -m http.server 9999 --bind 127.0.0.1
```

И настройте клиент на использование прокси:

```env
HTTP_PROXY=http://127.0.0.1:9999
```

### 4.3 Проверка поведения при ошибке
1. Убедитесь, что ошибка логируется (`ad_processing_error`).
2. Проверьте, что обработка других объявлений продолжается (не падает весь poller).
3. Убедитесь, что `last_poll_timestamp` обновлён даже при ошибках.

---

## 5. Принудительный запуск backfill

### 5.1 Способ 1: через SQL (сброс last_poll_timestamp)
```sql
UPDATE city_poll_state
SET last_poll_timestamp = '2025-01-01T00:00:00Z'
WHERE city = 'Минск';
```

После этого запустите poller – все объявления, опубликованные после этой даты, будут считаться новыми и отправлены как backfill.

### 5.2 Способ 2: через команду бота
Добавьте команду `/sync_my_subscription` (реализация требуется). Она должна:
1. Получить подписку пользователя.
2. Вызвать `send_catchup_for_user_subscription` с `DummyNotifier` (в DEV) или реальным ботом.
3. Отправить backfill‑уведомления.

### 5.3 Способ 3: через скрипт
Создайте файл `force_backfill.py`:

```python
import asyncio
from notifier import send_catchup_for_user_subscription, get_notify_config_from_env
from storage import list_subscriptions
from aiogram import Bot

async def main():
    bot = Bot(token=os.getenv('TELEGRAM_BOT_TOKEN'))
    config = get_notify_config_from_env()
    user_id = 123456789
    subs = await list_subscriptions(user_id)
    for sub in subs:
        await send_catchup_for_user_subscription(bot, user_id, sub, config)

if __name__ == '__main__':
    asyncio.run(main())
```

---

## 6. Отладка дедупликации

### 6.1 Включение подробного лога дедупликации
В коде `notifier.py` добавьте:

```python
LOGGER.debug(
    "deduplication_check",
    extra={
        "event": "deduplication_check",
        "telegram_id": telegram_id,
        "ad_id": ad_id,
        "already_sent": already_sent,
    },
)
```

### 6.2 Проверка race condition
Если два нотификатора пытаются отправить одно и то же объявление одновременно, используйте `SELECT ... FOR UPDATE` или `INSERT OR IGNORE` с проверкой после вставки.

**SQL для проверки:** 
```sql
BEGIN TRANSACTION;
SELECT * FROM user_seen_ads WHERE telegram_id = ? AND ad_id = ? FOR UPDATE;
-- если запись не существует, вставляем
INSERT OR IGNORE INTO user_seen_ads (...) VALUES (...);
COMMIT;
```

### 6.3 Логирование дубликатов
В `notifier.py` перед отправкой уведомления:

```python
if await was_ad_sent(telegram_id, ad_id):
    LOGGER.info(
        "duplicate_skipped",
        extra={
            "event": "duplicate_skipped",
            "telegram_id": telegram_id,
            "ad_id": ad_id,
        },
    )
    return
```

---

## 7. Мониторинг времени доставки

### 7.1 Логирование времени
В `notifier.send` добавьте:

```python
list_time = ad_detail.get('list_time')
if list_time:
    delivery_delay = (datetime.now(timezone.utc) - list_time).total_seconds()
    LOGGER.info(
        "delivery_delay",
        extra={
            "event": "delivery_delay",
            "ad_id": ad_id,
            "delay_seconds": delivery_delay,
        },
    )
```

### 7.2 Анализ задержек
```bash
grep 'delivery_delay' kufar-bot.log | jq '.delay_seconds' | stats.py
```

**Ожидание:** средняя задержка < 90 секунд при `GBX_POLL_INTERVAL=60`.

---

## 8. Частые проблемы и решения

### 8.1 «Бот не отправляет уведомления»
1. **Проверьте статус пользователя:** `SELECT * FROM user_settings WHERE telegram_id = ...`
2. **Проверьте, есть ли новые объявления:** `SELECT * FROM seen_ads WHERE city = ... ORDER BY list_time DESC LIMIT 5`
3. **Убедитесь, что poller работает:** проверьте логи на `poll_start` и `poll_completed`.
4. **Проверьте наличие подписок:** `SELECT * FROM subscriptions WHERE telegram_id = ...`

### 8.2 «Приходят дублирующие уведомления»
1. **Проверьте `user_seen_ads`:** нет ли записей с одинаковыми `telegram_id` и `ad_id`.
2. **Проверьте логи `duplicate_skipped`:** если их нет, дедупликация не срабатывает.
3. **Убедитесь, что `was_ad_sent` вызывается перед отправкой.**

### 8.3 «Backfill не работает»
1. **Проверьте режим подписки:** `SELECT delivery_mode FROM user_settings WHERE telegram_id = ...`
2. **Проверьте, есть ли подходящие объявления:** используйте поисковый API Kufar с теми же параметрами.
3. **Проверьте логи `backfill_sent` или `backfill_empty`.**

### 8.4 «Город не находится»
1. **Обновите locations.json:** `python -m kufar.seotools --refresh`
2. **Проверьте наличие города в файле:** `grep -i "минск" locations.json`
3. **Используйте location_id напрямую:** например, `240` для Минска.

---

## 9. Полезные команды

### 9.1 Просмотр логов в реальном времени
```bash
tail -f kufar-bot.log | jq -c '.event, .city, .ad_id?'
```

### 9.2 Очистка тестовых данных
```bash
sqlite3 data/db.sqlite "DELETE FROM seen_ads; DELETE FROM city_poll_state;"
```

### 9.3 Запуск тестового опроса для одного города
```bash
python -m scripts.debug_poller --city Минск --interval 10
```

### 9.4 Генерация тестового объявления
```python
# Вставить в БД как «новое»
INSERT INTO seen_ads (ad_id, city, list_time) VALUES (999999, 'Минск', datetime('now'));
```


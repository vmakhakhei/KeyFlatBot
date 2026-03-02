# Kufar Bot – Non‑Obvious Project‑Specific Information

## Runtime & Notification
- `USE_POLLING=1`: polling + background scheduler; `USE_POLLING=0`: webhook (`/api/telegram/webhook`) без scheduler.
- Anchor mechanism: подписки отслеживают `anchor_ad_id` и `last_scan_at`.
- Глобальная дедупликация по `(telegram_id, ad_id)`; режимы доставки `all`/`only_new`.

## Database & Migrations
- GBX geo‑indexes: таблицы `gbx_index`, `gbx_polygons` (миграция 003).
- Состояния подписок: `USER_STATUS_CONFIGURED_ACTIVE`, `USER_STATUS_CONFIGURED_PAUSED`, `USER_STATUS_IN_SETUP`.
- Миграции: SQL‑файлы в `migrations/` применяются автоматически; только additive изменения.

## Location & API
- `locations.json` маппит города на Kufar location IDs; атомарное обновление через временный файл.
- Автообновление если файл старше 30 дней и `LOCATIONS_AUTO_REFRESH=1`.
- Нормализация комнат: `"1,2"` → `"v.or:1,2"`, `"1-3"` → `"v.range:1-3"`.

## What Not to Change
- Синтаксис публичных команд (`/add`, `/list`, `/mode`).
- Обратная совместимость схемы БД (только добавление).
- Поддержка dual‑runtime (polling/webhook) без явного одобрения.
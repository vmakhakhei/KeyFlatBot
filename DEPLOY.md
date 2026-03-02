# Деплой Kufar Bot на Render

## Быстрый старт

1. Создайте репозиторий на GitHub и выполните первый push (см. план в `.cursor/plans/`).
2. В [Render Dashboard](https://dashboard.render.com) нажмите **New** → **Blueprint**.
3. Подключите репозиторий — Render автоматически обнаружит `render.yaml`.
4. Задайте переменные с `sync: false`:
   - `TELEGRAM_BOT_TOKEN` — токен от @BotFather
   - `WEBHOOK_BASE_URL` — `https://<your-service-name>.onrender.com` (после первого деплоя)
   - `TELEGRAM_WEBHOOK_SECRET` — случайная строка для проверки webhook
5. Нажмите **Apply** и дождитесь деплоя.
6. После деплоя обновите `WEBHOOK_BASE_URL` на фактический URL сервиса (если отличался) и выполните redeploy.

## SQLite и персистентность

На бесплатном тарифе Render использует ephemeral disk — данные SQLite теряются при рестарте. Для production подключите **Render Disk** или перейдите на внешнюю БД (Turso, PostgreSQL).

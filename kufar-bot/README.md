# Kufar Bot

Minimal async utilities for Kufar + Telegram bot skeleton.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Environment

Create `.env` (or copy `.env.example`) and set:

```
TELEGRAM_BOT_TOKEN=your_bot_token_here
USE_POLLING=1
LOCATIONS_AUTO_REFRESH=1
LOCATIONS_REFRESH_DAYS=30
LOCATIONS_REFRESH_TIMEOUT_SECONDS=20
WEBHOOK_BASE_URL=https://your-project.vercel.app
TELEGRAM_WEBHOOK_ROUTE=/telegram/webhook
TELEGRAM_WEBHOOK_PUBLIC_PATH=/api/telegram/webhook
TELEGRAM_WEBHOOK_SECRET=change_me
NOTIFY_BATCH_LIMIT=20
NOTIFY_SCAN_PAGES=3
NOTIFY_PAGE_SIZE=30
BACKFILL_LIMIT_PER_SUBSCRIPTION=20
LOG_LEVEL=INFO
USE_DUMMY_NOTIFIER=0
```

`LOCATIONS_AUTO_REFRESH=1` means the bot will refresh `locations.json` automatically when
the file is older than `LOCATIONS_REFRESH_DAYS` (default 30 days).

`USE_POLLING` is a feature flag:
- `1` -> old mode (`dp.start_polling`)
- `0` -> webhook mode via FastAPI

The bot now supports delivery mode configuration:
- `/mode` (show current)
- `/mode all` + `/mode all confirm`
- `/mode only_new` + `/mode only_new confirm`

## Run bot

```bash
python src/main.py
```

Or using wrapper (no PYTHONPATH needed):

```bash
python main.py
```

If `USE_POLLING=0`, `python src/main.py` starts a local FastAPI server for webhooks.

## Vercel Webhook Mode

Set `USE_POLLING=0` in Vercel env vars and deploy. ASGI entrypoint is:

- `api/index.py`

Webhook endpoint path (default):

- `/api/telegram/webhook`

The app auto-calls `setWebhook` on startup when `WEBHOOK_BASE_URL` is configured.

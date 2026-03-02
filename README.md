# Kufar Async Parser (Skeleton)

Minimal Python 3.11 async parsing skeleton using `asyncio` + `httpx`.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Configure

Copy `.env.example` to `.env` and edit values.

## Run

```bash
python -m kufar_parser.main
```

## Notes

- The endpoint path in `KufarClient` is a placeholder (`/search`).
- Adjust response mapping in `client.py` once the real API format is known.

## GitHub и деплой

1. Создайте репозиторий на [github.com/new](https://github.com/new) (без README/.gitignore).
2. Выполните: `git remote add origin https://github.com/YOUR_USERNAME/KeyFlatNew.git && git add . && git commit -m "Initial commit" && git push -u origin main`
3. Деплой бота на Render: см. [DEPLOY.md](DEPLOY.md)

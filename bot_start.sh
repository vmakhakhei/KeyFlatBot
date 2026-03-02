#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOT_DIR="$ROOT/kufar-bot"
MAIN="$BOT_DIR/src/main.py"

PIDFILE="/tmp/keyflat_bot.pid"
LOGFILE="/tmp/keyflat_bot.log"

: "${USE_POLLING:=1}"

if [[ ! -f "$MAIN" ]]; then
  echo "ERROR: not found: $MAIN" >&2
  exit 1
fi

PYTHON="python3"
if [[ -d "$BOT_DIR/.venv/bin" ]]; then
  if [[ -x "$BOT_DIR/.venv/bin/python" ]]; then
    PYTHON="$BOT_DIR/.venv/bin/python"
  elif [[ -x "$BOT_DIR/.venv/bin/python3" ]]; then
    PYTHON="$BOT_DIR/.venv/bin/python3"
  else
    # Fallback for versioned python binary names (e.g. python3.13)
    VENV_PY="$(ls "$BOT_DIR/.venv/bin"/python3.* 2>/dev/null | head -n 1 || true)"
    if [[ -n "${VENV_PY}" && -x "${VENV_PY}" ]]; then
      PYTHON="${VENV_PY}"
    fi
  fi
fi

echo "=== KeyFlat Bot Startup ==="
echo "USE_POLLING=$USE_POLLING"
echo "Python: $PYTHON"
echo "Main: $MAIN"
echo

# Check for existing bot processes BEFORE stopping
echo "Checking for existing bot processes..."
EXISTING_PROCESSES="$(ps -axo pid=,command= | grep -E "(python|Python).*main\.py" | grep -v grep || true)"
if [[ -n "$EXISTING_PROCESSES" ]]; then
  echo "Found existing bot processes:"
  echo "$EXISTING_PROCESSES"
  echo
  echo "Stopping existing processes..."
  "$ROOT/bot_stop.sh"
else
  echo "No existing bot processes found."
fi

echo
echo "Starting bot..."
echo "Log file: $LOGFILE"

mkdir -p "$(dirname "$LOGFILE")"
: >"$LOGFILE"

cd "$BOT_DIR"

# Start without pipelines so PID belongs to python, not to tee/shell wrapper.
echo "Launching: $PYTHON -u $MAIN"
env USE_POLLING="$USE_POLLING" "$PYTHON" -u "$MAIN" >>"$LOGFILE" 2>&1 &
BOT_PID="$!"

echo "$BOT_PID" >"$PIDFILE"
sleep 0.5  # Give process time to start

if ! ps -p "$BOT_PID" >/dev/null 2>&1; then
  echo "ERROR: Bot exited immediately. Last log lines:" >&2
  tail -n 60 "$LOGFILE" >&2 || true
  echo
  echo "Check for TelegramConflictError or other issues in the log."
  exit 1
fi

echo
echo "=== Bot Started Successfully ==="
echo "PID: $BOT_PID"
echo "Python: $PYTHON"
echo "Log: $LOGFILE"
echo "PID file: $PIDFILE"
echo
echo "To check status: ./bot_status.sh"
echo "To stop: ./bot_stop.sh"
echo "To view logs: tail -f $LOGFILE"

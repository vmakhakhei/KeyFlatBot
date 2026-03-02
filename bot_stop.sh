#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOT_DIR="$ROOT/kufar-bot"
MAIN="$BOT_DIR/src/main.py"

PIDFILE="/tmp/keyflat_bot.pid"

kill_pid() {
  local pid="$1"
  if [[ -z "${pid}" ]]; then
    return 0
  fi
  if ! ps -p "$pid" >/dev/null 2>&1; then
    return 0
  fi

  kill "$pid" >/dev/null 2>&1 || true

  # Wait up to ~5s
  for _ in {1..50}; do
    if ! ps -p "$pid" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.1
  done

  kill -9 "$pid" >/dev/null 2>&1 || true
}

echo "Stopping bot..."

# 1) Stop PID from pidfile first (fast path).
if [[ -f "$PIDFILE" ]]; then
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  kill_pid "$PID"
  rm -f "$PIDFILE"
fi

# 2) Hard cleanup: kill any remaining processes that match this repo's main.py.
if [[ -f "$MAIN" ]]; then
  # pgrep -f returns all PIDs where the full command contains $MAIN.
  PIDS="$(pgrep -f "$MAIN" || true)"
  if [[ -n "$PIDS" ]]; then
    while IFS= read -r pid; do
      kill_pid "$pid"
    done <<<"$PIDS"
  fi
fi

# 2b) Extra cleanup: kill older launch patterns that run from BOT_DIR with a relative src/main.py.
# This avoids TelegramConflictError when an old polling pipeline is still alive.
if [[ -d "$BOT_DIR" ]]; then
  ps -axo pid=,command= | while read -r pid cmd; do
    [[ -z "${pid}" ]] && continue
    if [[ "$cmd" == *"$BOT_DIR"* && "$cmd" == *"src/main.py"* ]]; then
      kill_pid "$pid"
    fi
  done
fi

# 2c) EXTRA CRITICAL CLEANUP: Find ALL Python processes running main.py ANYWHERE
# This catches processes launched from different directories (like src/ instead of kufar-bot/)
echo "Searching for all Python processes running main.py..."
ps -axo pid=,command= | grep -E "(python|Python).*main\.py" | grep -v grep || true | while read -r pid cmd; do
  [[ -z "${pid}" ]] && continue
  echo "Found bot process (from anywhere): PID=$pid, CMD=$cmd"
  kill_pid "$pid"
done

# 3) Verify nothing is left.
echo "Verifying no bot processes remain..."
REMAINING_PIDS=""
if [[ -f "$MAIN" ]]; then
  REMAINING_PIDS="$(pgrep -f "$MAIN" || true)"
fi

# Also check for any Python processes with main.py
EXTRA_PIDS="$(ps -axo pid=,command= | grep -E "(python|Python).*main\.py" | grep -v grep | awk '{print $1}' 2>/dev/null || true)"
REMAINING_PIDS="$REMAINING_PIDS $EXTRA_PIDS"

# Clean up: remove extra spaces and empty strings
CLEANED_PIDS=""
for pid in $REMAINING_PIDS; do
  if [[ -n "$pid" ]] && [[ "$pid" =~ ^[0-9]+$ ]]; then
    CLEANED_PIDS="$CLEANED_PIDS $pid"
  fi
done
CLEANED_PIDS="${CLEANED_PIDS## }"  # Remove leading space

if [[ -n "$CLEANED_PIDS" ]]; then
  echo "WARNING: some bot processes still appear to be running:" >&2
  ps -p "$CLEANED_PIDS" -o pid=,command= 2>/dev/null || true
  echo "Forcing kill with SIGKILL..."
  kill -9 $CLEANED_PIDS 2>/dev/null || true
  sleep 1
fi

# Final check
FINAL_PIDS="$(ps -axo pid=,command= | grep -E "(python|Python).*main\.py" | grep -v grep | awk '{print $1}' 2>/dev/null || true)"
if [[ -n "$FINAL_PIDS" ]]; then
  echo "ERROR: Could not stop all bot processes. Remaining PIDs: $FINAL_PIDS" >&2
  exit 1
fi

echo "Bot stopped successfully."

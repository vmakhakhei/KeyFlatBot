#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOT_DIR="$ROOT/kufar-bot"
MAIN_ABS="$BOT_DIR/src/main.py"

PIDFILE="/tmp/keyflat_bot.pid"
LOGFILE="/tmp/keyflat_bot.log"

echo "KeyFlat bot status"
echo "cwd: $ROOT"
echo

echo "=== ALL BOT PROCESSES (comprehensive search) ==="

# Method 1: Processes matching exact main.py path
echo "1) Processes matching exact path: $MAIN_ABS"
if pgrep -f "$MAIN_ABS" >/dev/null 2>&1; then
  pgrep -af "$MAIN_ABS"
else
  echo "(none)"
fi

# Method 2: Processes in BOT_DIR with src/main.py
echo
echo "2) Processes in $BOT_DIR with src/main.py"
if ps -axo pid=,command= | grep -F "$BOT_DIR" | grep -F "src/main.py" >/dev/null 2>&1; then
  ps -axo pid=,command= | grep -F "$BOT_DIR" | grep -F "src/main.py" | grep -v "bot_status.sh" || true
else
  echo "(none)"
fi

# Method 3: ANY Python process running main.py (catch-all)
echo
echo "3) ANY Python process running main.py (catch-all)"
BOT_PROCESSES="$(ps -axo pid=,command= | grep -E "(python|Python).*main\.py" | grep -v grep | grep -v "bot_status.sh" || true)"
if [[ -n "$BOT_PROCESSES" ]]; then
  echo "$BOT_PROCESSES"
else
  echo "(none)"
fi

echo
echo "=== BOT MANAGEMENT ==="
echo "PID file: $PIDFILE"
if [[ -f "$PIDFILE" ]]; then
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  echo "pid=$PID"
  if [[ -n "${PID}" ]] && ps -p "$PID" >/dev/null 2>&1; then
    echo "pid is running:"
    ps -p "$PID" -o pid=,command= || true
  else
    echo "pid is not running"
  fi
else
  echo "(missing)"
fi

echo
echo "Log file: $LOGFILE"
if [[ -f "$LOGFILE" ]]; then
  echo "size=$(wc -c <"$LOGFILE" | tr -d ' ') bytes"
  echo "last modified: $(stat -f "%Sm" "$LOGFILE" 2>/dev/null || date -r "$LOGFILE")"
  echo "tail (last 20 lines):"
  tail -n 20 "$LOGFILE" || true
else
  echo "(missing)"
fi

echo
echo "=== TELEGRAM CONFLICT CHECK ==="
# Check if there are multiple processes (potential TelegramConflictError)
PROCESS_COUNT=$(echo "$BOT_PROCESSES" | wc -l | tr -d ' ')
if [[ $PROCESS_COUNT -gt 1 ]]; then
  echo "WARNING: Found $PROCESS_COUNT bot processes! This will cause TelegramConflictError."
  echo "Run ./bot_stop.sh to stop all processes, then ./bot_start.sh to start fresh."
elif [[ $PROCESS_COUNT -eq 1 ]]; then
  echo "OK: Only 1 bot process found."
else
  echo "OK: No bot processes running."
fi

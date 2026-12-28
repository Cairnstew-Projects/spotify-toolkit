#!/usr/bin/env bash
# Start/stop/status the NiceGUI web app in the background.
#
# Used by .envrc to auto-start the web UI on direnv enter, and available
# manually:
#
#   scripts/webui.sh start|stop|restart|status
#
# Environment overrides: SPM_WEB_HOST, SPM_WEB_PORT, SPM_WEB_LOG.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

HOST="${SPM_WEB_HOST:-127.0.0.1}"
PORT="${SPM_WEB_PORT:-8080}"
IDLE_TIMEOUT="${SPM_WEB_IDLE_TIMEOUT:-60}"
STATE_DIR="$ROOT/.direnv"
PID_FILE="$STATE_DIR/webui.pid"
LOG_FILE="${SPM_WEB_LOG:-$STATE_DIR/webui.log}"
URL="http://$HOST:$PORT/"

PYTHON="${PYTHON:-$ROOT/.direnv/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python || true)"
fi

is_up() {
  "$PYTHON" - "$HOST" "$PORT" >/dev/null 2>&1 <<'PY'
import socket, sys
sock = socket.socket()
sock.settimeout(0.5)
try:
    sock.connect((sys.argv[1], int(sys.argv[2])))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
}

pid_alive() {
  local pid="${1:-}"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  if [[ -r "/proc/$pid/cmdline" ]]; then
    tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q "spotify_playlist_manager.webapp" || return 1
  fi
  return 0
}

start() {
  if is_up; then
    echo "webui: already running at $URL"
    return 0
  fi
  mkdir -p "$STATE_DIR" "$(dirname "$LOG_FILE")"
  nohup "$PYTHON" -m spotify_playlist_manager.webapp \
    --host "$HOST" --port "$PORT" --no-browser \
    --idle-timeout "$IDLE_TIMEOUT" \
    >>"$LOG_FILE" 2>&1 </dev/null &
  local pid=$!
  echo "$pid" >"$PID_FILE"
  for _ in $(seq 1 50); do
    if is_up; then
      echo "webui: started at $URL (pid $pid, log $LOG_FILE)"
      return 0
    fi
    if ! pid_alive "$pid"; then
      echo "webui: failed to start; see $LOG_FILE" >&2
      tail -n 20 "$LOG_FILE" >&2 || true
      rm -f "$PID_FILE"
      return 1
    fi
    sleep 0.1
  done
  echo "webui: timed out waiting for $URL (pid $pid)" >&2
  return 1
}

stop() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    rm -f "$PID_FILE"
    if pid_alive "$pid"; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 50); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
      done
      kill -9 "$pid" 2>/dev/null || true
      echo "webui: stopped (pid $pid)"
      return 0
    fi
  fi
  echo "webui: no managed process to stop"
}

status() {
  local pid=""
  [[ -f "$PID_FILE" ]] && pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if is_up; then
    echo "webui: running at $URL${pid:+ (pid $pid)}"
    return 0
  fi
  echo "webui: not running"
  return 1
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *)
    echo "usage: $0 {start|stop|restart|status}" >&2
    exit 2
    ;;
esac

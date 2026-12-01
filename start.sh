#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
if [ -f .env ]; then set -a; . ./.env; set +a; fi
mkdir -p runtime/pids runtime/logs

start_one() {
  local name="$1" pid_file="$2" log_file="$3"; shift 3
  if [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null; then
    echo "[$name] already running (pid $(cat "$pid_file"))"
    return 0
  fi
  nohup "$@" > "$log_file" 2>&1 &
  echo $! > "$pid_file"
  echo "[$name] started (pid $!)"
}

start_one backend runtime/pids/backend.pid runtime/logs/backend.log \
  env PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" python3 -m uvicorn p05_01_service:app \
  --host "${P05_API_HOST:-127.0.0.1}" --port "${P05_API_PORT:-8101}"

if [ ! -x console/node_modules/.bin/vite ]; then
  echo "frontend dependencies missing; run: cd console && npm install --cache .npm-cache"
  exit 1
fi
start_one console runtime/pids/console.pid runtime/logs/console.log \
  node console/node_modules/vite/bin/vite.js console --host 127.0.0.1 --port "${P05_CONSOLE_PORT:-5174}"

echo "waiting for backend..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${P05_API_PORT:-8101}/api/v1/health" >/dev/null 2>&1; then break; fi
  sleep 0.5
done
echo "waiting for console..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${P05_CONSOLE_PORT:-5174}/" >/dev/null 2>&1; then break; fi
  sleep 0.5
done
echo "Backend : http://127.0.0.1:${P05_API_PORT:-8101}"
echo "Console : http://127.0.0.1:${P05_CONSOLE_PORT:-5174}"
echo "Logs    : runtime/logs/"

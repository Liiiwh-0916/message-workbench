#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
for name in backend console; do
  pid_file="runtime/pids/${name}.pid"
  if [ ! -f "$pid_file" ]; then echo "[$name] not running"; continue; fi
  pid="$(cat "$pid_file")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
    kill -9 "$pid" 2>/dev/null || true
    echo "[$name] stopped (pid $pid)"
  else
    echo "[$name] stale pid ($pid)"
  fi
  rm -f "$pid_file"
done

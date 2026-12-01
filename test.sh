#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
python3 -m unittest discover -s tests -q
python3 p06_stress.py >/dev/null
python3 p06_audit.py >/dev/null
cd console
npm run build
echo "All tests, P06 stress/audit and frontend build passed."

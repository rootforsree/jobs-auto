#!/usr/bin/env bash
# jobs-auto one-command setup: bash install.sh
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3 || true)
[ -n "$PY" ] || { echo "Python 3.10+ required. Install it from python.org, then rerun."; exit 1; }
"$PY" - <<'CHECK'
import sys
if sys.version_info < (3, 10):
    sys.exit(f"Python 3.10+ required, found {sys.version.split()[0]}")
print("Python", sys.version.split()[0], "ok")
CHECK
[ -d venv ] || "$PY" -m venv venv
./venv/bin/pip install -q --upgrade pip
[ -f requirements.txt ] && ./venv/bin/pip install -q -r requirements.txt || true
mkdir -p profiles queue
echo "Done. Next: ./venv/bin/python onboard.py"

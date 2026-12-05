#!/usr/bin/env bash
# Local fallback: SQLite + inline processing. Starts the API in the background and runs the demo.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .run data
export VG_QUEUE_BACKEND=inline
export VG_DATABASE_URL="${VG_DATABASE_URL:-sqlite:///$PWD/data/voiceguard.db}"
if [ -f .run/api.pid ] && kill -0 "$(cat .run/api.pid)" 2>/dev/null; then
  echo "API already running (pid $(cat .run/api.pid))"
else
  uv run --frozen voiceguard api --host 127.0.0.1 --port 8000 > .run/api.log 2>&1 &
  echo $! > .run/api.pid
fi
uv run --frozen python scripts/demo.py --base http://127.0.0.1:8000
echo
echo "Dashboard + API: http://localhost:8000   (docs: http://localhost:8000/docs)   logs: .run/api.log"
echo "Stop with: make down"

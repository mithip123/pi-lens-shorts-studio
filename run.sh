#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
# Load .env if present
if [ -f .env ]; then set -a; . ./.env; set +a; fi
# Prefer a venv python if it exists
PY=${PYTHON:-python3}
exec "$PY" -m app.server

#!/usr/bin/env bash
# Launch the Python DDB Knowledge Agent.
# Requires: GOOGLE_API_KEY in the environment and PostgreSQL up on localhost:5432
# (start it with ../apptainer/start-db.sh). Uses python/.venv if present.
set -euo pipefail
cd "$(dirname "$0")"

module load apptainer 2>/dev/null || true   # only needed if you also manage the DB here

if [[ -d .venv ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

: "${GOOGLE_API_KEY:?Set GOOGLE_API_KEY (the Gemini models require it)}"

PORT="${SERVER_PORT:-8090}"
echo ">> starting uvicorn on 0.0.0.0:${PORT}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT}"

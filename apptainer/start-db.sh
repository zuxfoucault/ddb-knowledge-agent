#!/usr/bin/env bash
# Apptainer equivalent of `docker-compose up -d` for the PostgreSQL + pgvector stack.
# Rootless: runs as your own UID, shares the host network (no port mapping needed),
# and uses bind-mounted host directories instead of named volumes.
set -euo pipefail

module load apptainer 2>/dev/null || true

# ---- config (matches docker-compose.yml) -----------------------------------
POSTGRES_DB=ddb_agent
POSTGRES_USER=user
POSTGRES_PASSWORD=password

BASE="${PWD}/.apptainer-pg"          # all state lives here (add to .gitignore)
DATA="${BASE}/data"                  # -> /var/lib/postgresql/data  (was the named volume)
RUN="${BASE}/run"                    # -> /var/run/postgresql       (writable socket dir)
SIF="${BASE}/pgvector_pg16.sif"      # the image, converted to a SIF file
INSTANCE=ddb-postgres

mkdir -p "${DATA}" "${RUN}"

# ---- build the image once (docker:// -> .sif) ------------------------------
if [[ ! -f "${SIF}" ]]; then
  echo ">> pulling pgvector/pgvector:pg16 into ${SIF} (one-time)..."
  apptainer pull "${SIF}" docker://pgvector/pgvector:pg16
fi

# ---- start it in the background (the `-d` equivalent) ----------------------
apptainer instance start \
  --bind "${DATA}:/var/lib/postgresql/data" \
  --bind "${RUN}:/var/run/postgresql" \
  --env "POSTGRES_DB=${POSTGRES_DB}" \
  --env "POSTGRES_USER=${POSTGRES_USER}" \
  --env "POSTGRES_PASSWORD=${POSTGRES_PASSWORD}" \
  --env "PGDATA=/var/lib/postgresql/data" \
  "${SIF}" "${INSTANCE}"

echo ">> postgres starting as instance '${INSTANCE}'"
echo ">> connect at: postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:5432/${POSTGRES_DB}"
echo ">> logs:   apptainer instance list ; cat ~/.apptainer/instances/logs/*/${INSTANCE}.*"
echo ">> wait for readiness:"
echo "     apptainer exec instance://${INSTANCE} pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}"

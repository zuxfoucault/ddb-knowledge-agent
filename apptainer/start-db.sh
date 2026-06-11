#!/usr/bin/env bash
# Apptainer equivalent of `docker-compose up -d` for the PostgreSQL + pgvector stack.
# Rootless: runs as your own UID, shares the host network (no port mapping needed),
# and uses bind-mounted host directories instead of named volumes.
#
# NOTE: we use `apptainer run`/`exec`, NOT `apptainer instance start`. These OCI
# images carry their startup only in the *runscript*; `instance start` runs the
# (empty) startscript and would launch a container with no postgres inside.
set -euo pipefail

module load apptainer 2>/dev/null || true

# ---- config (matches docker-compose.yml) -----------------------------------
POSTGRES_DB=ddb_agent
POSTGRES_USER=user
POSTGRES_PASSWORD=password
PGPORT="${PGPORT:-5432}"
# pgweb's image hardcodes 8081; on a shared node it's often taken. Override with
# `PGWEB_PORT=8090 ./apptainer/start-db.sh`. We bypass the entrypoint to set it.
PGWEB_PORT="${PGWEB_PORT:-8081}"

BASE="${PWD}/.apptainer-pg"          # all state lives here (gitignored)
DATA="${BASE}/data"                  # -> /var/lib/postgresql/data  (was the named volume)
RUN="${BASE}/run"                    # -> /var/run/postgresql       (writable socket dir)
SIF="${BASE}/pgvector_pg16.sif"
PGWEB_SIF="${BASE}/pgweb.sif"
PG_PID="${BASE}/postgres.pid"
PGWEB_PID="${BASE}/pgweb.pid"
mkdir -p "${DATA}" "${RUN}"

# ---- build the images once (docker:// -> .sif) -----------------------------
if [[ ! -f "${SIF}" ]]; then
  echo ">> pulling pgvector/pgvector:pg16 into ${SIF} (one-time)..."
  apptainer pull "${SIF}" docker://pgvector/pgvector:pg16
fi
if [[ ! -f "${PGWEB_SIF}" ]]; then
  echo ">> pulling sosedoff/pgweb into ${PGWEB_SIF} (one-time)..."
  apptainer pull "${PGWEB_SIF}" docker://sosedoff/pgweb
fi

# ---- refuse to double-start ------------------------------------------------
if [[ -f "${PG_PID}" ]] && kill -0 "$(cat "${PG_PID}")" 2>/dev/null; then
  echo ">> postgres already running (pid $(cat "${PG_PID}")). Run stop-db.sh first." >&2
  exit 1
fi

# ---- start postgres via the runscript, in the background -------------------
nohup apptainer run \
  --bind "${DATA}:/var/lib/postgresql/data" \
  --bind "${RUN}:/var/run/postgresql" \
  --env "POSTGRES_DB=${POSTGRES_DB}" \
  --env "POSTGRES_USER=${POSTGRES_USER}" \
  --env "POSTGRES_PASSWORD=${POSTGRES_PASSWORD}" \
  --env "PGDATA=/var/lib/postgresql/data" \
  "${SIF}" postgres -c listen_addresses='*' -c port="${PGPORT}" \
  > "${BASE}/postgres.log" 2>&1 &
echo $! > "${PG_PID}"

# ---- wait for postgres, then start pgweb -----------------------------------
# pgweb exits if it can't reach the DB at startup, so block until it's ready.
echo ">> waiting for postgres to accept connections..."
ready=0
for _ in $(seq 1 30); do
  if apptainer exec --bind "${RUN}:/var/run/postgresql" "${SIF}" \
       pg_isready -h 127.0.0.1 -p "${PGPORT}" -U "${POSTGRES_USER}" -q 2>/dev/null; then
    ready=1; break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  echo ">> postgres did not become ready; see ${BASE}/postgres.log" >&2
  exit 1
fi

# Bail early with a clear message if the pgweb port is taken (common on shared nodes).
if ss -ltn 2>/dev/null | grep -q ":${PGWEB_PORT}\b"; then
  echo ">> port ${PGWEB_PORT} is already in use. Re-run with PGWEB_PORT=<free port>." >&2
  exit 1
fi

# `exec /usr/bin/pgweb ...` bypasses the image's baked-in `--listen=8081`.
# Host network is shared, so pgweb reaches the DB at 127.0.0.1 (no container DNS).
nohup apptainer exec \
  --env "PGWEB_DATABASE_URL=postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${PGPORT}/${POSTGRES_DB}?sslmode=disable" \
  "${PGWEB_SIF}" /usr/bin/pgweb --bind=0.0.0.0 --listen="${PGWEB_PORT}" \
  > "${BASE}/pgweb.log" 2>&1 &
echo $! > "${PGWEB_PID}"

echo ">> postgres running (pid $(cat "${PG_PID}"))   log: ${BASE}/postgres.log"
echo ">> pgweb   running (pid $(cat "${PGWEB_PID}")) log: ${BASE}/pgweb.log"
echo ">> connect:  postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${PGPORT}/${POSTGRES_DB}"
echo ">> pgweb UI: http://127.0.0.1:${PGWEB_PORT}"

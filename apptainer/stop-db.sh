#!/usr/bin/env bash
# Apptainer equivalent of `docker-compose down`.
# Your data survives in ./.apptainer-pg/data (the bind mount); delete that dir to wipe it.
set -euo pipefail
module load apptainer 2>/dev/null || true

BASE="${PWD}/.apptainer-pg"

stop_pid() { # $1=pidfile $2=label
  local pf="$1" label="$2" pid
  [[ -f "${pf}" ]] || { echo ">> ${label}: no pidfile, skipping"; return; }
  pid="$(cat "${pf}")"
  if kill -0 "${pid}" 2>/dev/null; then
    kill "${pid}" 2>/dev/null || true        # SIGTERM -> clean postgres shutdown
    for _ in $(seq 1 10); do kill -0 "${pid}" 2>/dev/null || break; sleep 1; done
    kill -9 "${pid}" 2>/dev/null || true
    echo ">> ${label}: stopped (pid ${pid})"
  else
    echo ">> ${label}: not running"
  fi
  rm -f "${pf}"
}

stop_pid "${BASE}/pgweb.pid"    pgweb
stop_pid "${BASE}/postgres.pid" postgres
echo ">> stopped. data preserved in ${BASE}/data"

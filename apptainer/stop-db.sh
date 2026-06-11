#!/usr/bin/env bash
# Apptainer equivalent of `docker-compose down`.
# Your data survives in ./.apptainer-pg/data (the bind mount); delete that dir to wipe it.
set -euo pipefail
module load apptainer 2>/dev/null || true
apptainer instance stop ddb-postgres || true
echo ">> stopped. data preserved in ./.apptainer-pg/data"

#!/usr/bin/env bash
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env"
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="$TAMS_REDIS_URL"
export JWT_SECRET="$TAMS_JWT_SECRET"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
cd "$STORE/backend" || exit 1
exec /opt/tams/venv/bin/python scripts/fill_dept_category_coverage.py "$@"

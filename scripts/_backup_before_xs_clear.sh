#!/bin/bash
set -e
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
OUT=/mnt/h/档案/scripts/tams-pre-xs-clear-$(date +%Y%m%d-%H%M%S).dump
pg_dump "$PSQL_URL" -Fc -f "$OUT"
ls -la "$OUT"

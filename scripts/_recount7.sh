#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 14:05 后 operation_log（archive 相关）=="
q "SELECT id, username, module, operation_type, target_type, target_id, created_at FROM operation_log WHERE created_at > '2026-11-18 14:05' ORDER BY id DESC LIMIT 40;"

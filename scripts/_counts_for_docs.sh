#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
q "SELECT 'status', status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1,2;"
q "SELECT 'maint_chain', count(*) FROM archive WHERE deleted_at IS NULL AND maintenance_item_id IS NOT NULL;"
q "SELECT 'ledger_only', count(*) FROM archive WHERE deleted_at IS NULL AND maintenance_item_id IS NULL AND department_id IS NOT NULL;"
q "SELECT 'pool', count(*) FROM archive WHERE deleted_at IS NULL AND department_id IS NULL;"
q "SELECT 'per_dept', d.name, count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id WHERE a.deleted_at IS NULL GROUP BY 1 ORDER BY 1;"

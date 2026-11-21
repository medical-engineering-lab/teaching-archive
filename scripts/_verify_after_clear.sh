#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== global counts =="
q "SELECT 'archive', count(*) FROM archive WHERE deleted_at IS NULL;"
q "SELECT 'archive_by_dept', COALESCE(d.name,'(pool)'), count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id WHERE a.deleted_at IS NULL GROUP BY 1,2;"
q "SELECT 'maintenance_item', count(*) FROM maintenance_item;"
q "SELECT 'annual_task', count(*) FROM archive_annual_task WHERE deleted_at IS NULL;"
q "SELECT 'task_item', count(*) FROM archive_annual_task_item WHERE deleted_at IS NULL;"
q "SELECT 'users', count(*) FROM sys_user;"
q "SELECT 'review_grant', count(*) FROM review_grant;"

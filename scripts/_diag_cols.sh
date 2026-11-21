#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== archive columns =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='archive' ORDER BY ordinal_position;"
echo "== archive sample (XS) =="
q "SELECT * FROM archive WHERE department_id=(SELECT id FROM department WHERE code='R-JX-XS') ORDER BY id LIMIT 3;"
echo "== maintenance_item columns =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='maintenance_item' ORDER BY ordinal_position;"
echo "== annual_task columns =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='archive_annual_task' ORDER BY ordinal_position;"

#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 档案状态 =="; q "SELECT status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1 ORDER BY 1;"
echo "== 维护链路档案（maintenance_item_id 非空）=="; q "SELECT count(*) FROM archive WHERE deleted_at IS NULL AND maintenance_item_id IS NOT NULL;"
echo "== 维护项 =="; q "SELECT title, status, count(*) FROM maintenance_item GROUP BY 1,2 ORDER BY 1,2;"
echo "== 维护项总数 =="; q "SELECT count(*) FROM maintenance_item;"
echo "== 各室档案 =="; q "SELECT d.name, count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id WHERE a.deleted_at IS NULL GROUP BY 1 ORDER BY 1;"

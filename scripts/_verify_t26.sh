#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 集体备课记录 维护项 =="; q "SELECT count(*) FROM maintenance_item WHERE title='集体备课记录（演示表）';"
echo "== 对应档案（840-848）=="; q "SELECT count(*) FROM archive WHERE id IN (840,841,842,843,844,845,846,847,848);"
echo "== 全局档案数 =="; q "SELECT status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1 ORDER BY 1;"
echo "== 维护项总数 =="; q "SELECT count(*) FROM maintenance_item;"
echo "== 剩余维护项标题 =="; q "SELECT title, status, count(*) FROM maintenance_item GROUP BY 1,2 ORDER BY 1,2;"

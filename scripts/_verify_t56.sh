#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 学生奖励 维护项 =="; q "SELECT count(*) FROM maintenance_item WHERE title='学生奖励记录（演示表）';"
echo "== 维护项全景 =="; q "SELECT f.form_no, f.name, m.status, count(*) FROM maintenance_item m JOIN archive_form f ON m.form_id=f.id GROUP BY 1,2,3 ORDER BY 1,2;"
echo "== 维护项总数 =="; q "SELECT count(*) FROM maintenance_item;"
echo "== 档案状态 =="; q "SELECT status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1;"

#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== T56 学生奖励 维护项的 archive_id =="
q "SELECT m.id, m.archive_id, a.status, a.name FROM maintenance_item m LEFT JOIN archive a ON m.archive_id=a.id WHERE m.title='学生奖励记录（演示表）' ORDER BY m.id;"
echo "== 名称含「演示表」或「学生奖励」的 archive =="
q "SELECT id, name, status, archive_no FROM archive WHERE name LIKE '%学生奖励%' OR name LIKE '%演示表%' ORDER BY id;"
echo "== 全部草稿档案 =="
q "SELECT id, name, status, department_id FROM archive WHERE deleted_at IS NULL AND status='draft' ORDER BY id;"
echo "== 按 name 分组（前 20）=="
q "SELECT name, status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1,2 ORDER BY 3 DESC, 1 LIMIT 20;"

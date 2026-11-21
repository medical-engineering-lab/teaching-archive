#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 维护项标题统计（含「演示表」）=="
q "SELECT title, status, count(*) FROM maintenance_item GROUP BY title, status ORDER BY title, status;"
echo "== 「集体备课记录（演示表）」维护项明细 =="
q "SELECT m.id, m.title, m.status, m.archive_id, m.user_id, u.real_name, d.name FROM maintenance_item m JOIN sys_user u ON m.user_id=u.id LEFT JOIN department d ON m.department_id=d.id WHERE m.title LIKE '%集体备课记录%' ORDER BY m.id;"
echo "== 对应档案 =="
q "SELECT a.id, a.name, a.status, a.archive_no, d.name FROM archive a JOIN maintenance_item m ON a.maintenance_item_id=m.id LEFT JOIN department d ON a.department_id=d.id WHERE m.title LIKE '%集体备课记录%' ORDER BY a.id;"

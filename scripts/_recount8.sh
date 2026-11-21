#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== pending 维护项按 form 分布 =="
q "SELECT f.form_no, f.name, count(*) FROM maintenance_item m JOIN archive_form f ON m.form_id=f.id WHERE m.status='pending' GROUP BY 1,2 ORDER BY 1;"
echo "== finalized 维护项 =="
q "SELECT f.form_no, f.name, count(*) FROM maintenance_item m JOIN archive_form f ON m.form_id=f.id WHERE m.status='finalized' GROUP BY 1,2 ORDER BY 1;"
echo "== 空 title 的 pending 是不是还没开始填 =="
q "SELECT id, form_id, title, status, archive_id FROM maintenance_item WHERE status='pending' ORDER BY id LIMIT 5;"

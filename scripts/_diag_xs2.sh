#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
XS=$(q "SELECT id FROM department WHERE code='R-JX-XS';")
echo "XS dept id=$XS"
echo "== XS archive breakdown =="
q "SELECT CASE WHEN maintenance_item_id IS NOT NULL THEN 'maint-chain' WHEN task_item_id IS NOT NULL THEN 'task-chain' WHEN category_id IS NOT NULL THEN 'ledger' ELSE 'other' END, status, count(*) FROM archive WHERE department_id=$XS AND deleted_at IS NULL GROUP BY 1,2 ORDER BY 1,2;"
echo "== XS maintenance_item by status / has archive =="
q "SELECT status, (archive_id IS NOT NULL) AS has_archive, count(*) FROM maintenance_item WHERE department_id=$XS GROUP BY 1,2 ORDER BY 1,2;"
echo "== XS annual tasks =="
q "SELECT t.id, t.topic_id, t.kind, t.status, t.submitted_count FROM archive_annual_task t WHERE t.department_id=$XS AND t.deleted_at IS NULL;"
echo "== XS task items =="
q "SELECT i.status, count(*) FROM archive_annual_task_item i JOIN archive_annual_task t ON i.task_id=t.id WHERE t.department_id=$XS AND i.deleted_at IS NULL GROUP BY 1;"
echo "== XS task items with archive_count>0 =="
q "SELECT count(*) FROM archive_annual_task_item i JOIN archive_annual_task t ON i.task_id=t.id WHERE t.department_id=$XS AND i.deleted_at IS NULL AND i.archive_count>0;"
echo "== compare RJ room maint breakdown =="
q "SELECT d.name, CASE WHEN a.maintenance_item_id IS NOT NULL THEN 'maint-chain' WHEN a.category_id IS NOT NULL THEN 'ledger' ELSE 'other' END, count(*) FROM archive a JOIN department d ON a.department_id=d.id WHERE a.deleted_at IS NULL GROUP BY 1,2 ORDER BY 1,2;"

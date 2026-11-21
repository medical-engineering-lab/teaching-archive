#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== archive by department =="
q "SELECT COALESCE(d.name,'(none)'), a.status, count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id GROUP BY 1,2 ORDER BY 1,2;"
echo "== archive by dept x source-ish flags (form_no/theme_code prefix) =="
q "SELECT COALESCE(d.name,'(none)'), CASE WHEN a.theme_code LIKE 'S%' THEN 'ledger(S)' WHEN a.form_no LIKE 'T%' THEN 'maint(T)' ELSE 'other' END, count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id GROUP BY 1,2 ORDER BY 1,2;"
echo "== XS archives detail =="
q "SELECT a.id, a.form_no, a.theme_code, a.theme_seq, a.status, a.title FROM archive a WHERE a.department_id=(SELECT id FROM department WHERE code='R-JX-XS') ORDER BY a.id LIMIT 100;"
echo "== maintenance_item by dept =="
q "SELECT d.name, count(*) FROM maintenance_item m JOIN department d ON m.department_id=d.id GROUP BY 1;"
echo "== annual_task by dept =="
q "SELECT d.name, count(*) FROM archive_annual_task t JOIN department d ON t.department_id=d.id GROUP BY 1;"
echo "== annual_task_item by dept =="
q "SELECT d.name, count(*) FROM archive_annual_task_item i JOIN department d ON i.department_id=d.id GROUP BY 1;"
echo "== task item -> archive links? =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='archive_annual_task_item' ORDER BY ordinal_position;"

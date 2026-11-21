#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
for t in archive_file archive_form_instance archive_form_data archive_form_pdf archive_form_attachment review_record task_required_form; do
  echo "== FKs referencing $t =="
  q "SELECT tc.table_name||'.'||kcu.column_name FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name=ccu.constraint_name WHERE tc.constraint_type='FOREIGN KEY' AND ccu.table_name='$t' ORDER BY 1;"
done
echo "== constraint types on maintenance_item.archive_id / archive_version.file_id =="
q "SELECT tc.table_name, kcu.column_name, rc.delete_rule FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name=ccu.constraint_name JOIN information_schema.referential_constraints rc ON tc.constraint_name=rc.constraint_name WHERE tc.constraint_type='FOREIGN KEY' AND ((ccu.table_name='archive' AND ccu.column_name='id') OR (ccu.table_name='archive_file' AND ccu.column_name='id') OR (ccu.table_name='archive_annual_task_item' AND ccu.column_name='id')) ORDER BY 1;"
echo "== XS maintenance items archive linkage =="
q "SELECT m.id, m.status, m.archive_id, a.name FROM maintenance_item m LEFT JOIN archive a ON m.archive_id=a.id WHERE m.department_id=7 ORDER BY m.id;"
echo "== XS maintenance_assignment count =="
q "SELECT count(*) FROM maintenance_assignment WHERE department_id=7;"

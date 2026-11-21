#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== FKs referencing archive (id) =="
q "SELECT tc.table_name, kcu.column_name FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name=ccu.constraint_name WHERE tc.constraint_type='FOREIGN KEY' AND ccu.table_name='archive' AND ccu.column_name='id' ORDER BY 1;"
echo "== FKs referencing maintenance_item (id) =="
q "SELECT tc.table_name, kcu.column_name FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name=ccu.constraint_name WHERE tc.constraint_type='FOREIGN KEY' AND ccu.table_name='maintenance_item' AND ccu.column_name='id' ORDER BY 1;"
echo "== FKs referencing archive_annual_task / item =="
q "SELECT tc.table_name, kcu.column_name, ccu.table_name AS refs FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name=ccu.constraint_name WHERE tc.constraint_type='FOREIGN KEY' AND ccu.table_name IN ('archive_annual_task','archive_annual_task_item') AND ccu.column_name='id' ORDER BY 1;"
echo "== XS archive_file / version linkage sample =="
q "SELECT count(*) FROM archive_version v JOIN archive a ON v.archive_id=a.id WHERE a.department_id=7;"
q "SELECT count(*) FROM archive_file f JOIN archive_version v ON f.id=v.file_id JOIN archive a ON v.archive_id=a.id WHERE a.department_id=7;"

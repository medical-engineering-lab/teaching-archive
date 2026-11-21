#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
AIDS="840,841,842,843,844,845,846,847,848"
echo "== form_instance (archive_id) =="
q "SELECT id, archive_id, form_id FROM archive_form_instance WHERE archive_id IN ($AIDS) ORDER BY id;"
echo "== form_attachment (instance_id / maintenance_item_id) =="
q "SELECT 'by_instance', count(*) FROM archive_form_attachment WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id IN ($AIDS));"
q "SELECT 'by_maint', count(*) FROM archive_form_attachment WHERE maintenance_item_id IN (133,134,135,136,137,138,139,140,141);"
echo "== form_data / form_pdf =="
q "SELECT 'data', count(*) FROM archive_form_data WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id IN ($AIDS));"
q "SELECT 'pdf', count(*) FROM archive_form_pdf WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id IN ($AIDS));"
echo "== archive_revision 明细 =="
q "SELECT id, archive_id, maintenance_item_id FROM archive_revision WHERE maintenance_item_id IN (133,134,135,136,137,138,139,140,141) ORDER BY id;"
echo "== 这些档案有没有 current_version_id / 其他指向 =="
q "SELECT id, current_version_id, maintenance_item_id, status FROM archive WHERE id IN ($AIDS) ORDER BY id;"

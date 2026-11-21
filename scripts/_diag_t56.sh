#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== T56 维护项 147-155 关联 =="
q "SELECT m.id, m.archive_id, a.status, a.deleted_at IS NOT NULL AS archived_deleted FROM maintenance_item m LEFT JOIN archive a ON m.archive_id=a.id WHERE m.id BETWEEN 147 AND 155 ORDER BY m.id;"
echo "== 这 9 份归档件的 revision =="
q "SELECT count(*) FROM archive_revision WHERE archive_id BETWEEN 854 AND 862;"
echo "== 这 9 份的 form_instance =="
q "SELECT count(*) FROM archive_form_instance WHERE archive_id BETWEEN 854 AND 862;"
echo "== 这 9 份的 form_data/pdf/attachment =="
q "SELECT 'data', count(*) FROM archive_form_data WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id BETWEEN 854 AND 862);"
q "SELECT 'pdf', count(*) FROM archive_form_pdf WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id BETWEEN 854 AND 862);"
q "SELECT 'attachment', count(*) FROM archive_form_attachment WHERE instance_id IN (SELECT id FROM archive_form_instance WHERE archive_id BETWEEN 854 AND 862) OR maintenance_item_id BETWEEN 147 AND 155;"
echo "== 这 9 份的 version/file =="
q "SELECT 'version', count(*) FROM archive_version WHERE archive_id BETWEEN 854 AND 862;"

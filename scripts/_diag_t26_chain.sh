#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 9 条 T26 维护项的 archive 关联 =="
q "SELECT m.id, m.archive_id, a.name, a.status, a.archive_no FROM maintenance_item m LEFT JOIN archive a ON m.archive_id=a.id WHERE m.title='集体备课记录（演示表）' ORDER BY m.id;"
echo "== 这些 archive 的版本/文件/实例/修订 =="
q "SELECT 'version', count(*) FROM archive_version WHERE archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'form_instance', count(*) FROM archive_form_instance WHERE maintenance_item_id IN (SELECT id FROM maintenance_item WHERE title='集体备课记录（演示表）') OR archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'revision', count(*) FROM archive_revision WHERE maintenance_item_id IN (SELECT id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'member', count(*) FROM archive_member WHERE archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'view_grant', count(*) FROM archive_view_grant WHERE archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'review_record', count(*) FROM review_record WHERE archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
q "SELECT 'member_attachment', count(*) FROM archive_member_attachment WHERE archive_id IN (SELECT archive_id FROM maintenance_item WHERE title='集体备课记录（演示表）');"
echo "== form_instance 关联列 =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='archive_form_instance' ORDER BY ordinal_position;"

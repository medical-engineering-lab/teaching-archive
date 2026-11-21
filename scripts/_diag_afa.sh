#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
psql "$PSQL_URL" -tAc "SELECT column_name FROM information_schema.columns WHERE table_name='archive_form_attachment' ORDER BY ordinal_position;"
echo "--- member_attachment ---"
psql "$PSQL_URL" -tAc "SELECT column_name FROM information_schema.columns WHERE table_name='archive_member_attachment' ORDER BY ordinal_position;"
echo "--- version ---"
psql "$PSQL_URL" -tAc "SELECT column_name FROM information_schema.columns WHERE table_name='archive_version' ORDER BY ordinal_position;"

#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$DBURL" -tAc "$1"; }
echo "== archive_file status =="
q "SELECT conversion_status, count(*) FROM archive_file GROUP BY 1 ORDER BY 1;"
echo "== queue lens =="
for qq in document.default document.office document.image document.cleanup; do
  echo "$qq: $(redis-cli -u "$TAMS_REDIS_URL" llen $qq 2>/dev/null)"
done
echo "== distinct pending ids left =="
q "SELECT id, file_type FROM archive_file WHERE conversion_status='pending' ORDER BY id;"

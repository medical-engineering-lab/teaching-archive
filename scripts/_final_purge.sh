#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
redis-cli -u "$TAMS_REDIS_URL" del document.office >/dev/null 2>&1
echo "== final archive_file =="
psql "$PSQL_URL" -tAc "SELECT conversion_status, count(*) FROM archive_file GROUP BY 1 ORDER BY 1;"
echo "== queue =="
for qq in document.default document.office document.image document.cleanup; do
  echo "$qq: $(redis-cli -u "$TAMS_REDIS_URL" llen $qq 2>/dev/null)"
done
echo "== archive totals =="
psql "$PSQL_URL" -tAc "SELECT status, count(*) FROM archive GROUP BY 1 ORDER BY 1;"
psql "$PSQL_URL" -tAc "SELECT count(*) AS total FROM archive;"

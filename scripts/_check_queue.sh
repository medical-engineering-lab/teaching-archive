#!/bin/bash
source /mnt/h/档案/.wsl_env
echo "== redis queue lengths =="
redis-cli -u "$TAMS_REDIS_URL" llen document.default 2>/dev/null
redis-cli -u "$TAMS_REDIS_URL" llen document.office 2>/dev/null
redis-cli -u "$TAMS_REDIS_URL" llen document.image 2>/dev/null
redis-cli -u "$TAMS_REDIS_URL" llen document.cleanup 2>/dev/null
echo "== soffice procs (converting now?) =="
ps aux | grep -iE "soffice|libreoffice" | grep -v grep | head -3
echo "== recent success timing =="
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
psql "$DBURL" -tAc "SELECT id, file_type, created_at, metadata_json::text LIKE '%converted%' FROM archive_file WHERE conversion_status='success' ORDER BY id DESC LIMIT 3;"

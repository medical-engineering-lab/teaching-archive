#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$DBURL" -tAc "$1"; }
echo "== pending by file_kind/file_type =="
q "SELECT file_kind, file_type, count(*) FROM archive_file WHERE conversion_status='pending' GROUP BY 1,2 ORDER BY 3 DESC;"
echo "== pending oldest/newest =="
q "SELECT min(created_at), max(created_at) FROM archive_file WHERE conversion_status='pending';"
echo "== celery procs =="
ps aux | grep -E "celery" | grep -v grep | head -5
echo "== worker log tail =="
tail -n 15 /opt/tams/logs/celery-worker.log 2>/dev/null || ls /opt/tams/logs/ 2>/dev/null || echo "no /opt/tams/logs"

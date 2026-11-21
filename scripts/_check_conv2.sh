#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$DBURL" -tAc "$1"; }
echo "== tables with user/archive_file =="
q "SELECT table_schema, table_name FROM information_schema.tables WHERE table_name LIKE '%user%' OR table_name LIKE 'archive_file%' ORDER BY 1,2;"
echo "== archive_file columns =="
q "SELECT column_name FROM information_schema.columns WHERE table_name='archive_file' ORDER BY ordinal_position;"
echo "== archive_file group =="
q "SELECT conversion_status, count(*) FROM archive_file GROUP BY 1 ORDER BY 1;" 2>/dev/null || q "SELECT count(*) FROM archive_file;"

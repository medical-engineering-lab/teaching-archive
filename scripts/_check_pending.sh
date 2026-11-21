#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
psql "$DBURL" -tAc "SELECT conversion_status, count(*) FROM archive_file GROUP BY 1 ORDER BY 1;"

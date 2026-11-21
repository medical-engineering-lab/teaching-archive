#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
echo "PID=$PID"
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2-)
echo "LEN=${#DBURL}"
echo "SCHEME=$(echo "$DBURL" | sed 's/:\/\/.*//')"
echo "HOSTPART=$(echo "$DBURL" | sed 's|.*@||')"
echo "HAS_USER=$(echo "$DBURL" | grep -c '@')"

#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
echo "PID=$PID"
echo "CWD=$(readlink /proc/$PID/cwd)"
echo "EXE=$(readlink /proc/$PID/exe)"
ls -la /proc/$PID/cwd/ | head -15
echo "== python path check =="
tr '\0' '\n' < /proc/$PID/environ | grep -E "^PYTHONPATH=|^PATH=|^DATABASE_URL=" | sed 's/DATABASE_URL=.*/DATABASE_URL=***/'

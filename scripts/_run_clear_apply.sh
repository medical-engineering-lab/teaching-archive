#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
export PYTHONPATH=/mnt/h/档案/backend
cd /mnt/h/档案/backend
/opt/tams/venv/bin/python scripts/clear_room_archives.py --room R-JX-XS --apply --dump-file /mnt/h/档案/scripts/tams-pre-xs-clear-20261118-123006.dump

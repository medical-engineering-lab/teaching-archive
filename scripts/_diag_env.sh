#!/bin/bash
echo "=== .wsl_env ==="
cat /mnt/h/档案/.wsl_env 2>/dev/null | sed 's/=.*/=***/' || echo "NO FILE"
echo "=== uvicorn procs ==="
ps aux | grep -E "uvicorn|celery" | grep -v grep | head -10
echo "=== env of first uvicorn ==="
for p in $(pgrep -f uvicorn | head -1); do
  echo "PID=$p"
  tr '\0' '\n' < /proc/$p/environ | grep -E "^TAMS_|^DATABASE|^POSTGRES|^PG" | sed 's/=.*/=***/'
done

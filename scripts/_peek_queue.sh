#!/bin/bash
source /mnt/h/档案/.wsl_env
echo "== sample 3 raw items from document.office =="
redis-cli -u "$TAMS_REDIS_URL" lrange document.office 0 2 2>/dev/null | head -40
echo "== count by task name =="
redis-cli -u "$TAMS_REDIS_URL" lrange document.office 0 -1 2>/dev/null | grep -o '"task":"[^"]*"' | sort | uniq -c | sort -rn | head -10

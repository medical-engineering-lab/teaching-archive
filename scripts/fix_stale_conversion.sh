#!/usr/bin/env bash
# 把卡在 processing 的转换记录重置为 pending（中断后遗留）
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
export PGPASSWORD="$TAMS_PG_PASSWORD"
psql -h 127.0.0.1 -U tams -d tams -c "
update archive_file set conversion_status='pending'
where conversion_status='processing' returning id, original_name, conversion_status;"

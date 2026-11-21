#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 学生奖励 维护项还剩下 =="; q "SELECT id, title, status, archive_id FROM maintenance_item WHERE title='学生奖励记录（演示表）' ORDER BY id;"
echo "== 维护项全部 =="; q "SELECT id, title, status FROM maintenance_item ORDER BY id;"
echo "== operation_log 里最近 archive 删除动作 =="; q "SELECT id, created_at, action, target_type, target_id, summary FROM operation_log WHERE created_at > '2026-11-18 14:05' ORDER BY id DESC LIMIT 30;"

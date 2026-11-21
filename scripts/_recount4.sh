#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== T56 维护项 147-155 现状 =="; q "SELECT id, status, archive_id, deleted_at FROM maintenance_item WHERE id BETWEEN 147 AND 155 ORDER BY id;"
echo "== maintenance_item 是否有 deleted_at 列 =="; q "SELECT column_name FROM information_schema.columns WHERE table_name='maintenance_item' AND column_name LIKE '%delet%';"
echo "== 时间线：T56 归档件 deleted_at 精确到秒 =="; q "SELECT id, deleted_at FROM archive WHERE id BETWEEN 854 AND 862 ORDER BY id;"
echo "== 审计日志（archive 软删动作）=="; q "SELECT table_name FROM information_schema.tables WHERE table_name LIKE '%audit%' OR table_name LIKE '%log%' ORDER BY 1;"

#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$PSQL_URL" -tAc "$1"; }
echo "== 全库 archive 总数（含 deleted）=="; q "SELECT count(*) FROM archive;"
echo "== 未删除 archive 状态分布 =="; q "SELECT status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1;"
echo "== T56 归档件 854-862 的 deleted_at =="; q "SELECT id, status, deleted_at, archive_mode, assign_status FROM archive WHERE id BETWEEN 854 AND 862 ORDER BY id;"
echo "== 台账 162 份确认 =="; q "SELECT count(*) FROM archive WHERE deleted_at IS NULL AND name LIKE '台账-%';"
echo "== 池 5 份 =="; q "SELECT count(*) FROM archive WHERE deleted_at IS NULL AND name LIKE '院系级档案-%';"
echo "== 学生奖励演示表 9 份 =="; q "SELECT count(*) FROM archive WHERE deleted_at IS NULL AND name LIKE '%演示表%';"

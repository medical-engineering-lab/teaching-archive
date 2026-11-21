#!/bin/bash
# 清理 document.office 重复积压 + 并行消化 pending 转换
# 依据：beat 每 60s 兜底重投 pending 文件，队列堆的是重复副本（claim 防双跑但串行 worker 消化不动）。
# 清队列安全：beat 的 dispatch_pending_conversions 就是为「任务丢失」设计的兜底。
set -u
cd /mnt/h/档案/backend

# 1) 环境：Redis/JWT 从 .wsl_env，DATABASE_URL 从 uvicorn 进程（.wsl_env 里没有库串）
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
if [ -z "$PID" ]; then echo "uvicorn not running"; exit 1; fi
while IFS= read -r -d '' kv; do export "$kv"; done < /proc/$PID/environ
export PYTHONPATH=/mnt/h/档案/backend

PSQL_URL=$(echo "$DATABASE_URL" | sed 's/postgresql+asyncpg/postgresql/')

# 2) 清掉重复积压队列
BEFORE=$(redis-cli -u "$TAMS_REDIS_URL" llen document.office 2>/dev/null || echo "?")
redis-cli -u "$TAMS_REDIS_URL" del document.office >/dev/null 2>&1
echo "queue purged: document.office $BEFORE -> 0"

# 3) 当前 pending 清单
IDS=$(psql "$PSQL_URL" -tAc "SELECT id FROM archive_file WHERE conversion_status='pending' ORDER BY id;" | paste -sd' ')
if [ -z "${IDS// /}" ]; then echo "no pending files, nothing to do"; exit 0; fi
COUNT=$(echo $IDS | wc -w)
echo "pending ids ($COUNT): $IDS"

# 4) 均分 4 片并行跑（每片内串行，claim 原子所以与 worker 撞车也安全）
i=0
SLICES=("", "", "", "")
for id in $IDS; do
  idx=$(( i % 4 ))
  SLICES[$idx]="${SLICES[$idx]} $id"
  i=$(( i + 1 ))
done

PIDS=()
for s in 0 1 2 3; do
  if [ -n "${SLICES[$s]// /}" ]; then
    echo "slice $s:${SLICES[$s]}"
    /opt/tams/venv/bin/python /mnt/h/档案/scripts/_oneshot_convert.py ${SLICES[$s]} \
      > /mnt/h/档案/scripts/_oneshot_$s.log 2>&1 &
    PIDS+=($!)
  fi
done

# 5) 等待全部完成
RC=0
for p in "${PIDS[@]:-}"; do
  [ -n "$p" ] && { wait "$p" || RC=1; }
done

echo "=== slice logs ==="
cat /mnt/h/档案/scripts/_oneshot_*.log 2>/dev/null | sort -n
echo "=== final status ==="
psql "$PSQL_URL" -tAc "SELECT conversion_status, count(*) FROM archive_file GROUP BY 1 ORDER BY 1;"
echo "=== queue after (beat may have re-dispatched leftovers) ==="
redis-cli -u "$TAMS_REDIS_URL" llen document.office 2>/dev/null
exit $RC

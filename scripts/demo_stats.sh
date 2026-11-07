#!/usr/bin/env bash
# 演示数据统计 + 转换状态（只读）
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi
export PGPASSWORD="$TAMS_PG_PASSWORD"
PSQL="psql -h 127.0.0.1 -U tams -d tams"

echo "--- 档案文件与 PDF 转换 ---"
$PSQL -c "
select f.file_kind, count(*) as n,
       count(*) filter (where f.conversion_status='success') as converted,
       count(*) filter (where f.conversion_status='failed') as failed,
       count(*) filter (where f.conversion_status='pending') as pending
from archive_file f group by f.file_kind order by f.file_kind;"

echo "--- 明细 ---"
$PSQL -c "
select a.id, a.name, f.original_name, f.file_kind, f.conversion_status
from archive a join archive_version v on v.archive_id=a.id
join archive_file f on f.id=v.file_id
where a.name like '演示-%' and a.deleted_at is null order by a.id limit 15;"

echo "--- 任务项统计 ---"
$PSQL -c "
select t.year, count(distinct t.id) as tasks, count(i.id) as items,
       count(i.id) filter (where i.status='pending') as pending_items,
       count(i.id) filter (where i.status='completed') as completed_items,
       count(i.id) filter (where i.status='reviewing') as reviewing_items,
       count(i.id) filter (where i.status='overdue') as overdue_items
from archive_annual_task t left join archive_annual_task_item i on i.task_id=t.id and i.deleted_at is null
where t.deleted_at is null group by t.year;"

echo "--- 任务完成率分布 ---"
$PSQL -c "
select status, count(*) as n, round(avg(completion_rate)::numeric, 3) as avg_rate
from archive_annual_task where deleted_at is null group by status order by n desc;"

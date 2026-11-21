#!/usr/bin/env bash
# 体检用：数据库口径（严格只读，全部 SELECT；peer 认证，不暴露口令）
set -u
Q() { sudo -u postgres psql -d tams -tAc "$1"; }
echo "== alembic 版本"
Q "SELECT version_num FROM alembic_version;"
echo "== archive 按状态（未删）"
Q "SELECT status, count(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1 ORDER BY 1;"
echo "== archive 三分（台账 / 维护链 / 未分配池）"
Q "SELECT 'ledger' AS k, count(*) FROM archive WHERE deleted_at IS NULL AND maintenance_item_id IS NULL AND department_id IS NOT NULL
   UNION ALL SELECT 'chain', count(*) FROM archive WHERE deleted_at IS NULL AND maintenance_item_id IS NOT NULL
   UNION ALL SELECT 'pool', count(*) FROM archive WHERE deleted_at IS NULL AND department_id IS NULL;"
echo "== archive 未删总数"
Q "SELECT count(*) FROM archive WHERE deleted_at IS NULL;"
echo "== archive 按部门"
Q "SELECT coalesce(d.name,'(未分配)'), count(*) FROM archive a LEFT JOIN department d ON a.department_id=d.id WHERE a.deleted_at IS NULL GROUP BY 1 ORDER BY 1;"
echo "== maintenance_item 按 status"
Q "SELECT status, count(*) FROM maintenance_item GROUP BY 1 ORDER BY 1;"
echo "== 账号总数 / 按角色"
Q "SELECT count(*) FROM sys_user;"
Q "SELECT r.code, count(*) FROM sys_user u JOIN sys_user_role ur ON ur.user_id=u.id JOIN sys_role r ON r.id=ur.role_id GROUP BY 1 ORDER BY 1;"
echo "== 审核授权"
Q "SELECT count(*) FROM review_grant;"
echo "== 年度任务 / 任务项"
Q "SELECT count(*) FROM archive_annual_task;"
Q "SELECT count(*) FROM archive_annual_task_item;"
echo "== 教研室（ROOM 类型）与教师人数"
Q "SELECT count(*) FROM department WHERE type='ROOM';"
Q "SELECT d.name, count(dp.id) FROM department d LEFT JOIN department_position dp ON dp.department_id=d.id WHERE d.type='ROOM' GROUP BY 1 ORDER BY 1;"

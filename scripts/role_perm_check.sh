#!/usr/bin/env bash
# 角色权限速查（只读）
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi
export PGPASSWORD="$TAMS_PG_PASSWORD"
psql -h 127.0.0.1 -U tams -d tams -c "
select r.code as role, count(rp.id) as perms,
       bool_or(p.code = 'task:view') as has_task_view,
       bool_or(p.code = 'archive:view') as has_archive_view
from sys_role r
left join sys_role_permission rp on rp.role_id = r.id
left join sys_permission p on p.id = rp.permission_id
group by r.code order by r.code;"
echo "--- 演示教师角色 ---"
psql -h 127.0.0.1 -U tams -d tams -c "
select u.username, r.code as role, u.college_id, u.department_id, u.status
from sys_user u left join sys_user_role ur on ur.user_id=u.id
left join sys_role r on r.id=ur.role_id
where u.username like 'demo-teacher-%' or u.username in ('admin','GM','wangxm') order by u.username;"

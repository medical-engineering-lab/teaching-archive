"""修复：恢复 admin 的 SUPER_ADMIN；停用测试账号 smoke_responsible。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
queries = [
    ("恢复 SUPER_ADMIN → admin(id=1)",
     "insert into sys_user_role (user_id, role_id) select 1, 1 where not exists (select 1 from sys_user_role where user_id=1 and role_id=1); select user_id, role_id from sys_user_role where user_id=1"),
    ("停用测试账号 smoke_responsible",
     "update sys_user set status=0 where username='smoke_responsible'; select id, username, real_name, status from sys_user order by id"),
    ("最终绑定核对", "select ur.user_id, u.username, r.code from sys_user_role ur join sys_user u on u.id=ur.user_id join sys_role r on r.id=ur.role_id order by ur.user_id"),
    ("确认角色/权限表未受损", "select (select count(*) from sys_role where status=1) roles, (select count(*) from sys_permission) perms, (select count(*) from sys_role_permission) role_perms"),
]
for title, q in queries:
    code, text = run(c, f"docker exec tams-prod-postgres-1 psql -U tams -d tams -c \"{q}\"", timeout=60)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

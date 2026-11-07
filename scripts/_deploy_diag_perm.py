"""排查：用户/角色/授权现状 + 最近的角色变更审计。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
queries = [
    ("用户表", "select id, username, real_name, status, password_version, deleted_at is null as alive from sys_user order by id"),
    ("角色表", "select id, code, name, is_system, status from sys_role order by id"),
    ("用户-角色绑定", "select ur.user_id, u.username, r.code, r.name from sys_user_role ur join sys_user u on u.id=ur.user_id join sys_role r on r.id=ur.role_id order by ur.user_id"),
    ("最近 20 条审计（角色/用户相关）", "select created_at::timestamp(0), username, operation_type, target_type, target_name, result from operation_log where module ilike '%role%' or module ilike '%user%' or target_type ilike '%role%' or target_type ilike '%user%' order by id desc limit 20"),
    ("最近 10 条审计（全部）", "select created_at::timestamp(0), username, module, operation_type, target_type, result from operation_log order by id desc limit 10"),
]
for title, q in queries:
    code, text = run(c, f"docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"{q}\"", timeout=60)
    print(f"== {title} ==\n{text}\n")
c.close()

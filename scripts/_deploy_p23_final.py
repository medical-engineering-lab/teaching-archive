"""P0 部署后最终核对：容器健康 + 无角色账号清单 + 关键 API。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()

code, text = run(c, "grep -E '^POSTGRES_(USER|DB)=' /root/tams-prod/.env")
print(f"== .env ==\n{text}\n")
user = db = "tams"
for line in text.splitlines():
    if line.startswith("POSTGRES_USER="):
        user = line.split("=", 1)[1].strip()
    if line.startswith("POSTGRES_DB="):
        db = line.split("=", 1)[1].strip()

psql = f"docker exec tams-prod-postgres-1 psql -U {user} -d {db} -tAc"
steps = [
    (
        "无活动角色账号清单（应为空或仅 GM 类初始号）",
        psql
        + " \"SELECT u.username FROM sys_user u WHERE NOT EXISTS (SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id=ur.role_id AND r.status=1 WHERE ur.user_id=u.id) AND u.deleted_at IS NULL\"",
    ),
    ("presets 端点（应 200 而非 500）", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/v1/archive-tasks/required-form-presets; echo"),
    ("无认证任务列表（401）", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/v1/archive-tasks; echo"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("容器状态", "docker ps --format 'table {{.Names}}\t{{.Status}}' | grep tams"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=120)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

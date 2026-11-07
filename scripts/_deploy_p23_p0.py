"""Phase 23 P0 修复版部署：上传 → 解压 → 重建 backend/frontend → nginx 重启 → 验证。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

PKG = r"D:\work\tams-deploy.tar.gz"

c = connect()
sftp = c.open_sftp()
print("上传部署包...")
sftp.put(PKG, "/root/tams-deploy.tar.gz")
sftp.close()
print("上传完成")

steps = [
    ("解压覆盖", "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED"),
    ("孤儿清理", "docker ps -a --format '{{.Names}}' | grep -E '^[0-9a-f]{12}_tams-prod' | xargs -r docker rm -f && echo ORPHANS_REMOVED"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} (exit={code}) ==\n{text}\n")

# 后台重建 backend（前端 dist 在静态镜像里？前端镜像打本地 dist——frontend 也要重建）
ch = c.get_transport().open_session()
ch.exec_command(
    "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build "
    "> /root/tams-build.log 2>&1 < /dev/null & disown"
)
time.sleep(3)
ch.close()
print("BUILD_STARTED (detached)")

# 轮询完成
for i in range(60):
    time.sleep(20)
    code, text = run(c, "tail -3 /root/tams-build.log", timeout=60)
    last = text.strip().splitlines()[-1] if text.strip() else "(no log)"
    print(f"[{i}] {last[:120]}")
    if "Built" in text and "Started" in text:
        break
    if "Error response from daemon" in text:
        print("容器启动冲突，停止轮询")
        break

steps = [
    ("孤儿清理2", "docker ps -a --format '{{.Names}}' | grep -E '^[0-9a-f]{12}_tams-prod' | xargs -r docker rm -f && echo REMOVED"),
    ("启动新版", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d 2>&1 | tail -6"),
    ("nginx 重启", "docker restart tams-prod-nginx-1 && echo NGINX_OK"),
    ("容器状态", "docker ps --format 'table {{.Names}}\t{{.Status}}' | grep tams"),
    ("迁移版本", "docker exec tams-prod-backend-1 alembic current 2>&1 | tail -1"),
    ("health", "docker exec tams-prod-backend-1 curl -s http://127.0.0.1:8000/health | head -c 100; echo"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("无角色拒登验证", "docker exec tams-prod-postgres-1 sh -c \"psql -U $POSTGRES_USER -d $POSTGRES_DB -tAc \\\"SELECT username FROM sys_user u WHERE NOT EXISTS (SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id=ur.role_id AND r.status=1 WHERE ur.user_id=u.id AND ur.deleted_at IS NULL) AND u.deleted_at IS NULL;\\\"\""),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

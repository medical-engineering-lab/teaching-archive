"""部署执行步骤 7：迁移 + 种子 + 状态确认。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("容器状态", "docker compose -f /root/tams-prod/docker-compose.prod.yml ps --format 'table {{.Name}}\t{{.Status}}' 2>/dev/null || docker ps --format 'table {{.Names}}\t{{.Status}}' | grep tams"),
    ("数据库迁移 0003→0009", "docker exec tams-prod-backend-1 alembic upgrade head 2>&1 | tail -3"),
    ("当前迁移版本", "docker exec tams-prod-backend-1 alembic current 2>&1 | tail -1"),
    ("表单配置种子", "docker exec tams-prod-backend-1 python scripts/seed_forms.py 2>&1 | tail -2"),
    ("健康检查", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health; echo; curl -s http://127.0.0.1:8000/health | head -c 200"),
    ("首页 HTTP", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

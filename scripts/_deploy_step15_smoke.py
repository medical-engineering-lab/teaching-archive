"""部署执行步骤 15：烟雾测试 + 最终验证。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("烟雾测试（22.0 验收门）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -14"),
    ("模板注册数复核", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select count(*) from archive_form_version where template_path is not null\""),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("API 健康（经 nginx）", "curl -s http://127.0.0.1/api/health | head -c 200; echo"),
    ("全部容器", "docker ps --format '{{.Names}} {{.Status}}' | grep tams"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

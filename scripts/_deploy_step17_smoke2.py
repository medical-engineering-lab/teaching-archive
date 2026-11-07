"""部署执行步骤 17：上传修正的烟雾测试 → 重跑 → 最终验证。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\backend\scripts\smoke_test_pdf.py", "/root/tams-prod/backend/scripts/smoke_test_pdf.py")
sftp.close()

steps = [
    ("拷入容器", "docker cp /root/tams-prod/backend/scripts/smoke_test_pdf.py tams-prod-backend-1:/app/scripts/ && echo COPIED"),
    ("烟雾测试（22.0 验收门）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -16"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("容器状态", "docker ps --format '{{.Names}} {{.Status}}' | grep tams"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

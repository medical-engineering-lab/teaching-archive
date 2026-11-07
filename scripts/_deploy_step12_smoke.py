"""部署执行步骤 12：轮询 backend 重建 → 烟雾测试 → 最终验证。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

DEADLINE = time.time() + 20 * 60
while time.time() < DEADLINE:
    try:
        c = connect()
        code, text = run(
            c,
            "pgrep -f 'docker.*compose.*backend' > /dev/null && echo RUNNING || echo DONE; tail -3 /root/tams-build-backend.log 2>/dev/null",
        )
        c.close()
        status = "DONE" if "DONE" in text else "RUNNING"
        print(f"[{time.strftime('%H:%M:%S')}] {status} | {text.splitlines()[-1][:90] if text else ''}", flush=True)
        if status == "DONE":
            break
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    time.sleep(40)
else:
    raise SystemExit("超时")

c = connect()
steps = [
    ("容器状态", "docker ps --format 'table {{.Names}}\t{{.Status}}' | grep tams"),
    ("soffice 可用（backend）", "docker exec tams-prod-backend-1 soffice --version 2>&1 | head -1"),
    ("烟雾测试", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -14"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("API 健康（经 nginx）", "curl -s http://127.0.0.1/api/health | head -c 160; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"\n== {title} (exit={code}) ==\n{text}")
c.close()

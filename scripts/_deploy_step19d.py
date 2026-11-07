"""步骤 19d：干净重建 frontend 并验证 bundle 指纹。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
run(c, "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build frontend > /root/tams-build-fe.log 2>&1 & echo STARTED", timeout=10)
c.close()
print("frontend 重建已触发", flush=True)

deadline = time.time() + 8 * 60
while time.time() < deadline:
    time.sleep(20)
    try:
        c = connect()
        code, text = run(
            c,
            "pgrep -f 'docker.*compose.*up' >/dev/null && echo BUILDING || echo DONE",
        )
        c.close()
        status = "DONE" if "DONE" in text else "BUILDING"
        print(f"[{time.strftime('%H:%M:%S')}] {status}", flush=True)
        if status == "DONE":
            break
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] SSH 重试", flush=True)

c = connect()
code, text = run(
    c,
    "sleep 5; "
    "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1; "
    "docker exec tams-prod-frontend-1 ls /usr/share/nginx/html; "
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo; "
    "docker ps --format '{{.Names}} {{.Status}}' | grep frontend",
)
print(text)
c.close()
print("期望 bundle: index-BjwFoQBV.js")

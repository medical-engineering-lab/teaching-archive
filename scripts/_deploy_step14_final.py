"""部署执行步骤 14：上传 compose 修复 → 重建 backend → 烟雾测试 → 最终验证。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\docker-compose.prod.yml", "/root/tams-prod/docker-compose.prod.yml")
sftp.close()
print("compose 已上传\n")

code, _ = run(
    c,
    "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build backend "
    "> /root/tams-build-backend.log 2>&1 & echo OK",
    timeout=10,
)
print("backend 重建已触发")

# 等待重建完成（层缓存，应 <5 分钟）
deadline = time.time() + 12 * 60
while time.time() < deadline:
    time.sleep(30)
    code, text = run(
        c,
        "pgrep -f 'docker.*compose.*up' >/dev/null && echo RUNNING || echo DONE; tail -2 /root/tams-build-backend.log",
    )
    status = "DONE" if "DONE" in text else "RUNNING"
    print(f"[{time.strftime('%H:%M:%S')}] {status} | {(text.splitlines()[-1] if text else '')[:90]}", flush=True)
    if status == "DONE":
        break

steps = [
    ("等 25s 后容器状态", "sleep 25; docker ps --format '{{.Names}} {{.Status}}' | grep backend"),
    ("backend 日志（应为 uvicorn）", "docker logs tams-prod-backend-1 2>&1 | tail -4"),
    ("烟雾测试（22.0 验收门）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -14"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("API 健康（经 nginx）", "curl -s http://127.0.0.1/api/health | head -c 200; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"\n== {title} (exit={code}) ==\n{text}")
c.close()

"""步骤 24：上传部署包（阶段一 A1-A4/A6/B 类修复）→ 解压 → 重建 backend + frontend。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\tams-deploy.tar.gz", "/root/tams-deploy.tar.gz")
sftp.close()
print("部署包已上传")

steps = [
    ("解压覆盖", "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && ls frontend/dist/index.html && echo EXTRACTED"),
    ("启动重建（backend+frontend）", "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build backend frontend > /root/tams-build-all.log 2>&1 & echo STARTED"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=60)
    print(f"== {title} (exit={code}) ==\n{text}\n")

deadline = time.time() + 20 * 60
while time.time() < deadline:
    time.sleep(30)
    try:
        c = connect()
        code, text = run(
            c,
            "pgrep -f 'docker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; tail -1 /root/tams-build-all.log",
        )
        c.close()
        status = "DONE" if "DONE" in text else "BUILDING"
        print(f"[{time.strftime('%H:%M:%S')}] {status}", flush=True)
        if status == "DONE":
            break
    except Exception:  # noqa: BLE001
        print("SSH 重试", flush=True)

c = connect()
code, text = run(
    c,
    "sleep 8; docker ps --format '{{.Names}} {{.Status}}' | grep tams; echo ---; "
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo; "
    "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1",
    timeout=120,
)
print(text)
c.close()

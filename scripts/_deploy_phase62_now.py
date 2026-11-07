"""Phase 62 线上重建：正确后台启动 compose build，等待完成，重启 nginx 并做基础验收。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

PROD = "/root/tams-prod"
LOG = "/root/tams-build-p62.log"
COMPOSE = "docker compose -f docker-compose.prod.yml"


def step(client, title: str, cmd: str, timeout: int = 300) -> tuple[int, str]:
    code, text = run(client, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)
    return code, text


client = connect()
start = (
    "nohup bash -lc 'cd " + PROD + " && " + COMPOSE + " up -d --build backend worker beat frontend' "
    f"> {LOG} 2>&1 < /dev/null & echo $!"
)
code, out = run(client, start, timeout=60)
print(f"== 启动重建 (exit={code}) ==\n{out}\n", flush=True)
client.close()
time.sleep(3)
client = connect()
step(client, "启动进程检查", "ps -ef | grep '[d]ocker compose.*up' || true; tail -3 " + LOG, 60)
client.close()

deadline = time.time() + 30 * 60
while time.time() < deadline:
    time.sleep(20)
    try:
        client = connect()
        _, text = run(
            client,
            "ps -ef | grep '[d]ocker compose.*up' >/dev/null && echo BUILDING || echo DONE; tail -1 " + LOG,
            timeout=60,
        )
        client.close()
        state = "DONE" if "DONE" in text else "BUILDING"
        print(f"[{time.strftime('%H:%M:%S')}] {state} | {text.splitlines()[-1][:140]}", flush=True)
        if state == "DONE":
            break
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
else:
    raise SystemExit("构建超时（30 分钟）")

client = connect()
step(client, "构建日志尾部", "tail -40 " + LOG, 180)
step(client, "容器状态", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams", 60)
step(client, "Phase 62 代码已进入容器", "docker exec tams-prod-backend-1 grep -n 'PDF_NO_MAX_ATTEMPTS' /app/app/services/form_pdf_service.py", 60)
step(client, "重启 nginx", COMPOSE + " restart nginx", 120)
step(
    client,
    "首页 / 健康检查",
    "curl -s -o /dev/null -w 'home=%{http_code}\\n' http://127.0.0.1/; "
    "curl -s -o /dev/null -w 'health=%{http_code}\\n' http://127.0.0.1/api/v1/system/health; "
    "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1",
    120,
)
client.close()
print("Phase 62 重建完成 ✅", flush=True)
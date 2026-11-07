"""backend unhealthy 诊断。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("backend 日志尾部", "docker logs tams-prod-backend-1 2>&1 | tail -12"),
    ("容器内自检", "docker exec tams-prod-backend-1 python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).status)\" 2>&1 | tail -3"),
    ("healthcheck 定义", "docker inspect tams-prod-backend-1 --format '{{json .Config.Healthcheck}}' | head -c 300"),
    ("最近健康检查结果", "docker inspect tams-prod-backend-1 --format '{{json .State.Health}}' 2>&1 | tail -c 400"),
]
for title, cmd in checks:
    code, text = run(c, cmd, timeout=60)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

"""快速状态检查 v2。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("compose 是否仍在跑", "pgrep -f 'docker.*compose.*up' >/dev/null && echo BUILDING || echo BUILD_DONE; tail -2 /root/tams-build-backend.log"),
    ("backend 容器", "docker ps --format '{{.Names}} {{.Status}}' | grep backend"),
    ("backend 日志尾部", "docker logs tams-prod-backend-1 2>&1 | tail -3"),
]
for title, cmd in checks:
    code, text = run(c, cmd, timeout=30)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

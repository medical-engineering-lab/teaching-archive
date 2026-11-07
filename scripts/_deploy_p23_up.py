"""清理孤儿容器并启动新版（镜像已构建完成）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("孤儿容器清单", "docker ps -a --format '{{.Names}}\t{{.Status}}' | grep -E '^[0-9a-f]{12}_tams-prod' || echo NONE"),
    ("强制移除孤儿", "docker ps -a --format '{{.Names}}' | grep -E '^[0-9a-f]{12}_tams-prod' | xargs -r docker rm -f && echo REMOVED"),
    ("启动新版（不重建镜像）", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d 2>&1 | tail -8"),
    ("容器状态", "docker compose -f /root/tams-prod/docker-compose.prod.yml ps --format 'table {{.Name}}\t{{.Status}}'"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

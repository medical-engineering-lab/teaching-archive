"""扫描 backend 最近错误日志。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("最近的 ERROR/异常（排除健康检查噪声）", "docker logs tams-prod-backend-1 --since 3h 2>&1 | grep -iE '\"level\": \"(ERROR|WARNING)\"|Traceback|Exception' | grep -v '/health' | tail -12"),
    ("最近的 5xx 响应", "docker logs tams-prod-backend-1 --since 3h 2>&1 | grep -oE '\"route\": \"[^\"]+\", \"status\": 5[0-9]{2}' | sort | uniq -c | head -8"),
    ("worker 错误", "docker logs tams-prod-worker-1 --since 3h 2>&1 | grep -iE 'error|exception|traceback' | grep -v 'INFO' | tail -6"),
    ("nginx 错误", "docker logs tams-prod-nginx-1 --since 3h 2>&1 | grep -iE 'error' | tail -6"),
]
for title, cmd in checks:
    code, text = run(c, cmd, timeout=60)
    print(f"== {title} (exit={code}) ==\n{text or '(无)'}\n")
c.close()

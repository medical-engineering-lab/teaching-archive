"""修复生产 CORS：把 http://112.124.62.53 加入 .env 的 CORS_ORIGINS 并重启 backend。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("当前 CORS_ORIGINS", "grep -n 'CORS_ORIGINS' /root/tams-prod/.env || echo NOT_SET"),
    ("追加白名单", "grep -q '^CORS_ORIGINS=' /root/tams-prod/.env && sed -i 's#^CORS_ORIGINS=.*#CORS_ORIGINS=http://112.124.62.53,http://localhost:5173,http://127.0.0.1:5173#' /root/tams-prod/.env || echo 'CORS_ORIGINS=http://112.124.62.53,http://localhost:5173,http://127.0.0.1:5173' >> /root/tams-prod/.env; grep -n 'CORS_ORIGINS' /root/tams-prod/.env"),
    ("确认 ENVIRONMENT", "grep -E '^ENVIRONMENT=' /root/tams-prod/.env"),
    ("重启 backend", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d backend 2>&1 | tail -2"),
    ("带 Origin 的写请求验证（应 401/400 而非 CSRF_FAILED）", "sleep 12; curl -s -X POST http://127.0.0.1/api/v1/auth/login -H 'Content-Type: application/json' -H 'Origin: http://112.124.62.53' -d '{\"username\":\"x\",\"password\":\"y\"}' | head -c 200; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=120)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

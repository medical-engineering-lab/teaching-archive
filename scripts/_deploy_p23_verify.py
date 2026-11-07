"""Phase 23 部署验证：新表/新列/种子/冒烟。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()

code, text = run(c, "grep -E '^(POSTGRES_USER|POSTGRES_DB)=' /root/tams-prod/.env")
print(f"== .env 数据库配置 ==\n{text}\n")
user = db = "tams"
for line in text.splitlines():
    if line.startswith("POSTGRES_USER="):
        user = line.split("=", 1)[1].strip()
    if line.startswith("POSTGRES_DB="):
        db = line.split("=", 1)[1].strip()

psql = f"docker exec tams-prod-postgres-1 psql -U {user} -d {db} -tAc"

steps = [
    (
        "新表核对",
        psql
        + " \"SELECT string_agg(table_name, ',' ORDER BY table_name) FROM information_schema.tables WHERE table_name IN ('form_catalog_topic','task_required_form')\"",
    ),
    (
        "instance.seq 列",
        psql
        + " \"SELECT column_name FROM information_schema.columns WHERE table_name='archive_form_instance' AND column_name='seq'\"",
    ),
    (
        "task.topic_id 回填抽查",
        psql
        + " \"SELECT count(*) FILTER (WHERE topic_id IS NOT NULL) AS with_topic, count(*) AS total FROM archive_annual_task\"",
    ),
    ("seed_forms(幂等)", "docker exec -w /app tams-prod-backend-1 python scripts/seed_forms.py 2>&1 | tail -2"),
    ("health", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health; echo"),
    ("首页(前端)", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    (
        "backend 最近错误",
        "docker logs tams-prod-backend-1 2>&1 | grep -iE 'traceback' | tail -3 || echo NO_TRACEBACK",
    ),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=180)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

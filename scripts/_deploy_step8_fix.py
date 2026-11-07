"""部署执行步骤 8：修 502（重启 nginx）+ 补跑种子 + 查 worker 日志。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("seed_forms（补 PYTHONPATH）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/seed_forms.py 2>&1 | tail -2"),
    ("重启 nginx（刷新 upstream）", "docker restart tams-prod-nginx-1 && sleep 3 && echo RESTARTED"),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
    ("API 经 nginx", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/health; echo; curl -s http://127.0.0.1/api/health | head -c 200"),
    ("worker 日志尾部", "docker logs tams-prod-worker-1 2>&1 | tail -5"),
    ("beat 日志尾部", "docker logs tams-prod-beat-1 2>&1 | tail -5"),
    ("表单数据量", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select (select count(*) from archive_form) forms, (select count(*) from archive_form_field) fields, (select count(*) from archive_category where code like 'T%') cats\" 2>&1"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=180)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

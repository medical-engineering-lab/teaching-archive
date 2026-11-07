"""8.15 验收遗留数据修正：required=0 任务的完成率存量 100% → 0%（B2 口径）。

只读预览模式：python scripts/_deploy_p23_fixdata.py preview
执行模式：  python scripts/_deploy_p23_fixdata.py apply
（本脚本只改数据，不动代码；部署确认后由用户授权执行 apply。）
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

mode = sys.argv[1] if len(sys.argv) > 1 else "preview"

c = connect()
code, text = run(c, "grep -E '^POSTGRES_(USER|DB)=' /root/tams-prod/.env")
user = db = "tams"
for line in text.splitlines():
    if line.startswith("POSTGRES_USER="):
        user = line.split("=", 1)[1].strip()
    if line.startswith("POSTGRES_DB="):
        db = line.split("=", 1)[1].strip()

psql = f"docker exec tams-prod-postgres-1 psql -U {user} -d {db} -tAc"

preview_sql = (
    "SELECT id, year, term, required_count, completed_count, completion_rate, status "
    "FROM archive_annual_task WHERE deleted_at IS NULL AND COALESCE(required_count,0)=0 "
    "AND completion_rate <> 0"
)
apply_sql = (
    "UPDATE archive_annual_task SET completion_rate=0 "
    "WHERE deleted_at IS NULL AND COALESCE(required_count,0)=0 AND completion_rate <> 0"
)

steps = [
    ("受影响任务清单", psql + f' "{preview_sql}"'),
]
if mode == "apply":
    steps.append(("执行修正", psql + f' "{apply_sql}"'))
    steps.append(("修正后核对", psql + f' "{preview_sql}"'))
steps.append(("任务 0/0 抽查（含新口径）", psql + " \"SELECT count(*) FROM archive_annual_task WHERE deleted_at IS NULL AND COALESCE(required_count,0)=0 AND completion_rate <> 0\""))

for title, cmd in steps:
    code, text = run(c, cmd, timeout=120)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()

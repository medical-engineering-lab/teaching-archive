"""Smoke-test archive attachment upload for a NONE-bound task item, then clean up."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
sql = (
    "SELECT ti.id, t.id, COALESCE(t.topic_id,t.category_id), t.college_id, t.department_id, t.year, ti.responsible_user_id "
    "FROM archive_annual_task_item ti JOIN archive_annual_task t ON t.id=ti.task_id "
    "WHERE t.bind_mode='NONE' AND ti.deleted_at IS NULL ORDER BY ti.id DESC LIMIT 1"
)
code, row = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + sql + '"', timeout=60)
parts = row.strip().split("|")
print("task row", parts)
if len(parts) != 7:
    raise SystemExit(1)
item_id, task_id, category_id, college_id, department_id, year, responsible_id = parts

login_cmd = (
    "curl -s -c /tmp/tams-attach-task.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-attach-task.cookies | tail -1", timeout=30)
csrf = csrf.strip()
run(c, "printf 'task-attachment-smoke' > /tmp/task-attachment-smoke.txt", timeout=30)
archive_no = "TASK-SMOKE-" + str(int(time.time()))
create_cmd = " ".join([
    "curl -s -b /tmp/tams-attach-task.cookies",
    "-H 'Origin: http://112.124.62.53'",
    "-H 'X-CSRF-Token: " + csrf + "'",
    "-H 'Authorization: Bearer " + token + "'",
    "-F 'name=任务附件冒烟测试'",
    "-F 'archive_no=" + archive_no + "'",
    "-F 'category_id=" + category_id + "'",
    "-F 'college_id=" + college_id + "'",
    "-F 'department_id=" + department_id + "'",
    "-F 'year=" + year + "'",
    "-F 'responsible_user_id=" + responsible_id + "'",
    "-F 'task_item_id=" + item_id + "'",
    "-F 'file=@/tmp/task-attachment-smoke.txt;filename=task-attachment-smoke.txt'",
    "http://127.0.0.1/api/v1/archives",
])
code, created = run(c, create_cmd, timeout=120)
print("create archive", code, created[:500])
payload = json.loads(created)
if not payload.get("data", {}).get("archive_id"):
    raise SystemExit(1)
archive_id = payload["data"]["archive_id"]
for method, path in [("DELETE", f"/archives/{archive_id}"), ("DELETE", f"/archives/{archive_id}/purge")]:
    cleanup_cmd = (
        "curl -s -b /tmp/tams-attach-task.cookies -X " + method + " http://127.0.0.1/api/v1" + path +
        " -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: " + csrf +
        "' -H 'Authorization: Bearer " + token + "'"
    )
    code, out = run(c, cleanup_cmd, timeout=120)
    print("cleanup", method, path, code, out[:300])
c.close()
print("TASK_ATTACHMENT_SMOKE_OK")

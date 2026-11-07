"""Smoke-test force_add publish and clean up the created item."""

from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
# Get an existing task/member combination.
q = (
    "SELECT t.id, t.topic_id, t.college_id, t.department_id, ti.responsible_user_id, COALESCE(MAX(ti.id),0) "
    "FROM archive_annual_task t JOIN archive_annual_task_item ti ON ti.task_id=t.id "
    "WHERE t.year=2026 AND t.topic_id=7 AND t.deleted_at IS NULL AND ti.deleted_at IS NULL "
    "GROUP BY t.id, t.topic_id, t.college_id, t.department_id, ti.responsible_user_id ORDER BY t.id LIMIT 1"
)
code, row = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
task_id, topic_id, college_id, department_id, responsible_id, max_item = row.strip().split("|")
print("before", row.strip())

login_cmd = (
    "curl -s -c /tmp/tams-force.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-force.cookies | tail -1", timeout=30)
csrf = csrf.strip()
body = json.dumps({
    "year": 2026,
    "term": 0,
    "topic_ids": [int(topic_id)],
    "member_ids": [int(responsible_id)],
    "force_add": True,
    "bind_mode": "NONE",
    "allow_extra": True,
}, ensure_ascii=False)
publish_cmd = (
    "curl -s -b /tmp/tams-force.cookies -X POST http://127.0.0.1/api/v1/archive-tasks/publish "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' "
    "--data '" + body + "'"
)
code, published = run(c, publish_cmd, timeout=120)
print("publish", code, published[:500])
pub = json.loads(published)
if int(pub.get("data", {}).get("created_items", 0)) < 1:
    raise SystemExit(1)

q2 = "SELECT id FROM archive_annual_task_item WHERE task_id=" + task_id + " AND id>" + max_item + " ORDER BY id DESC LIMIT 1"
code, new_item = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q2 + '"', timeout=60)
new_item = new_item.strip().splitlines()[0] if new_item.strip() else ""
print("new item", new_item)
if not new_item:
    raise SystemExit(1)
delete_cmd = (
    "curl -s -b /tmp/tams-force.cookies -X DELETE 'http://127.0.0.1/api/v1/archive-task-items/"
    + new_item + "?force=true' -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf + "' -H 'Authorization: Bearer " + token + "'"
)
code, deleted = run(c, delete_cmd, timeout=120)
print("cleanup", code, deleted[:300])
c.close()
print("FORCE_ADD_SMOKE_OK")

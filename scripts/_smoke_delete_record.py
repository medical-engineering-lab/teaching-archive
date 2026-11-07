"""Smoke-test delete published record endpoint."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-delrec.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-delrec.cookies | tail -1", timeout=30)
csrf = csrf.strip()
body = json.dumps({"title": "删除记录冒烟测试", "responsible_user_id": 3}, ensure_ascii=False)
create_cmd = (
    "curl -s -b /tmp/tams-delrec.cookies -X POST http://127.0.0.1/api/v1/archive-tasks/17/items "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' --data '" + body + "'"
)
code, created = run(c, create_cmd, timeout=120)
item_id = json.loads(created).get("data", {}).get("id")
print("create", item_id)
if not item_id:
    raise SystemExit(1)
delete_cmd = (
    "curl -s -b /tmp/tams-delrec.cookies -X DELETE http://127.0.0.1/api/v1/archive-task-items/"
    + str(item_id) + "/record -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf + "' -H 'Authorization: Bearer " + token + "'"
)
code, deleted = run(c, delete_cmd, timeout=120)
print("delete", code, deleted[:300])
q = "SELECT deleted_at IS NOT NULL FROM archive_annual_task_item WHERE id=" + str(item_id)
code, check = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
print("soft_deleted", check.strip())
if check.strip() != "t":
    raise SystemExit(1)
c.close()
print("DELETE_RECORD_SMOKE_OK")

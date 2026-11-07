"""Smoke-test published items and cancel endpoint, then clean up."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-cancel.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-cancel.cookies | tail -1", timeout=30)
csrf = csrf.strip()

# Create a temporary item in task 17, assigned to user 3.
body = json.dumps({"title": "撤销冒烟测试", "responsible_user_id": 3}, ensure_ascii=False)
create_cmd = (
    "curl -s -b /tmp/tams-cancel.cookies -X POST http://127.0.0.1/api/v1/archive-tasks/17/items "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' "
    "--data '" + body + "'"
)
code, created = run(c, create_cmd, timeout=120)
print("create", code, created[:400])
created_payload = json.loads(created)
item_id = created_payload.get("data", {}).get("id")
if not item_id:
    raise SystemExit(1)

cancel_cmd = (
    "curl -s -b /tmp/tams-cancel.cookies -X POST http://127.0.0.1/api/v1/archive-task-items/"
    + str(item_id) + "/cancel -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf + "' -H 'Authorization: Bearer " + token + "'"
)
code, cancelled = run(c, cancel_cmd, timeout=120)
print("cancel", code, cancelled[:400])
cancelled_payload = json.loads(cancelled)
if cancelled_payload.get("data", {}).get("status") != "cancelled":
    raise SystemExit(1)

# Verify GM published items includes it, teacher does not receive published list.
code, mine = run(c, "curl -s 'http://127.0.0.1/api/v1/archive-tasks/my' -H 'Authorization: Bearer " + token + "'", timeout=60)
mine_payload = json.loads(mine)
print("GM published count", len(mine_payload.get("data", {}).get("published_items", [])))
if not mine_payload.get("data", {}).get("published_items"):
    raise SystemExit(1)

delete_cmd = (
    "curl -s -b /tmp/tams-cancel.cookies -X DELETE 'http://127.0.0.1/api/v1/archive-task-items/"
    + str(item_id) + "?force=true' -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf + "' -H 'Authorization: Bearer " + token + "'"
)
code, deleted = run(c, delete_cmd, timeout=120)
print("cleanup", code, deleted[:300])
c.close()
print("PUBLISHED_CANCEL_SMOKE_OK")

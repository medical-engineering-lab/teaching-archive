"""Smoke-test task item attachments endpoint for review."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = "SELECT i.task_item_id FROM archive_form_attachment a JOIN archive_form_instance i ON i.id=a.instance_id ORDER BY a.id DESC LIMIT 1"
code, item_id = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
item_id = item_id.strip().splitlines()[0] if item_id.strip() else ""
print("task item", item_id)
if not item_id:
    raise SystemExit(1)
login_cmd = (
    "curl -s -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, body = run(c, "curl -s 'http://127.0.0.1/api/v1/archive-forms/task-items/" + item_id + "/attachments' -H 'Authorization: Bearer " + token + "'", timeout=60)
print(body[:500])
if not json.loads(body).get("data"):
    raise SystemExit(1)
c.close()
print("TASK_ITEM_ATTACHMENTS_SMOKE_OK")

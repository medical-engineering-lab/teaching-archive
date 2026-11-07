"""Verify NONE-bound task no longer auto-selects a form."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
sql = (
    "SELECT ti.id FROM archive_annual_task_item ti "
    "JOIN archive_annual_task t ON t.id=ti.task_id "
    "WHERE t.bind_mode='NONE' AND ti.deleted_at IS NULL ORDER BY ti.id DESC LIMIT 1"
)
code, ids = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + sql + '"', timeout=60)
item_id = ids.strip().splitlines()[0] if ids.strip() else ""
print("none item", item_id)
if not item_id:
    raise SystemExit(1)

login_cmd = (
    "curl -s -c /tmp/tams-none.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, http = run(
    c,
    "curl -s -o /tmp/none-form.json -w '%{http_code}' "
    "'http://127.0.0.1/api/v1/archive-forms/task-items/"
    + item_id
    + "/instance' -H 'Authorization: Bearer "
    + token
    + "'",
    timeout=60,
)
print("open default HTTP", http)
if http.strip() != "409":
    raise SystemExit(1)
code, body = run(c, "cat /tmp/none-form.json", timeout=30)
print(body[:300])
c.close()
print("NONE_FORM_SMOKE_OK")

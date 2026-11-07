"""Smoke-test archive detail attachments endpoint."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = (
    "SELECT a.id, COUNT(att.id) FROM archive a "
    "JOIN archive_annual_task_item ti ON ti.id=a.task_item_id "
    "JOIN archive_form_instance i ON i.task_item_id=ti.id "
    "JOIN archive_form_attachment att ON att.instance_id=i.id "
    "WHERE a.deleted_at IS NULL GROUP BY a.id HAVING COUNT(att.id)>0 ORDER BY a.id DESC LIMIT 1"
)
code, row = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
print("archive with attachments", row.strip())
parts = row.strip().split("|")
if len(parts) != 2:
    raise SystemExit(1)
archive_id, count = parts
login_cmd = (
    "curl -s -c /tmp/tams-archive-att.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, body = run(
    c,
    "curl -s 'http://127.0.0.1/api/v1/archives/" + archive_id + "/attachments' "
    "-H 'Authorization: Bearer " + token + "'",
    timeout=60,
)
print(body[:800])
payload = json.loads(body)
if not payload.get("data"):
    raise SystemExit(1)
c.close()
print("ARCHIVE_ATTACHMENTS_SMOKE_OK")

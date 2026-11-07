"""Smoke-test deleted status filter and generic task attachment upload."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-smoke.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, text = run(c, login_cmd, timeout=60)
print("login", code, text[:160])
payload = json.loads(text)
token = payload["data"]["access_token"]
csrf_cmd = "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-smoke.cookies | tail -1"
code, csrf = run(c, csrf_cmd, timeout=30)
csrf = csrf.strip()
print("csrf", bool(csrf))

code, text = run(
    c,
    "curl -s -o /tmp/deleted.json -w '%{http_code}' "
    "'http://127.0.0.1/api/v1/archives?status=deleted&page=1&page_size=10' "
    "-H 'Authorization: Bearer " + token + "'",
    timeout=60,
)
print("deleted status HTTP", text)
if text.strip() != "200":
    raise SystemExit(1)
code, body = run(c, "cat /tmp/deleted.json", timeout=30)
data = json.loads(body)["data"]
print("deleted rows", len(data.get("items", [])))
if any(not row.get("deleted_at") for row in data.get("items", [])):
    raise SystemExit("non-deleted row returned by deleted filter")

# Pick an editable form instance.
code, instance_id = run(
    c,
    "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "
    "\"SELECT i.id FROM archive_form_instance i JOIN archive_annual_task_item ti "
    "ON ti.id=i.task_item_id WHERE ti.status IN ('pending','overdue','rejected') "
    "ORDER BY i.id DESC LIMIT 1\"",
    timeout=60,
)
instance_id = instance_id.strip().splitlines()[0] if instance_id.strip() else ""
print("editable instance", instance_id)
if not instance_id:
    raise SystemExit("no editable form instance to test attachment upload")

run(c, "printf 'attachment-smoke-test' > /tmp/tams-attach-test.txt", timeout=30)
upload_cmd = (
    "curl -s -b /tmp/tams-smoke.cookies -c /tmp/tams-smoke.cookies "
    "-X POST 'http://127.0.0.1/api/v1/archive-forms/instances/"
    + instance_id
    + "/attachments?field_key=__task_attachment__' "
    "-H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf
    + "' -H 'Authorization: Bearer "
    + token
    + "' "
    "-F 'file=@/tmp/tams-attach-test.txt;filename=tams-attach-test.txt'"
)
code, text = run(c, upload_cmd, timeout=120)
print("upload", code, text[:500])
upload = json.loads(text)
if not upload.get("data", {}).get("id"):
    raise SystemExit("generic attachment upload failed")
att_id = upload["data"]["id"]

delete_cmd = (
    "curl -s -b /tmp/tams-smoke.cookies -X DELETE "
    "'http://127.0.0.1/api/v1/archive-forms/attachments/"
    + str(att_id)
    + "' -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf
    + "' -H 'Authorization: Bearer "
    + token
    + "'"
)
code, text = run(c, delete_cmd, timeout=60)
print("cleanup", code, text[:200])
print("LATEST_SMOKE_OK")
c.close()

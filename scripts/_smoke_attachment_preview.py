"""Smoke-test attachment PDF preview."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = "SELECT id FROM archive_form_attachment ORDER BY id DESC LIMIT 1"
code, att_id = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
att_id = att_id.strip().splitlines()[0] if att_id.strip() else ""
print("attachment", att_id)
if not att_id:
    raise SystemExit(1)
login_cmd = (
    "curl -s -c /tmp/tams-att-preview.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, out = run(
    c,
    "curl -s -o /tmp/attachment-preview.pdf -w '%{http_code} %{content_type} %{size_download}' "
    "'http://127.0.0.1/api/v1/archive-forms/attachments/" + att_id + "/preview-pdf' "
    "-H 'Authorization: Bearer " + token + "'",
    timeout=180,
)
print(out)
parts = out.split()
if parts[0] != "200" or "application/pdf" not in parts[1] or int(parts[2]) < 1000:
    raise SystemExit(1)
c.close()
print("ATTACHMENT_PREVIEW_SMOKE_OK")

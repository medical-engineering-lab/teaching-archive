"""Smoke-test default teacher permissions on role creation."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-role.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-role.cookies | tail -1", timeout=30)
csrf = csrf.strip()
suffix = str(int(time.time()))
body = json.dumps({"name": "教师基线冒烟", "code": "SMOKE_" + suffix, "data_scope": "SELF"}, ensure_ascii=False)
create_cmd = (
    "curl -s -b /tmp/tams-role.cookies -X POST http://127.0.0.1/api/v1/roles "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' --data '" + body + "'"
)
code, created = run(c, create_cmd, timeout=120)
print("create", created[:400])
role_id = json.loads(created).get("data", {}).get("id")
if not role_id:
    raise SystemExit(1)
code, perms = run(c, "curl -s 'http://127.0.0.1/api/v1/roles/" + str(role_id) + "/permissions' -H 'Authorization: Bearer " + token + "'", timeout=60)
perm_data = json.loads(perms).get("data", [])
codes = {p.get("code") for p in perm_data}
print("baseline", sorted(codes)[:10], "count", len(codes))
if "task:view" not in codes or "form:view" not in codes:
    raise SystemExit(1)
delete_cmd = (
    "curl -s -b /tmp/tams-role.cookies -X DELETE http://127.0.0.1/api/v1/roles/" + str(role_id) +
    " -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: " + csrf +
    "' -H 'Authorization: Bearer " + token + "'"
)
code, deleted = run(c, delete_cmd, timeout=60)
print("cleanup", code, deleted[:200])
c.close()
print("ROLE_BASELINE_SMOKE_OK")

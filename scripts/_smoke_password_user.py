"""Create and delete a smoke user with a 7-char password."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-pwd.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-pwd.cookies | tail -1", timeout=30)
csrf = csrf.strip()
suffix = str(int(time.time()))
username = "smoke" + suffix
employee_no = "SMK" + suffix
body = json.dumps(
    {
        "username": username,
        "real_name": "密码冒烟测试",
        "employee_no": employee_no,
        "password": "1234567",
    },
    ensure_ascii=False,
)
create_cmd = (
    "curl -s -b /tmp/tams-pwd.cookies -X POST http://127.0.0.1/api/v1/users "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' "
    "--data '" + body + "'"
)
code, created = run(c, create_cmd, timeout=60)
print("create", code, created[:500])
payload = json.loads(created)
if not payload.get("data", {}).get("id"):
    raise SystemExit(1)
uid = payload["data"]["id"]
delete_cmd = (
    "curl -s -b /tmp/tams-pwd.cookies -X DELETE http://127.0.0.1/api/v1/users/"
    + str(uid)
    + " -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: "
    + csrf
    + "' -H 'Authorization: Bearer "
    + token
    + "'"
)
code, deleted = run(c, delete_cmd, timeout=60)
print("cleanup", code, deleted[:300])
c.close()
print("PASSWORD_SMOKE_OK")

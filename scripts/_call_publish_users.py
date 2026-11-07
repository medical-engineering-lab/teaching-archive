"""Call users API for publish member picker as GM."""

from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-users.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"GM\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, body = run(
    c,
    "curl -s 'http://127.0.0.1/api/v1/users?college_id=1&department_id=3&status=1&page=1&page_size=100' "
    "-H 'Authorization: Bearer " + token + "'",
    timeout=60,
)
print(body[:1200])
c.close()

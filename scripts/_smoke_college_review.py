"""Verify college admin with also_handles_lower sees teacher submissions."""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"院系管理员\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
token = json.loads(login)["data"]["access_token"]
code, body = run(
    c,
    "curl -s 'http://127.0.0.1/api/v1/archive-tasks/my' -H 'Authorization: Bearer " + token + "'",
    timeout=60,
)
data = json.loads(body).get("data", {})
reviews = data.get("review_items", [])
print("college admin review items", [(x.get("id"), x.get("responsible_name")) for x in reviews])
if not reviews:
    raise SystemExit(1)
c.close()
print("COLLEGE_LOWER_REVIEW_SMOKE_OK")

"""Smoke-test college admin soft-delete and purge in own college."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
login_cmd = (
    "curl -s -c /tmp/tams-col-del.cookies -X POST http://127.0.0.1/api/v1/auth/login "
    "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
    "--data '{\"username\":\"院系管理员\",\"password\":\"1234567890\"}'"
)
code, login = run(c, login_cmd, timeout=60)
payload = json.loads(login)
token = payload["data"]["access_token"]
print("permissions", "archive:delete" in payload["data"]["permissions"], "archive:purge" in payload["data"]["permissions"])
if "archive:purge" not in payload["data"]["permissions"]:
    raise SystemExit(1)
code, csrf = run(c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-col-del.cookies | tail -1", timeout=30)
csrf = csrf.strip()
run(c, "printf 'college-delete-smoke' > /tmp/college-delete-smoke.txt", timeout=30)
archive_no = "COL-SMOKE-" + str(int(time.time()))
create_cmd = " ".join([
    "curl -s -b /tmp/tams-col-del.cookies",
    "-H 'Origin: http://112.124.62.53'",
    "-H 'X-CSRF-Token: " + csrf + "'",
    "-H 'Authorization: Bearer " + token + "'",
    "-F 'name=院系删除冒烟'",
    "-F 'archive_no=" + archive_no + "'",
    "-F 'category_id=8'",
    "-F 'college_id=1'",
    "-F 'department_id=3'",
    "-F 'year=2026'",
    "-F 'responsible_user_id=3'",
    "-F 'file=@/tmp/college-delete-smoke.txt;filename=college-delete-smoke.txt'",
    "http://127.0.0.1/api/v1/archives",
])
code, created = run(c, create_cmd, timeout=120)
print("create", code, created[:400])
archive_id = json.loads(created).get("data", {}).get("archive_id")
if not archive_id:
    raise SystemExit(1)
for path in [f"/archives/{archive_id}", f"/archives/{archive_id}/purge"]:
    cmd = (
        "curl -s -b /tmp/tams-col-del.cookies -X DELETE http://127.0.0.1/api/v1" + path +
        " -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: " + csrf +
        "' -H 'Authorization: Bearer " + token + "'"
    )
    code, out = run(c, cmd, timeout=120)
    print("delete", path, code, out[:300])
    if code != 0 or json.loads(out).get("code") != 0:
        raise SystemExit(1)
c.close()
print("COLLEGE_DELETE_PURGE_SMOKE_OK")

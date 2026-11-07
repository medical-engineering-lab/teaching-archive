from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()
_, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
             "-H 'Content-Type: application/json' --data '{\"username\":\"GM\",\"password\":\"1234567890\"}'", timeout=60)
t = json.loads(out)["data"]["access_token"]


def get(path):
    _, o = run(c, "curl -s '" + BASE + path + "' -H 'Authorization: Bearer " + t + "'", timeout=90)
    return json.loads(o)


for path in [
    "/users?page=1&page_size=50",
    "/users?page=1&page_size=50&college_id=1",
    "/users?page=1&page_size=50&department_id=3",
    "/users?page=1&page_size=50&college_id=1&department_id=3",
    "/users?page=1&page_size=50&department_id=11",
    "/users?page=1&page_size=50&college_id=1&department_id=11",
]:
    d = get(path).get("data") or {}
    names = [(r.get("real_name") or r.get("username"), r.get("department_id")) for r in (d.get("items") or [])]
    print(path, "-> total", d.get("total"), "|", names[:8])
c.close()

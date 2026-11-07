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
_, o = run(c, "curl -s '" + BASE + "/departments/tree' -H 'Authorization: Bearer " + t + "'", timeout=90)
d = json.loads(o)["data"]
for college in d:
    print("COLLEGE", college.get("id"), college.get("name"), "type=", college.get("type"), "parent=", college.get("parent_id"))
    for room in college.get("children") or []:
        print("   ROOM", room.get("id"), room.get("name"), "type=", room.get("type"), "parent=", room.get("parent_id"))
c.close()

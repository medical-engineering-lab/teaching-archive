from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()


def login(u):
    _, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
                 "-H 'Content-Type: application/json' --data '{\"username\":\"" + u + "\",\"password\":\"1234567890\"}'", timeout=60)
    return json.loads(out)["data"]["access_token"]


for user in ["院系管理员", "教研管理员"]:
    t = login(user)
    _, out = run(c, "curl -s '" + BASE + "/maintenance/assignments?page=1&page_size=5' -H 'Authorization: Bearer " + t + "'", timeout=90)
    d = json.loads(out).get("data") or {}
    items = d.get("items", [])
    print(f"=== {user} total={d.get('total')} ===")
    for r in items[:4]:
        print("  topic=", r.get("theme_code"), "| archive_type=", r.get("archive_type"),
              "| project_name=", r.get("project_name"), "| member_role=", r.get("member_role"),
              "| source_type=", r.get("source_type"), "| status=", r.get("item_status"))
c.close()

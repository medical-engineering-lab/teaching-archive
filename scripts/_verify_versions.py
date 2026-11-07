"""核实「表格清单」两行的 form_instance_id / version_no：是否同一张表的两个版本被当成两行。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()
_, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
             "-H 'Content-Type: application/json' --data '{\"username\":\"教研管理员\",\"password\":\"1234567890\"}'", timeout=60)
token = json.loads(out)["data"]["access_token"]
_, out = run(c, "curl -s '" + BASE + "/archives/201' -H 'Authorization: Bearer " + token + "'", timeout=90)
d = json.loads(out)["data"]
print("current_version_id:", d.get("current_version_id"))
for v in d.get("versions") or []:
    print({k: v.get(k) for k in ("id", "version_no", "file_name", "form_instance_id", "is_current", "created_at")})
c.close()

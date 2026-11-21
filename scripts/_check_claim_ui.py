"""抽查：教研主任视角能否看到「未分配」档案并拿到 can_claim。"""
import json
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"


def req(path, token=None, body=None, method="GET"):
    data = json.dumps(body).encode() if body else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(r, timeout=30) as resp:
        return json.loads(resp.read().decode())


tok = req("/auth/login", body={"username": "教研管理员", "password": "1234567890"}, method="POST")["data"]["access_token"]
lst = req("/archives?page=1&page_size=200", token=tok)["data"]
pool = [i for i in lst["items"] if i.get("assign_status") == "unassigned"]
print("教研主任 total =", lst["total"], "| 未分配 =", len(pool))
one = pool[0]
d = req(f"/archives/{one['id']}", token=tok)["data"]
print("抽查", one["id"], one["archive_no"])
print("  assign_status =", d.get("assign_status"), "| can_claim =", d.get("can_claim"),
      "| claim_blocked_reason =", d.get("claim_blocked_reason"))
print("  can_edit_metadata =", d.get("can_edit_metadata"), "| can_reopen =", d.get("can_reopen"))

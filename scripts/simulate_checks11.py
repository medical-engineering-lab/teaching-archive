"""精确复测：计算机应用教研室的待审任务项，被授权的教师能否看到并审核。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"; PASSWORD = "1234567890"
c = connect(); R = []
def check(n, o, d=""):
    R.append((n, o, d)); print(("PASS  " if o else "FAIL  ") + n + (f"  [{d}]" if d else ""))
def login(u, s):
    jar = f"/tmp/v11-{s}.cookies"
    cmd = (f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
           "-H 'Content-Type: application/json' --data '{\"username\":\"" + u + "\",\"password\":\"" + PASSWORD + "\"}'")
    p = json.loads(run(c, cmd, timeout=60)[1])
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return p["data"]["access_token"], csrf, jar
def call(t, jar, m, path, csrf=None, data=None):
    cmd = (f"curl -s -b {jar} -o /tmp/v11.json -w '%{{http_code}}' -X {m} '{BASE}{path}' "
           f"-H 'Authorization: Bearer {t}' -H 'Origin: http://112.124.62.53'")
    if csrf: cmd += f" -H 'X-CSRF-Token: {csrf}'"
    if data is not None:
        cmd += " -H 'Content-Type: application/json'"; cmd += f" --data '{json.dumps(data, ensure_ascii=False)}'"
    code = run(c, cmd, timeout=300)[1].strip(); body = run(c, "cat /tmp/v11.json", timeout=60)[1]
    try: return int(code), json.loads(body)
    except Exception: return int(code), body
def ok(b): return isinstance(b, dict) and b.get("code") == 0

gm, gm_csrf, gm_jar = login("GM", "gm")
t1, t1_csrf, t1_jar = login("1", "t1")
wang, w_csrf, w_jar = login("wangxm", "wang")

# 授权：教师王小明 审 计算机应用教研室 教师
code, body = call(gm, gm_jar, "POST", "/review-grants/batch", csrf=gm_csrf,
                  data={"grantee_user_id": 19, "college_id": 1, "scope_level": "ROOM_TEACHER",
                        "department_ids": [3], "can_reject": True, "remark": "精确复测"})
gid = body["data"][0]["id"] if ok(body) and body.get("data") else None
check("1 授权教师王小明为计算机应用教研室审核人", bool(gid), f"grant={gid}")

# 给教师1 造一个计算机应用教研室的新任务项（主题1），填写并提交
code, body = call(gm, gm_jar, "POST", "/archive-tasks/publish", csrf=gm_csrf,
                  data={"year": 2026, "term": 2, "topic_ids": [1], "member_ids": [3],
                        "name": "【复测】计算机应用教研室任务项", "task_kind": "ADHOC", "bind_mode": "NONE",
                        "allow_extra": True, "force_add": True, "requirement": "复测"})
tid = body["data"]["task_ids"][0] if ok(body) else None
items = call(gm, gm_jar, "GET", f"/archive-tasks/{tid}/items")[1].get("data", []) if tid else []
item = next((i for i in items if i["responsible_user_id"] == 3), None)
check("2 造出新任务项", bool(item), f"task={tid} item={item['id'] if item else '-'}")
if item:
    inst = call(t1, t1_jar, "POST", f"/archive-forms/task-items/{item['id']}/instance-for-form", csrf=t1_csrf, data={"form_id": 1})[1]
    if ok(inst):
        call(t1, t1_jar, "PUT", f"/archive-forms/instances/{inst['data']['id']}/draft", csrf=t1_csrf,
             data={"content": {"history": "复测：计算机应用教研室任务项"}})
    code, body = call(t1, t1_jar, "POST", f"/archive-task-items/{item['id']}/submit", csrf=t1_csrf)
    check("3 教师1 提交 → 待审核", ok(body) and (body.get("data") or {}).get("status") == "submitted", f"HTTP {code}")

    code, body = call(wang, w_jar, "GET", "/archive-tasks/my")
    data = body.get("data", {}) if ok(body) else {}
    rids = [i["id"] for i in data.get("review_items", [])]
    check("4 被授权教师能看到该待审任务项", item["id"] in rids, f"待审项={rids}")
    if item["id"] in rids:
        code, body = call(wang, w_jar, "POST", f"/archive-task-items/{item['id']}/review", csrf=w_csrf,
                          data={"action": "approve", "reject_reason": None})
        check("5 被授权教师审核通过", ok(body) and (body.get("data") or {}).get("status") == "completed",
              f"HTTP {code} {(body.get('data') or {}).get('status') if ok(body) else str(body)[:110]}")

if gid:
    call(gm, gm_jar, "DELETE", f"/review-grants/{gid}", csrf=gm_csrf)
print("（已清理临时授权）")
print("\n=========== 汇总 ==========="); f = [x for x in R if not x[1]]
print(f"通过 {len(R)-len(f)}/{len(R)}")
for n, _, d in f: print(" - FAIL:", n, d)

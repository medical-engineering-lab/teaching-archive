"""确认：教研室管理员对「已归档、本教研室」档案可以发起删除申请（不再 403），随后退回保留。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
BASE = "http://127.0.0.1/api/v1"


def login(username, slug):
    jar = f"/tmp/tams-dp-{slug}.cookies"
    cmd = (
        f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"1234567890\"}'"
    )
    token = json.loads(run(c, cmd, timeout=60)[1])["data"]["access_token"]
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return token, csrf, jar


def call(token, jar, method, path, csrf=None, data=None):
    cmd = (
        f"curl -s -b {jar} -o /tmp/tams-dp.json -w '%{{http_code}}' -X {method} '{BASE}{path}' "
        f"-H 'Authorization: Bearer {token}' -H 'Origin: http://112.124.62.53'"
    )
    if csrf:
        cmd += f" -H 'X-CSRF-Token: {csrf}'"
    if data is not None:
        cmd += " -H 'Content-Type: application/json'"
        cmd += f" --data '{data}'"
    code = run(c, cmd, timeout=300)[1].strip()
    body = run(c, "cat /tmp/tams-dp.json", timeout=60)[1]
    try:
        return code, json.loads(body)
    except Exception:
        return code, body[:300]


room_token, r_csrf, r_jar = login("研究室管理员", "room")
college_token, c_csrf, c_jar = login("院系管理员", "college")
gm_token, gm_csrf, gm_jar = login("GM", "gm")

code, rows = call(gm_token, gm_jar, "GET", "/archives?page=1&page_size=50")
items = rows["data"]["items"]
print("当前档案:", [(r["id"], r["archive_no"], r["status"], r["department_name"]) for r in items])
target = next((r for r in items if r["status"] == "archived" and r["department_name"] == "计算机应用教研室"), None)
if target is None:
    print("没有可用于验证的已归档档案，跳过")
    raise SystemExit(0)

aid = target["id"]
print("目标档案:", aid, target["archive_no"])
code, res = call(room_token, r_jar, "DELETE", f"/archives/{aid}?reason=%E6%95%99%E7%A0%94%E5%AE%A4%E7%94%B3%E8%AF%B7", csrf=r_csrf)
print("教研室管理员申请删除 →", code, res.get("data") if isinstance(res, dict) else res)

if isinstance(res, dict) and res.get("data", {}).get("review_requested"):
    code, back = call(college_token, c_jar, "POST", f"/archives/{aid}/review", csrf=c_csrf,
                      data=json.dumps({"action": "reject", "reject_reason": "验证用，保留档案"}))
    print("学院审核人退回 → status =", (back.get("data") or {}).get("status"), "（应恢复 archived）")
else:
    print("注意：未进入审核，请检查")

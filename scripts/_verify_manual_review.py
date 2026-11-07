"""端到端：教师手动上传档案 → 进入审核 → 教研室审核人可见 → 通过归档 → 清理测试数据。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
BASE = "http://127.0.0.1/api/v1"


def login(username: str, slug: str) -> tuple[str, str, str]:
    jar = f"/tmp/tams-mr-{slug}.cookies"
    cmd = (
        f"curl -s -c {jar} -X POST {BASE}/auth/login "
        "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"1234567890\"}'"
    )
    payload = json.loads(run(c, cmd, timeout=60)[1])
    token = payload["data"]["access_token"]
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return token, csrf, jar


def call(token: str, jar: str, method: str, path: str, csrf: str | None = None,
         data: str | None = None, multipart: str = ""):
    cmd = (
        f"curl -s -b {jar} -o /tmp/tams-mr.json -w '%{{http_code}}' -X {method} '{BASE}{path}' "
        f"-H 'Authorization: Bearer {token}' -H 'Origin: http://112.124.62.53'"
    )
    if csrf:
        cmd += f" -H 'X-CSRF-Token: {csrf}'"
    if data is not None:
        cmd += " -H 'Content-Type: application/json'"
        cmd += f" --data '{data}'"
    if multipart:
        cmd += " " + multipart
    code = run(c, cmd, timeout=300)[1].strip()
    body = run(c, "cat /tmp/tams-mr.json", timeout=60)[1]
    try:
        return code, json.loads(body)
    except Exception:
        return code, body[:400]


teacher, t_csrf, t_jar = login("1", "teacher")
room_token, r_csrf, r_jar = login("研究室管理员", "room")
gm_token, gm_csrf, gm_jar = login("GM", "gm")
print("== login ok")

code, cats = call(teacher, t_jar, "GET", "/archive-categories?page=1&page_size=5")
cat_data = cats.get("data") if isinstance(cats, dict) else None
cat_items = cat_data.get("items", []) if isinstance(cat_data, dict) else (cat_data or [])
cat_items = [i for i in cat_items if isinstance(i, dict) and i.get("id")]
cat_id = cat_items[0]["id"]
print("category", cat_id)

code, me = call(teacher, t_jar, "GET", "/auth/me")
profile = me.get("data", {}) if isinstance(me, dict) else {}
uid, college, dept = profile.get("id"), profile.get("college_id"), profile.get("department_id")
print("teacher id/college/dept:", uid, college, dept)

run(c, "printf 'manual-review-smoke' > /tmp/tams-mr.txt", timeout=30)
mp = (
    "-F 'name=【审核链测试】手动上传' -F 'archive_no=MR-TEST-0001' "
    f"-F 'category_id={cat_id}' -F 'college_id={college}' "
    f"-F 'department_id={dept}' -F 'year=2026' "
    f"-F 'responsible_user_id={uid}' -F 'file=@/tmp/tams-mr.txt;filename=mr-test.txt'"
)
code, created = call(teacher, t_jar, "POST", "/archives", csrf=t_csrf, multipart=mp)
print("create", code, str(created)[:200])
aid = created["data"]["archive_id"] if isinstance(created, dict) and created.get("code") == 0 else None
if not aid:
    raise SystemExit("create failed")

code, listed = call(teacher, t_jar, "GET", f"/archives/{aid}")
print("after create status =", (listed.get("data", {}) or {}).get("status"))

code, submitted = call(teacher, t_jar, "POST", f"/archives/{aid}/submit", csrf=t_csrf)
print("submit", code, "status =", (submitted.get("data", {}) or {}).get("status"))

code, my = call(room_token, r_jar, "GET", "/archive-tasks/my")
ra = my["data"]["review_archives"] if isinstance(my, dict) and my.get("code") == 0 else []
ids = [r["id"] for r in ra]
print("room 待我审核-档案项目:", ids, "本次档案在内:", aid in ids)

code, approved = call(room_token, r_jar, "POST", f"/archives/{aid}/review", csrf=r_csrf,
                      data=json.dumps({"action": "approve", "reject_reason": None}))
print("review", code, "status =", (approved.get("data", {}) or {}).get("status") if isinstance(approved, dict) else approved)

# 超管上传免审校验：上传后直接 archived
mp2 = mp.replace("MR-TEST-0001", "MR-TEST-0002").replace("【审核链测试】手动上传", "【审核链测试】超管上传")
code, created2 = call(gm_token, gm_jar, "POST", "/archives", csrf=gm_csrf, multipart=mp2)
aid2 = created2["data"]["archive_id"] if isinstance(created2, dict) and created2.get("code") == 0 else None
if aid2:
    code, sub2 = call(gm_token, gm_jar, "POST", f"/archives/{aid2}/submit", csrf=gm_csrf)
    print("超管上传提交", code, "status =", (sub2.get("data", {}) or {}).get("status"))

for target in [aid, aid2]:
    if not target:
        continue
    call(gm_token, gm_jar, "DELETE", f"/archives/{target}", csrf=gm_csrf)
    code, purged = call(gm_token, gm_jar, "POST", f"/archives/{target}/purge", csrf=gm_csrf)
    print("cleanup", target, code, str(purged)[:120])

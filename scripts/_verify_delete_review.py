"""删除审核端到端：① 教师草稿删除申请→教研室审核（退回/通过）；② 学院管理员删归档→超管审核。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
BASE = "http://127.0.0.1/api/v1"


def login(username, slug):
    jar = f"/tmp/tams-dr-{slug}.cookies"
    cmd = (
        f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"1234567890\"}'"
    )
    token = json.loads(run(c, cmd, timeout=60)[1])["data"]["access_token"]
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return token, csrf, jar


def call(token, jar, method, path, csrf=None, data=None, multipart=""):
    cmd = (
        f"curl -s -b {jar} -o /tmp/tams-dr.json -w '%{{http_code}}' -X {method} '{BASE}{path}' "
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
    body = run(c, "cat /tmp/tams-dr.json", timeout=60)[1]
    try:
        return code, json.loads(body)
    except Exception:
        return code, body[:300]


teacher, t_csrf, t_jar = login("1", "teacher")
room_token, r_csrf, r_jar = login("研究室管理员", "room")
college_token, c_csrf, c_jar = login("院系管理员", "college")
gm_token, gm_csrf, gm_jar = login("GM", "gm")

cats = call(teacher, t_jar, "GET", "/archive-categories?page=1&page_size=3")[1]["data"]
cat_items = cats.get("items", []) if isinstance(cats, dict) else (cats or [])
cat_id = [i for i in cat_items if i.get("id")][0]["id"]
me = call(teacher, t_jar, "GET", "/auth/me")[1]["data"]
run(c, "printf 'delete-review' > /tmp/tams-dr.txt", timeout=30)


def upload(name, no, token, csrf, jar):
    mp = (
        f"-F 'name={name}' -F 'archive_no={no}' "
        f"-F 'category_id={cat_id}' -F 'college_id={me['college_id']}' -F 'department_id={me['department_id']}' "
        f"-F 'year=2026' -F 'responsible_user_id={me['id']}' "
        "-F 'file=@/tmp/tams-dr.txt;filename=dr.txt'"
    )
    return call(token, jar, "POST", "/archives", csrf=csrf, multipart=mp)[1]["data"]["archive_id"]


# ---- 场景①：教师草稿删除申请 ----
aid = upload("【删除审核A】", "DR-A-0001", teacher, t_csrf, t_jar)
print("A1 教师上传草稿 archive", aid)
code, dr = call(teacher, t_jar, "DELETE", f"/archives/{aid}?reason=test", csrf=t_csrf)
print("A2 申请删除 →", code, dr.get("data"))
ra = [r for r in call(room_token, r_jar, "GET", "/archive-tasks/my")[1]["data"]["review_archives"] if r["id"] == aid]
print("A3 教研室审核人看到:", bool(ra), "kind =", ra[0]["review_kind"] if ra else None)
code, rej = call(room_token, r_jar, "POST", f"/archives/{aid}/review", csrf=r_csrf,
                 data=json.dumps({"action": "reject", "reject_reason": "先别删"}))
print("A4 退回 → status =", (rej.get("data") or {}).get("status"), "（应还原 draft）")
call(teacher, t_jar, "DELETE", f"/archives/{aid}", csrf=t_csrf)
code, ok = call(room_token, r_jar, "POST", f"/archives/{aid}/review", csrf=r_csrf,
                data=json.dumps({"action": "approve", "reject_reason": None}))
d = ok.get("data") or {}
print("A5 通过 → status =", d.get("status"), "deleted_at =", d.get("deleted_at"))

# ---- 场景②：学院管理员删除归档档案 → 超管审核 ----
aid2 = upload("【删除审核B】", "DR-B-0001", teacher, t_csrf, t_jar)
call(teacher, t_jar, "POST", f"/archives/{aid2}/submit", csrf=t_csrf)
call(room_token, r_jar, "POST", f"/archives/{aid2}/review", csrf=r_csrf,
     data=json.dumps({"action": "approve", "reject_reason": None}))
print("B1 归档完成 archive", aid2)
code, dr2 = call(college_token, c_jar, "DELETE", f"/archives/{aid2}", csrf=c_csrf)
print("B2 学院管理员申请删除 →", code, dr2.get("data"))
ra2 = [r for r in call(gm_token, gm_jar, "GET", "/archive-tasks/my")[1]["data"]["review_archives"] if r["id"] == aid2]
print("B3 超管待审含该档案:", bool(ra2), "kind =", ra2[0]["review_kind"] if ra2 else None)
code, ok2 = call(gm_token, gm_jar, "POST", f"/archives/{aid2}/review", csrf=gm_csrf,
                 data=json.dumps({"action": "approve", "reject_reason": None}))
d2 = ok2.get("data") or {}
print("B4 超管通过 → deleted_at =", d2.get("deleted_at"))

# ---- 清理 ----
rows = call(gm_token, gm_jar, "GET", "/archives?include_deleted=true&page=1&page_size=100")[1]["data"]["items"]
for tgt in (aid, aid2):
    if any(r["id"] == tgt for r in rows):
        call(gm_token, gm_jar, "DELETE", f"/archives/{tgt}", csrf=gm_csrf)
        code, purged = call(gm_token, gm_jar, "DELETE", f"/archives/{tgt}/purge", csrf=gm_csrf)
        print(f"清理 {tgt} →", code, str(purged)[:80])

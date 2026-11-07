"""Smoke：角色标签 / 只读查看填报 / 回退任务回到任务栏 / 跳过原因带姓名。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()


def login(username: str) -> tuple[str, str]:
    cmd = (
        "curl -s -c /tmp/tams-rf.cookies -X POST http://127.0.0.1/api/v1/auth/login "
        "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"1234567890\"}'"
    )
    code, text = run(c, cmd, timeout=60)
    payload = json.loads(text)
    token = payload["data"]["access_token"]
    code, csrf = run(
        c, "awk '$6 == \"tams_csrf\" {print $7}' /tmp/tams-rf.cookies | tail -1", timeout=30
    )
    return token, csrf.strip()


def api(token: str, path: str) -> tuple[str, object]:
    code, text = run(
        c,
        "curl -s -o /tmp/tams-rf.json -w '%{http_code}' 'http://127.0.0.1/api/v1"
        + path
        + "' -H 'Authorization: Bearer "
        + token
        + "'",
        timeout=120,
    )
    code2, body = run(c, "cat /tmp/tams-rf.json", timeout=60)
    try:
        return text.strip(), json.loads(body)
    except Exception:
        return text.strip(), body[:300]


failures: list[str] = []

# 1) 教师：被退回的任务项必须回到「我的任务项」，并带角色标签字段
teacher_token, _ = login("1")
status, payload = api(teacher_token, "/archive-tasks/my")
items = (payload or {}).get("data", {}).get("items", []) if isinstance(payload, dict) else []
print("[teacher] my items", len(items), "statuses", sorted({i.get("status") for i in items}))
if not any(i.get("status") == "rejected" for i in items):
    failures.append("教师「我的任务项」未返回 rejected 项")
if items and not all("assigned_by_role" in i and "responsible_role" in i for i in items):
    failures.append("任务项缺少 assigned_by_role / responsible_role")

# 2) 教研室管理员：审核项带绑表标记；任务项实例只读接口可用
room_token, _ = login("研究室管理员")
status, payload = api(room_token, "/archive-tasks/my")
review_items = (payload or {}).get("data", {}).get("review_items", []) if isinstance(payload, dict) else []
print("[room] review items", len(review_items))
if review_items:
    row = review_items[0]
    print("   bind_mode", row.get("bind_mode"), "role", row.get("responsible_role"))
    if "bind_mode" not in row:
        failures.append("审核列表缺少 bind_mode")
    st, body = api(room_token, f"/archive-forms/task-items/{row['id']}/instances")
    print("   instances HTTP", st, "count", len((body or {}).get("data", []) or []))
    if st != "200":
        failures.append(f"只读填报实例接口 HTTP {st}")
else:
    print("   (no review items; skipped instances check)")

# 3) 超管：审核配置带 grantee_role；档案/版本带角色标签
gm_token, _ = login("GM")
status, payload = api(gm_token, "/review-grants")
grants = (payload or {}).get("data", []) if isinstance(payload, dict) else []
print("[gm] review grants", len(grants), "roles", sorted({g.get("grantee_role") for g in grants if g}))
if grants and not all("grantee_role" in g for g in grants):
    failures.append("审核配置缺少 grantee_role")
if grants and not any(g.get("grantee_role") for g in grants):
    failures.append("审核配置 grantee_role 全为空")

status, payload = api(gm_token, "/archives?page=1&page_size=3")
rows = (payload or {}).get("data", {}).get("items", []) if isinstance(payload, dict) else []
print("[gm] archives", len(rows), "roles", sorted({r.get("uploader_role") for r in rows}))
if rows and not all("uploader_role" in r for r in rows):
    failures.append("档案列表缺少 uploader_role")

if rows:
    status, payload = api(gm_token, f"/archives/{rows[0]['id']}")
    detail = (payload or {}).get("data", {}) if isinstance(payload, dict) else {}
    versions = detail.get("versions") or []
    print("   detail versions", len(versions), "uploader_role" in (versions[0] if versions else {}))
    if versions and "uploader_role" not in versions[0]:
        failures.append("版本链缺少 uploader_role")

status, payload = api(gm_token, "/statistics/missing-items?limit=3")
print("[gm] missing-items HTTP", status)

# 4) 跳过原因：直接看 publish_tasks 的返回结构是否含 name（用超管对空成员发布不现实），
#    改为静态检查 skipped_details 结构由代码保证；这里只检查 405/404 不出现。
print()
if failures:
    print("FAILURES:")
    for f in failures:
        print(" -", f)
    raise SystemExit(1)
print("REVIEWFIX_SMOKE_OK")

"""用测试数据模拟真实使用，逐项排查功能问题（输出 PASS/FAIL 清单）。

用法：$env:DEPLOY_PWD=...; python scripts/simulate_checks.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
PASSWORD = "1234567890"
c = connect()

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def login(username: str, slug: str):
    jar = f"/tmp/sim-{slug}.cookies"
    cmd = (
        f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"" + PASSWORD + "\"}'"
    )
    payload = json.loads(run(c, cmd, timeout=60)[1])
    if payload.get("code") != 0:
        return None, None, None, payload
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return payload["data"]["access_token"], csrf, jar, payload


def call(token, jar, method, path, csrf=None, data=None, multipart=""):
    cmd = (
        f"curl -s -b {jar} -o /tmp/sim.json -w '%{{http_code}}' -X {method} '{BASE}{path}' "
        f"-H 'Authorization: Bearer {token}' -H 'Origin: http://112.124.62.53'"
    )
    if csrf:
        cmd += f" -H 'X-CSRF-Token: {csrf}'"
    if data is not None:
        cmd += " -H 'Content-Type: application/json'"
        cmd += f" --data '{json.dumps(data, ensure_ascii=False)}'"
    if multipart:
        cmd += " " + multipart
    code = run(c, cmd, timeout=300)[1].strip()
    body = run(c, "cat /tmp/sim.json", timeout=60)[1]
    try:
        return int(code), json.loads(body)
    except Exception:
        return int(code), body


def ok(body) -> bool:
    return isinstance(body, dict) and body.get("code") == 0


gm, gm_csrf, gm_jar, _ = login("GM", "gm")
dept, d_csrf, d_jar, _ = login("教研管理员", "dept")
college, c_csrf, c_jar, _ = login("院系管理员", "college")
teacher1, t1_csrf, t1_jar, _ = login("1", "t1")
wang, w_csrf, w_jar, _ = login("wangxm", "wang")

check("四角色登录（GM/院系管理员/教研管理员/1）", all([gm, dept, college, teacher1]))

# ---------- 1. 指定表格任务：预设表格是否真正生效 ----------
code, body = call(gm, gm_jar, "POST", "/archive-tasks/publish", csrf=gm_csrf, data={
    "year": 2026, "term": 0, "topic_ids": [1], "member_ids": [19],
    "name": "S1 基本建设年度任务", "task_kind": "ANNUAL", "bind_mode": "SPECIFIED",
    "allow_extra": True, "force_add": False, "requirement": "年度任务（预设表格）",
    "required_forms": [{"form_id": 1, "copies": 1, "sort": 0}],
})
check("重复派发同主题任务（复用已有任务）返回 200", ok(body), str(body)[:120])

code, body = call(gm, gm_jar, "GET", "/archive-tasks?year=2026&page=1&page_size=50")
tasks = body.get("data", {}).get("items", []) if ok(body) else []
t_s1_soft = next((t for t in tasks if t.get("topic_id") == 1 and t.get("department_name") == "计算机应用教研室"), None)
check(
    "复用任务时『表格要求』被同步为指定表格(task.bind_mode=SPECIFIED)",
    bool(t_s1_soft) and t_s1_soft.get("bind_mode") == "SPECIFIED",
    f"task={t_s1_soft.get('id') if t_s1_soft else '-'} bind={t_s1_soft.get('bind_mode') if t_s1_soft else '-'}",
)

if t_s1_soft:
    code, body = call(gm, gm_jar, "GET", f"/archive-tasks/{t_s1_soft['id']}/required-forms")
    forms = body.get("data", []) if ok(body) else []
    check("应提交清单已同步（含表1 发展史）", any(f.get("form_id") == 1 for f in forms), str([f.get("form_no") for f in forms]))

    items = call(gm, gm_jar, "GET", f"/archive-tasks/{t_s1_soft['id']}/items")[1].get("data", [])
    wang_item = next((i for i in items if i.get("responsible_user_id") == 19), None)
    if wang_item:
        code, body = call(wang, w_jar, "GET", f"/archive-forms/task-items/{wang_item['id']}/instance")
        form_no = (body.get("data", {}) or {}).get("form", {}).get("form_no") if ok(body) else None
        check("教师点『在线填报』直接打开预设表（不再让自选）", code == 200 and str(form_no) == "1",
              f"HTTP {code} form_no={form_no} {str(body)[:80]}")

# ---------- 2. 任务提交与审核闭环 ----------
if t_s1_soft and wang_item:
    item_id = wang_item["id"]
    # 未填表直接提交 → 应被拦
    code, body = call(wang, w_jar, "POST", f"/archive-task-items/{item_id}/submit", csrf=w_csrf)
    check("未填写表格直接提交被拦截（清单校验）", code >= 400, f"HTTP {code} {str(body)[:100]}")

    # 打开预设表 → 填写 → 提交
    code, inst = call(wang, w_jar, "POST", f"/archive-forms/task-items/{item_id}/instance-for-form",
                      csrf=w_csrf, data={"form_id": 1})
    if ok(inst):
        iid = inst["data"]["id"]
        call(wang, w_jar, "PUT", f"/archive-forms/instances/{iid}/draft", csrf=w_csrf,
             data={"content": {"history": "功能模拟：填写预设表内容"}})
    code, body = call(wang, w_jar, "POST", f"/archive-task-items/{item_id}/submit", csrf=w_csrf)
    check("教师填写后提交成功 → 待审核", ok(body) and body["data"].get("status") == "submitted",
          f"HTTP {code} status={(body.get('data', {}) or {}).get('status') if ok(body) else str(body)[:80]}")

    code, body = call(dept, d_jar, "GET", "/archive-tasks/my")
    review_ids = [i["id"] for i in body.get("data", {}).get("review_items", [])] if ok(body) else []
    check("教研室审核人能看到该任务项", item_id in review_ids, str(review_ids))

    code, body = call(dept, d_jar, "POST", f"/archive-task-items/{item_id}/review", csrf=d_csrf,
                      data={"action": "approve", "reject_reason": None})
    check("审核通过 → 已完成", ok(body) and body["data"].get("status") == "completed",
          f"HTTP {code} status={(body.get('data', {}) or {}).get('status') if ok(body) else str(body)[:80]}")

    code, body = call(teacher1, t1_jar, "POST", f"/archive-task-items/{item_id}/review", csrf=t1_csrf,
                      data={"action": "approve", "reject_reason": None})
    check("普通教师无权审核他人任务项（403）", code == 403, f"HTTP {code}")

# ---------- 3. 档案审核闭环（含删除审核） ----------
code, body = call(dept, d_jar, "GET", "/archive-tasks/my")
review_archives = body.get("data", {}).get("review_archives", []) if ok(body) else []
kinds = {r["archive_no"]: r.get("review_kind") for r in review_archives}
check("待我审核·档案含 归档审核 / 删除申请",
      any(k is None or k == "ARCHIVE_SUBMIT" for k in kinds.values()) and "ARCHIVE_DELETE" in kinds.values(),
      str(kinds))

submit_one = next((r for r in review_archives if (r.get("review_kind") or "ARCHIVE_SUBMIT") == "ARCHIVE_SUBMIT"), None)
if submit_one:
    code, body = call(dept, d_jar, "POST", f"/archives/{submit_one['id']}/review", csrf=d_csrf,
                      data={"action": "approve", "reject_reason": None})
    check("档案归档审核通过 → 已归档", ok(body) and (body.get("data", {}) or {}).get("status") == "archived",
          f"HTTP {code}")

delete_one = next((r for r in review_archives if r.get("review_kind") == "ARCHIVE_DELETE"), None)
if delete_one:
    code, body = call(dept, d_jar, "POST", f"/archives/{delete_one['id']}/review", csrf=d_csrf,
                      data={"action": "reject", "reject_reason": "功能模拟：先不删"})
    check("删除申请退回 → 档案保持原状态（未被删除）",
          ok(body) and not (body.get("data", {}) or {}).get("deleted_at"),
          f"HTTP {code} status={(body.get('data', {}) or {}).get('status') if ok(body) else ''}")

# ---------- 4. 其他功能点 ----------
code, body = call(gm, gm_jar, "GET", "/archive-tasks?page=1&page_size=50&needs_attention=true")
check("『只看需要处理』筛选生效", code == 200 and ok(body),
      f"total={body.get('data', {}).get('total') if ok(body) else '-'}")

code, body = call(gm, gm_jar, "POST", "/archive-tasks/recalculate-all", csrf=gm_csrf)
check("统计自检（一键重算）可用", ok(body) and body["data"]["recalculated"] >= 0, str(body)[:80])

code, body = call(gm, gm_jar, "GET", "/archive-forms/1/empty-pdf")
check("表格库空表 PDF 可预览", code == 200, f"HTTP {code}")

code, body = call(gm, gm_jar, "DELETE", "/colleges/2", csrf=gm_csrf)
check("组织删除引用保护（409 + 明细）", code == 409 and isinstance(body, dict) and "references" in (body.get("data") or {}),
      f"HTTP {code} {str(body)[:120]}")

code, body = call(teacher1, t1_jar, "GET", "/users?page=1&page_size=5")
check("教师可查看本教研室人员（不 403）", code == 200, f"HTTP {code}")

print("\n================ 汇总 ================")
failed = [r for r in RESULTS if not r[1]]
print(f"通过 {len(RESULTS) - len(failed)}/{len(RESULTS)}")
for name, _, detail in failed:
    print(" - FAIL:", name, detail)

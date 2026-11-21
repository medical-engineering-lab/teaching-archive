"""一键生成测试数据（可重复执行）：人员 / 任务 / 档案 / 审核链路各状态。

用法（本机）：
    $env:DEPLOY_PWD=...; python scripts/seed_test_data.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
ROLE_TEACHER = 4
COLLEGE_CS = 1          # 计算机学院
COLLEGE_DZ = 2          # 电子工程学院
ROOM_SOFT = 3           # 计算机应用教研室
ROOM_AI = 4             # 信息系统教研室
ROOM_COMM = 5           # 生物信息教研室
TOPIC_S1 = 1            # 基本建设
FORM_DOC = 1            # 表1 发展史（doc）
PASSWORD = "1234567890"

c = connect()


def login(username: str, slug: str):
    jar = f"/tmp/seed-{slug}.cookies"
    cmd = (
        f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' "
        "--data '{\"username\":\"" + username + "\",\"password\":\"" + PASSWORD + "\"}'"
    )
    payload = json.loads(run(c, cmd, timeout=60)[1])
    if payload.get("code") != 0:
        raise SystemExit(f"登录失败 {username}: {payload}")
    token = payload["data"]["access_token"]
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return token, csrf, jar


def call(token, jar, method, path, csrf=None, data=None, multipart=""):
    cmd = (
        f"curl -s -b {jar} -o /tmp/seed.json -w '%{{http_code}}' -X {method} '{BASE}{path}' "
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
    body = run(c, "cat /tmp/seed.json", timeout=60)[1]
    try:
        return code, json.loads(body)
    except Exception:
        return code, body[:300]


gm, gm_csrf, gm_jar = login("GM", "gm")
college, c_csrf, c_jar = login("院系管理员", "college")
dept, d_csrf, d_jar = login("教研管理员", "dept")
teacher1, t1_csrf, t1_jar = login("1", "t1")

print("== 登录完成（GM / 院系管理员 / 教研管理员 / 1）")

# ---------- 0. 清理空任务 ----------
code, body = call(gm, gm_jar, "POST", "/archive-tasks/cleanup-empty", csrf=gm_csrf)
print("清理空任务:", code, body.get("message") if isinstance(body, dict) else body)

# ---------- 1. 测试人员 ----------
TEACHERS = [
    ("wangxm", "王小明", "T-1001", COLLEGE_CS, ROOM_SOFT),
    ("lixh", "李小华", "T-1002", COLLEGE_CS, ROOM_SOFT),
    ("zhaoxd", "赵晓东", "T-2001", COLLEGE_DZ, ROOM_COMM),
]
teacher_ids: dict[str, int] = {}
for username, real_name, emp_no, college_id, dept_id in TEACHERS:
    code, body = call(
        gm, gm_jar, "POST", "/users", csrf=gm_csrf,
        data={
            "username": username, "real_name": real_name, "employee_no": emp_no,
            "password": PASSWORD, "college_id": college_id, "department_id": dept_id,
            "role_ids": [ROLE_TEACHER],
        },
    )
    if code == "200" and isinstance(body, dict) and body.get("code") == 0:
        teacher_ids[username] = body["data"]["id"]
        print(f"新增教师 {real_name}({username}) id={body['data']['id']}")
    else:
        # 已存在 → 查 id
        code2, body2 = call(gm, gm_jar, "GET", f"/users?keyword={username}&page=1&page_size=5")
        items = body2.get("data", {}).get("items", []) if isinstance(body2, dict) else []
        if items:
            teacher_ids[username] = items[0]["id"]
            print(f"教师已存在 {real_name}({username}) id={items[0]['id']}")
        else:
            print(f"新增教师失败 {real_name}: {code} {body}")

print("教师 id:", teacher_ids)


# ---------- 2. 任务数据 ----------
def publish(name: str, member_ids: list[int], *, bind_mode: str = "NONE", kind: str = "ADHOC", forms=None):
    payload = {
        "year": 2026, "term": 0, "topic_ids": [TOPIC_S1], "member_ids": member_ids,
        "name": name, "task_kind": kind, "bind_mode": bind_mode, "allow_extra": True,
        "force_add": False, "requirement": "测试数据：用于联调/演示",
    }
    if forms:
        payload["required_forms"] = forms
    code, body = call(gm, gm_jar, "POST", "/archive-tasks/publish", csrf=gm_csrf, data=payload)
    return code, body


def task_items(token, jar, task_id: int):
    code, body = call(token, jar, "GET", f"/archive-tasks/{task_id}/items")
    return body.get("data", []) if isinstance(body, dict) else []


def item_of(token, jar, task_id: int, user_id: int):
    return next((i for i in task_items(token, jar, task_id) if i["responsible_user_id"] == user_id), None)


def fill_and_submit(token, jar, csrf, item_id: int, *, submit: bool = True):
    code, inst = call(token, jar, "POST", f"/archive-forms/task-items/{item_id}/instance-for-form",
                      csrf=csrf, data={"form_id": FORM_DOC})
    if code != "200" or not isinstance(inst, dict) or inst.get("code") != 0:
        return f"打开表格失败 {code} {str(inst)[:120]}"
    iid = inst["data"]["id"]
    draft = call(token, jar, "PUT", f"/archive-forms/instances/{iid}/draft", csrf=csrf,
                 data={"content": {"history": "测试数据：建档于 2026 年，用于联调演示。"}})
    if not (isinstance(draft[1], dict) and draft[1].get("code") == 0):
        return f"保存草稿失败 {draft[0]} {str(draft[1])[:120]}"
    if submit:
        sub = call(token, jar, "POST", f"/archive-task-items/{item_id}/submit", csrf=csrf)
        if not (isinstance(sub[1], dict) and sub[1].get("code") == 0):
            return f"提交失败 {sub[0]} {str(sub[1])[:160]}"
    return None


# 2.1 不限表格任务 → 三人
code, body = publish("【测试】不限表格任务", list(teacher_ids.values()))
if code == "200" and isinstance(body, dict) and body.get("code") == 0:
    task_open = body["data"]["task_ids"][0]
    print(f"发布【测试】不限表格任务 task={task_open} 新增项={body['data']['created_items']}")
else:
    code2, body2 = call(gm, gm_jar, "GET", "/archive-tasks?year=2026&page=1&page_size=50")
    items = body2.get("data", {}).get("items", []) if isinstance(body2, dict) else []
    task_open = next((t["id"] for t in items if (t.get("topic_name") or "") == "基本建设"), None)
    print("发布任务失败/已存在，使用 task:", task_open, code, str(body)[:120])

if task_open:
    # 王小明：填写并提交 → 教研管理员通过（已完成 + 自动归档）
    it = item_of(gm, gm_jar, task_open, teacher_ids["wangxm"])
    if it and it["status"] in {"pending", "overdue", "rejected"}:
        wang, wang_csrf, wang_jar = login("wangxm", "wangxm")
        err = fill_and_submit(wang, wang_jar, wang_csrf, it["id"])
        print("王小明 填表+提交:", "OK" if err is None else err)
        if err is None:
            code, rv = call(dept, d_jar, "POST", f"/archive-task-items/{it['id']}/review", csrf=d_csrf,
                            data={"action": "approve", "reject_reason": None})
            print("教研管理员 审核通过:", code, (rv.get("data", {}) or {}).get("status") if isinstance(rv, dict) else str(rv)[:80])
    # 李小华：填写并提交 → 教研管理员退回
    it2 = item_of(gm, gm_jar, task_open, teacher_ids["lixh"])
    if it2 and it2["status"] in {"pending", "overdue", "rejected"}:
        li, li_csrf, li_jar = login("lixh", "lixh")
        err = fill_and_submit(li, li_jar, li_csrf, it2["id"])
        print("李小华 填表+提交:", "OK" if err is None else err)
        if err is None:
            code, rv = call(dept, d_jar, "POST", f"/archive-task-items/{it2['id']}/review", csrf=d_csrf,
                            data={"action": "reject", "reject_reason": "测试退回：请补充 2025 年材料"})
            print("教研管理员 退回:", code, (rv.get("data", {}) or {}).get("status") if isinstance(rv, dict) else str(rv)[:80])
    # 赵晓东：保持待提交（用于测试提交/填报）

# 2.2 指定表格的年度任务（应提交清单）→ 王小明
code, body = publish("【测试】指定表格年度任务", [teacher_ids["wangxm"]], bind_mode="SPECIFIED",
                     kind="ANNUAL", forms=[{"form_id": FORM_DOC, "copies": 1, "sort": 0}])
if code == "200" and isinstance(body, dict) and body.get("code") == 0:
    print("发布【测试】指定表格年度任务:", body["data"]["task_ids"], "新增项=", body["data"]["created_items"])
else:
    print("发布指定表格任务:", code, str(body)[:160])

# ---------- 3. 档案数据（教师 1 / 计算机应用教研室） ----------
def upload(name: str, no: str, *, submit: bool, who=None):
    who = who or (teacher1, t1_csrf, t1_jar)
    token, csrf, jar = who
    run(c, "printf 'seed-data' > /tmp/seed.txt", timeout=30)
    mp = (
        f"-F 'name={name}' -F 'archive_no={no}' -F 'category_id={TOPIC_S1}' "
        f"-F 'college_id={COLLEGE_CS}' -F 'department_id={ROOM_SOFT}' -F 'year=2026' "
        f"-F 'responsible_user_id=3' -F 'description=测试数据' "
        "-F 'file=@/tmp/seed.txt;filename=seed-doc.txt'"
    )
    code, created = call(token, jar, "POST", "/archives", csrf=csrf, multipart=mp)
    if not (isinstance(created, dict) and created.get("code") == 0):
        return None, f"上传失败 {code} {str(created)[:120]}"
    aid = created["data"]["archive_id"]
    if submit:
        code, sub = call(token, jar, "POST", f"/archives/{aid}/submit", csrf=csrf)
        if not (isinstance(sub, dict) and sub.get("code") == 0):
            return aid, f"提交失败 {code} {str(sub)[:120]}"
    return aid, None


aid_review, err = upload("【测试】待审核档案", "TEST-REVIEW-0001", submit=True)
print("档案·待审核:", aid_review, err or "OK")
aid_ok, err = upload("【测试】已归档档案", "TEST-ARCHIVED-0001", submit=True)
if aid_ok:
    call(dept, d_jar, "POST", f"/archives/{aid_ok}/review", csrf=d_csrf,
         data={"action": "approve", "reject_reason": None})
    print("档案·已归档:", aid_ok, "OK")
aid_back, err = upload("【测试】被退回档案", "TEST-REJECTED-0001", submit=True)
if aid_back:
    call(dept, d_jar, "POST", f"/archives/{aid_back}/review", csrf=d_csrf,
         data={"action": "reject", "reject_reason": "测试退回：请补全附件"})
    print("档案·已退回:", aid_back, "OK")
aid_del, err = upload("【测试】删除申请档案", "TEST-DELETE-0001", submit=False)
if aid_del:
    code, res = call(teacher1, t1_jar, "DELETE", f"/archives/{aid_del}?reason=%E6%B5%8B%E8%AF%95%E5%88%A0%E9%99%A4%E7%94%B3%E8%AF%B7", csrf=t1_csrf)
    print("档案·删除申请:", aid_del, code, (res.get("data") if isinstance(res, dict) else str(res)[:100]))

print("\n== 测试数据准备完成 ==")

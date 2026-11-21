# -*- coding: utf-8 -*-
"""TAMS 全链路自测（HTTP 层，只用标准库）。

覆盖：
  A. 组织下拉（学院 / 教研室）—— 复现「新增人员教研室为空」的后端口径
  B. 人员：新增 / 查询 / 编辑 / 停用启用 / 重置密码 / 换角色 / 有效权限 / 删除
  C. 人员权限边界：学院管理员跨院、教研室管理员强制本室、教师越权
  D. 任务：发布 / 幂等 / 删除空任务 / 完成率
  E. 档案：建档（文件型）→ 提交 → 退回 → 再提交 → 通过归档 → 时间轴 → 软删 / 恢复 → 撤销
  F. 免审直通：超管提交 → 直接归档
  G. 维护链路：管理员配置 → 教师填报 → 提交 → 档案归档 → 汇总口径 → 撤销配置
  H. 统计看板：学院 / 栏目统计

用法（WSL）：bash scripts/run_e2e.sh
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
NEW_PWD = "Test123456"
TS = time.strftime("%m%d%H%M%S")
YEAR = int(time.strftime("%Y"))

RESULTS: list[tuple[str, str, bool, str]] = []
# 双提交 CSRF：登录下发的可读 Cookie 值，写请求要原样放进 X-CSRF-Token 头
CSRF_BY_TOKEN: dict[str, str] = {}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----TAMS" + uuid.uuid4().hex
    body = bytearray()
    for key, value in fields.items():
        if value is None:
            continue
        body += (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n"
        ).encode()
    for key, (filename, content, ctype) in files.items():
        body += (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode()
        body += content + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _capture_csrf(body: dict, resp) -> None:
    """登录响应里拿到 access_token 时，同时记下 tams_csrf Cookie 供写请求使用。"""
    data = body.get("data") or {}
    token = data.get("access_token") if isinstance(data, dict) else None
    if not token:
        return
    for cookie in resp.headers.get_all("Set-Cookie") or []:
        head = cookie.split(";", 1)[0]
        if head.startswith("tams_csrf="):
            CSRF_BY_TOKEN[token] = head.split("=", 1)[1]
            return


def req(
    method: str,
    path: str,
    token: str | None = None,
    json_body: dict | None = None,
    form: dict | None = None,
    files: dict | None = None,
    timeout: int = 120,
) -> tuple[int, dict]:
    headers: dict[str, str] = {}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None or files is not None:
        data, ctype = _multipart(form or {}, files or {})
        headers["Content-Type"] = ctype
    request = urllib.request.Request(BASE + path, data=data, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
        csrf = CSRF_BY_TOKEN.get(token)
        if csrf and method.upper() not in ("GET", "HEAD", "OPTIONS"):
            # 双提交：请求头与 Cookie 必须是同一个值（后端比对）
            request.add_header("X-CSRF-Token", csrf)
            request.add_header("Cookie", f"tams_csrf={csrf}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode() or "{}"
            body = json.loads(raw)
            _capture_csrf(body, resp)
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode() or "{}"
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}
    except Exception as exc:  # noqa: BLE001
        return 0, {"raw": f"{type(exc).__name__}: {exc}"[:300]}


def req_raw(method: str, path: str, token: str | None = None) -> tuple[int, int]:
    """下载类接口：只关心状态码与字节数，不解析 JSON。"""
    request = urllib.request.Request(BASE + path, method=method)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=120) as resp:
            return resp.status, len(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, 0
    except Exception:  # noqa: BLE001
        return 0, 0


def check(section: str, name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((section, name, bool(ok), detail if not ok else ""))
    flag = "PASS" if ok else "FAIL"
    print(f"  [{flag}] {name}" + ("" if ok else f"  ← {detail[:220]}"))
    return bool(ok)


def brief(body: dict) -> str:
    code = body.get("code")
    msg = body.get("message")
    return f"code={code} msg={msg} raw={str(body.get('raw', ''))[:80]}"


def login(username: str, password: str = PWD) -> tuple[str | None, dict]:
    _status, body = req("POST", "/auth/login", json_body={"username": username, "password": password})
    data = body.get("data") or {}
    return data.get("access_token"), body


def items_of(body: dict) -> list:
    data = body.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("items") or []
    return []


def total_of(body: dict) -> int:
    data = body.get("data")
    if isinstance(data, dict):
        return int(data.get("total") or 0)
    return len(items_of(body))


def flatten_tree(nodes: list, out: list | None = None) -> list:
    out = out if out is not None else []
    for node in nodes or []:
        out.append(node)
        for key in ("children", "child"):
            if node.get(key):
                flatten_tree(node[key], out)
    return out


# --------------------------------------------------------------------------- #
def main() -> int:  # noqa: C901
    print(f"== TAMS 全链路自测  {time.strftime('%Y-%m-%d %H:%M:%S')} ==")

    # ---------------- 登录各角色 ----------------
    print("\n[A] 登录与组织下拉")
    tokens: dict[str, str] = {}
    user_ids: dict[str, int] = {}
    for role, username in (
        ("super", "GM"),
        ("college", "院系管理员"),
        ("college_dz", "DZ-ADMIN"),
        ("room", "教研管理员"),
        ("teacher", "wangxm"),
    ):
        token, body = login(username)
        if token:
            tokens[role] = token
            user_ids[role] = int(((body.get("data") or {}).get("user") or {}).get("id"))
        check("A", f"{username} 登录", bool(token), brief(body))

    if "super" not in tokens:
        print("超管登录失败，终止")
        return 1

    super_t = tokens["super"]
    super_uid = user_ids.get("super")
    status, body = req("GET", "/colleges?page=1&page_size=100", super_t)
    colleges = items_of(body)
    college_map = {c.get("code"): c for c in colleges}
    c_jx = (college_map.get("C-JX") or {}).get("id")
    c_dz = (college_map.get("C-DZ") or {}).get("id")
    # 2026-11-17：组织合并为单一学院「医学信息学系」，学院列表不再有第二个学院。
    check(
        "A",
        "学院列表为单一「医学信息学系」",
        status == 200 and len(colleges) == 1 and colleges[0].get("name") == "医学信息学系",
        f"{len(colleges)} 个 {brief(body)}",
    )

    status, body = req("GET", f"/rooms?college_id={c_jx}&page=1&page_size=100", super_t)
    rooms_jx = items_of(body)
    room_map = {r.get("code"): r for r in rooms_jx}
    r_rj = (room_map.get("R-JX-RJ") or {}).get("id")
    r_ai = (room_map.get("R-JX-AI") or {}).get("id")
    check(
        "A",
        "计算机学院下教研室下拉非空（§新增人员 bug 根因）",
        status == 200 and len(rooms_jx) >= 2,
        f"{len(rooms_jx)} 个 {brief(body)}",
    )
    check(
        "A",
        "教研室仅返回所选学院下（parent 正确）",
        all(r.get("parent_id") == c_jx for r in rooms_jx) and bool(rooms_jx),
        str([(r.get("name"), r.get("parent_id")) for r in rooms_jx]),
    )

    # 学院管理员自己拉本院教研室（前端修复后走这条）
    if "college" in tokens:
        status, body = req("GET", f"/rooms?college_id={c_jx}&page=1&page_size=100", tokens["college"])
        check("A", "学院管理员可读本院教研室", status == 200 and len(items_of(body)) >= 2, brief(body))

    status, body = req("GET", "/roles?page=1&page_size=50", super_t)
    roles = items_of(body)
    role_by_code = {r.get("code"): r.get("id") for r in roles}
    teacher_role = role_by_code.get("TEACHER")
    dept_admin_role = role_by_code.get("DEPARTMENT_ADMIN")
    check("A", "角色列表含 TEACHER/DEPARTMENT_ADMIN", bool(teacher_role and dept_admin_role), brief(body))

    # ---------------- 人员主流程 ----------------
    print("\n[B] 人员增删改查")
    uname = f"e2e{TS}"
    empno = f"E2E{TS}"
    status, body = req(
        "POST",
        "/users",
        super_t,
        json_body={
            "username": uname,
            "employee_no": empno,
            "real_name": "自测教师",
            "college_id": c_jx,
            "department_id": r_rj,
            "role_ids": [teacher_role] if teacher_role else [],
            "password": NEW_PWD,
        },
    )
    created = body.get("data") or {}
    uid = created.get("id")
    created_college_user = None
    created_room_user = None
    check("B", "新增教师（带教研室）", status == 200 and body.get("code") == 0 and bool(uid), brief(body))
    check("B", "新增结果回显教研室名称", created.get("department_name") == "计算机应用教研室", str(created.get("department_name")))
    check("B", "新增结果默认角色 TEACHER", [r.get("code") for r in created.get("roles", [])] == ["TEACHER"], str(created.get("roles")))

    status, body = req("POST", "/users", super_t, json_body={"username": uname, "employee_no": empno + "X", "real_name": "重复"})
    check("B", "用户名重复被拒", status >= 400 or body.get("code") != 0, brief(body))

    status, body = req("POST", "/users", super_t, json_body={"username": uname + "b", "employee_no": empno + "b", "real_name": "缺教研室"})
    check("B", "无教研室也可建人（学院级账号）", status == 200 and body.get("code") == 0, brief(body))
    uid_b = (body.get("data") or {}).get("id")

    status, body = req("GET", f"/users?keyword={uname}&page=1&page_size=20", super_t)
    check("B", "按用户名检索到新人", total_of(body) >= 1 and any(u.get("username") == uname for u in items_of(body)), brief(body))

    status, body = req("GET", f"/users/{uid}", super_t)
    check("B", "人员详情", status == 200 and (body.get("data") or {}).get("real_name") == "自测教师", brief(body))

    status, body = req("PUT", f"/users/{uid}", super_t, json_body={"real_name": "自测教师改名", "employee_no": empno + "2"})
    check("B", "编辑姓名 / 工号", status == 200 and (body.get("data") or {}).get("real_name") == "自测教师改名", brief(body))

    status, body = req("PATCH", f"/users/{uid}/status", super_t, json_body={"status": 0})
    check("B", "停用人员", status == 200 and (body.get("data") or {}).get("status") == 0, brief(body))
    token_disabled, body = login(uname, NEW_PWD)
    check("B", "停用后无法登录", not token_disabled, brief(body))

    status, body = req("PATCH", f"/users/{uid}/status", super_t, json_body={"status": 1})
    check("B", "启用人员", status == 200 and (body.get("data") or {}).get("status") == 1, brief(body))
    token_t, body = login(uname, NEW_PWD)
    check("B", "启用后可登录", bool(token_t), brief(body))

    status, body = req("POST", f"/users/{uid}/password/reset", super_t, json_body={"new_password": "Reset123456"})
    check("B", "管理员重置密码", status == 200 and body.get("code") == 0, brief(body))
    token_t2, body = login(uname, "Reset123456")
    check("B", "重置后新密码可登录", bool(token_t2), brief(body))
    token_t = token_t2 or token_t

    status, body = req("GET", f"/users/{uid}/effective-permissions", super_t)
    perms = (body.get("data") or {})
    perm_list = perms.get("permissions") or perms.get("permission_codes") or []
    check("B", "有效权限预览可用", status == 200 and bool(perm_list), brief(body))

    status, body = req("PUT", f"/users/{uid}/roles", super_t, json_body={"role_ids": [dept_admin_role] if dept_admin_role else []})
    role_codes = [r.get("code") for r in (body.get("data") or {}).get("roles", [])]
    check("B", "替换角色 TEACHER→DEPARTMENT_ADMIN", status == 200 and role_codes == ["DEPARTMENT_ADMIN"], f"{role_codes} {brief(body)}")
    status, body = req("PUT", f"/users/{uid}/roles", super_t, json_body={"role_ids": [teacher_role] if teacher_role else []})
    role_codes = [r.get("code") for r in (body.get("data") or {}).get("roles", [])]
    check("B", "角色改回 TEACHER", status == 200 and role_codes == ["TEACHER"], f"{role_codes} {brief(body)}")

    # ---------------- 权限边界 ----------------
    print("\n[C] 人员权限边界")
    if "college" in tokens:
        status, body = req(
            "POST",
            "/users",
            tokens["college"],
            json_body={
                "username": uname + "c",
                "employee_no": empno + "c",
                "real_name": "本院新人",
                "college_id": c_jx,
                "department_id": r_rj,
            },
        )
        new_college_user = (body.get("data") or {}).get("id") if isinstance(body.get("data"), dict) else None
        check("C", "学院管理员在本院建人成功", status == 200 and body.get("code") == 0, brief(body))
        created_college_user = new_college_user

        # 2026-11-17：合并为单一学院后没有「第二个学院」可越，改用**院外/不存在学院**验同一道闸门
        outside_college = c_dz or 999999
        status, body = req(
            "POST",
            "/users",
            tokens["college"],
            json_body={
                "username": uname + "x",
                "employee_no": empno + "x",
                "real_name": "跨院越权",
                "college_id": outside_college,
            },
        )
        check(
            "C",
            "学院管理员跨院建人被拒" if c_dz else "学院管理员建人到院外/无效学院被拒",
            status >= 400 or body.get("code") != 0,
            brief(body),
        )

        if created_college_user:
            token_c, _ = login(uname + "c", "123456")
            check("C", "学院管理员建的人可登录", bool(token_c), "默认口令 123456 登录失败")

    if "room" in tokens:
        status, body = req(
            "POST",
            "/users",
            tokens["room"],
            json_body={
                "username": uname + "r",
                "employee_no": empno + "r",
                "real_name": "教研室新人",
                "college_id": c_jx,
                "department_id": r_rj,
            },
        )
        created_room_user = (body.get("data") or {}).get("id") if isinstance(body.get("data"), dict) else None
        forced = (body.get("data") or {}).get("department_id") if isinstance(body.get("data"), dict) else None
        check("C", "教研室管理员在本室建人", status == 200 and forced == r_rj, f"department_id={forced} {brief(body)}")

        status, body = req(
            "POST",
            "/users",
            tokens["room"],
            json_body={
                "username": uname + "r2",
                "employee_no": empno + "r2",
                "real_name": "跨室越权",
                "college_id": c_jx,
                "department_id": r_ai,
            },
        )
        check("C", "教研室管理员跨室建人被拒", status >= 400 or body.get("code") != 0, brief(body))

    if "teacher" in tokens:
        status, body = req("POST", "/users", tokens["teacher"], json_body={"username": uname + "t", "employee_no": empno + "t", "real_name": "教师越权"})
        check("C", "教师新增人员被拒", status >= 400 or body.get("code") != 0, brief(body))
        status, body = req("GET", "/users?page=1&page_size=20", tokens["teacher"])
        check("C", "教师看人员列表被拒", status >= 400 or body.get("code") != 0, brief(body))

    # ---------------- 任务发布 ----------------
    print("\n[D] 任务发布")
    status, body = req("GET", "/archive-categories/tree", super_t)
    tree_nodes = flatten_tree(items_of(body))
    topic_nodes = [n for n in tree_nodes if n.get("code") in ("S1", "S2", "S3") and n.get("parent_id") is None]
    topic_id = topic_nodes[0].get("id") if topic_nodes else None
    cat_t01 = next((n for n in tree_nodes if n.get("code") == "T01"), None)
    check("D", "栏目树读到顶层主题与 T01 叶栏目", bool(topic_id and cat_t01), f"topic={topic_id} t01={bool(cat_t01)}")

    publish_year = YEAR + 1
    publisher = tokens.get("college")
    if topic_id and publisher and uid:
        payload = {
            "year": publish_year,
            "term": 0,
            "topic_ids": [topic_id],
            "member_ids": [uid],
            "deadline": f"{publish_year}-12-31",
        }
        status, body = req("POST", "/archive-tasks/publish", publisher, json_body=payload)
        data = body.get("data") or {}
        task_ids = data.get("task_ids") or []
        task_id = task_ids[0] if task_ids else None
        check(
            "D",
            f"{publish_year} 年任务发布成功",
            status == 200 and body.get("code") == 0 and (data.get("created_tasks") or 0) >= 1,
            brief(body),
        )
        check("D", "发布返回新建任务数与任务 ID", bool(task_ids), json.dumps(data, ensure_ascii=False)[:220])

        status, body = req("POST", "/archive-tasks/publish", publisher, json_body=payload)
        again = body.get("data") or {}
        check(
            "D",
            "同主题同组织重复发布幂等（不重复建任务）",
            status == 200 and body.get("code") == 0 and (again.get("created_tasks") or 0) == 0,
            json.dumps(again, ensure_ascii=False)[:200],
        )

        status, body = req("GET", f"/archive-tasks?year={publish_year}&page=1&page_size=20", super_t)
        tasks = items_of(body)
        t = next((x for x in tasks if x.get("year") == publish_year), None)
        check("D", "任务列表可按学年查到新任务", bool(t), f"{len(tasks)} 条 {brief(body)}")
        if t:
            task_id = t.get("id")

        if task_id:
            status, body = req("GET", f"/archive-tasks/{task_id}/items?page=1&page_size=50", super_t)
            task_items = items_of(body)
            check("D", "任务项按成员生成", len(task_items) >= 1, f"{len(task_items)} 项 {brief(body)}")
            remaining = 0
            for item in task_items:
                status2, body2 = req("DELETE", f"/archive-task-items/{item.get('id')}/record", super_t)
                if status2 != 200:
                    remaining += 1
            if remaining == 0:
                status, body = req("DELETE", f"/archive-tasks/{task_id}", super_t)
                check("D", "删除发布记录 + 空任务（清理自测数据）", status == 200 and body.get("code") == 0, brief(body))
            else:
                check("D", "删除自测任务项", False, f"{remaining} 项删除失败")

    # ---------------- 档案全流程 ----------------
    print("\n[E] 档案：建档 → 提交 → 退回 → 再审 → 归档 → 软删 / 恢复 → 撤销")
    archive_id = None
    txt = ("TAMS 自测文件\n" + "用于验证上传、预览、审核、归档、撤销全链路。\n").encode()
    if cat_t01 and uid:
        status, body = req(
            "POST",
            "/archives",
            super_t,
            form={
                "name": f"自测档案-{TS}",
                "category_id": cat_t01.get("id"),
                "college_id": c_jx,
                "department_id": r_rj,
                "year": YEAR,
                "responsible_user_id": uid,
                "archive_type": "PROJECT",
                "description": "全流程自测",
            },
            files={"file": (f"e2e-{TS}.txt", txt, "text/plain")},
        )
        data = body.get("data") or {}
        archive_id = data.get("archive_id") if isinstance(data, dict) else None
        check("E", "上传文件建档（草稿）", status == 200 and body.get("code") == 0 and bool(archive_id), brief(body))

    if archive_id:
        status, body = req("GET", f"/archives/{archive_id}", super_t)
        detail = body.get("data") or {}
        check("E", "档案详情可读（含状态 draft）", status == 200 and detail.get("status") == "draft", f"status={detail.get('status')} {brief(body)}")

        status, body = req("PUT", f"/archives/{archive_id}", super_t, json_body={"description": "自测-已编辑"})
        check("E", "编辑档案说明", status == 200 and body.get("code") == 0, brief(body))

        # 教师提交（有审核授权 → submitted；无授权则免审直通 archived）
        status, body = req("POST", f"/archives/{archive_id}/submit", token_t)
        new_status = (body.get("data") or {}).get("status")
        check("E", "教师提交 → submitted（有审核人）", status == 200 and new_status == "submitted", f"status={new_status} {brief(body)}")

        reviewer_t = tokens.get("room") or tokens.get("college")
        if new_status == "submitted" and reviewer_t:
            status, body = req(
                "POST",
                f"/archives/{archive_id}/review",
                reviewer_t,
                json_body={"action": "reject", "reject_reason": "自测退回：材料不完整"},
            )
            if status >= 400 or body.get("code") != 0:
                reviewer_t = tokens.get("college")
                status, body = req(
                    "POST",
                    f"/archives/{archive_id}/review",
                    reviewer_t,
                    json_body={"action": "reject", "reject_reason": "自测退回：材料不完整"},
                )
            after = (body.get("data") or {}).get("status")
            check("E", "审核退回 → 回到草稿", status == 200 and after == "draft", f"status={after} {brief(body)}")

            status, body = req("POST", f"/archives/{archive_id}/review", reviewer_t, json_body={"action": "reject"})
            check("E", "退回未填原因被拒", status >= 400 or body.get("code") != 0, brief(body))

        # 再审通过
        status, body = req("POST", f"/archives/{archive_id}/submit", token_t)
        check(
            "E",
            "退回后重新提交 → submitted",
            status == 200 and (body.get("data") or {}).get("status") == "submitted",
            brief(body),
        )

        if reviewer_t:
            status, body = req("POST", f"/archives/{archive_id}/review", reviewer_t, json_body={"action": "approve"})
            after = (body.get("data") or {}).get("status")
            check("E", "审核通过 → 已归档", status == 200 and after == "archived", f"status={after} {brief(body)}")

        status, body = req("POST", f"/archives/{archive_id}/review", token_t, json_body={"action": "approve"})
        check("E", "提交人不能自审", status >= 400 or body.get("code") != 0, brief(body))

        status, body = req("GET", f"/archives/{archive_id}/timeline", super_t)
        nodes = body.get("data") or []
        nodes = nodes if isinstance(nodes, list) else (nodes.get("items") or [])
        check("E", "档案流转时间轴有记录", status == 200 and len(nodes) >= 3, f"{len(nodes)} 条 {brief(body)}")
        dump = json.dumps(nodes, ensure_ascii=False)
        check("E", "时间轴留痕：提交 / 退回 / 通过", "材料不完整" in dump or "退回" in dump, dump[:240])

        status, body = req("GET", f"/archives/{archive_id}/versions", super_t)
        check("E", "档案版本列表可读", status == 200, brief(body))

        raw_status, size = req_raw("GET", f"/archives/{archive_id}/download", super_t)
        check("E", "下载当前版本（二进制流）", raw_status == 200 and size > 0, f"status={raw_status} bytes={size}")

        # 软删 / 恢复
        reason = urllib.parse.quote("自测删除")
        status, body = req("DELETE", f"/archives/{archive_id}?reason={reason}", super_t)
        check("E", "软删除已归档档案", status == 200 and body.get("code") == 0, brief(body))
        status, body = req("POST", f"/archives/{archive_id}/restore", super_t)
        check("E", "恢复软删除档案", status == 200 and body.get("code") == 0, brief(body))

        # 档案页撤销：设计上只允许从维护配置入口撤销
        status, body = req("POST", f"/archives/{archive_id}/revoke", super_t, json_body={"reason": "自测撤销"})
        check(
            "E",
            "档案页撤销被拦截（只允许维护配置入口）",
            status >= 400 and body.get("code") in (40301, 40001),
            brief(body),
        )

    # ---------------- 免审直通 ----------------
    print("\n[F] 免审直通（提交人无审核人 → 提交即归档）")
    if cat_t01 and super_uid:
        status, body = req(
            "POST",
            "/archives",
            super_t,
            form={
                "name": f"自测免审-{TS}",
                "category_id": cat_t01.get("id"),
                "college_id": c_jx,
                "department_id": r_rj,
                "year": YEAR,
                "responsible_user_id": super_uid,
                "archive_type": "PROJECT",
            },
            files={"file": (f"e2e-direct-{TS}.txt", txt, "text/plain")},
        )
        direct_data = body.get("data") or {}
        direct_id = direct_data.get("archive_id") if isinstance(direct_data, dict) else None
        check("F", "免审档案建档", status == 200 and bool(direct_id), brief(body))
        if direct_id:
            status, body = req("POST", f"/archives/{direct_id}/submit", super_t)
            after = (body.get("data") or {}).get("status")
            check("F", "超管提交免审直通 → archived", status == 200 and after == "archived", f"status={after} {brief(body)}")
            reason = urllib.parse.quote("自测清理")
            del_status, _ = req("DELETE", f"/archives/{direct_id}?reason={reason}", super_t)
            purge_status, purge_body = req("DELETE", f"/archives/{direct_id}/purge", super_t)
            check(
                "F",
                "自测档案清理（删除 + 永久删除）",
                del_status == 200 and purge_status == 200,
                f"delete={del_status} purge={purge_status} {brief(purge_body)}",
            )

    # ---------------- 维护链路 ----------------
    print("\n[G] 维护链路：配置 → 教师填报 → 提交 → 归档")
    status, body = req("GET", "/archive-forms?page=1&page_size=100", super_t)
    forms = items_of(body)
    form_id = None
    if forms:
        sample = forms[0]
        form_id = sample.get("id")
    check("G", "表单目录可读", status == 200 and bool(forms), brief(body))

    item_ids: list[int] = []
    if form_id and uid and "room" in tokens:
        status, body = req(
            "POST",
            "/maintenance/assignments",
            tokens["room"],
            json_body={
                "user_ids": [uid],
                "form_id": form_id,
                "year": YEAR,
                "term": 0,
                "required": True,
                "deadline": f"{YEAR}-12-20",
                "remark": "自测维护项",
            },
        )
        data = body.get("data") or {}
        raw_items = data.get("items") if isinstance(data, dict) else None
        item_ids = [x for x in (raw_items or []) if isinstance(x, int)]
        check(
            "G",
            "教研管理员为教师生成维护项",
            status == 200 and body.get("code") == 0 and bool(item_ids),
            json.dumps(data, ensure_ascii=False)[:220],
        )
        if isinstance(data, dict) and isinstance(data.get("skipped"), int):
            print(f"       （skipped={data.get('skipped')} blocked={data.get('blocked')}）")

    if uid:
        # 教师视角：汇总 + 列表
        token_main, _ = login(uname, "Reset123456")
        status, body = req("GET", "/maintenance/mine?page=1&page_size=50", token_main or token_t)
        mine = items_of(body)
        check("G", "教师「我的档案」可见维护项", status == 200 and len(mine) >= 1, f"{len(mine)} 条 {brief(body)}")

        pending = next((x for x in mine if x.get("status") in ("pending", "draft")), None)
        if pending:
            status, body = req("POST", f"/maintenance/items/{pending.get('id')}/start-fill", token_main or token_t)
            item_data = body.get("data") or {}
            check("G", "开始填报（按需建档为草稿）", status == 200 and body.get("code") == 0, brief(body))
            instance_id = item_data.get("form_instance_id") or item_data.get("instance_id")
            arch = item_data.get("archive_id")
            if instance_id:
                status, body = req(
                    "PUT",
                    f"/archive-forms/instances/{instance_id}/draft",
                    token_main or token_t,
                    json_body={"content": {"title": "自测维护材料", "remark": "自测"}},
                )
                check("G", "在线表格保存草稿", status == 200 and body.get("code") == 0, brief(body))
            status, body = req("POST", f"/maintenance/items/{pending.get('id')}/submit", token_main or token_t, json_body={"remark": "自测提交"})
            submit_data = body.get("data") or {}
            item_archive_id = submit_data.get("archive_id") if isinstance(submit_data, dict) else None
            check(
                "G",
                "教师提交维护档案（材料 finalized，档案仍 draft）",
                status == 200 and body.get("code") == 0 and submit_data.get("status") == "finalized",
                f"status={submit_data.get('status')} {brief(body)}",
            )

            status, body = req("GET", "/maintenance/summary", token_main or token_t)
            summary = body.get("data") or {}
            check(
                "G",
                "提交后汇总进「已提交」桶（口径：finalized 且档案未归档）",
                status == 200 and (summary.get("submitted") or 0) >= 1 and (summary.get("pending") or 0) == 0,
                json.dumps(summary, ensure_ascii=False)[:220],
            )

    # ---------------- 统计 ----------------
    print("\n[H] 统计看板")
    status, body = req("GET", "/statistics/colleges", super_t)
    check("H", "学院档案统计", status == 200 and bool(items_of(body) or body.get("data")), brief(body))
    status, body = req("GET", "/statistics/categories", super_t)
    check("H", "栏目档案统计", status == 200 and bool(items_of(body) or body.get("data")), brief(body))
    status, body = req("GET", "/statistics/maintenance/overview", super_t)
    check("H", "维护链路看板", status == 200, brief(body))

    # ---------------- 清理 ----------------
    print("\n[Z] 清理自测数据")
    if uid:
        status, body = req("GET", f"/maintenance/assignments?user_id={uid}&page=1&page_size=50", super_t)
        assignments = items_of(body)
        cancelable = [r for r in assignments if r.get("can_cancel_assignment")]
        cancelled = 0
        for row in cancelable:
            status2, body2 = req(
                "POST",
                f"/maintenance/assignments/{row.get('assignment_id')}/cancel",
                tokens.get("room") or super_t,
                json_body={"reason": "自测清理"},
            )
            if status2 == 200:
                cancelled += 1
        if cancelable:
            check("Z", "撤销自测维护配置（档案转 void）", cancelled == len(cancelable), f"{cancelled}/{len(cancelable)}")
        print(f"       （自测维护配置 {len(assignments)} 条，其中可撤销 {len(cancelable)} 条）")
    for cleanup_id in (uid, uid_b, created_college_user, created_room_user):
        if cleanup_id:
            status, body = req("DELETE", f"/users/{cleanup_id}", super_t)
            ok = status == 200 and body.get("code") == 0
            if ok:
                print(f"  [PASS] 删除自测人员 {cleanup_id}")
            else:
                # 有草稿 / 未完成任务项时产品层拒绝删除（正确护栏），收尾交给 purge_e2e.py
                print(f"  [WARN] 人员 {cleanup_id} 有在办档案，产品层拒绝删除：{body.get('message')}")

    # 汇总
    total = len(RESULTS)
    passed = sum(1 for *_, ok, _ in [(s, n, ok, d) for s, n, ok, d in RESULTS] if ok)
    failed = [r for r in RESULTS if not r[2]]
    print(f"\n===== 结果：{passed}/{total} 通过，{len(failed)} 失败 =====")
    if failed:
        print("失败明细：")
        for section, name, _ok, detail in failed:
            print(f"  - [{section}] {name} :: {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

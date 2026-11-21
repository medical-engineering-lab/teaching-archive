# -*- coding: utf-8 -*-
"""Phase 226 学年任务发布 + 逐项分配 的 HTTP 层验证。

用法（WSL）：/opt/tams/venv/bin/python scripts/_e2e_annual_task.py
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
YEAR = 2027
TS = time.strftime("%H%M%S")
CSRF: dict[str, str] = {}


def _capture_csrf(body: dict, resp) -> None:
    data = body.get("data") or {}
    token = data.get("access_token") if isinstance(data, dict) else None
    if not token:
        return
    for cookie in resp.headers.get_all("Set-Cookie") or []:
        head = cookie.split(";", 1)[0]
        if head.startswith("tams_csrf="):
            CSRF[token] = head.split("=", 1)[1]
            return


def req(method, path, token=None, json_body=None):
    headers = {}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=data, method=method)
    for k, v in headers.items():
        request.add_header(k, v)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
        csrf = CSRF.get(token)
        if csrf and method.upper() not in ("GET", "HEAD", "OPTIONS"):
            request.add_header("X-CSRF-Token", csrf)
            request.add_header("Cookie", f"tams_csrf={csrf}")
    try:
        with urllib.request.urlopen(request, timeout=180) as resp:
            body = json.loads(resp.read().decode() or "{}")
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


def login(username: str) -> str:
    status, body = req("POST", "/auth/login", json_body={"username": username, "password": PWD})
    if status != 200:
        raise SystemExit(f"登录失败 {username}: {body}")
    return str((body.get("data") or {}).get("access_token") or "")


def brief(body) -> str:
    return json.dumps(body, ensure_ascii=False)[:300]


def main() -> int:
    print("== 登录 ==")
    room = login("030546")
    teacher = login("030741")
    master = login("GM")
    college = login("院系管理员")
    print("  教研室主任 / 教师 030741 / 超管 已登录")

    print("\n[1] 只读盘点：2027 学年 · 本室")
    status, body = req("GET", f"/archives/annual-task/preview?year={YEAR}", room)
    print(f"    {status} {brief(body)}")

    print("\n[2] 只读盘点：2026 学年 · 本室（应 missing=0，证明幂等底座）")
    status, body = req("GET", "/archives/annual-task/preview?year=2026", room)
    print(f"    {status} {brief(body)}")

    print("\n[3] 越权：教研室主任替别室发布（应 403）")
    status, body = req("GET", f"/archives/annual-task/preview?year={YEAR}&department_ids=4", room)
    print(f"    {status} {brief(body)}")

    print("\n[3.5] 院系负责人视角：本院三个教研室 + 院系本身")
    q = "&".join(f"department_ids={d}" for d in (2, 4, 7)) + "&include_college=true"
    status, body = req("GET", f"/archives/annual-task/preview?year={YEAR}&{q}", college)
    print(f"    {status} {brief(body)[:280]}")
    print("\n[3.6] 越权：院系负责人给别院教研室发布（不存在→404 / 别院→403）")
    status, body = req("GET", f"/archives/annual-task/preview?year={YEAR}&department_ids=999", college)
    print(f"    不存在的室：{status} {brief(body)[:100]}")

    print("\n[4] 发布 2027 学年任务（院系负责人 · 全室 + 院系本身）")
    status, body = req("POST", f"/archives/annual-task/publish?year={YEAR}&{q}", college)
    data = body.get("data") or {}
    for t in data.get("targets") or []:
        print(f"    {t.get('department_name')}: total={t.get('total')} created={t.get('created')} "
              f"skipped={t.get('skipped')}")
    print(f"    合计 created={data.get('created')} skipped={data.get('skipped')}")
    status, body = req("POST", f"/archives/annual-task/publish?year={YEAR}", room)
    print(f"    {status} created={(body.get('data') or {}).get('created')} "
          f"skipped={(body.get('data') or {}).get('skipped')}")
    ids = (body.get("data") or {}).get("archive_ids") or []
    print(f"    新档案 id 数：{len(ids)}，前三 {ids[:3]}")

    print("\n[5] 重复发布（应 created=0 / skipped=81）")
    status, body = req("POST", f"/archives/annual-task/publish?year={YEAR}", room)
    print(f"    {status} created={(body.get('data') or {}).get('created')} "
          f"skipped={(body.get('data') or {}).get('skipped')}")

    print("\n[6] 逐项分配：把 2027 学年前 3 项分给本室教师")
    st_a, body_a = req("GET", f"/archives?year={YEAR}&department_id=2&page=1&page_size=10", room)
    mine = [m for m in ((body_a.get("data") or {}).get("items") or [])
            if m.get("status") == "draft"]
    print(f"    本室 2027 档案 {len(mine)} 份，前三条：{[m.get('name') for m in mine[:3]]}")
    st_u, users = req("GET", "/users?page=1&page_size=50&department_id=2&role_code=TEACHER", room)
    print(f"    GET /users → {st_u} {(users.get('data') or {}).get('total')}")
    rows = (users.get("data") or {}).get("items") or []
    teachers = rows
    print(f"    本室教师 {len(teachers)} 位：{[t.get('real_name') for t in teachers]}")
    assigned = []
    for index, row in enumerate(mine[:3]):
        if not teachers:
            break
        target = teachers[index % len(teachers)]
        st, body = req(
            "POST", f"/archives/{row['id']}/assign", room,
            json_body={"responsible_user_id": int(target["id"])},
        )
        data = body.get("data") or {}
        print(f"    {row['name'][:16]} → {target.get('real_name')}：{st} "
              f"responsible={data.get('responsible_name')} {'' if st == 200 else brief(body)[:140]}")
        if st == 200:
            assigned.append((row["id"], target))

    print("\n[7] 分配后教师端可见性")
    for aid, target in assigned[:1]:
        t_token = login(str(target["username"]))
        st, body = req("GET", f"/archives?year={YEAR}&page=1&page_size=50", t_token)
        rows_t = (body.get("data") or {}).get("items") or []
        print(f"    {target.get('real_name')} 看到 2027 档案 {len(rows_t)} 份，"
              f"其中含刚分配的 {aid}：{any(r.get('id') == aid for r in rows_t)}")

    print("\n[9] 老师填报 → 提交 → 主任审核 → 学院可见")
    # 挑一条**挂了在线表**的（UPLOAD 类档案没有表单实例，不能用来跑填报）
    pick = None
    for aid, target in assigned:
        token = login(str(target["username"]))
        st, body = req("GET", f"/archives/{aid}/form-instance", token)
        inst = (body.get("data") or {}).get("id")
        print(f"    {aid} 取原表实例：{st} instance={inst}")
        if inst:
            pick = (aid, target, token, inst)
            break
    if pick:
        aid, target, t_token, inst = pick
        if inst:
            st, body = req(
                "PUT", f"/archive-forms/instances/{inst}/draft", t_token,
                json_body={"content": {"备注": "2027 学年任务填报（Phase 226 验证）"}},
            )
            print(f"    保存草稿：{st} {brief(body)[:80]}")
        st, body = req("POST", f"/archives/{aid}/submit", t_token)
        st_val = (body.get("data") or {}).get("status")
        print(f"    老师提交：{st} status={st_val}")
        if st_val == "submitted":
            st, body = req("POST", f"/archives/{aid}/review", room, json_body={"action": "approve"})
            print(f"    教研室主任审核通过：{st} status={(body.get('data') or {}).get('status')}")
        st, body = req("GET", f"/archives/{aid}", master)
        print(f"    超管读终态：{st} status={(body.get('data') or {}).get('status')}")
        st, body = req(
            "GET", f"/archives?year={YEAR}&department_id=2&page=1&page_size=100", college
        )
        cols = (body.get("data") or {}).get("items") or []
        print(f"    学院管理员看到 2027 档案 {len(cols)} 份，含该份：{any(c.get('id') == aid for c in cols)}")

    print("\n[10] 可见范围：学院管理员 / 超管能否看到全部教研室")
    for name, token in (("学院管理员", college), ("超管", master), ("教研室主任", room)):
        st, body = req("GET", "/archives?page=1&page_size=1", token)
        total = (body.get("data") or {}).get("total")
        print(f"    {name:<6} 可见 {total} 份")

    print("\n[8] 已归档档案不允许分配（拿 2026 的一份已归档试）")
    status, body = req("GET", "/archives?year=2026&page=1&page_size=1&status=archived", room)
    row = ((body.get("data") or {}).get("items") or [None])[0]
    if row:
        status, body = req(
            "POST", f"/archives/{row['id']}/assign", room,
            json_body={"responsible_user_id": int(row["responsible_user_id"])},
        )
        print(f"    同一负责人再分配（应 200 幂等）：{status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""真实花名册冒烟（2026-11-18 重建后验收）：登录 + 数据范围 + 列表计数。

用法：
    bash scripts/run_with_env.sh /opt/tams/venv/bin/python scripts/verify_real_roster.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"

CASES = [
    ("079052", "赵峻", "TEACHER", "计算机应用教研室"),
    ("030546", "刘跃娟", "DEPARTMENT_ADMIN", "计算机应用教研室"),
    ("004008", "崔文娟", "DEPARTMENT_ADMIN", "学生部门"),
    ("院系管理员", "李建国", "COLLEGE_ADMIN", None),
]


def req(method: str, path: str, token: str | None = None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=60) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    failures = 0
    for username, real_name, role, room in CASES:
        try:
            login = req("POST", "/auth/login", body={"username": username, "password": PWD})
            token = login["data"]["access_token"]
            me = req("GET", "/auth/me", token)["data"]
            ok = me["real_name"] == real_name and role in me["roles"]
            if room:
                ok = ok and (me.get("department_name") == room or room in str(me))
            print(f"  [{'OK' if ok else 'FAIL'}] {username}({real_name}) roles={me['roles']} scope={me.get('data_scope')} dept={me.get('department_id')}")
            failures += 0 if ok else 1
        except urllib.error.HTTPError as exc:
            print(f"  [FAIL] {username} 登录/取信息失败: {exc.code} {exc.read()[:200]}")
            failures += 1

    # 超管视角：组织与档案总量
    try:
        login = req("POST", "/auth/login", body={"username": "GM", "password": PWD})
        token = login["data"]["access_token"]
        rooms = req("GET", "/rooms?page=1&page_size=50", token)["data"]["items"]
        archives = req("GET", "/archives?page=1&page_size=1", token)["data"]
        names = sorted(r["name"] for r in rooms)
        print(f"  [{'OK' if len(rooms) == 3 else 'FAIL'}] GM 教研室 = {names}")
        print(f"  [{'OK' if archives['total'] >= 243 else 'FAIL'}] GM 档案总数 = {archives['total']}（期望 243）")
        if len(rooms) != 3 or archives["total"] < 243:
            failures += 1
    except urllib.error.HTTPError as exc:
        print(f"  [FAIL] GM 视角失败: {exc.code} {exc.read()[:200]}")
        failures += 1

    # 学生部门「暂不设置档案」（2026-11-18）：主任本室 0 份。
    # 2026-11-18 晚：院系级台账改为 `assigned`（不再进公共池），原本靠池看到的 5 份也没了 → 期望 0。
    try:
        login = req("POST", "/auth/login", body={"username": "004008", "password": PWD})
        token = login["data"]["access_token"]
        mine = req("GET", "/archives?page=1&page_size=1", token)["data"]
        ok = mine["total"] == 0
        print(f"  [{'OK' if ok else 'FAIL'}] 004008（学生部门）档案总数 = {mine['total']}（期望 0：本室与公共池均无）")
        if not ok:
            failures += 1
    except urllib.error.HTTPError as exc:
        print(f"  [FAIL] 004008 视角失败: {exc.code} {exc.read()[:200]}")
        failures += 1

    print("PASS" if failures == 0 else f"FAILED({failures})")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

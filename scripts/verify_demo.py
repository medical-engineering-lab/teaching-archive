"""演示数据在线自检：登录不同角色 → 检查任务 / 栏目树 / 档案可见性。

不依赖 curl 与 shell 引号，直接用 urllib 打本机后端：
    /opt/tams/venv/bin/python /mnt/h/档案/scripts/verify_demo.py
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"

ACCOUNTS = [
    ("admin", "e134de072ae1a049", "SUPER_ADMIN"),
    ("GM", "1234567890", "SUPER_ADMIN"),
    ("院系管理员", "1234567890", "COLLEGE_ADMIN(C-JX)"),
    ("DZ-ADMIN", "1234567890", "COLLEGE_ADMIN(C-DZ)"),
    ("教研管理员", "1234567890", "DEPT_ADMIN(软件)"),
    ("AI-ADMIN", "1234567890", "DEPT_ADMIN(人工智能)"),
    ("TX-ADMIN", "1234567890", "DEPT_ADMIN(通信)"),
    ("DZ-ROOM-ADMIN", "1234567890", "DEPT_ADMIN(电子信息)"),
    ("wangxm", "1234567890", "TEACHER(软件)"),
    ("1", "1234567890", "TEACHER(软件)"),
    ("lixm", "1234567890", "TEACHER(人工智能)"),
    ("zhangwei", "1234567890", "TEACHER(人工智能)"),
    ("liufang", "1234567890", "TEACHER(通信)"),
    ("chenzq", "1234567890", "TEACHER(通信)"),
    ("zhaomin", "1234567890", "TEACHER(电子信息)"),
    ("zhouhy", "1234567890", "TEACHER(电子信息)"),
]


def call(path: str, token: str | None = None, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode() or "{}")


def login(username: str, password: str) -> dict | None:
    body = call("/auth/login", payload={"username": username, "password": password})
    if body.get("code") != 0:
        print(f"  ! 登录失败 {username}: {body.get('message')}")
        return None
    return body["data"]


def tree_count(token: str) -> None:
    body = call("/archive-categories/tree", token)
    if body.get("code") != 0:
        print("  栏目树：", body.get("code"), body.get("message"))
        return
    nodes = body["data"] or []
    total = 0

    def walk(items: list) -> None:
        nonlocal total
        for item in items:
            total += 1
            walk(item.get("children") or [])

    walk(nodes)
    print(f"  栏目树：顶层 {len(nodes)} 个 / 全树 {total} 个节点")


def main() -> None:
    for username, password, role in ACCOUNTS:
        print(f"=== {username} ({role}) ===")
        data = login(username, password)
        if data is None:
            continue
        token = data["access_token"]
        print(f"  角色 {data.get('roles')} / 数据范围 {data.get('data_scope')}")

        tree_count(token)

        body = call("/archive-tasks?page=1&page_size=3", token)
        if body.get("code") == 0:
            payload = body.get("data") or {}
            print(f"  任务列表：total {payload.get('total')}")
            for item in (payload.get("items") or [])[:3]:
                print(
                    f"    - {item.get('year')} {item.get('topic_name') or item.get('category_name')}"
                    f" / {item.get('department_name')}"
                    f"  应交{item.get('required_count')} 已完成{item.get('completed_count')}"
                    f" 完成率{item.get('completion_rate')} 状态{item.get('status')}"
                )
        else:
            print("  任务列表：", body.get("code"), body.get("message"))

        body = call("/archives?page=1&page_size=3", token)
        if body.get("code") == 0:
            payload = body.get("data") or {}
            print(f"  档案列表：total {payload.get('total')}")
            for item in (payload.get("items") or [])[:3]:
                print(f"    - {item.get('archive_no')} {item.get('name')} [{item.get('status')}]")
        else:
            print("  档案列表：", body.get("code"), body.get("message"))
        print()


if __name__ == "__main__":
    main()

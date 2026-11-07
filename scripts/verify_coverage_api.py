"""按角色核对「档案中心」实际可见量（走真实 HTTP 接口，不直读库）。

用途：回答「学院管理员登录后为什么看不到完整一套台账」这类问题。
需要后端已在 127.0.0.1:8000 运行。

    /opt/tams/venv/bin/python /mnt/h/档案/scripts/verify_coverage_api.py
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"

ACCOUNTS = [
    ("超级管理员", "GM"),
    ("计算机学院管理员", "院系管理员"),
    ("电子学院管理员", "DZ-ADMIN"),
    ("软件教研室管理员", "教研管理员"),
    ("教师（王小明）", "wangxm"),
]


def _req(method: str, path: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode() or "{}")
        except json.JSONDecodeError:
            return exc.code, {}
    except Exception as exc:  # noqa: BLE001
        return 0, {"raw": f"{type(exc).__name__}: {exc}"}


def login(username: str) -> str | None:
    _status, payload = _req(
        "POST", "/auth/login", body={"username": username, "password": PWD}
    )
    data = payload.get("data") or {}
    return data.get("access_token")


def tree_leaves(node: dict, out: list[int]) -> None:
    children = node.get("children") or []
    if not children:
        out.append(int(node["id"]))
        return
    for child in children:
        tree_leaves(child, out)


def main() -> int:
    _, payload = _req("GET", "/archive-categories/tree", token=login("GM"))
    roots = payload.get("data") or []
    leaves: list[int] = []
    for root in roots:
        tree_leaves(root, leaves)
    print(f"栏目树：{len(roots)} 个一级大类 / 共 {len(leaves)} 个叶栏目")

    print()
    print(f"{'账号角色':<20}{'可见档案数':>10}{'覆盖栏目数':>12}")
    print("-" * 46)
    for label, account in ACCOUNTS:
        token = login(account)
        if not token:
            print(f"{label:<20}{'登录失败':>14}")
            continue
        status, body = _req("GET", "/archives?page=1&page_size=500", token=token)
        if status != 200:
            print(f"{label:<20}{'查询失败 ' + str(status):>16}")
            continue
        data = body.get("data") or {}
        items = data.get("items") or []
        total = data.get("total", len(items))
        cats = {item.get("category_id") for item in items if item.get("category_id")}
        print(f"{label:<20}{total:>10}{len(cats):>12}")

    print()
    print("说明：台账档案（PROJECT 类型，名称以「台账-」开头）每院各 81 份，")
    print("      覆盖全部叶栏目；学院管理员的可见量 = 本院台账 81 + 本院维护档案。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

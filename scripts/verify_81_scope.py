"""核对：院系 / 各教研室看到的档案，是否覆盖 81 个叶栏目、是否只含本室档案。

用法：python scripts/verify_81_scope.py
输出每个账号的：可见总数 / 覆盖叶栏目数 / 非本室档案数（应为 0，公共池除外）。
"""
from __future__ import annotations

import json
import urllib.request
from collections import Counter

BASE = "http://127.0.0.1:8088/api/v1"
PWD = "1234567890"
ACCOUNTS = [
    ("院系管理员", "学院（医学信息学系）", "COLLEGE"),
    ("教研管理员", "计算机应用教研室", "DEPARTMENT"),
    ("AI-ADMIN", "信息系统教研室", "DEPARTMENT"),
    ("TX-ADMIN", "生物信息教研室", "DEPARTMENT"),
    ("DZ-ROOM-ADMIN", "数理教研室", "DEPARTMENT"),
]


def login(username: str) -> str:
    req = urllib.request.Request(
        BASE + "/auth/login",
        data=json.dumps({"username": username, "password": PWD}).encode(),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())["data"]["access_token"]


def get(token: str, path: str) -> dict:
    req = urllib.request.Request(BASE + path)
    req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def main() -> None:
    print(f"{'账号':<14}{'范围':<22}{'可见':>5}{'栏目':>6}{'本室/本院':>10}{'公共池':>7}{'越界':>6}")
    print("-" * 76)
    for username, label, scope in ACCOUNTS:
        token = login(username)
        me = get(token, "/auth/me")["data"]
        dept_id = me.get("department_id")
        # 后端 page_size 上限 100（传 200 会被裁成 100 且 total 不变），按实际条数翻页
        rows: list[dict] = []
        page = 1
        while True:
            payload = get(token, f"/archives?page={page}&page_size=100")["data"]
            rows.extend(payload["items"])
            if not payload["items"] or len(rows) >= payload["total"]:
                break
            page += 1
        cats = {r.get("category_id") for r in rows if r.get("category_id")}
        own = pool = foreign = 0
        foreign_names: Counter[str] = Counter()
        for row in rows:
            if row.get("assign_status") == "unassigned":
                pool += 1
            elif scope == "COLLEGE" or row.get("department_id") in (None, dept_id):
                own += 1
            else:
                foreign += 1
                foreign_names[str(row.get("department_name") or row.get("department_id"))] += 1
        print(
            f"{username:<14}{label:<22}{len(rows):>5}{len(cats):>6}{own:>10}{pool:>7}{foreign:>6}"
        )
        if foreign:
            print(f"  ⚠ 越界来源：{dict(foreign_names)}")


if __name__ == "__main__":
    main()

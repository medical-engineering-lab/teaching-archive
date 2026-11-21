"""每个教研室主任给本室指定教师分配 20 项档案（改负责人，走真实接口）。

「分配」= 把档案的 `responsible_user_id` 改成该教师（`PUT /archives/{id}`，
后端 `_validate_responsible` 会校验负责人必须落在本室范围内）。
挑档案的口径：本室、草稿态、**栏目不重复**，按 id 升序取前 20 条，
跳过本来就由该教师负责的（避免"分配了但没有变化"）。

用法：
    /opt/tams/venv/bin/python scripts/assign_20_per_room.py --dry-run
    /opt/tams/venv/bin/python scripts/assign_20_per_room.py
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from collections import Counter

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
PAGE_SIZE = 100

# (主任账号, 本室名称, 目标教师 id, 目标教师姓名)
# 2026-11-18：按真实花名册（登录名 = 工号）重建；id 为当前库实际值。
ROOMS = [
    ("030546", "计算机应用教研室", 173, "赵峻"),
    ("030740", "信息系统教研室", 178, "韩晓乐"),
    ("004008", "学生部门", 182, "毕禛"),
]

CSRF_BY_TOKEN: dict[str, str] = {}


def login(username: str) -> str:
    request = urllib.request.Request(
        BASE + "/auth/login",
        data=json.dumps({"username": username, "password": PWD}).encode(),
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=60) as resp:
        payload = json.loads(resp.read().decode())
        cookies = resp.headers.get_all("Set-Cookie") or []
    token = payload["data"]["access_token"]
    for head in cookies:
        if head.startswith("tams_csrf="):
            CSRF_BY_TOKEN[token] = head.split("=", 1)[1].split(";", 1)[0]
            break
    if not CSRF_BY_TOKEN.get(token):
        raise SystemExit(f"登录 {username} 未拿到 tams_csrf Cookie，写请求会 40303")
    return token


def req(method: str, path: str, token: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", f"Bearer {token}")
    if method.upper() not in ("GET", "HEAD", "OPTIONS"):
        csrf = CSRF_BY_TOKEN[token]
        request.add_header("X-CSRF-Token", csrf)
        request.add_header("Cookie", f"tams_csrf={csrf}")
    try:
        with urllib.request.urlopen(request, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}


def room_archives(token: str) -> list[dict]:
    rows: list[dict] = []
    page = 1
    while True:
        status, payload = req(
            "GET",
            f"/archives?page={page}&page_size={PAGE_SIZE}&status=draft&assign_status=assigned",
            token,
        )
        if status != 200:
            raise SystemExit(f"查询本室草稿失败：HTTP {status} {payload}")
        data = payload.get("data") or {}
        items = data.get("items") or []
        rows.extend(items)
        if not items or len(rows) >= int(data.get("total") or 0):
            break
        page += 1
    return rows


def pick(rows: list[dict], teacher_id: int, count: int) -> list[dict]:
    """栏目不重复地挑 N 条，跳过本来就归该教师的。

    **项目档案优先**：维护档案（`MAINTENANCE`）的「归属人」真相在
    `maintenance_item.user_id`，只改 `archive.responsible_user_id` 会让两者脱节
    （教师端「我的档案」按维护项过滤，改完反而看不到）。所以先挑 PROJECT，
    不够再用维护档案补。
    """
    ordered = sorted(
        rows,
        key=lambda r: (0 if r.get("archive_type") == "PROJECT" else 1, int(r["id"])),
    )
    seen: set[int] = set()
    picked: list[dict] = []
    for row in ordered:
        if row.get("responsible_user_id") == teacher_id:
            continue
        category_id = row.get("category_id")
        if category_id in seen:
            continue
        seen.add(category_id)
        picked.append(row)
        if len(picked) >= count:
            break
    return picked


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    total_ok = 0
    for account, room, teacher_id, teacher_name in ROOMS:
        token = login(account)
        rows = room_archives(token)
        targets = pick(rows, teacher_id, args.count)
        print(f"\n{room} → {teacher_name}(id={teacher_id})：本室草稿 {len(rows)} 条，选中 {len(targets)} 条")
        if len(targets) < args.count:
            print(f"  ! 不足 {args.count} 条（栏目去重后只有 {len(targets)} 个栏目可选）")
        for row in targets[:3]:
            print(f"    · {row['id']} {row.get('category_name')} / {row.get('name')}")
        if args.dry_run:
            continue
        ok = 0
        for row in targets:
            status, payload = req(
                "PUT", f"/archives/{row['id']}", token, body={"responsible_user_id": teacher_id}
            )
            if status == 200:
                ok += 1
            else:
                message = (payload.get("message") if isinstance(payload, dict) else "") or ""
                print(f"    × {row['id']} HTTP {status} {message[:60]}")
        total_ok += ok
        print(f"  分配成功 {ok}/{len(targets)}")

    if args.dry_run:
        print("\n[dry-run] 未写库")
    else:
        print(f"\n合计分配 {total_ok} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())

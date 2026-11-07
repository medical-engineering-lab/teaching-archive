"""教师端自检：登录后看工作台汇总 + 三页签数据。"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
TEACHERS = ["1", "wangxm", "lixm", "zhangwei", "liufang", "chenzq", "zhaomin", "zhouhy"]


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


def main() -> None:
    for username in TEACHERS:
        body = call("/auth/login", payload={"username": username, "password": "1234567890"})
        if body.get("code") != 0:
            print(f"{username}: 登录失败 {body.get('message')}")
            continue
        token = body["data"]["access_token"]

        summary = (call("/maintenance/summary", token) or {}).get("data") or {}
        mine = (call("/maintenance/mine?page=1&page_size=20", token) or {}).get("data") or {}
        items = mine.get("items") or []
        by_archive_status: dict[str, int] = {}
        by_item_status: dict[str, int] = {}
        for item in items:
            by_archive_status[str(item.get("archive_status"))] = (
                by_archive_status.get(str(item.get("archive_status")), 0) + 1
            )
            by_item_status[str(item.get("status"))] = by_item_status.get(str(item.get("status")), 0) + 1
        print(
            f"{username:9s} 汇总 待维护={summary.get('pending')} 即将到期={summary.get('due_soon')} "
            f"已提交={summary.get('submitted')} 已归档={summary.get('archived')} | "
            f"材料 {len(items)} 条 状态={by_item_status} 档案={by_archive_status}"
        )


if __name__ == "__main__":
    main()

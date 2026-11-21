"""把「已归档」档案批量退回草稿（`archived → draft`，走真实接口 + 审计日志）。

口径（与服务层 `can_reopen_archive` 同源）：仅超管 / 持 `archive:reopen` 的学院管理员；
已删除、已作废、处于「修改中」、维护已结束的档案会被后端拒绝 —— 脚本按返回码分流，
不会静默跳过。

用法：
    /opt/tams/venv/bin/python scripts/reopen_archived_bulk.py --dry-run
    /opt/tams/venv/bin/python scripts/reopen_archived_bulk.py --reason "演示前重置"
退回后用 `scripts/sql/_rollback_reopen.sql`（如未删除）可整批恢复。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from collections import Counter

BASE = "http://127.0.0.1:8000/api/v1"
ACCOUNT = "GM"
PWD = "1234567890"
PAGE_SIZE = 100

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


def archived_ids(token: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    page = 1
    while True:
        status, payload = req(
            "GET", f"/archives?page={page}&page_size={PAGE_SIZE}&status=archived", token
        )
        if status != 200:
            raise SystemExit(f"查询已归档失败：HTTP {status} {payload}")
        data = payload.get("data") or {}
        items = data.get("items") or []
        for row in items:
            out.append((int(row["id"]), str(row.get("name") or "")))
        if not items or len(out) >= int(data.get("total") or 0):
            break
        page += 1
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="批量退回草稿（演示前重置，待重新提交）")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 条（调试用）")
    args = parser.parse_args()

    token = login(ACCOUNT)
    rows = archived_ids(token)
    if args.limit:
        rows = rows[: args.limit]
    print(f"待退回（已归档）：{len(rows)} 份")
    if args.dry_run:
        for archive_id, name in rows[:10]:
            print(f"  {archive_id}  {name}")
        print("  …" if len(rows) > 10 else "")
        print("[dry-run] 未写库")
        return 0

    buckets: Counter[str] = Counter()
    failed: list[tuple[int, str, int, str]] = []
    for index, (archive_id, name) in enumerate(rows, start=1):
        status, payload = req(
            "POST", f"/archives/{archive_id}/reopen", token, body={"reason": args.reason}
        )
        if status == 200:
            got = ((payload.get("data") or {}).get("status")) or "?"
            buckets[f"ok:{got}"] += 1
        else:
            code = (payload.get("code") if isinstance(payload, dict) else None) or status
            message = (payload.get("message") if isinstance(payload, dict) else None) or str(
                payload
            )[:80]
            buckets[f"fail:{code}"] += 1
            failed.append((archive_id, name, status, str(message)))
        if index % 50 == 0:
            print(f"  ... 已处理 {index}/{len(rows)}")

    print("\n结果：")
    for key, count in sorted(buckets.items()):
        print(f"  {key:<16}{count:>5}")
    if failed:
        print(f"\n失败 {len(failed)} 条（前 10 条）：")
        for archive_id, name, status, message in failed[:10]:
            print(f"  {archive_id} {name[:28]:<30} HTTP {status} {message}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

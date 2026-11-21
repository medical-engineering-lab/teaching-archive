"""Phase 233 验收：当期档案催办端点 `POST /archives/remind`。

步骤：
  [1] 院系管理员取 2 份草稿档案 → 催办 → 200 且 notified ≥ 1
  [2] 同一天再催一次 → deduplicated=true
  [3] 越权（教研室主任催别室档案）→ 404
  [4] 已归档档案 → 只跳过，不发通知
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/mnt/h/档案/scripts")
from _e2e_batch_assign import login, req  # noqa: E402

ok = True


def check(title: str, cond: bool, detail: str) -> None:
    global ok
    ok = ok and cond
    print(f"{'PASS' if cond else 'FAIL'}  {title} → {detail}")


def find_drafts(token: str, department_id: int | None = None) -> list[int]:
    query = "/archives?year=2026&status=draft&page=1&page_size=5"
    if department_id:
        query += f"&department_id={department_id}"
    status, body = req("GET", query, token)
    items = (body.get("data") or {}).get("items") or []
    return [int(item["id"]) for item in items]


def main() -> None:
    print("=" * 74)
    print("Phase 233 当期档案催办验收")
    print("=" * 74)

    college = login("院系管理员")
    dept = login("030740")  # 白雪峰：信息系统教研室

    ids = find_drafts(college)
    check("[0] 院系管理员能取到草稿档案", bool(ids), f"{len(ids)} 份 {ids[:3]}")

    status, body = req("POST", "/archives/remind", college, {"archive_ids": ids[:2]})
    data = body.get("data") or {}
    check("[1] 首次催办", status == 200 and data.get("notified", 0) >= 1, f"HTTP {status} {data}")

    status, body = req("POST", "/archives/remind", college, {"archive_ids": ids[:2]})
    data = body.get("data") or {}
    check(
        "[2] 当天重复催办去重",
        status == 200 and data.get("notified") == 0 and data.get("deduplicated") is True,
        f"HTTP {status} {data}",
    )

    # 越权：教研室主任拿别的教研室的草稿（计算机应用 = 2）
    others = find_drafts(college, department_id=2)
    if others:
        status, body = req("POST", "/archives/remind", dept, {"archive_ids": others[:1]})
        check("[3] 越权催办被拒", status == 404, f"HTTP {status} {body.get('message')}")
    else:
        print("SKIP  [3] 计算机应用教研室没有草稿档案")

    # 已归档：应被跳过，不发通知
    status, body = req("GET", "/archives?year=2026&status=archived&page=1&page_size=2", college)
    archived = [int(item["id"]) for item in (body.get("data") or {}).get("items") or []]
    if archived:
        status, body = req("POST", "/archives/remind", college, {"archive_ids": archived})
        data = body.get("data") or {}
        check(
            "[4] 已归档只跳过",
            status == 200 and data.get("notified") == 0,
            f"HTTP {status} {data}",
        )

    print("-" * 74)
    print("全部通过" if ok else "有失败项")
    if not ok:
        raise SystemExit(1)


main()

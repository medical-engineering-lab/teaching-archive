# -*- coding: utf-8 -*-
"""Phase 227 批量分配（勾选多条 → 一次分给同一位老师）的 HTTP 层验证。

用法（WSL）：/opt/tams/venv/bin/python scripts/_e2e_batch_assign.py

覆盖：
  [1] 教研室主任登录
  [2] 挑该室 2027 学年、草稿态、已认领的档案 5 条
  [3] 批量分给同一位老师 → 断言 assigned 数量、逐条回查负责人
  [4] 同参数再跑一次 → 全部 skipped（幂等，不是报错）
  [5] 混入一条「审核中」+ 一条不存在的 id → 只跳过这两条，其余照常，失败原因逐条回传
  [6] 教师账号调用 → 403（不能分配）
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
YEAR = 2027
DEPT_ID = 2  # 计算机应用教研室
DIRECTOR = "030546"  # 刘跃娟
TEACHER_TARGET = "070748"  # 李学沧（本室教师）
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


def ok(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}{' · ' + detail if detail else ''}")
    if not cond:
        raise SystemExit(1)


def user_id_of(token: str, username: str) -> int:
    status, body = req("GET", f"/users?keyword={username}&page_size=50", token)
    if status != 200:
        raise SystemExit(f"查用户失败: {body}")
    for item in (body.get("data") or {}).get("items") or []:
        if item.get("username") == username:
            return int(item["id"])
    raise SystemExit(f"用户 {username} 不存在")


def list_archives(token: str, *, status: str | None = None) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        query = f"/archives?year={YEAR}&department_id={DEPT_ID}&page={page}&page_size=100"
        if status:
            query += f"&status={status}"
        got, body = req("GET", query, token)
        if got != 200:
            raise SystemExit(f"列档案失败: {body}")
        data = body.get("data") or {}
        items.extend(data.get("items") or [])
        if len(items) >= int(data.get("total") or 0) or not data.get("items"):
            return items
        page += 1


def main() -> None:
    print("=" * 78)
    print("Phase 227 批量分配端到端")
    print("=" * 78)

    token = login(DIRECTOR)
    target_id = user_id_of(token, TEACHER_TARGET)
    print(f"[1] 主任登录 OK，目标教师 {TEACHER_TARGET} = {target_id}")

    drafts = [
        row
        for row in list_archives(token, status="draft")
        if row.get("assign_status") != "unassigned"
        # 跳过本来就归目标教师的：那是 [4] 幂等用例的场景，不能混进 [3] 的预期
        and int(row.get("responsible_user_id") or 0) != target_id
    ]
    ok("[2] 本室 2027 草稿档案可用", len(drafts) >= 5, f"候选 {len(drafts)} 条")
    picked = drafts[:5]
    picked_ids = [int(row["id"]) for row in picked]
    print("    选中：" + "、".join(f"#{row['id']} {row['name']}" for row in picked[:5]))

    status, body = req(
        "POST",
        "/archives/batch-assign",
        token,
        {"archive_ids": picked_ids, "responsible_user_id": target_id},
    )
    result = (body.get("data") or {}) if status == 200 else {}
    ok(
        "[3] 批量分配返回 200",
        status == 200 and result.get("total") == len(picked_ids),
        f"assigned={len(result.get('assigned') or [])} skipped={len(result.get('skipped') or [])} failed={len(result.get('failed') or [])}",
    )
    ok("[3.1] 5 条全部换成目标教师", len(result.get("assigned") or []) == len(picked_ids))

    bad = []
    for archive_id in picked_ids:
        got, detail = req("GET", f"/archives/{archive_id}", token)
        if got != 200 or int((detail.get("data") or {}).get("responsible_user_id") or 0) != target_id:
            bad.append(archive_id)
    ok("[3.2] 逐条回查负责人一致", not bad, f"不一致 {bad}" if bad else "5/5 一致")

    status, body = req(
        "POST",
        "/archives/batch-assign",
        token,
        {"archive_ids": picked_ids, "responsible_user_id": target_id},
    )
    again = (body.get("data") or {}) if status == 200 else {}
    ok(
        "[4] 重复提交全部 skipped（幂等）",
        status == 200
        and len(again.get("skipped") or []) == len(picked_ids)
        and not (again.get("assigned") or [])
        and not (again.get("failed") or []),
        f"skipped={len(again.get('skipped') or [])}",
    )

    submitted = list_archives(token, status="submitted")
    mixed_ids = picked_ids[:3] + [int(row["id"]) for row in submitted[:1]] + [999999]
    status, body = req(
        "POST",
        "/archives/batch-assign",
        token,
        {"archive_ids": mixed_ids, "responsible_user_id": target_id},
    )
    mixed = (body.get("data") or {}) if status == 200 else {}
    failures = mixed.get("failed") or []
    reasons = " | ".join(f"{item['archive_id']}:{item['reason']}" for item in failures)
    ok(
        "[5] 混入审核中 + 不存在 id：其余照常完成",
        status == 200
        and len(mixed.get("skipped") or []) == 3
        and len(failures) == (1 if submitted else 0) + 1,
        f"skipped={len(mixed.get('skipped') or [])} failed={len(failures)} → {reasons}",
    )
    ok(
        "[5.1] 不存在的 id 回了可读原因",
        any(item["archive_id"] == 999999 for item in failures),
    )

    teacher_token = login(TEACHER_TARGET)
    status, body = req(
        "POST",
        "/archives/batch-assign",
        teacher_token,
        {"archive_ids": picked_ids[:1], "responsible_user_id": target_id},
    )
    denied = (body.get("data") or {}) if status == 200 else {}
    denied_reasons = {item.get("reason") for item in denied.get("failed") or []}
    # 批量接口刻意「逐条尽力而为」：教师调用**不抛 4xx**，而是 200 + 每一条都失败。
    # 真正的前端闸门是不给教师渲染这个按钮（`canBatchAssign`），后端逐条兜底。
    ok(
        "[6] 教师调用：一条都分不出去（200 + 逐条 无权分配）",
        status == 200
        and not (denied.get("assigned") or [])
        and denied_reasons == {"无权分配该档案"},
        f"failed={len(denied.get('failed') or [])} reasons={sorted(denied_reasons)}",
    )
    status, _body = req(
        "POST",
        f"/archives/{picked_ids[0]}/assign",
        teacher_token,
        {"responsible_user_id": target_id},
    )
    ok("[6.1] 单条接口对教师直接 403（与批量同源闸门）", status == 403, f"status={status}")

    print("=" * 78)
    print("全部通过")


if __name__ == "__main__":
    main()

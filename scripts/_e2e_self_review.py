# -*- coding: utf-8 -*-
"""Phase 236 端到端：**教研室主任自己提交的档案由自己审核**。

用户原话（贴的是 `T02 学院、教研室历届负责人`，负责人=提交人=教研室主任，卡在审核中）：

> 教研室主任自己提交的档案，改为自己审核？

选择的是「自审」：提交后仍进「审核中」，审核人就是他自己，点通过即归档。

覆盖：
  [1] 学院下发一个项目给计算机应用教研室（负责人=主任，`use_director=True`）
  [2] 主任配置表格 → 填报 → 提交材料
  [3] 主任提交档案 → 状态 submitted（**有审核人 = 自己**，不是免审直通）
  [4] 主任读档案：`requires_review=True` 且 `can_review_archive=True`（前端才出「审核」按钮）
  [5] 主任「待我审核」列表里能看到这份档案（改动前被「禁自审」剔除）
  [6] 学院管理员：`can_review_archive=False`，直接调审核接口 → 403（不再上交学院）
  [7] 主任自己审核通过 → archived
  [8] 教师自审仍禁止：教师 token 调审核接口 → 403
  [9] 清理本次验证项目（保持演示数据不变）

用法（WSL）：/opt/tams/venv/bin/python scripts/_e2e_self_review.py
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
YEAR = 2027
DEPT_ID = 2  # 计算机应用教研室
DIRECTOR = "030546"  # 刘跃娟（DEPARTMENT_ADMIN，本室审核人）
COLLEGE = "院系管理员"  # 李建国（COLLEGE_ADMIN，原先的审核人）
TEACHER = "070748"  # 李学沧（本室教师）
CSRF: dict[str, str] = {}
TS = time.strftime("%H%M%S")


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


def brief(body: dict) -> str:
    text = json.dumps(body, ensure_ascii=False)
    return text[:220]


def ok(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}{' · ' + detail if detail else ''}")
    if not cond:
        raise SystemExit(1)


def items_of(body: dict) -> list[dict]:
    data = body.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "list", "rows"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def main() -> int:
    print("=" * 78)
    print("Phase 236 教研室主任自审端到端")
    print("=" * 78)

    print("\n[1] 登录")
    college = login(COLLEGE)
    room = login(DIRECTOR)
    teacher = login(TEACHER)
    print(f"     学院={COLLEGE} · 主任={DIRECTOR} · 教师={TEACHER}  轮次={TS}")

    print("\n[2] 学院下发项目（负责人=主任）")
    title = f"2026 主任自审验证（{TS}）"
    status, body = req(
        "POST",
        "/maintenance/projects",
        college,
        json_body={
            "title": title,
            "year": YEAR,
            "term": 0,
            "department_ids": [DEPT_ID],
            "use_director": True,
            "archive_mode": "FORM_AND_ATTACHMENT",
        },
    )
    data = body.get("data") or {}
    archives = data.get("archives") or [] if isinstance(data, dict) else []
    archive_id = (archives[0] or {}).get("archive_id") if archives else data.get("archive_id")
    ok("[2] 下发成功并拿到 archive_id", status == 200 and bool(archive_id), brief(body))
    archive_id = int(archive_id)
    print(f"     archive_id={archive_id}")

    print("\n[3] 主任配置表格（T18-1）→ 填报 → 提交材料")
    status, body = req("GET", "/archive-forms", room)
    forms = body.get("data") or []
    picked = next((f for f in forms if str(f.get("form_no")) == "18-1"), None) if isinstance(forms, list) else None
    ok("[3] 找到表格 T18-1", picked is not None, brief(body))
    form_id = int(picked["id"])
    status, body = req(
        "POST",
        f"/maintenance/projects/{archive_id}/config",
        room,
        json_body={"form_ids": [form_id], "member_ids": [], "form_items": []},
    )
    ok("[3] 教研室配置 OK", status == 200 and body.get("code") == 0, brief(body))

    status, body = req("GET", "/maintenance/mine?page=1&page_size=100", room)
    item = next((x for x in items_of(body) if int(x.get("archive_id") or 0) == archive_id), None)
    ok("[3] 主任名下生成本项目的维护项", item is not None, brief(body))
    item_id = int(item["id"])

    status, body = req("POST", f"/maintenance/items/{item_id}/start-fill", room)
    fill = body.get("data") or {}
    instance_id = fill.get("form_instance_id") or fill.get("instance_id")
    if instance_id:
        req(
            "PUT",
            f"/archive-forms/instances/{instance_id}/draft",
            room,
            json_body={"content": {"课程名称": "档案管理", "学时": "32", "备注": f"自审验证 {TS}"}},
        )
    status, body = req("POST", f"/maintenance/items/{item_id}/submit", room, json_body={"remark": "自审验证提交"})
    ok("[3] 提交材料", status == 200 and body.get("code") == 0, brief(body))

    print("\n[4] 主任提交档案 → 必须进「审核中」（不是免审直通）")
    status, body = req("POST", f"/archives/{archive_id}/submit", room)
    st = (body.get("data") or {}).get("status") if isinstance(body.get("data"), dict) else None
    ok("[4] 提交后 status=submitted（原来会等学院审，现在等自己审）", st == "submitted", f"实际={st} {brief(body)}")

    print("\n[5] 主任读档案：requires_review / can_review_archive")
    status, body = req("GET", f"/archives/{archive_id}", room)
    det = body.get("data") or {}
    ok(
        "[5] requires_review=True（审核池非空）",
        det.get("requires_review") is True,
        f"requires_review={det.get('requires_review')}",
    )
    ok(
        "[5] can_review_archive=True（自己就能审）",
        det.get("can_review_archive") is True,
        f"can_review_archive={det.get('can_review_archive')}",
    )

    print("\n[6] 主任「待我审核」列表包含这份档案")
    status, body = req("GET", f"/archive-tasks/my?year={YEAR}", room)
    center = body.get("data") or {}
    review_ids = [int(x.get("id")) for x in (center.get("review_archives") or [])] if isinstance(center, dict) else []
    ok("[6] 待我审核命中本档案", archive_id in review_ids, f"共 {len(review_ids)} 条 {review_ids[:8]}")

    print("\n[7] 学院管理员：不再可审、直接调用被拒")
    status, body = req("GET", f"/archives/{archive_id}", college)
    det_c = body.get("data") or {}
    ok(
        "[7] 学院 can_review_archive=False（不再上交学院）",
        det_c.get("can_review_archive") is False,
        f"can_review_archive={det_c.get('can_review_archive')}",
    )
    status, body = req("POST", f"/archives/{archive_id}/review", college, json_body={"action": "approve"})
    ok("[7] 学院直接审核 → 403", status == 403, f"{status} {brief(body)}")

    print("\n[8] 教师自审仍禁止")
    status, body = req("POST", f"/archives/{archive_id}/review", teacher, json_body={"action": "approve"})
    ok("[8] 教师调审核 → 403", status == 403, f"{status} {brief(body)}")

    print("\n[9] 主任自己审核通过 → 归档")
    status, body = req("POST", f"/archives/{archive_id}/review", room, json_body={"action": "approve"})
    ok("[9] 本人审核通过 200", status == 200 and body.get("code") == 0, brief(body))
    status, body = req("GET", f"/archives/{archive_id}", room)
    det = body.get("data") or {}
    ok("[9] 档案已归档", det.get("status") == "archived", f"实际={det.get('status')}")

    print("\n[10] 清理本次验证项目")
    if os.environ.get("KEEP_PROJECT") == "1":
        print("     KEEP_PROJECT=1 → 保留，archive_id=" + str(archive_id))
    else:
        req("POST", f"/maintenance/projects/{archive_id}/cancel", college, json_body={"reason": "自审验证数据清理"})
        status, body = req("DELETE", f"/maintenance/projects/{archive_id}/record", college)
        print(f"     撤销+删除记录 {status} {brief(body)[:80]}")

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

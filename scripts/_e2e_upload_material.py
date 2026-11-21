# -*- coding: utf-8 -*-
"""Phase 238 端到端：**上传类栏目发布的档案，负责人在「我维护的档案」里能看到并上传**。

用户原话（贴两张并排图：左「当期档案」有 T42，右「我维护的档案」没有）：

> 当期档案中有T42 教学检查记录，我的维护档案中没有 T42 教学检查记录

根因不是权限，是建档时**没建材料**：`entry_mode='UPLOAD'` 的栏目 `form_id=None`，
而 `create_archive` 只在有表时建 `maintenance_item`；「我维护的档案」却是按材料行出的。

覆盖（**全程只读**，不提交、不改数据）：
  [1] 取目标档案，确认它属于「UPLOAD 栏目 + 项目档案 + 未归档」
  [2] 库里确认该档案有材料行，`form_id IS NULL`，归属 = 档案负责人
  [3] 以**负责人本人**账号登录
  [4] `GET /maintenance/self/assignments` → 该档案命中（回填前这里是空的，就是问题现象）
  [5] 合成的行能拿到可显示的标题（`project_name` = 档案名，`form_id` 为空）
  [6] `GET /archives/{id}` → 材料清单里能看到这条材料
  [7] 全库门槛：**零材料的 UPLOAD 项目档案 = 0**（新增漏建会在这里亮红）

用法（WSL）：
    /opt/tams/venv/bin/python scripts/_e2e_upload_material.py
    /opt/tams/venv/bin/python scripts/_e2e_upload_material.py --archive-id 1217
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request

import asyncpg

sys.path.insert(0, "/mnt/h/档案/backend")

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
DEFAULT_ARCHIVE_ID = 1018  # T42 教学检查记录（计算机应用教研室，负责人刘跃娟）
CSRF: dict[str, str] = {}

PASS = 0
FAIL = 0


def ok(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {extra}")


def brief(body) -> str:
    return json.dumps(body, ensure_ascii=False)[:260]


def _capture_csrf(token: str, resp) -> None:
    for cookie in resp.headers.get_all("Set-Cookie") or []:
        head = cookie.split(";", 1)[0]
        if head.startswith("tams_csrf="):
            CSRF[token] = head.split("=", 1)[1]
            return


def req(method: str, path: str, token: str | None = None, json_body=None):
    headers: dict[str, str] = {}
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
        with urllib.request.urlopen(request, timeout=120) as resp:
            body = json.loads(resp.read().decode() or "{}")
            if token:
                _capture_csrf(token, resp)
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
        raise SystemExit(f"登录失败 {username}: {brief(body)}")
    return str((body.get("data") or {}).get("access_token") or "")


async def main(archive_id: int) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        archive = await conn.fetchrow(
            """
            select a.id, a.name, a.status, a.year, a.department_id, a.responsible_user_id,
                   a.assign_status, c.code as cat_code, c.entry_mode, u.username, u.real_name
            from archive a
            join archive_category c on c.id = a.category_id
            left join sys_user u on u.id = a.responsible_user_id
            where a.id = $1
            """,
            archive_id,
        )
        if archive is None:
            raise SystemExit(f"档案 {archive_id} 不存在")
        items = await conn.fetch(
            """
            select mi.id, mi.title, mi.form_id, mi.user_id, mi.status, mi.assignment_id
            from maintenance_item mi where mi.archive_id = $1 order by mi.id
            """,
            archive_id,
        )
        zero_left = await conn.fetchval(
            """
            select count(*) from archive a
            join archive_category c on c.id = a.category_id
            where a.archive_type = 'PROJECT' and a.deleted_at is null
              and a.status not in ('archived','void')
              and c.entry_mode = 'UPLOAD'
              and not exists (select 1 from maintenance_item mi where mi.archive_id = a.id)
            """
        )
    finally:
        await conn.close()

    owner_id = int(archive["responsible_user_id"] or 0)
    print(
        f"目标档案：#{archive['id']} 《{archive['name']}》 栏目={archive['cat_code']} "
        f"entry_mode={archive['entry_mode']} 负责人={archive['real_name']}({owner_id})"
    )

    print("\n[1] 目标档案是「UPLOAD 栏目 + 项目档案 + 未归档」")
    ok("entry_mode=UPLOAD", str(archive["entry_mode"]) == "UPLOAD", f"实际={archive['entry_mode']}")
    ok("未归档/未作废", str(archive["status"]) not in ("archived", "void"), f"实际={archive['status']}")
    ok("有负责人", owner_id > 0, f"responsible_user_id={owner_id}")

    print("\n[2] 档案下有一条无表材料，归属 = 负责人")
    ok("存在材料行", len(items) > 0, f"实际 {len(items)} 条")
    if items:
        it = items[0]
        ok("form_id 为空（上传类无表材料）", it["form_id"] is None, f"实际={it['form_id']}")
        ok("材料归属是负责人", int(it["user_id"]) == owner_id, f"实际={it['user_id']}")
        ok("未派发（才能走成员通道）", it["assignment_id"] is None, f"实际={it['assignment_id']}")
        print(f"       材料 #{it['id']} 《{it['title']}》 status={it['status']}")

    print(f"\n[3] 以负责人 {archive['username']} 登录")
    token = login(str(archive["username"]))
    ok("登录成功", bool(token))

    print("\n[4] 「我维护的档案」能查到这份档案")
    status, body = req(
        "GET",
        f"/maintenance/self/assignments?year={archive['year']}&page=1&page_size=100",
        token,
    )
    ok("接口 200", status == 200, brief(body))
    rows = ((body.get("data") or {}).get("items")) or []
    hit = [r for r in rows if r.get("archive_id") == archive_id]
    ok("列表命中该档案", bool(hit), f"返回 {len(rows)} 行，未见 archive_id={archive_id}")

    print("\n[5] 合成行有可显示的名字（无表 → 只能靠 project_name）")
    if hit:
        row = hit[0]
        ok(
            "project_name = 档案名",
            row.get("project_name") == archive["name"],
            f"实际={row.get('project_name')}",
        )
        ok("form_id 为空", row.get("form_id") is None, f"实际={row.get('form_id')}")
        ok("assignment_id 为空（不许渲染「撤销」）", row.get("assignment_id") is None)
        print(f"       卡片标题会是：{row.get('project_name')}")

    print("\n[6] 档案详情的「材料清单」接口能看到它")
    status, body = req("GET", f"/archives/{archive_id}", token)
    ok("详情 200", status == 200, brief(body))
    # 材料清单不在详情体里（详情只给能力位），走 `/archives/{id}/entries`
    status, body = req("GET", f"/archives/{archive_id}/entries", token)
    ok("材料清单接口 200", status == 200, brief(body))
    entries = (body.get("data") if isinstance(body.get("data"), list) else None) or []
    ok("清单里有材料", len(entries) > 0, f"实际 {len(entries)} 条")
    matched = [e for e in entries if e.get("form_id") is None]
    ok("其中有无表材料（上传类）", bool(matched), f"清单={[e.get('title') for e in entries][:5]}")
    if matched:
        print(f"       材料标题：{matched[0].get('title')}")

    print("\n[7] 全库门槛：零材料的 UPLOAD 项目档案为 0")
    ok(
        "剩余零材料 UPLOAD 项目档案 = 0",
        int(zero_left) == 0,
        f"实际={zero_left} 条，需重跑 backend/scripts/backfill_upload_archive_materials.py",
    )

    print(f"\n结果：PASS={PASS} FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive-id", type=int, default=DEFAULT_ARCHIVE_ID)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.archive_id)))

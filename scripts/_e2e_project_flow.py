# -*- coding: utf-8 -*-
"""项目下发全流程验证（HTTP 层，只用标准库）。

2026-11-19 用户交办：「去掉完成形式，主题改为档案类别，下拉为全称+全部，跑通一个项目
下发的完整流程验证各个过程」。本脚本就是"各个过程"的可复现证据：

  0) 清掉探测阶段留下的空项目
  1) 学院下发：档案类别=**全部**（topic_id 不传）、不选表 → 模式应为 FORM_AND_ATTACHMENT
  2) 学院角度读项目：类别未锁（config_json.sources 里没有 category_id）
  3) 教研室配置：选 T26（S4 教学制度与记录的表）—— **修复前这里必 400**
     「学院已确定主题，只能选择该主题下的表格」
  4) 生成维护项：负责人=教研室主任，表格已挂
  5) 教师/负责人开始填报 → 保存草稿 → 提交材料
  6) 提交档案 → 主任/学院审核 → 归档
  7) 终态断言：archive.status = archived，且全程 mode 未被改回仅附件

用法（WSL）：/opt/tams/venv/bin/python scripts/_e2e_project_flow.py
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
YEAR = int(time.strftime("%Y"))
TS = time.strftime("%H%M%S")

RESULTS: list[tuple[str, str, bool, str]] = []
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
        with urllib.request.urlopen(request, timeout=120) as resp:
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


def check(section: str, name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((section, name, bool(ok), detail if not ok else ""))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f"  ← {detail[:240]}"))
    return bool(ok)


def brief(body: dict) -> str:
    return json.dumps(body.get("data") if isinstance(body, dict) else body, ensure_ascii=False)[:240]


def items_of(body: dict) -> list[dict]:
    data = body.get("data") or {}
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "list", "records", "rows"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def main() -> int:
    print("== 登录 ==")
    college = login("院系管理员")
    room = login("030546")
    print(f"  学院管理员 / 教研室主任（030546）登录成功  轮次={TS}")

    # ---------------- 0) 清理探测遗留 ----------------
    print("\n[0] 清理探测阶段留下的空项目")
    for aid in (955, 956, 957, 958):
        # 删除记录要求「已归档 / 已撤销」，所以先撤销再删
        req("POST", f"/maintenance/projects/{aid}/cancel", college, json_body={"reason": "探测数据清理"})
        status, body = req("DELETE", f"/maintenance/projects/{aid}/record", college)
        print(f"     {aid} → 撤销+删除 {status} {brief(body)[:60]}")

    # ---------------- 1) 学院下发 ----------------
    print("\n[1] 学院下发：档案类别=全部（不传 topic_id）、不选表")
    title = f"2026 教学制度档案（全流程验证 {TS}）"
    status, body = req(
        "POST",
        "/maintenance/projects",
        college,
        json_body={
            "title": title,
            "year": YEAR,
            "term": 0,
            "department_ids": [2],
            "use_director": True,
            # 与前端下发载荷逐字对齐（2026-11-19 改版：学院不选表 → 不再发 form_ids）
            "archive_mode": "FORM_AND_ATTACHMENT",
            # topic_id 故意不传 = 下拉里的「全部」
        },
    )
    data = body.get("data") or {}
    archive_id = None
    if isinstance(data, dict):
        archives = data.get("archives") or []
        archive_id = (archives[0] or {}).get("archive_id") if archives else data.get("archive_id")
    check("1", "下发成功并返回 archive_id", status == 200 and bool(archive_id), brief(body))
    if not archive_id:
        return 1
    archive_id = int(archive_id)
    print(f"     archive_id={archive_id}")

    # ---------------- 2) 读项目：模式与类别锁定 ----------------
    print("\n[2] 读项目：模式 / 类别来源")
    status, body = req("GET", f"/maintenance/projects/{archive_id}/config", college)
    cfg = body.get("data") or {}
    fields = cfg.get("fields") if isinstance(cfg, dict) else None
    mode = None
    category_id = None
    if isinstance(fields, dict):
        mode = (fields.get("archive_mode") or {}).get("value")
        category_id = (fields.get("category_id") or {}).get("value")
    if mode is None:
        status2, body2 = req("GET", f"/maintenance/projects/{archive_id}", college)
        row = (body2.get("data") or {}) if isinstance(body2.get("data"), dict) else {}
        mode = row.get("archive_mode")
        category_id = row.get("category_id")
    cat_source = ((fields or {}).get("category_id") or {}).get("source")
    check("2", f"模式为两可（FORM_AND_ATTACHMENT），实际={mode}", mode == "FORM_AND_ATTACHMENT", brief(body))
    check("2", f"档案已有落档类别，实际 category_id={category_id}", bool(category_id), brief(body))
    check("2", f"「全部」不锁类别（source 非 COLLEGE，实际={cat_source}）", cat_source != "COLLEGE", brief(body))

    # ---------------- 3) 教研室配置（修复点的关键断言） ----------------
    # 2026-11-19（Phase 223）：T26 集体备课记录是「文件上传」类，已不再挂在线表格，
    # 这里改选 T18-1 教师任课情况（表格类，表号 18-1，字段取自权威 85 表表头）。
    print("\n[3] 教研室配置：选 T18-1 教师任课情况")
    status, body = req("GET", "/archive-forms", room)
    forms = body.get("data") or []
    picked = None
    if isinstance(forms, list):
        picked = next((f for f in forms if str(f.get("form_no")) == "18-1"), None)
        if picked is None:
            picked = next((f for f in forms if str(f.get("form_no")) == "26"), None)
    check("3", "表格目录里找到 T18-1", picked is not None, brief(body))
    if not picked:
        return 1
    form_id = int(picked["id"])
    print(f"     form_id={form_id} form_no={picked.get('form_no')} "
          f"theme_code={picked.get('theme_code')} category_id={picked.get('category_id')}")
    status, body = req(
        "POST",
        f"/maintenance/projects/{archive_id}/config",
        room,
        json_body={"form_ids": [form_id], "member_ids": [], "form_items": []},
    )
    check(
        "3",
        "「全部」类别下可配置任意类别的表格（修复前 400）",
        status == 200 and body.get("code") == 0,
        brief(body),
    )

    # ---------------- 4) 维护项 ----------------
    print("\n[4] 维护项：负责人=教研室主任，表格已挂")
    status, body = req("GET", f"/maintenance/projects/{archive_id}", room)
    row = body.get("data") or {}
    members = row.get("members") if isinstance(row, dict) else None
    owner = None
    if isinstance(members, list):
        owner = next((m for m in members if str(m.get("role")) == "OWNER"), None)
    check("4", "项目有负责人（OWNER）", owner is not None, brief(body))
    status, body = req("GET", "/maintenance/mine?page=1&page_size=100", room)
    mine = items_of(body)
    item = next((x for x in mine if int(x.get("archive_id") or 0) == archive_id), None)
    check("4", "负责人名下生成了本项目的维护项", item is not None, f"{len(mine)} 条 / {brief(body)}")
    if not item:
        return 1
    item_id = int(item["id"])
    print(f"     item_id={item_id} form_id={item.get('form_id')} status={item.get('status')}")

    # ---------------- 5) 填报 ----------------
    print("\n[5] 填报：开始填报 → 保存草稿 → 提交材料")
    status, body = req("POST", f"/maintenance/items/{item_id}/start-fill", room)
    fill = body.get("data") or {}
    instance_id = fill.get("form_instance_id") or fill.get("instance_id")
    check("5", "开始填报（建/取表格实例）", status == 200 and body.get("code") == 0, brief(body))
    if instance_id:
        status, body = req(
            "PUT",
            f"/archive-forms/instances/{instance_id}/draft",
            room,
            json_body={"content": {"课程名称": "档案管理", "学时": "32", "备注": "全流程验证"}},
        )
        check("5", "在线表格保存草稿", status == 200 and body.get("code") == 0, brief(body))
    status, body = req("POST", f"/maintenance/items/{item_id}/submit", room, json_body={"remark": "全流程验证提交"})
    sub = body.get("data") or {}
    check(
        "5",
        "提交材料（维护项 finalized）",
        status == 200 and body.get("code") == 0 and (sub.get("status") == "finalized" if isinstance(sub, dict) else False),
        brief(body),
    )

    # ---------------- 6) 档案提交 → 审核 → 归档 ----------------
    print("\n[6] 档案提交 → 审核 → 归档")
    status, body = req("POST", f"/archives/{archive_id}/submit", room)
    st = (body.get("data") or {}).get("status") if isinstance(body.get("data"), dict) else None
    print(f"     提交后状态={st}  ({status})")
    check("6", "档案进入审核（submitted）或免审归档", st in ("submitted", "archived"), brief(body))
    if st == "submitted":
        status, body = req(
            "POST",
            f"/archives/{archive_id}/review",
            college,
            json_body={"action": "approve"},
        )
        check("6", "学院管理员审核通过", status == 200 and body.get("code") == 0, brief(body))

    # ---------------- 7) 终态 ----------------
    print("\n[7] 终态")
    status, body = req("GET", f"/archives/{archive_id}", college)
    det = body.get("data") or {}
    final_status = det.get("status") if isinstance(det, dict) else None
    final_mode = det.get("archive_mode") if isinstance(det, dict) else None
    check("7", f"档案已归档（实际={final_status}）", final_status == "archived", brief(body))
    check("7", f"模式未被改成仅附件（实际={final_mode}）", final_mode in ("FORM_AND_ATTACHMENT", None), brief(body))
    print(f"\n     本项目：archive_id={archive_id} title={title}")

    # ---------------- 8) 自带清理（保持 243 口径） ----------------
    import os

    if os.environ.get("KEEP_PROJECT") != "1":
        print("\n[8] 清理本次验证项目（保持演示数据 243 份不变）")
        req("POST", f"/maintenance/projects/{archive_id}/cancel", college, json_body={"reason": "全流程验证数据清理"})
        status, body = req("DELETE", f"/maintenance/projects/{archive_id}/record", college)
        print(f"     {archive_id} → 撤销+删除 {status} {brief(body)[:60]}")

    passed = sum(1 for *_, ok, _d in [(r[0], r[1], r[2], r[3]) for r in RESULTS] if ok)
    total = len(RESULTS)
    print(f"\n== 结果：{passed}/{total} 通过 ==")
    for section, name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAIL [{section}] {name} ← {detail[:200]}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())

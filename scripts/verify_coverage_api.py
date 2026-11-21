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
    ("学院管理员（李建国）", "院系管理员"),
    ("计算机应用教研室主任", "030546"),
    ("信息系统教研室主任", "030740"),
    ("学生部门主任", "004008"),
    ("教师（赵峻）", "079052"),
]

# 后端 `page_size` 上限 100（传更大值会被裁到 100 而 `total` 不变），必须翻页取全量，
# 否则「覆盖栏目数」只统计了前 100 条，会算出一个偏小的假数字。
PAGE_SIZE = 100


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
    print(f"{'账号角色':<20}{'可见档案数':>10}{'覆盖栏目数':>12}{'其中未分配':>12}")
    print("-" * 58)
    for label, account in ACCOUNTS:
        token = login(account)
        if not token:
            print(f"{label:<20}{'登录失败':>14}")
            continue
        status, body = _req("GET", f"/archives?page=1&page_size={PAGE_SIZE}", token=token)
        if status != 200:
            print(f"{label:<20}{'查询失败 ' + str(status):>16}")
            continue
        data = body.get("data") or {}
        items = list(data.get("items") or [])
        total = data.get("total", len(items))
        page = 1
        while len(items) < total:
            page += 1
            _st, more = _req(
                "GET", f"/archives?page={page}&page_size={PAGE_SIZE}", token=token
            )
            chunk = ((more.get("data") or {}).get("items")) or []
            if not chunk:
                break
            items.extend(chunk)
        cats = {item.get("category_id") for item in items if item.get("category_id")}
        pool = sum(1 for item in items if item.get("assign_status") == "unassigned")
        print(f"{label:<20}{total:>10}{len(cats):>12}{pool:>12}")

    print()
    print("说明：档案按组织分级隔离 —— 院系保存院系的档案，教研室保存教研室的档案，彼此独立。")
    print("      台账档案（PROJECT 类型，名称以「台账-」开头）共 243 份 = 81 个叶栏目 × 3 个归属")
    print("      （医学信息学系（院系）+ 计算机应用 + 信息系统），每套各覆盖全部 81 个栏目。")
    print("      ⚠️ 学生部门**暂不设置档案**（2026-11-18 用户裁决）：组织与人员保留，")
    print("         但不生成台账 / 维护项 / 年度任务，主任登录后列表为空。")
    print("      院系那 81 份是**院系自己的台账**（归属 = 学院、负责人 = 学院管理员），")
    print("      与教研室台账同形同状态（`assign_status = 'assigned'`），**不是**待认领件、")
    print("      不进公共池，教研室主任看不到也认领不走；筛选用「教研室下拉 → 院系档案」一组。")
    print("      学院层级的「院系级未分配」公共池当前为 **0**（2026-11-18 晚按裁决清退）；")
    print("      `认领到本室` 能力保留，恢复动线见《使用说明》§1.3 末条。")
    print("      教师仍只看本人归档件。")
    print("      教师维护链路 T26 集体备课 / T56 学生奖励演示件已按裁决移除（2026-11-18），")
    print("      教师端维护项只剩 T01/T11/T18-1 三张（9 位教师 × 3 = 27 项待维护）。")
    print("      ⚠️ 数字会随演示动作变（新分配 / 重跑 demo_lesson_plan_flow.py），")
    print("         以上表实时输出为准，不要拿旧文档里的数字对账。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

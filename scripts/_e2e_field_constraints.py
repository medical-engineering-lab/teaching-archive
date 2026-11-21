"""Phase 230 验收：字段约束在**保存接口**上真的拦得住错值。

用例针对表 7 硕士生导师 v1（实例 146，字段 col1..col8）：
  [1] 出生年月填 `1900000000`        → 400，提示必须是 YYYY-MM-DD
  [2] 性别填 `其他`（不在选项里）     → 400
  [3] 起止时间填 `乱写` / `2020/09` / `2020-13` → 400，提示格式
  [4] 毕业生数填 `十余人`             → 400，提示必须是数字
  [5] 全部合法（含 `2026-至今`）      → 200
  [6] 复原为演示数据                  → 200

跑法：
    MSYS_NO_PATHCONV=1 wsl -u root bash -lc \
      "cd /mnt/h/档案 && /opt/tams/venv/bin/python scripts/_e2e_field_constraints.py"
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/mnt/h/档案/scripts")
from _e2e_batch_assign import login, req  # noqa: E402

INSTANCE_ID = 146
OWNER = "079054"  # 邢开原（该档案负责人）

results: list[bool] = []


def row(**over) -> dict:
    base = {
        "col1": "1",
        "col2": "张三",
        "col3": "男",
        "col4": "1990-01-01",
        "col5": "副教授",
        "col6": "博士",
        "col7": "2026-至今",
        "col8": "2",
    }
    base.update(over)
    return base


def save(token: str, rows: list[dict]) -> tuple[int, dict]:
    return req(
        "PUT",
        f"/archive-forms/instances/{INSTANCE_ID}/draft",
        token,
        {"content": {"rows": rows}},
    )


def check(title: str, ok: bool, detail: str) -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {title} → {detail}")


def main() -> None:
    token = login(OWNER)
    print("=" * 78)
    print(f"Phase 230 字段约束验收（表 7 硕士生导师 · 实例 {INSTANCE_ID}）")
    print("=" * 78)

    cases = [
        ("[1] 出生年月 1900000000", row(col4="1900000000"), "日期"),
        ("[2] 性别 其他（不在选项）", row(col3="其他"), "选项"),
        ("[3] 起止时间 乱写", row(col7="乱写"), "格式"),
        ("[3b] 起止时间 2020/09", row(col7="2020/09"), "格式"),
        ("[3c] 起止时间 2020-13（月份越界）", row(col7="2020-13"), "格式"),
        ("[4] 毕业生数 十余人", row(col8="十余人"), "数字"),
    ]
    for title, bad_row, keyword in cases:
        status, body = save(token, [bad_row])
        message = str(body.get("message") or body)
        check(title, status == 400 and keyword in message, f"HTTP {status} · {message[:70]}")

    status, body = save(
        token,
        [row(), row(col1="2", col2="李四", col3="女", col4="1991-12-01", col8=3)],
    )
    check("[5] 全部合法（数字用 int / 字符串都收）", status == 200, f"HTTP {status}")

    # 复原演示数据（原来那条 1900000000 在迁移时已清空，故第二行出生年月留空）
    status, _ = save(
        token,
        [
            row(col8=2),
            row(col1="2", col2="李四", col3="女", col4=None, col5="副教授", col6="博士", col7="2026-至今", col8=2),
        ],
    )
    check("[6] 复原演示数据", status == 200, f"HTTP {status}")

    print("-" * 78)
    passed = sum(results)
    print(f"{passed}/{len(results)} 通过")
    if passed != len(results):
        raise SystemExit(1)


main()

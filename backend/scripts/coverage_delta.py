"""覆盖率前后对比（Phase 118 §1.1：基线冻结 + 每批前后对比）。

用法（在 `backend/` 下跑）：

    .\\.venv\\Scripts\\python.exe -m pytest -q --cov=app --cov-report=json:coverage.json
    .\\.venv\\Scripts\\python.exe scripts/coverage_delta.py coverage.json

读新报告与冻结基线（默认 `tests/coverage_baseline.json`）对比，打印：

- 总量变化（`covered_lines` / `missing_lines` / `percent_covered`）；
- 每个**有变化**的文件（按 `|Δcovered|` 降序）；
- 覆盖率**下降**超过容差的文件标 `⚠`；下降在容差内的标 `~`（见下）。

**已知抖动容差（`JITTER_TOLERANCE = 3`）**：`conversion_engine.py` 含
可选依赖 / 外部二进制分支（LibreOffice、Pillow、PyMuPDF 等，本机未装），
同一测试文件集下实测 `covered` 在 129 ↔ 132 间抖动。`|Δcovered| <= 3` 视为噪声，不报 `⚠`。
理由：**一个会随机报 `⚠` 的门禁，跑几次之后就没人数看了 —— 门禁的第一要求是可信，不是灵敏。**

退出码：总 `covered_lines` **下降** → `1`；持平或上升 → `0`。
（覆盖率是 Phase 118 的**主判据**，但**不作硬门禁** —— 下降只报红，
提示先解释清楚再入库。）

参数：

    coverage.json              新生成的 coverage json 报告路径（必填）
    --baseline <path>          冻结基线路径（默认 tests/coverage_baseline.json）
    --top <N>                  只列变化最大的 N 个文件（默认全部）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = BACKEND / "tests" / "coverage_baseline.json"

# 已知抖动容差：|Δcovered| <= 此值的**下降**不报 ⚠（视为噪声）。
# 来源：`app/services/conversion_engine.py` 含可选依赖 / 外部二进制分支
# （`_find_libreoffice` 的 `shutil.which` / `Path.exists`、`subprocess.run`、
# Pillow、PyMuPDF），本机无 LibreOffice，同一测试文件集下实测 covered 在
# 129 ↔ 132 之间抖动。门禁第一要求是可信，不是灵敏 —— 宁放 3 行噪声，不报假 ⚠。
JITTER_TOLERANCE = 3


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _normalize(raw: dict) -> tuple[dict, dict]:
    """把任意 coverage json 归一成 {totals, files} 两个扁平字典。"""
    totals = raw.get("totals") or {}
    files: dict[str, dict] = {}
    for name, info in (raw.get("files") or {}).items():
        summary = info.get("summary") or {}
        files[name.replace("\\", "/")] = {
            "covered": int(summary.get("covered_lines", 0)),
            "stmts": int(summary.get("num_statements", 0)),
            "missing": int(summary.get("missing_lines", 0)),
            "pct": round(float(summary.get("percent_covered", 0.0)), 1),
        }
    return totals, files


def _fmt_delta(value: int) -> str:
    return f"{value:+d}" if value else "0"


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in {"-h", "--help"}:
        print(__doc__)
        return 2

    new_path = Path(argv[1])
    baseline_path = DEFAULT_BASELINE
    top: int | None = None
    rest = argv[2:]
    index = 0
    while index < len(rest):
        if rest[index] == "--baseline" and index + 1 < len(rest):
            baseline_path = Path(rest[index + 1])
            index += 2
        elif rest[index] == "--top" and index + 1 < len(rest):
            top = int(rest[index + 1])
            index += 2
        else:
            print(f"未知参数：{rest[index]}")
            return 2

    if not new_path.exists():
        print(f"找不到新报告：{new_path}")
        return 2
    if not baseline_path.exists():
        print(f"找不到冻结基线：{baseline_path}")
        return 2

    base = _load(baseline_path)
    new_totals, new_files = _normalize(_load(new_path))
    base_totals = base["totals"]
    base_files: dict[str, dict] = base["files"]

    print(f"基线：{baseline_path}（冻结于 {base.get('frozen_at', '?')}）")
    print(f"新报告：{new_path}")
    print()
    print("== 总量 ==")
    d_covered = int(new_totals.get("covered_lines", 0)) - int(base_totals["covered_lines"])
    d_missing = int(new_totals.get("missing_lines", 0)) - int(base_totals["missing_lines"])
    d_pct = round(float(new_totals.get("percent_covered", 0.0)) - float(base_totals["percent_covered"]), 2)
    print(
        f"  covered {base_totals['covered_lines']} → {new_totals.get('covered_lines', 0)} ({_fmt_delta(d_covered)})"
    )
    print(
        f"  missing {base_totals['missing_lines']} → {new_totals.get('missing_lines', 0)} ({_fmt_delta(d_missing)})"
    )
    print(f"  pct     {round(float(base_totals['percent_covered']), 2)}% → {round(float(new_totals.get('percent_covered', 0.0)), 2)}% ({d_pct:+.2f})")
    print()

    rows = []
    for name in sorted(set(base_files) | set(new_files)):
        before = base_files.get(name)
        after = new_files.get(name)
        b_cov = before["covered"] if before else 0
        a_cov = after["covered"] if after else 0
        b_miss = before["missing"] if before else 0
        a_miss = after["missing"] if after else 0
        if b_cov == a_cov and b_miss == a_miss and before and after:
            continue
        rows.append((a_cov - b_cov, name, b_cov, a_cov, b_miss, a_miss, after["pct"] if after else 0.0))
    rows.sort(key=lambda row: (-abs(row[0]), row[1]))

    print(f"== 有变化的文件（{len(rows)} 个）==")
    if not rows:
        print("  （无变化）")
    tolerated: list[tuple[int, str]] = []
    for delta, name, b_cov, a_cov, b_miss, a_miss, pct in rows[:top]:
        if delta < -JITTER_TOLERANCE:
            flag = "⚠"
        elif delta < 0:
            flag = "~"  # 下降但在抖动容差内
            tolerated.append((delta, name))
        else:
            flag = " "
        print(f"  {flag} Δcovered {_fmt_delta(delta):>5}  {b_cov}→{a_cov}  missing {b_miss}→{a_miss}  {pct:>5}%  {name}")
    if tolerated:
        print()
        print(f"  ~ = 下降在抖动容差内（|Δ| <= {JITTER_TOLERANCE}，不告警）：")
        for delta, name in tolerated:
            print(f"      {_fmt_delta(delta)}  {name}")

    decreased = d_covered < 0
    print()
    print("结论：" + ("⚠ 总覆盖下降，请先解释原因再入库。" if decreased else "总覆盖未下降。"))
    return 1 if decreased else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

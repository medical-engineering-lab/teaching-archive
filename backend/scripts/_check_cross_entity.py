#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""跨实体副作用检查：校验 `# cross-entity:` 标记的**格式**、**位置**与 **DR 绑定**。

**零依赖**（只用标准库），**只读**，不改任何文件。

## 它做什么、不做什么

- 做：扫描源码里的 `# cross-entity:` 标记，逐条校验三件事（见下），并输出**标记数量**。
- **不做**：把「未标记的跨实体写入」找出来。跨文件、跨函数的写入链
  （`service_a.delete_x()` 里顺手扣了 `service_b` 的东西）机器判不准，硬做会滚成一个
  静态分析器。**「找出来」靠人**（写代码的人顺手标一行）。
  工具的价值是让**已经标了的那份清单始终可信、可数、可拦** —— 而不是假装能枚举全量。
- **阶段二（半自动 AST 分析）永久不做**（2026-10-13 v3 §0.1）：实测全 `app/services` 层
  **只有 3 个函数**对 ≥2 个模型有写操作 —— **规模不支持**再上分析器。
  （v1 → v2 → v3 两次收窄的落点：**先留记忆 → 再让记忆可检索 → 最后才谈自动化**。）

## 三类校验

1. **格式**：`# cross-entity: <被改动的实体>（须显式确认，见 DR-NNN）`
   —— 必须解析出「实体描述」+「DR 编号」，且必须是**独立注释行**。
2. **紧邻写语句**：标记下面（跳过空行 / 连续注释，最多 `--max-gap` 行）必须紧跟一条
   **写语句**（赋值，或一次调用）。用于拦住「悬空注释」——标了但下面是个 `if` / `return` /
   函数到此结束。
3. **引用的 DR 必须存在**：`DR-NNN` 必须有 `--decisions` 目录下对应的 `DR-NNN-*.md`
   —— 没落库的 DR = 悬空引用，标记等于散文。

## 观察指标：标记数量

    ≤ 10    正常（跨实体、且需要裁决的写入本来就少）
    ≥ 100   说明「跨实体写入」已遍地都是 → 该**独立评估**（另开一轮，不是加标记能解决的）

## 用法

    python scripts/_check_cross_entity.py                 # 文本报告
    python scripts/_check_cross_entity.py --json          # JSON（给 CI / 测试用）
    python scripts/_check_cross_entity.py --root app      # 指定扫描根
    python scripts/_check_cross_entity.py --decisions ../docs/decisions

## 退出码

    0  全部标记合法
    1  有标记格式错 / 悬空 / 未紧跟写语句
    2  用法错误（路径不存在等）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# `backend/scripts/_check_cross_entity.py` → backend / repo根
BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
DEFAULT_ROOT = BACKEND / "app"
DEFAULT_DECISIONS = REPO / "docs" / "decisions"

# 标记本体：`# cross-entity: <实体>（须显式确认，见 DR-NNN）`
MARKER_RE = re.compile(r"^\s*#\s*cross-entity:\s*(?P<body>.*)$")
BODY_RE = re.compile(r"^(?P<entity>.+?)（须显式确认，见\s*(?P<dr>DR-\d{3})）\s*$")
DR_RE = re.compile(r"^DR-\d{3}")

# 「写语句」：赋值（排除 == / != / <= / >= / += 等复合号）或一次调用。
_ASSIGN_RE = re.compile(r"^[^=<>!+\-*/%|&^]*=(?!=)")
_CALL_RE = re.compile(r"[A-Za-z_)\]]\s*\(")


def _is_writeish(line: str) -> bool:
    body = line.strip()
    if not body or body.startswith("#"):
        return False
    if _ASSIGN_RE.match(body):
        return True
    return bool(_CALL_RE.search(body))


def _iter_py(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".venv", "node_modules"}]
        for name in filenames:
            if name.endswith(".py"):
                out.append(Path(dirpath) / name)
    return sorted(out)


def _check_file(path: Path, *, max_gap: int) -> list[dict[str, object]]:
    """返回该文件里每条标记的校验结果。"""
    results: list[dict[str, object]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:  # pragma: no cover - 读不到就报出来
        return [{"line": 0, "dr": None, "entity": None, "reason": f"读取失败：{exc}"}]

    for index, raw in enumerate(lines):
        m = MARKER_RE.match(raw)
        if m is None:
            continue
        body = m.group("body").strip()
        entry: dict[str, object] = {"line": index + 1, "dr": None, "entity": None, "reason": None}

        b = BODY_RE.match(body)
        if b is None:
            entry["reason"] = (
                "格式不符：应为 `# cross-entity: <被改动的实体>（须显式确认，见 DR-NNN）`"
            )
            results.append(entry)
            continue
        entry["entity"] = b.group("entity")
        entry["dr"] = b.group("dr")

        # 校验 2：紧邻写语句
        indent = len(raw) - len(raw.lstrip())
        gap = 0
        found: str | None = None
        for follow in lines[index + 1 :]:
            stripped = follow.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                gap += 1
                if gap > max_gap:
                    break
                continue
            found = follow
            break
        if found is None:
            entry["reason"] = "悬空：标记之后（跳过注释）没有写语句"
        else:
            found_indent = len(found) - len(found.lstrip())
            if found_indent < indent:
                entry["reason"] = "缩进不符：标记下方语句比标记本身更浅，疑似悬空注释"
            elif not _is_writeish(found):
                entry["reason"] = (
                    f"未紧跟写语句：下一行是 `{found.strip()[:48]}`（不是赋值 / 调用）"
                )
        results.append(entry)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验 `# cross-entity:` 标记的格式 / 位置 / DR 绑定。"
    )
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="扫描根（默认 backend/app）")
    parser.add_argument(
        "--decisions", default=str(DEFAULT_DECISIONS), help="Decision Record 目录"
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--max-gap", type=int, default=3, help="标记与其写语句之间允许的注释/空行数（默认 3）"
    )
    args = parser.parse_args(argv)

    root = Path(args.root)
    decisions = Path(args.decisions)
    if not root.exists():
        print(f"扫描根不存在：{root}", file=sys.stderr)
        return 2
    if not decisions.exists():
        print(f"Decision Record 目录不存在：{decisions}", file=sys.stderr)
        return 2

    dr_files = {
        p.name[:6] for p in decisions.glob("DR-*.md") if DR_RE.match(p.name)
    }

    markers: list[dict[str, object]] = []
    for path in _iter_py(root):
        for r in _check_file(path, max_gap=args.max_gap):
            r["file"] = str(path).replace(os.sep, "/")
            # 校验 3：引用的 DR 必须存在
            dr = r.get("dr")
            if r["reason"] is None and isinstance(dr, str) and dr not in dr_files:
                r["reason"] = f"悬空 DR：{dr} 在 {decisions} 下没有对应的 DR-*.md"
            markers.append(r)

    violations = [m for m in markers if m["reason"]]
    ok = not violations

    if args.json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "marker_count": len(markers),
                    "root": str(root).replace(os.sep, "/"),
                    "decisions_dir": str(decisions).replace(os.sep, "/"),
                    "dr_files": sorted(dr_files),
                    "markers": markers,
                    "violations": violations,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if ok else 1

    print(f"扫描根：{root}；Decision Record：{decisions}")
    print(f"标记数量：{len(markers)}")
    if len(markers) >= 100:
        print("  ⚠ 标记数 ≥ 100 —— 跨实体写入已遍地都是，该独立评估，不是加标记能解决的。")
    for m in markers:
        flag = "OK " if not m["reason"] else "BAD"
        head = f"{flag} {m['file']}:{m['line']}  [{m['dr']}] {m['entity']}"
        print(head)
        if m["reason"]:
            print(f"      → {m['reason']}")
    print()
    if ok:
        print("结论：全部标记合法。")
    else:
        print(f"结论：{len(violations)} 条标记不合法（见上）。")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

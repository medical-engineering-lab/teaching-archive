#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DR 守卫测试锚点校验：DR 里写的 `*.py::test_name` 必须真实存在。

**零依赖**（只用标准库），**只读**，不改任何文件。

## 为什么需要它（反向校验）

`_check_cross_entity.py` 只做了**单向**校验：代码引用的 DR 必须落库。
**反向**没人管 —— 每条 DR 末尾写着

    守卫测试：backend/tests/test_phase99_...py::test_xxx

那个用例被**删 / 改名 / 文件被拆**，没人发现 → DR 会慢慢变成「指向虚空的散文」，
而它长得像有守卫。（同构问题实录：交办里写「结论见交办」而那处没有结论。）

## 解析规则

1. **全锚点（后端）**：`<路径>.py::test_name`（如 `backend/tests/test_x.py::test_y`）——
   同时记住该文件，供后续裸锚点沿用。
1b. **全锚点（前端 spec，2026-10-14 补）**：`<路径>.spec.ts::<标题子串>`
   （如 `frontend/src/utils/x.spec.ts::连续 5 次往返`）—— vitest 用例标题是**中文散文**、
   不是标识符，故锚点取**标题的子串**，校验方式是「存在某个 `it(...)` / `test(...)`
   的标题**包含**该子串」。**不要**给前端锚点用裸锚点写法（见第 2 条只认标识符）。
2. **裸锚点**：`` `::test_name` ``（反引号包裹）—— 归到同一 DR 里**最近一次**出现的文件。
3. **散文引用不算锚点**：不带 `::` 的纯用例名（如「原测试 test_x docstring 里那句」）不校验。
4. **已被取代的锚点跳过**：匹配行**或其下一行**若同时含「已被」与「取代」
   （如 DR-003 裁决前的旧锚点就地标注「已被裁决补记① 取代」—— 标注常换行跟在锚点后），
   该行锚点不校验 —— 但**取代方（补记）必须提供新锚点**。
   约定：取代标注必须紧跟被取代的锚点（同行或下一行），别隔着正文。

## 校验

- 文件存在（相对 repo 根；也兼容省略 `backend/` 前缀的写法）；
- `.py`：文件内存在 `def test_name` / `async def test_name`；
- `.ts` / `.tsx`：文件内存在某个 `it(...)` / `test(...)` **标题包含**该锚点子串。

## 用法

    python scripts/_check_dr_anchors.py                 # 文本报告
    python scripts/_check_dr_anchors.py --json          # JSON（给 CI / 测试用）
    python scripts/_check_dr_anchors.py --decisions ../docs/decisions

## 退出码

    0  全部锚点可达
    1  有悬空锚点（文件不存在 / 用例不存在）
    2  用法错误（路径不存在等）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# `backend/scripts/_check_dr_anchors.py` → backend / repo 根
BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
DEFAULT_DECISIONS = REPO / "docs" / "decisions"
DR_RE = re.compile(r"^DR-\d{3}")

# 全锚点（后端）：`backend/tests/test_x.py::test_y`（路径里至少带 .py）
FULL_PY_RE = re.compile(
    r"(?P<path>(?:[\w\-.]+/)*[\w\-.]+\.py)::(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
)
# 全锚点（前端 spec）：`frontend/src/x.spec.ts::连续 5 次往返`
# `::` 后是 `it()` 标题的**子串**（标题是中文散文，故不约束为标识符；终止于反引号 / 行尾）
FULL_TS_RE = re.compile(r"(?P<path>(?:[\w\-.]+/)*[\w\-.]+\.tsx?)::(?P<name>[^`\n]+)")
# 前端 spec 的用例标题：`it('…')` / `it("…")` / `test(`…`)`
TS_TITLE_RE = re.compile(r"""(?:it|test)\s*\(\s*(?:'([^']*)'|"([^"]*)"|`([^`]*)`)""")
# 裸锚点：`::test_y`（反引号紧跟，避免误伤普通冒号）
BARE_RE = re.compile(r"`::(?P<name>[A-Za-z_][A-Za-z0-9_]*)`")
# 已被取代标记：行内同时出现「已被」「取代」→ 跳过该行锚点
SUPERSEDE_HINTS = ("已被", "取代")


def _def_exists(test_file: Path, name: str) -> bool:
    try:
        text = test_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if test_file.suffix == ".py":
        return re.search(rf"^(?:async\s+)?def\s+{re.escape(name)}\s*\(", text, re.M) is not None
    # `.ts` / `.tsx`（vitest spec）：锚点是 `it()` 标题的子串
    for match in TS_TITLE_RE.finditer(text):
        title = next((group for group in match.groups() if group is not None), "")
        if name in title:
            return True
    return False


def _resolve(repo: Path, rel: str) -> Path | None:
    """锚点路径解析：相对 repo 根；兼容省略 `backend/` 前缀。"""
    for cand in (repo / rel, repo / "backend" / rel):
        if cand.is_file():
            return cand
    return None


def check_dr_file(dr_path: Path, repo: Path) -> tuple[list[dict[str, object]], str | None]:
    """返回（锚点校验结果列表, 首个解析错误）。"""
    try:
        lines = dr_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return [], f"读取失败：{exc}"

    results: list[dict[str, object]] = []
    last_rel: str | None = None  # 裸锚点沿用的「最近一次文件」
    superseded_lines = {
        i for i, raw in enumerate(lines) if all(h in raw for h in SUPERSEDE_HINTS)
    }
    for lineno, raw in enumerate(lines, start=1):
        # 本行或下一行带「已被 … 取代」→ 该行锚点视为已被补记取代，跳过
        superseded = lineno - 1 in superseded_lines or lineno in superseded_lines
        for m in FULL_PY_RE.finditer(raw):
            rel = m.group("path")
            last_rel = rel
            if superseded:
                continue
            results.append(_verify(repo, rel, m.group("name"), lineno, superseded=False))
        for m in FULL_TS_RE.finditer(raw):
            rel = m.group("path")
            last_rel = rel
            if superseded:
                continue
            results.append(_verify(repo, rel, m.group("name").strip(), lineno, superseded=False))
        if superseded:
            continue
        for m in BARE_RE.finditer(raw):
            if last_rel is None:
                results.append(
                    {
                        "dr": dr_path.name,
                        "line": lineno,
                        "anchor": f"::{m.group('name')}",
                        "reason": "裸锚点之前没有出现过任何 `*.py::name` 全锚点，归属不明",
                    }
                )
                continue
            results.append(_verify(repo, last_rel, m.group("name"), lineno, superseded=False))
    return results, None


def _verify(repo: Path, rel: str, name: str, lineno: int, *, superseded: bool) -> dict[str, object]:
    entry: dict[str, object] = {
        "dr": None,
        "line": lineno,
        "anchor": f"{rel}::{name}",
        "reason": None,
    }
    if superseded:  # pragma: no cover - 调用方已过滤，防御性保留
        return entry
    resolved = _resolve(repo, rel)
    if resolved is None:
        entry["reason"] = f"悬空锚点：文件不存在（{rel}）"
        return entry
    if not _def_exists(resolved, name):
        entry["reason"] = f"悬空锚点：用例不存在（{resolved.name} 里找不到 def {name}）"
    return entry


def collect(decisions: Path, repo: Path) -> tuple[list[dict[str, object]], list[str]]:
    anchors: list[dict[str, object]] = []
    errors: list[str] = []
    for dr_path in sorted(decisions.glob("DR-*.md")):
        if not DR_RE.match(dr_path.name):
            continue
        results, err = check_dr_file(dr_path, repo)
        if err:
            errors.append(f"{dr_path.name}: {err}")
            continue
        for r in results:
            r["dr"] = dr_path.name
        anchors.extend(results)
    return anchors, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验 docs/decisions/DR-*.md 的「守卫测试」锚点（文件与用例必须真实存在）。"
    )
    parser.add_argument("--decisions", default=str(DEFAULT_DECISIONS), help="Decision Record 目录")
    parser.add_argument("--repo", default=str(REPO), help="仓库根（锚点相对路径的基准）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    decisions = Path(args.decisions)
    repo = Path(args.repo)
    if not decisions.exists():
        print(f"Decision Record 目录不存在：{decisions}", file=sys.stderr)
        return 2

    anchors, errors = collect(decisions, repo)
    violations = [a for a in anchors if a["reason"]]
    ok = not violations and not errors

    if args.json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "anchor_count": len(anchors),
                    "dr_count": len({a["dr"] for a in anchors}),
                    "decisions_dir": str(decisions).replace("\\", "/"),
                    "repo_root": str(repo).replace("\\", "/"),
                    "anchors": anchors,
                    "errors": errors,
                    "violations": violations,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if ok else 1

    print(f"Decision Record：{decisions}；仓库根：{repo}")
    print(f"锚点数量：{len(anchors)}（来自 {len({a['dr'] for a in anchors})} 条 DR）")
    for e in errors:
        print(f"BAD  {e}")
    for a in anchors:
        flag = "OK " if not a["reason"] else "BAD"
        print(f"{flag} [{a['dr']}:{a['line']}] {a['anchor']}")
        if a["reason"]:
            print(f"      → {a['reason']}")
    print()
    if ok:
        print("结论：全部守卫测试锚点可达。")
    else:
        print(f"结论：{len(violations) + len(errors)} 条锚点不合法（见上）。")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

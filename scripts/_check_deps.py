#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""结构检查：量出 app 内的 import 环、层级违规与延迟导入清单。

**零依赖**（只用标准库 `ast`），**只读**，不改任何文件。

## 为什么要两套图

- **顶层图**：只算模块顶层的 `import` / `from ... import`。它决定 `import` 会不会炸
  —— 真环会在这里现形。
- **完整图**：再把**函数体内的延迟导入**也算上。它才是「真实耦合」。
  「顶层干净、完整图有环」= 环被延迟导入掩盖了，这才是要还的债。

2026-10-13 实测（`backend/app`，131 个模块）：顶层图 **643 边 / 0 环**；
完整图 **983 边 / 2 环** —— 一个 10 节点 services 环，一个 2 节点 core↔repositories 环。

## 用法

    python scripts/_check_deps.py                 # 文本报告
    python scripts/_check_deps.py --json          # JSON（给 CI / 测试用）
    python scripts/_check_deps.py --root backend/app
    python scripts/_check_deps.py --edges         # 额外打印全部环内边

## 退出码

    0  顶层环为 0，且层级违规未超基线
    1  出现顶层环，或层级违规超出基线
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import os
import sys

# ---- 基线（2026-10-13 实测冻结；改动后请同步 docs/roadmap-110-117.md §4）----
BASELINE = {
    # 完整图允许的环组数上限（目标：逐步降到只剩 core↔repositories 那一个）
    "full_cycle_groups": 2,
    # 允许的最大环规模（当前是那个 10 节点 services 环）
    "full_cycle_max_size": 10,
    # 层级违规：**允许**存在的（冻结清单）。发现新条目即视为回归。
    "layer_violations": [],
}

# 架构不变量：**低层**模块的顶层 import **不得**指向**高层**模块。
#
# 为什么只分两层：`app.core` 顶层 import `app.models`（`Base` / `enums`）与
# `app.repositories.identity_repository`（`auth` 要装 principal）是**有意**的 ——
# 它们同属「内层」，互相依赖不构成环问题。真正要防的是**内层反向依赖外层**
# （`core` / `models` / `repositories` / `schemas` 去顶层 import `services` / `api` / `workers`）。
TIER_LOW = ("app.core", "app.models", "app.repositories", "app.schemas")
TIER_HIGH = ("app.services", "app.api", "app.workers")


def _tier(mod: str) -> str | None:
    for p in TIER_HIGH:
        if mod == p or mod.startswith(p + "."):
            return "high"
    for p in TIER_LOW:
        if mod == p or mod.startswith(p + "."):
            return "low"
    return None


def _modname(root: str, path: str) -> str:
    rel = os.path.relpath(path, os.path.dirname(root)).replace(os.sep, "/")
    if rel.endswith(".py"):
        rel = rel[:-3]
    if rel.endswith("/__init__"):
        rel = rel[: -len("/__init__")]
    return rel.replace("/", ".")


def _targets(node: ast.AST, mod: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    assert isinstance(node, ast.ImportFrom)
    if node.level and node.level > 0:
        base = ".".join(mod.split(".")[: -node.level])
        head = base + ("." + node.module if node.module else "")
    else:
        head = node.module or ""
    return [head] + [head + "." + a.name for a in node.names]


def analyze(root: str = "backend/app") -> dict:
    files = []
    for dp, _dn, fn in os.walk(root):
        if "__pycache__" in dp:
            continue
        files.extend(os.path.join(dp, f) for f in fn if f.endswith(".py"))
    mods = {_modname(root, p): p for p in files}

    top: dict[str, set[str]] = collections.defaultdict(set)
    full: dict[str, set[str]] = collections.defaultdict(set)
    top_edges: list[tuple[str, str, int]] = []
    def_edges: list[tuple[str, str, int]] = []
    syntax_errors: list[str] = []

    for m, p in mods.items():
        try:
            tree = ast.parse(open(p, encoding="utf-8").read(), filename=p)
        except SyntaxError as e:  # pragma: no cover
            syntax_errors.append("%s: %s" % (p, e))
            continue
        top_level = {id(n) for n in tree.body}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            is_top = id(node) in top_level
            for c in _targets(node, m):
                if c in mods and c != m:
                    full[m].add(c)
                    if is_top:
                        top[m].add(c)
                        top_edges.append((m, c, node.lineno))
                    else:
                        def_edges.append((m, c, node.lineno))

    top_cycles = _scc(top)
    full_cycles = _scc(full)

    violations = []
    for a, b, ln in top_edges:
        if _tier(a) == "low" and _tier(b) == "high":
            violations.append({"from": a, "to": b, "line": ln})

    return {
        "root": root.replace(os.sep, "/"),
        "module_count": len(mods),
        "top_edges": len(top_edges),
        "deferred_edges": len(def_edges),
        "top_cycles": [sorted(c) for c in top_cycles],
        "full_cycles": [sorted(c) for c in full_cycles],
        "layer_violations": sorted(violations, key=lambda v: (v["from"], v["line"])),
        "deferred_service_pairs": sorted({(a, b) for a, b, _ in def_edges
                                          if ".services." in a and ".services." in b}),
        "syntax_errors": syntax_errors,
    }


def _scc(graph: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan（迭代版）：返回规模 > 1 的强连通分量。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = [0]
    for root in graph:
        if root in index:
            continue
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on.add(root)
        work = [(root, iter(sorted(graph.get(root, ()))))]
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph.get(w, ())))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                pv = work[-1][0]
                low[pv] = min(low[pv], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    out.append(comp)
    return out


def verdict(r: dict) -> tuple[bool, list[str]]:
    reasons = []
    if r["top_cycles"]:
        reasons.append("顶层 import 图出现 %d 组环（必须为 0）" % len(r["top_cycles"]))
    if r["syntax_errors"]:
        reasons.append("有 %d 个文件语法解析失败" % len(r["syntax_errors"]))
    got = len(r["full_cycles"])
    if got > BASELINE["full_cycle_groups"]:
        reasons.append("完整图环组数 %d > 基线 %d" % (got, BASELINE["full_cycle_groups"]))
    biggest = max((len(c) for c in r["full_cycles"]), default=0)
    if biggest > BASELINE["full_cycle_max_size"]:
        reasons.append("最大环 %d 节点 > 基线 %d" % (biggest, BASELINE["full_cycle_max_size"]))
    frozen = {(v["from"], v["to"]) for v in BASELINE["layer_violations"]}
    now = {(v["from"], v["to"]) for v in r["layer_violations"]}
    for pair in sorted(now - frozen):
        reasons.append("新增层级违规：%s -> %s" % pair)
    return (not reasons), reasons


def report(r: dict, show_edges: bool = False) -> str:
    L = []
    L.append("root = %s  模块数 = %d" % (r["root"], r["module_count"]))
    L.append("顶层静态 import 边 = %d    函数内延迟 import 边 = %d" % (r["top_edges"], r["deferred_edges"]))
    L.append("")
    L.append("顶层图环组数 = %d   （必须为 0）" % len(r["top_cycles"]))
    for c in r["top_cycles"]:
        L.append("   %s" % c)
    L.append("完整图环组数 = %d   （基线 %d）" % (len(r["full_cycles"]), BASELINE["full_cycle_groups"]))
    for c in sorted(r["full_cycles"], key=lambda x: -len(x)):
        L.append("   [%d] %s" % (len(c), c))
    L.append("")
    L.append("层级违规 = %d" % len(r["layer_violations"]))
    for v in r["layer_violations"]:
        L.append("   %s:%d  %s -> %s" % ("", v["line"], v["from"], v["to"]))
    L.append("")
    L.append("services 内部的延迟导入边 = %d" % len(r["deferred_service_pairs"]))
    if show_edges:
        for a, b in r["deferred_service_pairs"]:
            L.append("   %s -> %s" % (a, b))
    if r["syntax_errors"]:
        L.append("")
        L.append("语法错误：")
        L.extend("   " + e for e in r["syntax_errors"])
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="TAMS 结构检查（只读 · 零依赖）")
    ap.add_argument("--root", default=os.path.join("backend", "app"))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--edges", action="store_true", help="打印环内/延迟边的明细")
    args = ap.parse_args(argv)

    r = analyze(args.root)
    ok, reasons = verdict(r)
    if args.json:
        print(json.dumps({"ok": ok, "reasons": reasons, **r}, ensure_ascii=False, indent=2))
    else:
        print(report(r, show_edges=args.edges))
        print()
        print("结论：%s" % ("通过" if ok else "不通过"))
        for x in reasons:
            print("  - " + x)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

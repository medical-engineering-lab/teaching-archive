# -*- coding: utf-8 -*-
"""Phase 112a：`scripts/_check_deps.py` 的自检。

两道题：
  1. **活体不变量** —— 真实代码上顶层 import 图必须 0 环、层级违规 0。
  2. **合成反例** —— 造一个真环，工具必须**量到**并判不通过。
     （没有第 2 条，第 1 条可能是「工具坏了所以恒通过」。）
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "_check_deps.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO),
    )


def _data(*args: str) -> dict:
    r = _run("--json", *args)
    assert r.stdout.strip(), "工具没有输出：%s" % r.stderr
    return json.loads(r.stdout)


def test_顶层import图必须零环() -> None:
    r = _run("--json")
    assert r.returncode == 0, "结构检查未通过：\n%s" % r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is True, d["reasons"]
    assert d["top_cycles"] == []
    assert d["syntax_errors"] == []
    assert d["layer_violations"] == []


def test_工具确实量到了模块() -> None:
    d = _data()
    # 防止「路径写错→解析 0 个模块→恒通过」
    assert d["module_count"] > 100, d["module_count"]
    assert d["top_edges"] > 100, d["top_edges"]
    assert d["deferred_edges"] > 100, d["deferred_edges"]


def test_合成环必须被量到(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("from pkg import b\n", encoding="utf-8")
    (pkg / "b.py").write_text("from pkg import a\n", encoding="utf-8")

    r = _run("--json", "--root", str(pkg))
    assert r.returncode == 1, "有顶层环却没判不通过：\n%s" % r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is False
    assert ["pkg.a", "pkg.b"] in d["top_cycles"]


def test_合成_低层import高层_必须被量到(tmp_path: Path) -> None:
    root = tmp_path / "app"
    (root / "core").mkdir(parents=True)
    (root / "services").mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "__init__.py").write_text("", encoding="utf-8")
    (root / "services" / "__init__.py").write_text("", encoding="utf-8")
    (root / "services" / "s.py").write_text("x = 1\n", encoding="utf-8")
    (root / "core" / "c.py").write_text("from app.services import s\n", encoding="utf-8")

    r = _run("--json", "--root", str(root))
    assert r.returncode == 1, r.stdout
    d = json.loads(r.stdout)
    assert {"from": "app.core.c", "to": "app.services.s", "line": 1} in d["layer_violations"]

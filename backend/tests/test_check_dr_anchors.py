# -*- coding: utf-8 -*-
"""DR 守卫锚点校验：`scripts/_check_dr_anchors.py` 的自检。

四道题：

1. **活体不变量** —— 真实 DR 的锚点必须全部可达，且数量在观察区间内。
2. **工具确实解析到了锚点** —— 防止「路径写错 → 解析 0 条 → 恒通过」。
3. **合成反例** —— 悬空锚点（文件不存在 / 用例不存在）工具必须**逐类**判不通过。
   （没有这一组，第 1 条可能是「工具坏了所以恒通过」。）
4. **合成正例 + 取代豁免** —— 可达锚点必须通过；标注「已被 … 取代」的旧锚点跳过，
   裸 `::name` 归到最近一次出现的文件。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "_check_dr_anchors.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=str(BACKEND),
    )


def _data(*args: str) -> dict:
    r = _run("--json", *args)
    assert r.stdout.strip(), "工具没有输出：%s" % r.stderr
    return json.loads(r.stdout)


def _make_dr(tmp_path: Path, text: str, name: str = "DR-901-synthetic.md") -> Path:
    d = tmp_path / "decisions"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return d


def test_真实DR的锚点全部可达() -> None:
    r = _run("--json")
    assert r.returncode == 0, "DR 守卫锚点校验未通过：\n%s" % r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is True, d["violations"]


def test_工具确实解析到了锚点() -> None:
    """防止「解析 0 条 → 恒通过」。当前 4 条 DR、10 个锚点（见 docs/decisions/README.md §6）。"""
    d = _data()
    assert d["dr_count"] >= 4, d
    assert d["anchor_count"] >= 10, "锚点数异常偏少，解析可能坏了"


def test_合成_文件不存在必须被拒(tmp_path: Path) -> None:
    d = _make_dr(
        tmp_path,
        "- 守卫测试：`backend/tests/test_no_such_file_xyz.py::test_a`\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 1, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is False
    assert "文件不存在" in out["violations"][0]["reason"]


def test_合成_用例不存在必须被拒(tmp_path: Path) -> None:
    tests = tmp_path / "backend" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_real.py").write_text(
        "async def test_other() -> None:\n    ...\n", encoding="utf-8"
    )
    d = _make_dr(
        tmp_path,
        "- 守卫测试：`backend/tests/test_real.py::test_missing_case`\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 1, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is False
    assert "用例不存在" in out["violations"][0]["reason"]


def test_合成_可达锚点必须通过(tmp_path: Path) -> None:
    tests = tmp_path / "backend" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_real.py").write_text(
        "async def test_ok() -> None:\n    ...\n\ndef test_ok2():\n    ...\n",
        encoding="utf-8",
    )
    d = _make_dr(
        tmp_path,
        "- 守卫测试：`backend/tests/test_real.py::test_ok`（配套：`::test_ok2`）\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is True, out["violations"]
    assert out["anchor_count"] == 2  # 全锚点 + 裸锚点都归到同一文件


def test_合成_已被取代的旧锚点跳过(tmp_path: Path) -> None:
    """标注「已被 … 取代」的悬空锚点跳过（取代方另提供新锚点）—— 同行与下一行两种写法。"""
    tests = tmp_path / "backend" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_real.py").write_text(
        "def test_new_guard() -> None:\n    ...\n", encoding="utf-8"
    )
    text = (
        "- 守卫测试：`backend/tests/test_old.py::test_old_case`\n"
        "  （已被裁决补记① 取代：更名为 test_new_guard）。\n"
        "  另见 `::test_gone_case`（已被裁决补记② 取代：该用例删除）与"
        " `::test_new_guard`（有效）。\n"
        "- 新守卫：`backend/tests/test_real.py::test_new_guard`\n"
    )
    d = _make_dr(tmp_path, text)
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is True, out["violations"]


def test_合成_散文引用不算锚点(tmp_path: Path) -> None:
    """不带 `::` 的纯用例名（历史证据 / 散文）不校验 —— 否则历史标注会误报。"""
    d = _make_dr(
        tmp_path,
        "- **删除的自造依据**：原测试 test_removed_case docstring 里那句「属调用方契约」。\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["anchor_count"] == 0


def test_合成_前端spec锚点可达必须通过(tmp_path: Path) -> None:
    """前端 vitest 锚点 = `it()` 标题的**子串**（标题是中文散文，不是标识符）。"""
    spec = tmp_path / "frontend" / "src" / "utils"
    spec.mkdir(parents=True)
    (spec / "demo.spec.ts").write_text(
        "import { it } from 'vitest'\n"
        "it('【硬】连续 5 次往返：第 1 次输出 == 第 2 次', () => {})\n"
        "it('其它用例', () => {})\n",
        encoding="utf-8",
    )
    d = _make_dr(
        tmp_path,
        "- 守卫测试：`frontend/src/utils/demo.spec.ts::连续 5 次往返`\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is True, out["violations"]
    assert out["anchor_count"] == 1


def test_合成_前端spec标题对不上必须被拒(tmp_path: Path) -> None:
    """子串必须真的落在某个 `it()` 标题里 —— 写在注释 / 变量名里的不算。"""
    spec = tmp_path / "frontend" / "src" / "utils"
    spec.mkdir(parents=True)
    (spec / "demo.spec.ts").write_text(
        "import { it } from 'vitest'\n"
        "// 曾经有个用例叫 已删除的用例\n"
        "const 已删除的用例 = 1\n"
        "it('别的用例', () => {})\n",
        encoding="utf-8",
    )
    d = _make_dr(
        tmp_path,
        "- 守卫测试：`frontend/src/utils/demo.spec.ts::已删除的用例`\n",
    )
    r = _run("--json", "--decisions", str(d), "--repo", str(tmp_path))
    assert r.returncode == 1, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is False
    assert "用例不存在" in out["violations"][0]["reason"]

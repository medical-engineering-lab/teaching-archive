# -*- coding: utf-8 -*-
"""交叉实体标记机制：`scripts/_check_cross_entity.py` 的自检。

四道题：

1. **活体不变量** —— 真实代码上的标记必须全部合法，且数量在观察区间内（≤ 10）。
2. **工具确实找到了标记** —— 防止「路径写错 → 扫到 0 条 → 恒通过」。
3. **合成反例** —— 格式错 / 悬空 / 悬空 DR，工具必须**逐类**判不通过。
   （没有这一组，第 1 条可能是「工具坏了所以恒通过」。）
4. **合成正例** —— 合法标记 + DR 落库 → 必须通过（否则工具只会说「不」，也是个坏工具）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "_check_cross_entity.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(BACKEND),
    )


def _data(*args: str) -> dict:
    r = _run("--json", *args)
    assert r.stdout.strip(), "工具没有输出：%s" % r.stderr
    return json.loads(r.stdout)


def _make_decisions(tmp_path: Path, *ids: str) -> Path:
    """造一个临时的 Decision Record 目录（含指定编号的空 DR 文件）。"""
    d = tmp_path / "decisions"
    d.mkdir(exist_ok=True)
    for dr in ids:
        (d / f"{dr}-synthetic.md").write_text("# synthetic\n", encoding="utf-8")
    return d


def test_真实代码的标记全部合法() -> None:
    r = _run("--json")
    assert r.returncode == 0, "跨实体检查未通过：\n%s" % r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is True, d["violations"]


def test_工具确实找到了标记() -> None:
    """防止「扫到 0 条 → 恒通过」。当前实测 1 条（见 docs/decisions/README.md §5）。"""
    d = _data()
    assert d["marker_count"] >= 1, d
    assert d["marker_count"] <= 10, "标记数超过观察区间 10，请先看 docs/decisions/README.md §5"
    assert d["dr_files"], "没有识别到任何决策记录文件"


def test_合成_格式错必须被拒(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text(
        "# cross-entity: 格式不对没有括号\nx = 1\n", encoding="utf-8"
    )
    decisions = _make_decisions(tmp_path, "DR-001")
    r = _run("--json", "--root", str(pkg), "--decisions", str(decisions))
    assert r.returncode == 1, r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is False
    assert "格式不符" in d["violations"][0]["reason"]


def test_合成_悬空标记必须被拒(tmp_path: Path) -> None:
    """标记下面不是写语句（是个 `if`）→ 视为悬空注释。"""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text(
        "# cross-entity: 删材料 → 作废配置（须显式确认，见 DR-001）\nif True:\n    y = 1\n",
        encoding="utf-8",
    )
    decisions = _make_decisions(tmp_path, "DR-001")
    r = _run("--json", "--root", str(pkg), "--decisions", str(decisions))
    assert r.returncode == 1, r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is False
    assert "未紧跟写语句" in d["violations"][0]["reason"]


def test_合成_悬空DR必须被拒(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text(
        "# cross-entity: 删材料 → 作废配置（须显式确认，见 DR-999）\nowner.status = 'x'\n",
        encoding="utf-8",
    )
    decisions = _make_decisions(tmp_path, "DR-001")
    r = _run("--json", "--root", str(pkg), "--decisions", str(decisions))
    assert r.returncode == 1, r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is False
    assert "悬空 DR" in d["violations"][0]["reason"]


def test_合成_合法标记必须通过(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text(
        "# cross-entity: 删材料 → 作废配置（须显式确认，见 DR-001）\n"
        "await session.delete(obj)\n",
        encoding="utf-8",
    )
    decisions = _make_decisions(tmp_path, "DR-001")
    r = _run("--json", "--root", str(pkg), "--decisions", str(decisions))
    assert r.returncode == 0, r.stdout
    d = json.loads(r.stdout)
    assert d["ok"] is True, d["violations"]
    assert d["marker_count"] == 1

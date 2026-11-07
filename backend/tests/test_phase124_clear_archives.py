"""Phase 124 阶段 1 脚本 `clear_archives.py`（离线，无需 PG）。

`scripts/` 不进 pytest 收集路径，故按文件路径加载脚本。本批要清的是**生产档案域**，
顺序错一下就是外键报错 / 部分清理，所以这里把最危险的地方钉死：

  1. **删除顺序**（11 步，逐表）—— 顺序即外键安全顺序，逐条对照线上实测 FK 图；
  2. **`archive_file` 必须晚于 `archive_member_attachment` 与 `archive_version`**
     （这两条是 RESTRICT，实测得到；Phase 92 §1 踩过同一个坑）；
  3. **只清档案域**：白名单里不得出现组织 / 用户 / 栏目 / 表目录 / 权限 / 配置表；
  4. **dry-run 只发 SELECT**（不发任何 DELETE / UPDATE）；
  5. **`--apply` 没有 dump 就拒绝**（退出码 2）—— dump 是唯一的后悔药；
  6. **不 `DROP TABLE`、不用 CASCADE**（逐表显式 DELETE 才可报数、可验证）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "clear_archives.py"

#: 线上实测 FK 图推出来的**期望顺序**（逐表；每张表一条 DELETE）。
EXPECTED_ORDER = [
    "archive_member_attachment",
    "archive_form_attachment",
    "archive_form_pdf",
    "archive_form_data",
    "archive_revision",
    "archive_version",
    "archive_file",
    "maintenance_item",
    "archive_form_instance",
    "archive_member",
    "archive_view_grant",
    "review_record",
    "archive",
]

#: 绝不能被清的表（组织 / 用户 / 栏目 / 表目录 / 权限 / 配置）。
MUST_KEEP = [
    "archive_category",
    "archive_form",
    "archive_form_version",
    "archive_annual_task",
    "sys_user",
    "sys_role",
    "department",
    "academic_year",
    "system_config",
]


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("clear_archives", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- 顺序


def test_delete_order_matches_measured_fk_graph(script: ModuleType) -> None:
    """11 步逐表展开后，顺序与实测 FK 安全顺序**逐条一致**。"""
    flat = [t for _label, tables in script.DELETE_STEPS for t in tables]
    assert flat == EXPECTED_ORDER


def test_archive_file_comes_after_its_restrict_holders(script: ModuleType) -> None:
    """`archive_file` 被 2 条 RESTRICT 钉住 ⇒ 必须晚于 `archive_member_attachment` 与 `archive_version`。"""
    flat = [t for _label, tables in script.DELETE_STEPS for t in tables]
    assert flat.index("archive_member_attachment") < flat.index("archive_file")
    assert flat.index("archive_version") < flat.index("archive_file")


def test_children_never_after_their_cascade_parents(script: ModuleType) -> None:
    """级联/引用关系：子表必须先于父表 —— 否则「逐表报数」会被 CASCADE 悄悄吃掉。"""
    flat = [t for _label, tables in script.DELETE_STEPS for t in tables]
    # archive_form_* 引 instance / maintenance_item / revision
    for child, parent in [
        ("archive_form_attachment", "archive_form_instance"),
        ("archive_form_attachment", "maintenance_item"),
        ("archive_form_attachment", "archive_revision"),
        ("archive_form_pdf", "archive_form_instance"),
        ("archive_form_data", "archive_form_instance"),
        ("archive_revision", "archive_version"),
        ("archive_revision", "maintenance_item"),
        ("archive_member_attachment", "archive_member"),
    ]:
        assert flat.index(child) < flat.index(parent), (child, parent)
    # archive 永远最后
    assert flat[-1] == "archive"


def test_archive_last(script: ModuleType) -> None:
    flat = [t for _label, tables in script.DELETE_STEPS for t in tables]
    assert flat.count("archive") == 1
    assert flat[-1] == "archive"


# --------------------------------------------------------------------------- 范围


def test_only_archive_domain_tables(script: ModuleType) -> None:
    """白名单里**不含**任何必须保留的表。"""
    flat = {t for _label, tables in script.DELETE_STEPS for t in tables}
    flat.add(script.BREAK_CYCLES_TABLE)
    for kept in MUST_KEEP:
        assert kept not in flat, kept


def test_register_only_covers_assignment_and_tasks(script: ModuleType) -> None:
    """只登记不动的表 = 维护配置行 / 批次 / 下发任务（各有写死的理由）。"""
    names = [t for t, _why in script.REGISTER_ONLY]
    assert names == ["maintenance_assignment", "task_batch", "department_task"]
    assert all(why.strip() for _t, why in script.REGISTER_ONLY)


def test_break_cycles_is_the_documented_update(script: ModuleType) -> None:
    """断环 = 把 `archive` 的两个可空指针置 NULL（与子表的 archive_id 互指成环）。"""
    sql = " ".join(script.BREAK_CYCLES_SQL.split())
    assert sql.startswith("UPDATE archive SET")
    assert "current_version_id = NULL" in sql
    assert "maintenance_item_id = NULL" in sql
    assert script.BREAK_CYCLES_TABLE == "archive"


def test_no_cascade_and_no_drop(script: ModuleType) -> None:
    """逐表显式 DELETE（不用 CASCADE）；不 DROP TABLE。

    只查**可执行语句**：表名是纯标识符（不接受 `x CASCADE`），且脚本里没有任何 `DROP` 语句。
    """
    assert "CASCADE" not in script.BREAK_CYCLES_SQL
    for _label, tables in script.DELETE_STEPS:
        for table in tables:
            assert " " not in table, table  # 纯表名，不接受 "x CASCADE"
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert 'text("DROP' not in src
    assert 'text(f"DROP' not in src


# --------------------------------------------------------------------------- dry-run / apply


class _Result:
    def __init__(self, rowcount: int = 0) -> None:
        self.rowcount = rowcount


class _FakeSession:
    """dry-run 只该用 `scalar`；任何 `execute` 都被记下来（用来证明「没发写语句」）。"""

    def __init__(self, count: int = 3) -> None:
        self._count = count
        self.executed: list[str] = []
        self.rolled_back = 0

    async def scalar(self, stmt: Any, _params: Any = None) -> Any:
        return self._count

    async def execute(self, stmt: Any) -> _Result:
        self.executed.append(str(stmt))
        return _Result(self._count)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        self.rolled_back += 1


class _FakeCtx:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> _FakeSession:
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _FakeFactory:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    def __call__(self) -> _FakeCtx:
        return _FakeCtx(self._session)


def test_dry_run_sends_no_write_statement(script: ModuleType) -> None:
    """dry-run 恒 0；**一条 DELETE / UPDATE 都不发**（只有 SELECT 计数）。"""
    session = _FakeSession()
    rc = asyncio.run(script.run(apply=False, dump_file=None, factory=_FakeFactory(session)))
    assert rc == 0
    assert session.executed == []
    assert session.rolled_back == 1


def test_apply_refused_without_dump(script: ModuleType) -> None:
    """`--apply` 没有 `--dump-file` → 拒绝，退出码 2，且**不碰库**。"""
    session = _FakeSession()
    rc = asyncio.run(script.run(apply=True, dump_file=None, factory=_FakeFactory(session)))
    assert rc == 2
    assert session.executed == []


def test_apply_refused_when_dump_missing(script: ModuleType, tmp_path: Path) -> None:
    """`--apply` 指向不存在的 dump → 拒绝（退出码 2）。"""
    session = _FakeSession()
    missing = tmp_path / "nope.dump"
    rc = asyncio.run(script.run(apply=True, dump_file=str(missing), factory=_FakeFactory(session)))
    assert rc == 2
    assert session.executed == []


def test_apply_refused_when_dump_empty(script: ModuleType, tmp_path: Path) -> None:
    """空文件也算 dump 未成功 → 拒绝（退出码 2）。"""
    empty = tmp_path / "empty.dump"
    empty.write_bytes(b"")
    session = _FakeSession()
    rc = asyncio.run(script.run(apply=True, dump_file=str(empty), factory=_FakeFactory(session)))
    assert rc == 2
    assert session.executed == []


def test_apply_with_dump_runs_every_step(script: ModuleType, tmp_path: Path) -> None:
    """dump 通过 → 断环 1 条 + 13 张表各 1 条 DELETE（共 14 条写语句），退出码 0。"""
    dump = tmp_path / "tams-pre-seed.dump"
    dump.write_bytes(b"PGDMP" + b"\0" * 16)
    session = _FakeSession(count=2)
    rc = asyncio.run(script.run(apply=True, dump_file=str(dump), factory=_FakeFactory(session)))
    assert rc == 0
    assert len([s for s in session.executed if s.startswith("UPDATE archive")]) == 1
    deletes = [s for s in session.executed if s.startswith("DELETE FROM")]
    assert len(deletes) == len(EXPECTED_ORDER)
    assert {s.split()[-1] for s in deletes} == set(EXPECTED_ORDER)


def test_apply_reports_failure_and_stops(script: ModuleType, tmp_path: Path) -> None:
    """任一步失败 → 停下、退出码 1，且**后续表不再执行**。"""

    class _BoomSession(_FakeSession):
        async def execute(self, stmt: Any) -> _Result:
            self.executed.append(str(stmt))
            if "archive_form_attachment" in str(stmt):
                raise RuntimeError("外键冲突")
            return _Result(1)

    dump = tmp_path / "tams-pre-seed.dump"
    dump.write_bytes(b"PGDMP" + b"\0" * 16)
    session = _BoomSession()
    rc = asyncio.run(script.run(apply=True, dump_file=str(dump), factory=_FakeFactory(session)))
    assert rc == 1
    assert not any("archive_file" in s for s in session.executed)
    assert not any(s.startswith("DELETE FROM archive ") for s in session.executed)


def test_dry_run_output_lists_every_table(script: ModuleType, capsys: pytest.CaptureFixture) -> None:
    """dry-run 要**逐表**打印（可核对），并显式声明未写库。"""
    session = _FakeSession()
    asyncio.run(script.run(apply=False, dump_file=None, factory=_FakeFactory(session)))
    out = capsys.readouterr().out
    for table in EXPECTED_ORDER:
        assert table in out, table
    assert "未写库" in out


def test_dry_run_labels_only_break_cycle_as_null(
    script: ModuleType, capsys: pytest.CaptureFixture
) -> None:
    """⚠️ 显示层回归：判据曾是 `name.startswith("archive")` → 把 `archive_member_attachment` /
    `archive_file` / `archive_version` … 全误标成「→ 置 NULL」（它们其实是 DELETE）。
    正确判据必须带「（」，只有断环那一行才是置 NULL。"""
    session = _FakeSession()
    asyncio.run(script.run(apply=False, dump_file=None, factory=_FakeFactory(session)))
    out = capsys.readouterr().out

    labeled: dict[str, str] = {}
    for line in out.splitlines():
        if "行  " not in line:
            continue
        left, name = line.split("行  ", 1)
        if name in EXPECTED_ORDER or name.startswith(f"{script.BREAK_CYCLES_TABLE}（"):
            labeled[name] = left.strip()

    break_labels = [
        v for k, v in labeled.items() if k.startswith(f"{script.BREAK_CYCLES_TABLE}（")
    ]
    assert len(break_labels) == 1, labeled
    assert break_labels[0].startswith("→ 置 NULL")

    for table in EXPECTED_ORDER:
        left = labeled[table]
        assert "将删" in left, (table, left)
        assert "置 NULL" not in left, (table, left)

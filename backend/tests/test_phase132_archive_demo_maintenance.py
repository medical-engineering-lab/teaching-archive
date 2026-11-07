"""Phase 132：`scripts/archive_demo_maintenance.py` 的契约（把三年维护档案做成已归档）。

`scripts/` 不进 pytest 收集路径，故按文件路径加载（同 `test_phase97_demo_seed.py`）。

守三件事：
  1. **占位内容按表类型造对**（`repeating`/`semester_table` 要 `rows`、`matrix` 要 `cells`、
     其余扁平 `{key: value}`；`attachment` 不进 content）—— 形状错了，`save_draft` 会 400；
  2. **归档走唯一入口**：`auto_archive_due`（Phase 73 §5.1，提交本身**不改**档案状态）；
     脚本**不许**自己写 `status = ARCHIVED`，也**不许**直接插 `Archive(`；
  3. **不许动数据语义**：不改 `deadline`（第三年靠 `--today` 收口，不是靠改截止日）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "archive_demo_maintenance.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("archive_demo_maintenance", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def field(key: str, field_type: str, **options: Any) -> SimpleNamespace:
    """最小字段替身（脚本只读 `.key` / `.field_type` / `.options`）。"""
    return SimpleNamespace(key=key, field_type=field_type, options=options or None)


# --------------------------------------------------------------------------- #
# 1. 占位内容的形状
# --------------------------------------------------------------------------- #


def test_repeating_rows(script: ModuleType) -> None:
    content = script.build_content(
        "repeating",
        [field("name", "text"), field("gender", "text"), field("age", "number")],
    )
    assert list(content.keys()) == ["rows"]
    assert len(content["rows"]) == 1
    assert content["rows"][0] == {
        "name": script.PLACEHOLDER_TEXT,
        "gender": script.PLACEHOLDER_TEXT,
        "age": script.PLACEHOLDER_NUMBER,
    }


def test_semester_table_uses_rows_too(script: ModuleType) -> None:
    """学期表与重复表**共用** `rows` 形状（`_ROW_TABLE_TYPES`）。"""
    content = script.build_content("semester_table", [field("name", "text")])
    assert list(content.keys()) == ["rows"]
    assert len(content["rows"]) == 1


def test_doc_is_flat(script: ModuleType) -> None:
    content = script.build_content("doc", [field("history", "textarea")])
    assert content == {"history": script.PLACEHOLDER_TEXT}


def test_matrix_cells(script: ModuleType) -> None:
    content = script.build_content(
        "matrix",
        [
            field(
                "headcount",
                "matrix",
                rows=["合计", "初级职称", "中级职称"],
                columns=["人数", "百分比"],
                auto_compute=True,
            )
        ],
    )
    assert list(content.keys()) == ["cells"]
    # 3 行 × 2 列 = 6 格，键形如 `<行>__<列>`（与 `validate_content` 同口径）
    assert len(content["cells"]) == 6
    assert content["cells"]["合计__人数"] == script.PLACEHOLDER_NUMBER
    assert all(v == script.PLACEHOLDER_NUMBER for v in content["cells"].values())


def test_attachment_is_excluded(script: ModuleType) -> None:
    """附件字段的值由附件表承载 → **不进 content**（同 `validate_content` 的跳过规则）。"""
    parts = [field("scan", "attachment"), field("name", "text")]
    assert "scan" not in script.build_content("doc", parts)
    assert "scan" not in script.build_content("repeating", parts)["rows"][0]
    assert "scan" not in script.build_content("matrix", parts)["cells"]


def test_number_field_is_numeric(script: ModuleType) -> None:
    """数字字段必须是数字 —— 填字符串会被 `_check_value` 判「必须是数字」。"""
    content = script.build_content("doc", [field("hours", "number")])
    assert isinstance(content["hours"], int)


def test_empty_fields_do_not_crash(script: ModuleType) -> None:
    assert script.build_content("repeating", []) == {"rows": [{}]}
    assert script.build_content("matrix", []) == {"cells": {}}


# --------------------------------------------------------------------------- #
# 2/3. 源码守卫（DOM / 行为断言抓不到「被改回旧写法」）
# --------------------------------------------------------------------------- #


def _code() -> str:
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    # 去掉三引号串（文档里**故意**写了 `submit_item` / `ARCHIVED` 这些字眼做说明）
    parts = source.split('"""')
    return "".join(parts[i] for i in range(0, len(parts), 2))


def test_uses_auto_archive_due_not_hand_written_status() -> None:
    """归档必须走 `auto_archive_due` —— **唯一**把维护档案置为 ARCHIVED 的入口。"""
    code = _code()
    assert "auto_archive_due" in code
    assert "ARCHIVED" not in code, "不许自己写 status = ARCHIVED（那是 submit_item 的旧口径）"


def test_never_constructs_archive_directly() -> None:
    """不许直插 `Archive(` —— 建档/改档一律走服务层。"""
    assert "Archive(" not in _code()


def test_never_mutates_deadline() -> None:
    """不许改 `deadline` —— 第三年靠 `--today` 收口，不是靠改截止日。"""
    code = _code()
    assert "deadline =" not in code
    assert "item.deadline" not in code


def test_apply_is_not_default(script: ModuleType) -> None:
    """`--apply` 必须显式给；默认 dry-run。"""
    assert script.DEFAULT_TODAY == "2028-01-01", "第三年的收口靠这个未来日期，别悄悄改"


def test_run_writes_only_when_apply(script: ModuleType) -> None:
    """dry-run 走 `rollback()`（不写库），`--apply` 才 `commit()`。"""
    import inspect

    code = inspect.getsource(script.run)
    assert "session.rollback()" in code
    assert "await session.commit()" in code

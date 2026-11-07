"""Phase 92 §F.B：存量维护档案处置脚本 `fix_manual_maintenance_archives.py` 纯函数矩阵（离线，无需 PG）。

`scripts/` 不进 pytest 收集路径，脚本核心逻辑抽成纯函数（`compute_fix` / `decide`）；
本文件按文件路径加载脚本并对两个模式（`soft-delete` / `backfill`）共用的判定做单测矩阵，
同时钉住 `series_key` 与运行时 `build_series_key` 同源（防复制漂移），
并守住「只软删、不硬删」的边界。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.services.archive_entry_service import build_series_key

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "fix_manual_maintenance_archives.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """按文件路径加载处置脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location("fix_manual_maintenance_archives", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 必须先登记进 sys.modules：脚本带 `from __future__ import annotations` + `@dataclass`，
    # `dataclasses` 处理字符串注解时要按 `cls.__module__` 回查模块（否则 NoneType 报错）。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _archive(**over: Any) -> SimpleNamespace:  # noqa: ANN401
    base: dict[str, Any] = {
        "id": 244,
        "archive_no": "M-2026-0244",
        "name": "手动上传档案",
        "archive_type": "MAINTENANCE",
        "series_key": None,
        "status": "draft",
        "lifecycle_status": "",
        "college_id": 1,
        "department_id": 2,
        "responsible_user_id": 5,
        "category_id": 3,
        "year": 2026,
        "deleted_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- backfill 路线


def test_fix_targets_manual_maintenance_archive(script: ModuleType) -> None:
    """手动上传的维护档案（series_key 空 + status=draft）→ 三项全部要补。"""
    fixes = script.compute_fix(_archive())
    assert fixes is not None
    assert fixes["status"] == "archived"
    assert fixes["lifecycle_status"] == "active"
    assert fixes["series_key"] == build_series_key(
        college_id=1,
        department_id=2,
        owner_user_id=5,
        category_id=3,
        form_id=None,
        year=2026,
    )


def test_fix_series_key_uses_maint_rule_form_zero(script: ModuleType) -> None:
    """series_key 按 MAINT 规则且 form=0（手动档案无配置表），year 取档案自身。"""
    fixes = script.compute_fix(_archive(year=2027))
    assert fixes is not None
    assert fixes["series_key"] == (
        "MAINT:college=1:department=2:owner=5:category=3:form=0:year=2027"
    )


def test_fix_skips_project_archive(script: ModuleType) -> None:
    assert script.compute_fix(_archive(archive_type="PROJECT")) is None


def test_fix_skips_archive_with_series_key(script: ModuleType) -> None:
    assert script.compute_fix(_archive(series_key="MAINT:college=1")) is None


def test_fix_idempotent_when_already_backfilled(script: ModuleType) -> None:
    """已补过（status=archived / lifecycle=active）→ 只剩 series_key 一项，幂等不重复写状态。"""
    fixes = script.compute_fix(_archive(status="archived", lifecycle_status="active"))
    assert fixes is not None
    assert set(fixes) == {"series_key"}


def test_would_be_series_key_matches_build_series_key(script: ModuleType) -> None:
    """`would_be_series_key` 与运行时 `build_series_key` 同源（撞键判定用的就是它）。"""
    assert script.would_be_series_key(_archive()) == build_series_key(
        college_id=1,
        department_id=2,
        owner_user_id=5,
        category_id=3,
        form_id=None,
        year=2026,
    )


# --------------------------------------------------------------------------- decide：soft-delete（默认）


def test_decide_soft_delete_duplicate_conflict(script: ModuleType) -> None:
    """撞键（键被 #253 占）→ 软删，原因点名占用者。"""
    action, reason = script.decide(
        _archive(), conflict_holder_id=253, material_count=0, mode=script.MODE_SOFT_DELETE
    )
    assert action == script.ACTION_SOFT_DELETE
    assert "253" in reason and "同 key" in reason


def test_decide_soft_delete_empty_without_conflict(script: ModuleType) -> None:
    """键不冲突但仍是空档案 → 按统一口径软删（如 #246）。"""
    action, reason = script.decide(
        _archive(), conflict_holder_id=None, material_count=0, mode=script.MODE_SOFT_DELETE
    )
    assert action == script.ACTION_SOFT_DELETE
    assert "空档案" in reason


def test_decide_soft_delete_refuses_non_empty_archive(script: ModuleType) -> None:
    """**安全闸**：有材料的档案一律拒绝软删（跳过 + 提示条数）。"""
    action, reason = script.decide(
        _archive(), conflict_holder_id=253, material_count=4, mode=script.MODE_SOFT_DELETE
    )
    assert action == script.ACTION_SKIP
    assert "材料" in reason


# --------------------------------------------------------------------------- decide：backfill


def test_decide_backfill_skips_conflicting_row(script: ModuleType) -> None:
    """backfill 模式撞键 → 跳过（不再让一条冲突拖垮整批），并指路 soft-delete。"""
    action, reason = script.decide(
        _archive(), conflict_holder_id=253, material_count=0, mode=script.MODE_BACKFILL
    )
    assert action == script.ACTION_SKIP
    assert "253" in reason and "soft-delete" in reason


def test_decide_backfill_when_key_free(script: ModuleType) -> None:
    action, _reason = script.decide(
        _archive(), conflict_holder_id=None, material_count=0, mode=script.MODE_BACKFILL
    )
    assert action == script.ACTION_BACKFILL


# --------------------------------------------------------------------------- decide：防御性跳过


@pytest.mark.parametrize("mode", ["soft-delete", "backfill"])
def test_decide_skips_project_archive(script: ModuleType, mode: str) -> None:
    action, _reason = script.decide(
        _archive(archive_type="PROJECT"), conflict_holder_id=None, material_count=0, mode=mode
    )
    assert action == script.ACTION_SKIP


@pytest.mark.parametrize("mode", ["soft-delete", "backfill"])
def test_decide_skips_row_with_series_key(script: ModuleType, mode: str) -> None:
    action, _reason = script.decide(
        _archive(series_key="MAINT:x"), conflict_holder_id=None, material_count=0, mode=mode
    )
    assert action == script.ACTION_SKIP


# --------------------------------------------------------------------------- 常量 / 边界


def test_constants_match_decision_doc(script: ModuleType) -> None:
    """目标值与 docs/phase92-backlog-fix.md §F.B 写死的口径逐字一致。"""
    assert script.TARGET_STATUS == "archived"
    assert script.TARGET_LIFECYCLE == "active"


def test_modes_default_is_soft_delete(script: ModuleType) -> None:
    """两种模式，默认 soft-delete（`MODES[0]` = argparse 默认值）。"""
    assert script.MODES == ("soft-delete", "backfill")
    assert script.MODE_SOFT_DELETE == "soft-delete"
    assert script.MODES[0] == script.MODE_SOFT_DELETE


def test_cleanup_operation_logged(script: ModuleType) -> None:
    """软删写审计日志，动作码 = `cleanup_dup_maintenance`。"""
    assert script.CLEANUP_OPERATION == "cleanup_dup_maintenance"


def test_script_soft_deletes_via_repository_only(script: ModuleType) -> None:
    """边界：**只软删、不硬删** —— 走既有删除链仓储，且记 `prev_status` 以便恢复。"""
    src = Path(str(_SCRIPT_PATH)).read_text(encoding="utf-8")
    assert "archive_repository.soft_delete(" in src
    assert "prev_status" in src
    assert "session.delete(" not in src
    assert ".delete(" not in src

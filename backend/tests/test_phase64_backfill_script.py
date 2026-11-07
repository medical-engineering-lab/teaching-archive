"""Phase 64 回填脚本与运行时口径的一致性守卫（**离线**，不需要 PostgreSQL）。

`scripts/backfill_archive_revisions.py` 为了让脚本能独立在容器里跑起来，
**复制**了一份「状态归一映射」和「维护档案判据」。复制就会漂移：
脚本口径与 `app/services/archive_entry_service.py` / `archive_service.py` 一旦不一致，
存量数据回填出来的状态与 `series_key` 就和线上运行时对不上——
表现为「回填完了但老师看到的还是旧状态」「同一档案仍被重复创建」。

`scripts/` 被 ruff / mypy 排除，所以这里补上门禁。本文件把「两边必须一致」固化成断言。
TTL：脚本执行完、存量数据对齐后可删，但**建议长期保留**——零成本、无数据库依赖。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.services import archive_entry_service as entry_service
from app.services import archive_service
from app.services.archive_entry_service import build_series_key

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "backfill_archive_revisions.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """按文件路径加载回填脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location("backfill_archive_revisions", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------- 1. 状态口径不漂移


def test_status_alias_map_matches_runtime(script: ModuleType) -> None:
    """脚本的旧→新状态映射必须与运行时 `_STATUS_ALIASES` 逐条相同。"""
    assert script._STATUS_NORMALIZE == entry_service._STATUS_ALIASES


def test_new_status_set_matches_runtime_constants(script: ModuleType) -> None:
    """脚本的「新口径状态集合」必须与运行时常量一致。"""
    # Phase 68：维护档案只有三态（无 locked）
    assert set(script._NEW_STATUSES) == {
        entry_service.STATUS_DRAFT,
        entry_service.STATUS_FINALIZED,
        entry_service.STATUS_CANCELLED,
    }


@pytest.mark.parametrize("raw", ["pending", "rejected"])
def test_normalize_status_maps_legacy_to_draft(script: ModuleType, raw: str) -> None:
    assert script._normalize_status(raw) == entry_service.STATUS_DRAFT


@pytest.mark.parametrize("raw", sorted(entry_service._STATUS_ALIASES))
def test_normalize_status_agrees_with_runtime(script: ModuleType, raw: str) -> None:
    """逐个旧值比对脚本与运行时的归一结果。"""
    assert script._normalize_status(raw) == entry_service.normalize_status(raw)


@pytest.mark.parametrize("raw", ["draft", "finalized", "cancelled", "", None, "weird"])
def test_normalize_status_is_idempotent(script: ModuleType, raw: Any) -> None:
    """新口径值与未知值必须原样保留（保证幂等、可重复执行）。"""
    result = script._normalize_status(raw)
    if raw in ("", None):
        assert result == ""
    else:
        assert result == raw


# --------------------------------------------- 2. 维护档案判据不误伤手工上传


def test_maintenance_judgment_matches_service(script: ModuleType) -> None:
    """脚本判据必须与 `archive_service._is_maintenance_series` 完全一致。"""
    samples = [
        SimpleNamespace(series_key="MAINT:x", maintenance_item_id=None),
        SimpleNamespace(series_key=None, maintenance_item_id=7),
        SimpleNamespace(series_key=None, maintenance_item_id=None),
        # 关键：只有 archive_type 取默认值（手工上传）时**不能**算维护档案
        SimpleNamespace(series_key=None, maintenance_item_id=None, archive_type="MAINTENANCE"),
    ]
    for sample in samples:
        assert script._is_maintenance_archive(sample) == archive_service._is_maintenance_series(
            sample
        )


def test_maintenance_judgment_ignores_archive_type(script: ModuleType) -> None:
    """只看 `archive_type` 的档案不算维护档案（否则会误伤默认值的项目/手工上传档案）。"""
    only_type = SimpleNamespace(
        series_key=None, maintenance_item_id=None, archive_type="MAINTENANCE"
    )
    assert script._is_maintenance_archive(only_type) is False


# ------------------------------------------------- 3. series_key 口径不漂移


def test_series_key_for_matches_build_series_key(script: ModuleType) -> None:
    """脚本现算的 series_key 必须与运行时 `build_series_key` 逐字符一致。"""
    archive = SimpleNamespace(
        college_id=1, department_id=3, responsible_user_id=9, category_id=12, year=2026
    )
    items = [SimpleNamespace(form_id=7)]
    assert script._series_key_for(archive, items) == build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=7, year=2026
    )


def test_series_key_for_handles_missing_category_and_form(script: ModuleType) -> None:
    """栏目/表缺失时两边都要落到 0（否则键不同 → 同一档案被重复创建）。"""
    archive = SimpleNamespace(
        college_id=1, department_id=3, responsible_user_id=9, category_id=None, year=2026
    )
    assert script._series_key_for(archive, [SimpleNamespace(form_id=None)]) == build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=0, form_id=None, year=2026
    )

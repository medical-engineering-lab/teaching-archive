"""Phase 351：停用栏目的存量档案在「各个端」隐藏（2026-12-23 用户口径）。

用户口径：「T18-4 外聘教师任课情况这个表各个端都隐藏暂时不用」。
线上 T18-4 栏目 `status=0`、表单 `status=0`，但 5 份存量档案仍在
（教师端「我的档案」/ 档案中心仍能看到 → 用户截图反馈）。

本文件是契约测试：断言三个查询点位都按「启用中栏目」过滤
（`archive_category.status == 1` 且未软删）—— 停用即不进列表 / 不进统计。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_maintenance_item_page_filters_inactive_category() -> None:
    raw = _text("app/repositories/maintenance_repository.py")
    assert "def _visible_category_ids_subquery()" in raw
    assert "ArchiveCategory.status == 1" in raw
    idx = raw.index("async def item_page(")
    chunk = raw[idx : idx + 2500]
    # 维护项经 archive.category_id 反查栏目；无档案的孤儿行不拦
    assert "category_id_of_item.in_(visible_category_ids)" in chunk
    assert "MaintenanceItem.archive_id.is_(None)" in chunk


def test_archive_search_defaults_to_active_category() -> None:
    raw = _text("app/repositories/archive_repository.py")
    assert "include_inactive_category: bool = False" in raw
    assert "Archive.category_id.in_(" in raw
    assert "ArchiveCategory.status == 1" in raw
    assert "from app.models.category import ArchiveCategory" in raw


def test_archive_service_passes_through_include_inactive_flag() -> None:
    raw = _text("app/services/archive_service.py")
    assert "include_inactive_category: bool = False" in raw
    # 透传给仓储（filter 字典）—— search 之后仍可显式找回（测试 / 运维）
    assert "include_inactive_category=include_inactive_category" in raw
    assert '"include_inactive_category": include_inactive_category' in raw


def test_archive_check_excludes_inactive_category() -> None:
    raw = _text("app/services/archive_check_service.py")
    assert "Archive.category_id.in_(_active_category_ids())" in raw
    assert "def _active_category_ids()" in raw
    # 评分列表（_list_stmt）同样排除停用栏目的档案
    idx = raw.index("def _list_stmt(")
    chunk = raw[idx : idx + 900]
    assert "_active_category_ids()" in chunk


def test_statistics_repository_excludes_inactive_category() -> None:
    raw = _text("app/repositories/statistics_repository.py")
    idx = raw.index("def _archive_conditions(")
    chunk = raw[idx : idx + 1400]
    assert "ArchiveCategory.status == 1" in chunk
    assert "Archive.category_id.in_(" in chunk

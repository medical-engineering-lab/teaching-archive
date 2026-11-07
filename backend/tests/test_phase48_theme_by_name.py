"""Phase 48：主题编号**按主题生成，不按表生成** —— 离线单测。

线上反馈（2026-10-05 部署后）：表库分组出现

    S1 基本建设 / S2 基本建设 / S3 基本建设 / S4 师资队伍 / …

根因：迁移 0033 回填把 `theme_code` 按**栏目节点**编号，库里存在多个同名一级节点。
Phase 48 改为**按主题名称去重**（`build_theme_catalog`），同一主题下所有表共享
`S{n}`，主题内用 `theme_seq` 排出 `S1-1`、`S1-2`…，并加 `uq_form_theme_seq` 唯一索引。

覆盖：
- 目录构建：同名去重、顺序按最小节点 id、空白名跳过；
- 展示编号：`display_no` = `theme_code-theme_seq`，无主题回退 `form_no`；
- 唯一索引 `uq_form_theme_seq`（部分索引，theme_code 非空才参与）在模型上；
- 迁移 0038 存在且在链上（head）。

需真实库验证：回填 SQL 的实际效果（递归走根、同名合并、主题内序号）。
"""

from __future__ import annotations

import os

import pytest

from app.models.form import ArchiveForm
from app.services import archive_code_service as code


# --------------------------------------------------------------------------
# 主题目录：按名称去重（核心修复）
# --------------------------------------------------------------------------


def test_catalog_dedupes_by_name() -> None:
    """3 个同名「基本建设」节点 + 3 个「师资队伍」→ 只有两个主题 S1/S2。"""
    rows = [
        (11, "基本建设"),
        (12, "基本建设"),
        (13, "基本建设"),
        (21, "师资队伍"),
        (22, "师资队伍"),
        (23, "师资队伍"),
    ]
    catalog = code.build_theme_catalog(rows)
    assert catalog == {"基本建设": "S1", "师资队伍": "S2"}


def test_catalog_orders_by_first_node_id() -> None:
    """编号顺序按同名节点中最小 id（不是字母序、不是出现序）。"""
    rows = [(30, "课程与教学运行"), (10, "教材与资料"), (20, "基本建设")]
    catalog = code.build_theme_catalog(rows)
    assert catalog == {"教材与资料": "S1", "基本建设": "S2", "课程与教学运行": "S3"}


def test_catalog_skips_blank_names_and_is_stable() -> None:
    rows = [(1, "  "), (2, "基本建设"), (3, ""), (4, "基本建设")]
    assert code.build_theme_catalog(rows) == {"基本建设": "S1"}


def test_catalog_reaches_double_digits() -> None:
    """主题超过 9 个时 S10 排在 S9 后面（编号本身仍是 `S10`，排序交给前端自然序）。"""
    rows = [(i, f"主题{i}") for i in range(1, 13)]
    catalog = code.build_theme_catalog(rows)
    assert catalog["主题10"] == "S10"
    assert catalog["主题12"] == "S12"


def test_display_no_prefers_theme_then_falls_back() -> None:
    """`S1-1` 优先；无主题归属回退旧 `form_no`（不伪造 S 编号）。"""
    themed = ArchiveForm(form_no="18-1", theme_code="S1", theme_seq=1)
    unthemed = ArchiveForm(form_no="18-1")
    assert themed.display_no == "S1-1"
    assert unthemed.display_no == "18-1"


# --------------------------------------------------------------------------
# 唯一索引与迁移
# --------------------------------------------------------------------------


def test_form_theme_unique_index_declared() -> None:
    """`uq_form_theme_seq` 部分唯一索引必须在模型上（与迁移 0038 对齐）。"""
    indexes = {ix.name: ix for ix in ArchiveForm.__table__.indexes}
    assert "uq_form_theme_seq" in indexes
    ix = indexes["uq_form_theme_seq"]
    assert ix.unique is True
    assert [c.name for c in ix.columns] == ["theme_code", "theme_seq"]


def test_migration_0038_on_chain() -> None:
    """迁移 0038 存在、位于链上，且包含"按名称去重"的关键逻辑。"""
    path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "migrations",
        "versions",
        "0038_theme_by_name.py",
    )
    assert os.path.exists(path)
    text = open(path, encoding="utf-8").read()
    assert 'revision = "0038_theme_by_name"' in text
    assert 'down_revision = "0037_member_attachments"' in text
    # 名称去重（同名主题共用编号）与主题内序号
    assert "GROUP BY r.root_name" in text
    assert "PARTITION BY p.theme_code" in text
    # 先清空再回填，避免半新半旧
    assert "SET theme_code = NULL" in text
    # 唯一索引
    assert "uq_form_theme_seq" in text


# --------------------------------------------------------------------------
# 编号服务口径
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("term", "expected"),
    [(1, "202601"), (2, "202602"), (0, "202600"), (None, "202600")],
)
def test_year_code_unchanged(term: int | None, expected: str) -> None:
    """学年编号口径不受本轮影响：第一学期 01 / 第二学期 02 / 全学年 00。"""
    assert code.build_year_code(2026, term) == expected

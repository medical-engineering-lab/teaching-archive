"""演示种子数据校验（Phase 15 收尾，85 表栏目树）。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from scripts.seed_demo import (
    CHILDREN,
    DEMO_CATEGORIES,
    TOP_LEVEL,
    _minimal_docx,
    _minimal_pdf,
    _minimal_xlsx,
    category_description,
)

VALID_FREQUENCIES = {"annual", "semester", "on_change", "first", "na"}


def test_demo_tree_shape() -> None:
    assert len(TOP_LEVEL) == 9
    assert all(item.parent is None for item in TOP_LEVEL)
    assert len(DEMO_CATEGORIES) == len(TOP_LEVEL) + len(CHILDREN)
    # code 唯一
    codes = [item.code for item in DEMO_CATEGORIES]
    assert len(codes) == len(set(codes))
    # 父级必须存在
    code_set = set(codes)
    assert all(item.parent in code_set for item in CHILDREN)


def test_demo_frequency_metadata() -> None:
    """轻量 C：每个栏目都必须带合法的填报周期标记。"""
    assert all(item.frequency in VALID_FREQUENCIES for item in DEMO_CATEGORIES)
    # 学期粒度的栏目确实存在（真实业务的学期频次）
    semester_codes = [item.code for item in CHILDREN if item.frequency == "semester"]
    assert "T17" in semester_codes and "T18-1" in semester_codes
    assert len(semester_codes) >= 10


def test_category_description_carries_table_and_frequency() -> None:
    item = next(c for c in CHILDREN if c.code == "T18-1")
    text = category_description(item)
    assert "表18-1" in text
    assert "每学期一次" in text
    assert "动态表单 MVP 首选" in text  # 备注

    top = TOP_LEVEL[0]
    text_top = category_description(top)
    assert "表1-3" in text_top
    assert "填报周期" in text_top


def test_demo_leaf_count_covers_85_forms() -> None:
    # 85 表中制度页与主表合并为 70+ 个子栏目；核对关键表号全部在列
    codes = {item.code for item in CHILDREN}
    for required in ("T01", "T15", "T18-1", "T23", "T45", "T56", "T68", "T77", "T83", "T85-2"):
        assert required in codes, required


def test_minimal_samples_pass_file_validation(tmp_path: Path) -> None:
    """最小样本必须能通过 TAMS 的上传校验（魔数 + OOXML 二级结构）。"""
    from app.services import file_service

    assert file_service.matches_magic(_minimal_pdf(), ".pdf")
    assert file_service.validate_secondary_structure(tmp_path / "x.pdf", ".pdf") == (True, None)

    docx = tmp_path / "a.docx"
    docx.write_bytes(_minimal_docx())
    assert file_service.validate_secondary_structure(docx, ".docx") == (True, None)

    xlsx = tmp_path / "a.xlsx"
    xlsx.write_bytes(_minimal_xlsx())
    assert file_service.validate_secondary_structure(xlsx, ".xlsx") == (True, None)

    # ZIP 结构完整性（file_service 上传链路同样依赖 zipfile 可读）
    for payload in (_minimal_docx(), _minimal_xlsx()):
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            assert "[Content_Types].xml" in archive.namelist()

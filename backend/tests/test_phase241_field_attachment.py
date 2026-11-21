# -*- coding: utf-8 -*-
"""Phase 241：表格「附件列」（佐证 PDF）——纯函数与渲染口径。

链路：`FormRenderer` 一格一份 PDF → `archive_form_attachment(instance_id, field_key)`
→ `content.rows[i][key] = {attachment_id, file_name, file_size}` → 归档 PDF 只出文件名。

本文件只测**不碰库**的部分（校验豁免 / 归属扫描 / PDF 单元格 / 列可见性）——
上传、替换、可见性由 `scripts/_e2e_field_attachment.py` 在真库上跑。
"""

from __future__ import annotations

from types import SimpleNamespace

from app.models.enums import FormFieldType, FormType
from app.services import form_field_attachment_service as fa
from app.services import form_pdf_service, form_service


def _spec(key: str, label: str, field_type: str, *, required: bool = False) -> form_service.FieldSpec:
    return form_service.FieldSpec(
        key=key,
        label=label,
        field_type=field_type,
        required=required,
        choices=(),
    )


# --------------------------------------------------------------------------- #
# 1. 保存校验：附件列**跳过文本校验**（值由附件表承载）
# --------------------------------------------------------------------------- #
def test_附件列不参与文本校验也不因必填被拦_行表() -> None:
    specs = [
        _spec("col1", "序号", str(FormFieldType.TEXT)),
        _spec("col8", "佐证内容", str(FormFieldType.ATTACHMENT), required=True),
    ]
    content = {
        "rows": [
            {"col1": "1", "col8": {"attachment_id": 91, "file_name": "论文.pdf", "file_size": 12}},
            {"col1": "2", "col8": None},
        ]
    }
    assert form_service.validate_content(
        specs, str(FormType.REPEATING), content, strict=True
    ) == []


def test_附件列不参与文本校验_平铺表() -> None:
    specs = [_spec("col8", "佐证内容", str(FormFieldType.ATTACHMENT), required=True)]
    assert form_service.validate_content(
        specs, str(FormType.DOC), {"col8": None}, strict=True
    ) == []


# --------------------------------------------------------------------------- #
# 2. 归属扫描：content 里出现的 attachment_id（嵌套也要扫到）
# --------------------------------------------------------------------------- #
def test_collect_attachment_ids_扫到行表嵌套() -> None:
    content = {
        "rows": [
            {"col8": {"attachment_id": 11, "file_name": "a.pdf"}},
            {"col8": None},
            {"col8": {"attachment_id": 12, "file_name": "b.pdf"}},
        ]
    }
    assert fa.collect_attachment_ids(content) == {11, 12}


def test_collect_attachment_ids_忽略空与非正数() -> None:
    content = {
        "rows": [
            {"col8": {"attachment_id": 0}},
            {"col8": {"attachment_id": None}},
            {"col8": {"file_name": "没有 id.pdf"}},
        ]
    }
    assert fa.collect_attachment_ids(content) == set()


def test_collect_attachment_ids_空内容() -> None:
    assert fa.collect_attachment_ids(None) == set()
    assert fa.collect_attachment_ids({}) == set()


# --------------------------------------------------------------------------- #
# 3. 归档 PDF：附件单元格只出文件名（不能打出一坨 Python 字面量）
# --------------------------------------------------------------------------- #
def test_pdf_cell_附件只出文件名() -> None:
    ref = {"attachment_id": 91, "file_name": "多模态检索.pdf", "file_size": 2048}
    assert form_pdf_service._plain(ref) == "多模态检索.pdf"


def test_pdf_cell_空附件为空串() -> None:
    assert form_pdf_service._plain(None) == ""
    assert form_pdf_service._plain({}) == ""


def test_pdf_columns_包含佐证列且可被_pdf_hide_隐藏() -> None:
    fields = [
        SimpleNamespace(key="col2", label="题目", options=None),
        SimpleNamespace(key="col8", label="佐证内容", options={"accept": "application/pdf"}),
    ]
    columns = form_pdf_service.pdf_columns(fields)  # type: ignore[arg-type]
    assert [c["label"] for c in columns] == ["题目", "佐证内容"]

    hidden = [
        SimpleNamespace(key="col8", label="佐证内容", options={"pdf_hide": True}),
    ]
    assert form_pdf_service.pdf_columns(hidden) == []  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# 4. 上传前的前置判据（常量口径）
# --------------------------------------------------------------------------- #
def test_附件通道只收_pdf() -> None:
    assert fa.PDF_SUFFIX == ".pdf"
    assert fa.PDF_MAGIC == b"%PDF"

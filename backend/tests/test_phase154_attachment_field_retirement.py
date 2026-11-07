"""Phase 154 A：表单附件字段退役（seed / PDF / 存量清理脚本）。

背景：材料模型收敛为两类后，`FormFieldType.ATTACHMENT` 不再有填报入口；
本文件守住三件事：

1. seed 里**不再生成** attachment 字段（新环境干净）；
2. 完整性门禁把「残留 attachment 字段」判为失败；
3. PDF 对历史 legacy 字段**跳过**，不再打印「附件：… / 见附件清单」。
"""

from __future__ import annotations

import asyncio

from docx import Document

from app.models.enums import FormFieldType
from app.models.form import ArchiveFormField
from app.services import form_pdf_service
from scripts import remove_attachment_form_fields as retire
from scripts.check_form_completeness import check_fields
from scripts.seed_forms import SEED_FORM_FIELDS, catalog_entries


def test_seed_has_no_attachment_fields() -> None:
    offenders = {
        form_no: [f["key"] for f in fields if f.get("field_type") == str(FormFieldType.ATTACHMENT)]
        for form_no, fields in SEED_FORM_FIELDS.items()
    }
    offenders = {k: v for k, v in offenders.items() if v}
    assert offenders == {}, f"seed 里仍有 attachment 字段：{offenders}"


def test_completeness_gate_flags_any_attachment_field() -> None:
    results = check_fields(catalog_entries())
    item = next(r for r in results if r.name == "附件字段已全部退役")
    assert item.passed is True, item.detail
    assert "0 张" in item.detail


def test_pdf_skips_legacy_attachment_field() -> None:
    doc = Document()
    fields = [
        ArchiveFormField(
            version_id=1,
            key="name",
            label="姓名",
            field_type=str(FormFieldType.TEXT),
            required=False,
            sort_order=1,
        ),
        ArchiveFormField(
            version_id=1,
            key="task_book_file",
            label="教学任务书原件（附件）",
            field_type=str(FormFieldType.ATTACHMENT),
            required=False,
            sort_order=2,
        ),
    ]
    form_pdf_service._add_flat_fields(doc, fields, {"name": "张三"})  # noqa: SLF001

    text = "\n".join(p.text for p in doc.paragraphs)
    assert "张三" in text
    assert "教学任务书原件" not in text
    assert "附件：" not in text
    assert "见附件清单" not in text


def test_retire_script_apply_requires_backup() -> None:
    assert asyncio.run(retire.run(apply=True, backup=None)) == 2


def test_retire_script_query_shape() -> None:
    import inspect

    src = inspect.getsource(retire.build_plans)
    assert "ArchiveFormField.field_type == RETIRED_FIELD_TYPE" in src
    assert "ArchiveFormAttachment.instance_id.is_not(None)" in src
    assert "ArchiveFormAttachment.maintenance_item_id.is_(None)" in src


def test_retire_manifest_shape() -> None:
    fields = [
        retire.FieldPlan(
            field_id=1,
            form_no="39",
            form_name="教学任务书",
            version_no=1,
            key="task_book_file",
            label="教学任务书原件（附件）",
            sort_order=2,
        )
    ]
    attachments = [
        retire.AttachmentPlan(
            attachment_id=9,
            instance_id=7,
            file_name="任务书.pdf",
            file_size=123,
            storage_path="form-attachments/x.pdf",
        )
    ]
    payload = retire.manifest_payload(fields, attachments, purge_form_attachments=False)
    assert payload["field_count"] == 1
    assert payload["form_attachment_count"] == 1
    assert payload["fields"][0]["form_no"] == "39"
    assert payload["form_attachments"][0]["storage_path"] == "form-attachments/x.pdf"
"""表单 PDF 归档引擎测试（Phase 20）。

无需数据库与 LibreOffice：命名/列装配/DOCX 渲染为纯函数（用 python-docx 回读断言）；
生成流转通过 FakeSession + monkeypatch 验证权限、状态前置、幂等与落盘登记。
本机未安装 LibreOffice，转换一律 mock（部署容器内有 LibreOffice，E2E 实跑见 Phase 21）。
"""

from __future__ import annotations

import asyncio
import io
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError
from app.models.enums import DataScope, FormType
from app.models.form import ArchiveFormField, ArchiveForm, ArchiveFormPdf, ArchiveFormVersion
from app.services import form_pdf_service, task_service
from app.services.form_pdf_service import (
    build_pdf_file_name,
    build_pdf_no,
    fill_template,
    generate_pdf,
    pdf_columns,
    render_docx_bytes,
    sanitize_filename_part,
)

from scripts.seed_forms import SEED_FORM_FIELDS

NOW = datetime(2026, 9, 29, 10, 0, 0)


def _principal(
    user_id: int = 99,
    scope: DataScope = DataScope.DEPARTMENT,
    roles: tuple[str, ...] = ("DEPARTMENT_ADMIN",),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="审核人",
        college_id=10,
        department_id=20,
        roles=roles,
        permissions=frozenset(ROLE_PERMISSIONS.get(roles[0], ALL_PERMISSION_CODES)),
        data_scope=scope,
    )


def _fields_from_seed(form_no: str) -> list[ArchiveFormField]:
    return [
        ArchiveFormField(
            key=f["key"],
            label=f["label"],
            field_type=f["field_type"],
            required=bool(f.get("required")),
            options=f.get("options"),
            sort_order=i,
        )
        for i, f in enumerate(SEED_FORM_FIELDS[form_no], start=1)
    ]


# --------------------------------------------------------------------------- #
# 纯函数：命名与列装配
# --------------------------------------------------------------------------- #
def test_build_pdf_file_name_and_no() -> None:
    assert (
        build_pdf_file_name(
            year=2026,
            term=1,
            form_no="18-1",
            form_name="教师授课情况",
            responsible_name="张三",
        )
        == "2026-2027_第一学期_18-1_教师授课情况_张三.pdf"
    )
    # 全学年任务不带学期歧义
    assert "全学年" in build_pdf_file_name(
        year=2026, term=0, form_no="1", form_name="发展史", responsible_name=None
    )
    # 非法字符清洗
    assert sanitize_filename_part('张三/1:*?"<>|') == "张三1"
    assert (
        build_pdf_no(year=2026, form_no="18-1", seq=1) == "PDF-2026-18-1-000001"
    )
    assert build_pdf_no(year=2026, form_no="18-1", seq=123456) == "PDF-2026-18-1-123456"


def test_pdf_columns_merge_and_hide() -> None:
    """表18-1：理论/实验两列在 PDF 合并回原版式（学时（理论/实验）），实验列隐藏。"""
    fields = _fields_from_seed("18-1")
    columns = pdf_columns(fields)
    labels = [c["label"] for c in columns]
    assert "学时（理论/实验）" in labels
    assert "实验学时" not in labels  # pdf_hide 生效
    merged = next(c for c in columns if c["label"] == "学时（理论/实验）")
    assert merged["merge_with"] == "lab_hours"
    row = {"theory_hours": 74, "lab_hours": "48/26"}
    text = form_pdf_service._cell_text(merged, row)  # noqa: SLF001
    assert text == "74（48/26）"  # 原表示例数据的版式（仅渲染样例，不作默认值）


# --------------------------------------------------------------------------- #
# 纯函数：DOCX 渲染
# --------------------------------------------------------------------------- #
def _read_docx(data: bytes) -> Any:
    return Document(io.BytesIO(data))


def test_render_docx_repeating_merges_hours() -> None:
    fields = _fields_from_seed("18-1")
    content = {
        "rows": [
            {"name": "张三", "course": "药剂学", "theory_hours": 48, "lab_hours": 26},
            {"name": "李四", "course": "药理学", "theory_hours": 54, "lab_hours": 0},
        ]
    }
    data = render_docx_bytes(
        form_no="18-1",
        form_name="教师授课情况",
        form_type=str(FormType.SEMESTER_TABLE),
        fields=fields,
        content=content,
        meta={
            "year_label": "2026-2027",
            "term_label": "第一学期",
            "college": "药学院",
            "department": "药剂学教研室",
            "responsible": "张三",
        },
        generated_at=NOW,
    )
    doc = _read_docx(data)
    assert "表18-1" in doc.paragraphs[0].text and "教师授课情况" in doc.paragraphs[0].text
    assert any("学年：2026-2027" in p.text and "第一学期" in p.text for p in doc.paragraphs)
    table = doc.tables[0]
    header = [cell.text for cell in table.rows[0].cells]
    assert "学时（理论/实验）" in header and "实验学时" not in header
    assert table.rows[1].cells[0].text == "张三"
    assert any(cell.text == "48（26）" for cell in table.rows[1].cells)
    assert any(cell.text == "54（0）" for cell in table.rows[2].cells)
    assert any("填表人：张三" in p.text and "2026-09-29" in p.text for p in doc.paragraphs)


def test_render_docx_doc_type() -> None:
    fields = _fields_from_seed("1")
    data = render_docx_bytes(
        form_no="1",
        form_name="发展史",
        form_type=str(FormType.DOC),
        fields=fields,
        content={"history": "从建院、建室写起，每年补充一次。"},
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )
    doc = _read_docx(data)
    assert any(p.text == "表1　发展史" for p in doc.paragraphs)
    assert any(p.text == "从建院、建室写起，每年补充一次。" for p in doc.paragraphs)


def test_render_docx_matrix() -> None:
    fields = _fields_from_seed("11")
    content = {"cells": {"初级职称__合计": "12", "初级职称__50岁以上": "1"}}
    data = render_docx_bytes(
        form_no="11",
        form_name="教师情况统计",
        form_type=str(FormType.MATRIX),
        fields=fields,
        content=content,
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )
    doc = _read_docx(data)
    table = doc.tables[0]
    assert table.rows[0].cells[0].text == "项目"
    assert table.rows[0].cells[1].text == "合计"
    labels = [table.rows[i].cells[0].text for i in range(1, len(table.rows))]
    assert "初级职称" in labels and "博士生导师" in labels  # 11 行项目逐行抽取
    row = next(r for r in table.rows if r.cells[0].text == "初级职称")
    assert row.cells[1].text == "12" and row.cells[2].text == "1"


def test_fill_template_appends_rows() -> None:
    template = Document()
    table = template.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    for i, label in enumerate(["序号", "姓名", "课程"]):
        table.rows[0].cells[i].text = label
    columns = [
        {"key": "name", "label": "姓名", "merge_with": None, "format": None},
        {"key": "course", "label": "课程", "merge_with": None, "format": None},
    ]
    sample = template.tables[0].add_row().cells
    sample[0].text = "99"
    sample[1].text = "旧示例"
    sample[2].text = "旧课程"
    assert fill_template(template, columns, [{"name": "张三", "course": "药剂学"}]) is True
    assert template.tables[0].rows[1].cells[0].text == "1"
    assert template.tables[0].rows[1].cells[1].text == "张三"
    assert template.tables[0].rows[1].cells[2].text == "药剂学"
    assert "旧示例" not in [c.text for c in template.tables[0].rows[1].cells]

    # 原版式表头含排版空格（如「姓 名」）也应匹配——空白归一化
    spaced = Document()
    table2 = spaced.add_table(rows=1, cols=2)
    table2.style = "Table Grid"
    table2.rows[0].cells[0].text = "姓 名"
    table2.rows[0].cells[1].text = "课 程"
    assert fill_template(spaced, columns, [{"name": "李四", "course": "药理学"}]) is True
    assert spaced.tables[0].rows[1].cells[0].text == "李四"
    assert spaced.tables[0].rows[1].cells[1].text == "药理学"

    # 表头不匹配 → 回退合成版式
    plain = Document()
    assert fill_template(plain, columns, [{"name": "张三", "course": "药剂学"}]) is False


# --------------------------------------------------------------------------- #
# 服务流转：生成 / 幂等 / 守卫
# --------------------------------------------------------------------------- #
class FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value

    def scalars(self) -> Any:
        return _ScalarResult(self._value)


class _ScalarResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def all(self) -> Any:
        return self._value if isinstance(self._value, list) else []


class _FakeNested:
    """Phase 62：保存点替身（异常继续向外抛，等价于回滚后调用方仍能看到冲突）。"""

    async def __aenter__(self) -> "_FakeNested":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class FakeSession:
    def __init__(self, existing: Any = None) -> None:
        self._existing = existing
        self.added: list[Any] = []
        self.flushed = 0

    async def execute(self, sql: Any) -> FakeResult:
        return FakeResult(self._existing)

    async def scalar(self, sql: Any) -> Any:
        # 2026-10-03：`generate_pdf` 会先取转换超时配置
        # （`system_config_service.password/conversion timeout` → `session.scalar`）。
        # 返回 None → 走默认超时；返回标量（非 list）由调用方决定。
        return self._existing if not isinstance(self._existing, list) else None

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 500
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    # Phase 62：PDF 登记行改为在保存点内插入（编号冲突可回滚重试）
    def begin_nested(self) -> Any:
        return _FakeNested()


class FakeDriver:
    def __init__(self) -> None:
        self.put: list[tuple[Path, str]] = []

    def put_stream(self, source_path: Path, object_key: str) -> None:
        self.put.append((source_path, object_key))


def _install_flow(monkeypatch, *, item_status: str = "completed", responsible: int = 7) -> None:
    instance = SimpleNamespace(
        id=50, form_id=9, version_id=11, task_item_id=1, year=2026, term=1,
        college_id=10, department_id=20,
    )
    form = ArchiveForm(
        id=9, form_no="18-1", name="教师授课情况",
        form_type=str(FormType.SEMESTER_TABLE), form_frequency="semester", status=1,
    )
    version = ArchiveFormVersion(id=11, form_id=9, version_no=1, template_path=None, status=1)
    item = SimpleNamespace(
        id=1, task_id=5, responsible_user_id=responsible, status=item_status,
    )

    async def _load(session, instance_id):  # noqa: ANN001, ANN202
        return instance, form, version, item, SimpleNamespace(
            content={"rows": [{"name": "张三", "course": "药剂学", "theory_hours": 48, "lab_hours": 26}]}
        )

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(id=task_id)

    async def _scope(session, principal, task):  # noqa: ANN001, ANN202
        return None

    async def _fields(session, version_id):  # noqa: ANN001, ANN202
        return _fields_from_seed("18-1")

    async def _labels(session, ids):  # noqa: ANN001, ANN202
        return {7: ("zhangsan", "张三")}

    async def _org_names(session, ids):  # noqa: ANN001, ANN202
        return {10: "药学院", 20: "药剂学教研室"}

    async def _seq(session, *, year, form_no):  # noqa: ANN001, ANN202
        return 1

    audits: list[dict[str, Any]] = []

    async def _audit(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        audits.append(kwargs)

    def _convert(source, output, *, timeout):  # noqa: ANN001, ANN202
        output.write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr(form_pdf_service.form_service, "_load_instance", _load)
    monkeypatch.setattr(form_pdf_service.task_repository, "get_task_by_id", _task)
    monkeypatch.setattr(task_service, "ensure_task_scope", _scope)
    monkeypatch.setattr(form_pdf_service.form_service, "_fields_of", _fields)
    monkeypatch.setattr(form_pdf_service.user_repository, "user_labels", _labels)
    monkeypatch.setattr(form_pdf_service.user_repository, "names_for_departments", _org_names)
    monkeypatch.setattr(form_pdf_service, "_next_seq", _seq)
    monkeypatch.setattr(form_pdf_service.audit_repository, "create_operation_log", _audit)
    monkeypatch.setattr(form_pdf_service.conversion_engine, "convert_office", _convert)
    monkeypatch.setattr(form_pdf_service, "validate_pdf", lambda path: 1)
    driver = FakeDriver()
    monkeypatch.setattr(form_pdf_service, "get_storage_driver", lambda: driver)
    return driver, audits, instance


def test_generate_pdf_success(monkeypatch) -> None:
    driver, audits, _instance = _install_flow(monkeypatch)
    session = FakeSession(existing=None)  # 无既有成果
    pdf = asyncio.run(
        generate_pdf(session, principal=_principal(user_id=99), instance_id=50, now=NOW)
    )
    # 落盘与登记
    assert len(driver.put) == 1
    assert driver.put[0][1].startswith("pdf/") and driver.put[0][1].endswith(".pdf")
    assert len(pdf.file_hash) == 64 and pdf.file_size > 0
    assert pdf.pdf_no == "PDF-2026-18-1-000001"
    assert pdf.file_name == "2026-2027_第一学期_18-1_教师授课情况_张三.pdf"
    assert pdf.storage_path == driver.put[0][1] and pdf.generated_by == 99
    assert session.flushed == 1 and len(session.added) == 1
    assert audits and audits[0]["module"] == "form_pdf"
    assert audits[0]["detail"]["form_no"] == "18-1"


def test_generate_pdf_idempotent_same_version(monkeypatch) -> None:
    driver, _audits, _instance = _install_flow(monkeypatch)
    existing = SimpleNamespace(id=777, pdf_no="PDF-2026-18-1-000001")
    session = FakeSession(existing=existing)
    pdf = asyncio.run(
        generate_pdf(session, principal=_principal(user_id=99), instance_id=50, now=NOW)
    )
    assert pdf is existing  # 同实例同版本幂等返回，不重复落盘
    assert driver.put == [] and session.added == []


@pytest.mark.parametrize(
    ("principal_id", "item_status", "message"),
    [
        (7, "completed", "不得对本人负责"),  # 自生成禁止
        (99, "reviewing", "审核通过后"),  # 未审核通过
    ],
)
def test_generate_pdf_guards(monkeypatch, principal_id: int, item_status: str, message: str) -> None:
    _install_flow(monkeypatch, item_status=item_status, responsible=7)
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            generate_pdf(
                FakeSession(), principal=_principal(user_id=principal_id), instance_id=50, now=NOW
            )
        )
    assert message in exc.value.message


def test_generate_pdf_requires_review_permission(monkeypatch) -> None:
    _install_flow(monkeypatch)
    teacher = _principal(user_id=99, scope=DataScope.SELF, roles=("TEACHER",))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            generate_pdf(FakeSession(), principal=teacher, instance_id=50, now=NOW)
        )
    # forbidden：403/FORBIDDEN（40300），消息点名缺 task:review
    assert exc.value.status_code == 403
    assert "task:review" in exc.value.message


def test_pdf_object_kind_is_dedicated_prefix(monkeypatch) -> None:
    """PDF 成果与档案转换产物同属 pdf/ 对象空间，但编号体系独立、可审计追溯。"""
    _install_flow(monkeypatch)
    driver = FakeDriver()
    monkeypatch.setattr(form_pdf_service, "get_storage_driver", lambda: driver)
    session = FakeSession(existing=None)
    pdf = asyncio.run(
        generate_pdf(session, principal=_principal(user_id=99), instance_id=50, now=NOW)
    )
    assert isinstance(pdf, ArchiveFormPdf)
    assert pdf.storage_path.split("/")[0] == "pdf"


# --------------------------------------------------------------------------- #
# Phase 22.7：多矩阵/多区块渲染
# --------------------------------------------------------------------------- #
def _render_bytes(form_no: str, form_type: str, content: dict[str, Any]) -> Any:
    return _read_docx(
        render_docx_bytes(
            form_no=form_no,
            form_name="测试",
            form_type=form_type,
            fields=_fields_from_seed(form_no),
            content=content,
            meta={"year_label": "2026-2027", "term_label": "全学年"},
            generated_at=NOW,
        )
    )


def test_render_table19_dual_matrix() -> None:
    """表19 双矩阵：人数版 + 学时版两个矩阵都要出现在 PDF。"""
    doc = _render_bytes(
        "19",
        str(FormType.MATRIX),
        {"cells": {"理论课__正高职-人数": "3"}},
    )
    titles = [p.text for p in doc.paragraphs]
    assert "教师授课人数统计" in titles
    assert "教师授课学时统计" in titles
    tables = doc.tables
    assert len(tables) == 2
    assert "正高职-人数" in [c.text for c in tables[0].rows[0].cells]
    assert "正高职-学时" in [c.text for c in tables[1].rows[0].cells]


def test_render_table77_book_catalog_rows() -> None:
    """表 77（Phase 262）：按《2025图书目录-评估完整.doc》重设计成**重复表** —— 一行一本书。

    源文档是一张 304 行 × 6 列的清单（序号/名称/主编/出版社/出版日期/种类），
    所以这里的断言也按"行"来：书名、主编、种类都要落在同一张合成表里。
    「序号」由行号生成，不设字段（Phase 230/253 口径）。
    """
    doc = _render_bytes(
        "77",
        str(FormType.REPEATING),
        {
            "rows": [
                {
                    "name": "数据库系统概论",
                    "editor": "王珊",
                    "publisher": "高等教育出版社",
                    "publish_date": "2008.04",
                    "category": "专业图书",
                },
                {
                    "name": "Photoshop 图像处理",
                    "editor": "李四",
                    "publisher": "机械工业出版社",
                    "publish_date": "2020.11",
                    "category": "公共图书",
                },
            ]
        },
    )
    titles = [p.text for p in doc.paragraphs]
    # `_render_bytes` 传的表名是「测试」，所以只钉表号
    assert any("77" in text for text in titles)
    # 所有单元格拼起来找关键字：合成行表里"一行一条"才会出现下面这些组合
    body = "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells
    )
    for expect in ("名称", "主编", "出版社", "出版日期", "种类"):
        assert expect in body, f"表头缺少「{expect}」"
    for expect in ("数据库系统概论", "王珊", "2008.04", "专业图书", "Photoshop 图像处理"):
        assert expect in body, f"内容缺少「{expect}」"

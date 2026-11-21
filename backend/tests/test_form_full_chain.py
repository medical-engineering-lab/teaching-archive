"""Phase 22.10：全链路自动测试（按表型抽样）。

六种表型各取一张代表表（配置驱动，非逐表手测）：

- 普通重复表 → 表2；富文本/文字表 → 表1；学期表 → 表18-1；
- 矩阵表（auto_compute 双矩阵）→ 表19；综合表（多区块）→ 表77；附件表 → 表79-1。

链路：**seed 配置 → 构造填报内容 → 严格校验（提交口径）→ has_content →
矩阵自动计算 → PDF 渲染**——全用真实 `SEED_FORM_FIELDS`，任何配置回退
（字段缺失/类型错误/矩阵规则破坏/渲染分支缺失）立即红灯。

附件链路（Phase 22.6 服务）：上传前置校验、上传落库+审计、删除权限。
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import (
    ALL_PERMISSION_CODES,
    DEFAULT_EXTENSIONS,
    ROLE_PERMISSIONS,
)
from app.models.enums import DataScope, FormFieldType, FormType
from app.models.form import ArchiveFormField
from app.services import form_attachment_service, form_service
from app.services.form_pdf_service import render_docx_bytes

from scripts.seed_forms import SEED_FORM_FIELDS

NOW = datetime(2026, 9, 29, 12, 0, 0)

# 表型 → 代表表号（覆盖六种渲染分支与 22.6/22.7/22.8 特殊能力）
REPRESENTATIVES: dict[str, str] = {
    "repeating": "2",  # 学院、教研室历届负责人
    "doc": "1",  # 发展史（富文本长文本）
    "semester_table": "18-1",  # 教师任课情况
    "matrix": "19",  # 授课情况汇总（双矩阵 + 自动计算）
    "composite": "77",  # 图书资料（多区块：双矩阵 + textarea）
    # attachment 见 test_attachment_*；79-1 的 content 为平铺字段 + 附件字段
    "attachment": "79-1",
}


def _principal(
    user_id: int = 7,
    scope: DataScope = DataScope.DEPARTMENT,
    roles: tuple[str, ...] = ("TEACHER",),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="教师",
        college_id=10,
        department_id=20,
        roles=roles,
        permissions=frozenset(ROLE_PERMISSIONS.get(roles[0], ()))  # type: ignore[arg-type]
        or frozenset(ALL_PERMISSION_CODES),
        data_scope=scope,
    )


def _fields_from_seed(form_no: str) -> list[ArchiveFormField]:
    return [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=i,
        )
        for i, spec in enumerate(SEED_FORM_FIELDS[form_no], start=1)
    ]


def _sample_value(field_type: str, label: str, options: dict[str, Any] | None) -> Any:
    """按字段类型给中性示例值（一律手工构造，不引用 docx 历史示例数据）。"""
    if field_type == str(FormFieldType.NUMBER):
        return 5
    if field_type == str(FormFieldType.DATE):
        return "2026-09-01"
    if field_type == str(FormFieldType.SELECT):
        choices = ((options or {}).get("choices") or ["是"])
        return choices[0]
    if field_type == str(FormFieldType.TEXTAREA):
        return f"{label}测试内容。\n第二段长文本，验证 PDF 分段渲染不破坏版式。"
    # Phase 230：字段可能带 `options.pattern`（如「起止时间」要求 2020-09 至 2024-06），
    # 示例值必须自己符合写法 —— 否则这条链路测的就是「非法值也能过」。
    pattern = (options or {}).get("pattern")
    if pattern:
        for candidate in ("2023-09 至 2024-06", "2023-09", "2023"):
            if re.fullmatch(pattern, candidate):
                return candidate
    return f"{label}示例"


def content_for(form_no: str) -> dict[str, Any]:
    """按表单配置构造合法填报内容（矩阵只填基础数字，合计/% 交给系统算）。"""
    form_type = SEED_FORM_FIELDS and None  # 占位：类型从 catalog 取（见下方 form_type）
    _ = form_type
    content: dict[str, Any] = {}
    cells: dict[str, str] = {}
    has_matrix = False
    for spec in SEED_FORM_FIELDS[form_no]:
        field_type = spec["field_type"]
        if field_type == str(FormFieldType.MATRIX):
            has_matrix = True
            options = spec.get("options") or {}
            for row in options.get("rows") or []:
                for col in options.get("columns") or []:
                    if "合计" in col or "%" in col:
                        continue  # 自动计算列不手填
                    cells[f"{row}__{col}"] = "4"
        elif field_type == str(FormFieldType.ATTACHMENT):
            continue  # 附件走附件表，不进 content
        else:
            content[spec["key"]] = _sample_value(field_type, spec["label"], spec.get("options"))
    if has_matrix:
        content["cells"] = cells
    if _row_table_hint(form_no) in ("repeating", "semester_table"):
        content = {"rows": [dict(content)]}
    return content


def _row_table_hint(form_no: str) -> str:
    """行表型标记（测试内自用；真实类型来自 form_type_for）。"""
    from scripts.seed_forms import form_type_for

    return form_type_for(form_no)


@pytest.mark.parametrize(
    ("form_no", "form_type"),
    [
        ("2", str(FormType.REPEATING)),
        ("1", str(FormType.DOC)),
        ("18-1", str(FormType.SEMESTER_TABLE)),
        ("19", str(FormType.MATRIX)),
        ("77", str(FormType.COMPOSITE)),
        ("79-1", str(FormType.COMPOSITE)),
    ],
)
def test_full_chain_config_to_pdf(form_no: str, form_type: str) -> None:
    """全链路：配置 → 内容 → 严格校验 → has_content → （矩阵计算）→ PDF 渲染。"""
    fields = _fields_from_seed(form_no)
    specs = form_service.specs_from_fields(fields)
    content = content_for(form_no)

    # 1) 提交口径严格校验必须零错误（必填纪律 + 类型合法）
    errors = form_service.validate_content(specs, form_type, content, strict=True)
    assert errors == [], f"表{form_no} 严格校验失败: {errors}"

    # 2) 有内容判定
    assert form_service.has_content(form_type, content) is True

    # 3) 矩阵自动计算（表19：基础数字 4×2 → 合计 8）
    if form_type == str(FormType.MATRIX):
        matrix_spec = next(
            s for s in SEED_FORM_FIELDS[form_no] if s["field_type"] == str(FormFieldType.MATRIX)
        )
        computed = form_service.compute_matrix_cells(
            matrix_spec.get("options") or {}, dict(content["cells"])
        )
        assert any("合计" in key for key in computed), "合计列未被自动计算"
        assert all("NaN" not in v and v != "" for v in computed.values())

    # 4) PDF 渲染（合成版式回退路径，无需 LibreOffice）
    docx_bytes = render_docx_bytes(
        form_no=form_no,
        form_name=f"表{form_no}测试",
        form_type=form_type,
        fields=fields,
        content=content,
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )
    assert docx_bytes and docx_bytes[:2] == b"PK"  # 合法 DOCX（ZIP 容器）


def test_matrix_auto_compute_only_fills_base_numbers() -> None:
    """19/77 矩阵：用户不填合计/%，系统计算结果覆盖全部自动列。"""
    for form_no in ("19", "77"):
        content = content_for(form_no)
        for spec in SEED_FORM_FIELDS[form_no]:
            if spec["field_type"] != str(FormFieldType.MATRIX):
                continue
            options = spec.get("options") or {}
            cells = dict(content["cells"])
            computed = form_service.compute_matrix_cells(options, cells)
            for row in options.get("rows") or []:
                for col in options.get("columns") or []:
                    if "合计" in col or "%" in col:
                        key = f"{row}__{col}"
                        assert key in computed and computed[key], (
                            f"表{form_no} 自动列 {key} 未计算"
                        )


# --------------------------------------------------------------------------- #
# 附件链路（Phase 22.6 服务）
# --------------------------------------------------------------------------- #
class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalars(self) -> "_FakeResult":
        return self

    def all(self) -> list[Any]:
        return []

    def first(self) -> Any:
        # Phase 64：`entry_for_instance` 用 `.scalars().first()` 反查维护档案年度记录；
        # 这些用例都是非维护档案（任务项 / 手工），返回 None 即走原链路。
        return None

    def scalar_one_or_none(self) -> Any:
        return self._value


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0
        self._store: dict[tuple[type, int], Any] = {}

    async def get(self, model: type, pk: int) -> Any:
        return self._store.get((model, pk))

    async def execute(self, _sql: Any) -> _FakeResult:
        return _FakeResult(None)

    async def scalar(self, _sql: Any) -> Any:
        # Phase 116 A1：材料链扩展白名单改为读全局配置（`upload.allowed_extensions`）
        # —— 假会话不模拟配置行，返回 None 即由仓储回退种子默认（13 项，含 `.gif`）。
        return None

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 900 + len(self.added)
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


class _FakeDriver:
    def __init__(self) -> None:
        self.put: list[str] = []
        self.deleted: list[str] = []

    def put_stream(self, _path: Any, object_key: str) -> None:
        self.put.append(object_key)

    def delete(self, object_key: str) -> None:
        self.deleted.append(object_key)


def _stub_load(monkeypatch: pytest.MonkeyPatch, status: str = "pending") -> Any:
    """替身 _load_for_rights：返回 (instance, item, task) 三元组，不走数据库。

    2026-10-03 同步生产 `_load_for_rights()` 的新返回值（早期版本为二元组
    `(instance, (item, task))`，`upload`/`delete_attachment` 按 3 路解包）。
    """
    from types import SimpleNamespace

    instance = SimpleNamespace(id=1, task_item_id=1, version_id=99)
    item = SimpleNamespace(id=1, task_id=5, status=status, responsible_user_id=7)
    task = SimpleNamespace(id=5)

    async def _load(session: Any, *, instance_id: int) -> Any:
        return instance, item, task

    monkeypatch.setattr(form_attachment_service, "_load_for_rights", _load)
    monkeypatch.setattr(form_attachment_service.audit_repository, "create_operation_log", _noop)
    return instance, item


async def _noop(*_args: Any, **_kwargs: Any) -> None:
    return None


def _stub_fields(monkeypatch: pytest.MonkeyPatch, form_no: str) -> None:
    async def _fields(_session: Any, _version_id: int) -> list[ArchiveFormField]:
        return _fields_from_seed(form_no)

    monkeypatch.setattr(form_attachment_service.form_service, "_fields_of", _fields)


def test_material_whitelist_reads_global_config() -> None:
    """Phase 116 A1：材料 / 表单附件链的扩展白名单读**全局配置**，不再是模块硬编码。

    - **库值优先**：`upload.allowed_extensions = [".pdf"]` → `.docx` 被拒
      （旧 11 项硬编码会放行 —— 本条即回归保护）；
    - **缺行回退种子默认**：`DEFAULT_EXTENSIONS`（13 项，含 `.gif` / `.jpeg`），
      即 A1 落地的**行为增量** —— 材料链开始接受 `.gif` / `.jpeg`；
    - **20MB 上限保留**（Q2 已裁定两层上限合理）。
    """

    class _ConfigSession:
        """只答 `scalar`（配置读取）的替身；任何真实 SQL 都不会走到这里。"""

        def __init__(self, value: Any) -> None:
            self._value = value

        async def scalar(self, _sql: Any) -> Any:
            return None if self._value is None else {"value": self._value}

    narrowed = asyncio.run(
        form_attachment_service.allowed_extensions_for_upload(_ConfigSession([".pdf"]))
    )
    assert narrowed == {".pdf"}
    assert form_attachment_service.validate_upload("a.docx", 10, narrowed) is not None
    assert form_attachment_service.validate_upload("a.pdf", 10, narrowed) is None

    fallback = asyncio.run(
        form_attachment_service.allowed_extensions_for_upload(_ConfigSession(None))
    )
    assert fallback == {e.lower() for e in DEFAULT_EXTENSIONS}
    # A1 的行为增量：全局默认含 `.gif` / `.jpeg`，材料链不再拦它们
    assert form_attachment_service.validate_upload("动图.gif", 10, fallback) is None
    assert form_attachment_service.validate_upload("照片.jpeg", 10, fallback) is None
    # 不传白名单时的兜底口径 = 全局默认（与 `resolve_allowed_extensions` 同源）
    assert form_attachment_service.validate_upload("动图.gif", 10) is None
    assert form_attachment_service.validate_upload("virus.exe", 10) is not None
    # 20MB 上限保留（Q2）
    assert form_attachment_service.validate_upload("a.pdf", 20 * 1024 * 1024) is None
    assert (
        form_attachment_service.validate_upload("a.pdf", 20 * 1024 * 1024 + 1) is not None
    )


def test_attachment_user_side_entries_are_gone() -> None:
    """Phase 154 第 2 批：表单附件的上传 / 删除 / 下载用户侧能力已删除。

    保留的是**文件校验**（白名单 + 20MB）—— 文件材料的创建仍走这套校验。
    """
    for name in (
        "upload",
        "list_attachments",
        "list_attachments_for_task_item",
        "delete_attachment",
        "attachment_for_download",
        "preview_pdf",
    ):
        assert not hasattr(form_attachment_service, name), f"{name} 应已下线"
    assert hasattr(form_attachment_service, "validate_upload")
    assert hasattr(form_attachment_service, "allowed_extensions_for_upload")

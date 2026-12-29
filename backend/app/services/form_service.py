"""在线表单引擎（Phase 18）。

职责与口径（`docs/archive-forms.md`）：

- **审核单元仍是任务项**：实例与数据不设状态列；可编辑性由任务项状态派生——
  `pending/overdue/rejected` 可改，`submitted/reviewing/completed` 锁定（服务层强制）。
- **提交前置放宽**：任务项提交时「已有有效档案」或「已填写表单实例（内容非空）」其一即可；
  走表单路径时按字段定义做严格校验（必填完整，缺项点名）。
- **校验分两档**：草稿宽松（类型/选项/行数上限），提交严格（required 完整）。
- 权限沿用现有体系，不新增权限码：填报=负责人本人或 `task:manage`；查看=任务数据范围
  （`task:review` 审核人天然在范围内）。
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, conflict, forbidden, not_found
from app.models.enums import (
    ArchiveMemberRole,
    ArchiveStatus,
    ArchiveType,
    FormFieldType,
    FormType,
    OperationType,
    TaskItemStatus,
)
from app.models.form import (
    ArchiveForm,
    ArchiveFormAttachment,
    ArchiveFormData,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormVersion,
)
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
from app.repositories import category_repository, form_catalog_repository, task_repository
from app.schemas.forms import (
    DraftSaveRequest,
    DraftSaveResult,
    FormCreate,
    FormDetailRead,
    FormFieldRead,
    FormInstanceRead,
    FormRead,
    FormTopicRead,
    FormUpdate,
    FormVersionRead,
)
from app.services import task_service

# 可编辑的任务项状态（与提交前置一致：pending/overdue/rejected）
# 注意：这里只放**任务项**（`archive_annual_task_item`）的状态。维护档案年度记录的新状态
# `draft` 不并入此处 —— 它由 `archive_entry_service.can_edit_entry` 单独判定，
# 以免污染「任务项状态集合」的不变式（见 tests/test_form_engine.py）。
EDITABLE_ITEM_STATUSES = ("pending", "overdue", "rejected")
# 2026-12-21：200 → 2000 —— 「表56 学生奖励记录」的 Word 原表有 561 行，
# 「上传 Word 导入」一次导入后保存不能被 200 行上限挡掉；前端的「每页 20 行」分页
# 与后端逐行校验在 561 行量级都无压力（校验是纯内存循环）。
MAX_ROWS = 2000
# 表单在严格校验时视为"有内容"所需的最小行数
MIN_ROWS_SUBMIT = 1

_ROW_TABLE_TYPES = (str(FormType.REPEATING), str(FormType.SEMESTER_TABLE))


@dataclass(frozen=True)
class FieldSpec:
    """校验用的字段规格（从 ORM 抽取的轻量视图）。"""

    key: str
    label: str
    field_type: str
    required: bool
    choices: tuple[str, ...]
    # Phase 230：文本字段的写法约束（`options.pattern`），与给用户看的提示（`options.placeholder`）
    pattern: str = ""
    pattern_hint: str = ""


def specs_from_fields(fields: list[ArchiveFormField]) -> list[FieldSpec]:
    return [
        FieldSpec(
            key=f.key,
            label=f.label,
            field_type=str(f.field_type),
            required=bool(f.required),
            choices=tuple((f.options or {}).get("choices") or []),
            pattern=str((f.options or {}).get("pattern") or ""),
            pattern_hint=str((f.options or {}).get("placeholder") or ""),
        )
        for f in fields
    ]


# --------------------------------------------------------------------------- #
# 纯函数：内容校验
# --------------------------------------------------------------------------- #
def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


#: 日期字段里被认作「年月日分隔符」的字符：半角 `- / .`、全角 `－ ／ ．`、
#: 各种连接号（连字符/长横线/减号/波浪）、中文「年月日」。
_DATE_SEPARATORS = r"[-/.－／．‐‑‒–—―−~～年月日]"
_DATE_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _normalize_date(value: Any) -> str | None:
    """把日期字段的常见写法归一成 `YYYY-MM-DD`；认不出返回 None。

    2026-12-22 用户反馈 T04「时间」保存报「必须是日期」：前端日期控件在手输/粘贴
    或浏览器回填时，可能传出带空白的 `2027-03-30 `、`2027-3-30`、`2027/03/30`
    或 ISO 时间串 `2027-03-30T00:00:00+08:00`。这些值在界面上看着就是合法日期，
    直接 `fromisoformat` 会拒掉整张表 —— 这里先按常见写法解析，再统一成 ISO。

    2026-12-23 用户再次反馈：老缓存前端 / 导入文本会出现更多形态，一并兜住：
    - 全角 / 长横线 / 中文年月日：`2027－08－14`、`2027—08—14`、`2027年08月14日`、`2027年8月`；
    - 无分隔：`20270814`；
    - 带星期/括号后缀：`2027-08-14（周一）`；
    - JS `Date.prototype.toString()`：`Mon Aug 14 2027 00:00:00 GMT+0800 (中国标准时间)`。
    解析结果仍用 `dt.date(...)` 做真实日历校验（`2027-02-30` 拒绝）。
    """
    text = str(value).strip()
    if not text:
        return None
    # JS Date 的 toString / toUTCString 形态：`Mon Aug 14 2027 ...` / `Aug 14 2027 ...`
    js_date = re.match(
        r"^(?:[A-Za-z]{3,9}\s+)?([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b",
        text,
    )
    if js_date:
        month = _DATE_MONTH_NAMES.get(js_date.group(1).lower()[:3])
        if month is not None:
            try:
                return dt.date(int(js_date.group(3)), month, int(js_date.group(2))).isoformat()
            except ValueError:
                return None
    # ISO 日期时间（带 T 或空格的时间部分）只取日期段
    if "T" in text or " " in text:
        text = re.split(r"[T ]", text, maxsplit=1)[0]
    # 去掉括号 / 星期后缀（如「2027-08-14（周一）」「2027-08-14星期一」）
    text = re.sub(r"[（(].*$", "", text).strip()
    text = re.sub(r"(星期|周)[一二三四五六日天]$", "", text).strip()
    # 中文年月日形态：2027年08月14日 / 2027年8月
    cn = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日?)?", text)
    if cn:
        year, month = int(cn.group(1)), int(cn.group(2))
        day = int(cn.group(3)) if cn.group(3) else 1
        try:
            return dt.date(year, month, day).isoformat()
        except ValueError:
            return None
    # 无分隔：20270814
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if compact:
        try:
            return dt.date(int(compact.group(1)), int(compact.group(2)), int(compact.group(3))).isoformat()
        except ValueError:
            return None
    match = re.fullmatch(
        rf"(\d{{4}})\s*{_DATE_SEPARATORS}\s*(\d{{1,2}})\s*{_DATE_SEPARATORS}\s*(\d{{1,2}})",
        text,
    )
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _check_value(spec: FieldSpec, value: Any) -> str | None:
    """单值类型校验；返回错误信息（None=通过）。空值交给 required 检查。"""
    if _is_blank(value):
        return None
    if spec.field_type == str(FormFieldType.NUMBER):
        try:
            float(value)
        except (TypeError, ValueError):
            return f"「{spec.label}」必须是数字"
    elif spec.field_type == str(FormFieldType.SELECT):
        if str(value) not in spec.choices:
            return f"「{spec.label}」必须是以下选项之一：{'/'.join(spec.choices)}"
    elif spec.field_type == str(FormFieldType.DATE):
        if _normalize_date(value) is None:
            return f"「{spec.label}」必须是日期（YYYY-MM-DD）"
    elif spec.field_type in (str(FormFieldType.TEXT), str(FormFieldType.TEXTAREA)):
        if not isinstance(value, str):
            return f"「{spec.label}」必须是文本"
        # Phase 230：字段定义了写法（如「起止时间」必须是 2020-09 至 2024-06）就按它卡。
        # 这类字段不能简单换成 date（「至今」不是日期），但又不能继续放任自由文本。
        if spec.pattern and re.fullmatch(spec.pattern, value.strip()) is None:
            hint = spec.pattern_hint or spec.pattern
            return f"「{spec.label}」格式不正确，{hint}"
    return None


def validate_content(
    specs: list[FieldSpec],
    form_type: str,
    content: dict[str, Any] | None,
    *,
    strict: bool,
) -> list[str]:
    """内容校验（纯函数）。返回错误列表（空 = 通过）。

    - 重复表类（`repeating`/`semester_table`）：`{"rows": [...]}`，逐行校验；
      `strict` 时要求至少一行、且每行必填字段完整；
    - 矩阵类（`matrix`）：`{"cells": {"<行>__<列>": value}}`；`strict` 时要求至少一格
      （逐格数值校验与自动计算留 Phase 22 批量配置时完善）；
    - 其余类型：`{key: value}`，`strict` 时要求必填字段非空。
    草稿（`strict=False`）只做类型/选项/结构校验，不检查必填。
    """
    errors: list[str] = []
    data = content or {}
    if form_type == str(FormType.MATRIX):
        cells = data.get("cells")
        if cells is None:
            cells = {}
        if not isinstance(cells, dict):
            return ["内容结构错误：cells 必须是对象"]
        if strict and spec_required_matrix(specs) and not cells:
            errors.append("矩阵尚未填写任何数据")
        return errors
    if form_type in _ROW_TABLE_TYPES:
        rows = data.get("rows")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            return ["内容结构错误：rows 必须是数组"]
        if len(rows) > MAX_ROWS:
            return [f"行数超过上限（{MAX_ROWS} 行）"]
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                errors.append(f"第 {index} 行结构错误")
                continue
            for spec in specs:
                # Phase 241：附件列的值由附件表承载（`{attachment_id, file_name, file_size}`），
                # 不做文本校验；归属校验在保存服务里按实例做（见 `_ensure_field_attachments_owned`）。
                if spec.field_type == str(FormFieldType.ATTACHMENT):
                    continue
                value = row.get(spec.key)
                message = _check_value(spec, value)
                if message:
                    errors.append(f"第 {index} 行 {message}")
                if strict and spec.required and _is_blank(value):
                    errors.append(f"第 {index} 行「{spec.label}」为必填项")
        if strict and len(rows) < MIN_ROWS_SUBMIT:
            errors.append("至少填写一行数据")
        return errors

    for spec in specs:
        # attachment 字段的值由附件表承载（Phase 22.6），不在 content 内校验
        if spec.field_type == str(FormFieldType.ATTACHMENT):
            continue
        value = data.get(spec.key)
        message = _check_value(spec, value)
        if message:
            errors.append(message)
        if strict and spec.required and _is_blank(value):
            errors.append(f"「{spec.label}」为必填项")
    return errors


async def _ensure_field_attachments_owned(
    session: AsyncSession, *, instance_id: int, content: dict[str, Any] | None
) -> None:
    """Phase 241：content 里引用的附件必须**属于本实例且未软删**。

    没有这层，填报人可以在 `content` 里手写别人的 `attachment_id` —— 下载端点只校验
    「这个实例你看不看得见」，附件 id 一旦被写进自己的内容就成了"自己的"。
    """
    from app.services import form_field_attachment_service

    referenced = form_field_attachment_service.collect_attachment_ids(content)
    if not referenced:
        return
    owned = await form_field_attachment_service.collect_owned_attachments(
        session, instance_id=int(instance_id), content=content
    )
    if referenced - owned:
        raise bad_request(
            "佐证附件引用无效（可能已被替换或删除），请重新上传后再保存",
            ErrorCode.INVALID_PARAMETER,
        )


def normalize_date_fields(
    specs: list[FieldSpec], form_type: str, content: dict[str, Any]
) -> dict[str, Any]:
    """保存前把日期字段归一成 `YYYY-MM-DD`（原地生成新对象，不改调用方字典）。

    `date` 字段接受 `2027-3-30` / `2027/03/30` / ISO 时间串等写法，校验通过后
    统一落成标准形态，否则下次回显时日期控件可能识别不了。
    """
    date_specs = [spec for spec in specs if spec.field_type == str(FormFieldType.DATE)]
    if not date_specs:
        return content
    keys = {spec.key for spec in date_specs}
    result = dict(content)
    rows = result.get("rows")
    if form_type in _ROW_TABLE_TYPES and isinstance(rows, list):
        normalized_rows = []
        for row in rows:
            if not isinstance(row, dict):
                normalized_rows.append(row)
                continue
            item = dict(row)
            for key in keys:
                if key in item:
                    normalized = _normalize_date(item[key])
                    if normalized is not None:
                        item[key] = normalized
            normalized_rows.append(item)
        result["rows"] = normalized_rows
    else:
        for key in keys:
            if key in result:
                normalized = _normalize_date(result[key])
                if normalized is not None:
                    result[key] = normalized
    return result


def spec_required_matrix(specs: list[FieldSpec]) -> bool:
    """矩阵字段是否必填（矩阵表通常只有一个 matrix 字段）。"""
    return any(s.field_type == str(FormFieldType.MATRIX) and s.required for s in specs)


# --------------------------------------------------------------------------- #
# Phase 22.6：矩阵自动计算（用户只填基础数字，合计与百分比由系统算）
# --------------------------------------------------------------------------- #
def _as_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text_value = str(value).strip().rstrip("%")
    try:
        return float(text_value)
    except ValueError:
        return None


def _fmt_number(value: float) -> str:
    """整数去小数点，百分比保留 1 位小数。"""
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def compute_matrix_cells(options: dict[str, Any], cells: dict[str, Any]) -> dict[str, Any]:
    """矩阵自动计算（纯函数，`options.auto_compute` 启用；服务端与前端同规则）。

    约定式规则（由表头命名驱动，不写死表号）：

    - 列名含「合计」→ 该列 = 同行**其余数值列**之和；
    - 列名含「%」→ 分子 = 同前缀主列（`X-%` ← `X-人数`/`X-学时`），
      分母 = 行内「合计」列；分母缺失/为 0 时保持空白。

    覆盖表11（合计列）与表19（合计列 + % 列）；非数值单元格不参与计算。
    """
    if not options.get("auto_compute"):
        return cells
    columns = [str(c) for c in options.get("columns") or []]
    rows = [str(r) for r in options.get("rows") or []]
    out = dict(cells)

    def _num(row: str, col: str) -> float | None:
        return _as_number(out.get(f"{row}__{col}"))

    sum_cols = [c for c in columns if "合计" in c]
    pct_cols = [c for c in columns if "%" in c]
    base_cols = [c for c in columns if "合计" not in c and "%" not in c]

    for row in rows:
        # 合计列 = 其余数值列之和
        if len(sum_cols) == 1:
            total = 0.0
            has_value = False
            for col in base_cols:
                value = _num(row, col)
                if value is not None:
                    total += value
                    has_value = True
            if has_value:
                out[f"{row}__{sum_cols[0]}"] = _fmt_number(total)
        # % 列 = 同组主列 / 合计（组 = `-%` 前的类别前缀，如 正高职-% ← 正高职-人数）
        denominator = _num(row, sum_cols[0]) if len(sum_cols) == 1 else None
        for col in pct_cols:
            prefix = col.split("%")[0].rstrip("-")
            base = next(
                (c for c in base_cols if c.split("-")[0] == prefix.split("-")[0]),
                prefix,
            )
            numerator = _num(row, base)
            if numerator is None or not denominator:
                continue
            out[f"{row}__{col}"] = _fmt_number(round(numerator / denominator * 100, 1))
    return out


def has_content(form_type: str, content: dict[str, Any] | None) -> bool:
    """内容是否非空（提交前置：走表单路径时必须非空）。"""
    if not content:
        return False
    if form_type == str(FormType.MATRIX):
        cells = content.get("cells")
        return isinstance(cells, dict) and len(cells) > 0
    if form_type in _ROW_TABLE_TYPES:
        rows = content.get("rows")
        return isinstance(rows, list) and len(rows) > 0
    return any(not _is_blank(value) for value in content.values())


def is_editable(item_status: str) -> bool:
    """任务项状态 → 表单可编辑（与提交前置一致）。"""
    return item_status in EDITABLE_ITEM_STATUSES


# --------------------------------------------------------------------------- #
# 仓储式内部查询
# --------------------------------------------------------------------------- #
async def _get_form_or_404(session: AsyncSession, form_id: int) -> ArchiveForm:
    form = await session.get(ArchiveForm, form_id)
    if form is None:
        raise not_found("表单不存在", ErrorCode.NOT_FOUND)
    return form


async def _active_version(
    session: AsyncSession, form_id: int
) -> ArchiveFormVersion | None:
    stmt = (
        select(ArchiveFormVersion)
        .where(ArchiveFormVersion.form_id == form_id, ArchiveFormVersion.status == 1)
        .order_by(ArchiveFormVersion.version_no.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _fields_of(session: AsyncSession, version_id: int) -> list[ArchiveFormField]:
    stmt = (
        select(ArchiveFormField)
        .where(ArchiveFormField.version_id == version_id)
        .order_by(ArchiveFormField.sort_order.asc(), ArchiveFormField.id.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def _get_item(session: AsyncSession, task_item_id: int) -> ArchiveAnnualTaskItem:
    item = await session.get(ArchiveAnnualTaskItem, task_item_id)
    if item is None or item.deleted_at is not None:
        raise not_found("任务项不存在", ErrorCode.NOT_FOUND)
    return item


async def _load_instance(
    session: AsyncSession, instance_id: int
) -> tuple[
    ArchiveFormInstance,
    ArchiveForm,
    ArchiveFormVersion,
    ArchiveAnnualTaskItem | None,
    ArchiveFormData | None,
]:
    instance = await session.get(ArchiveFormInstance, instance_id)
    if instance is None:
        raise not_found("表单实例不存在", ErrorCode.NOT_FOUND)
    form = await _get_form_or_404(session, instance.form_id)
    version = await session.get(ArchiveFormVersion, instance.version_id)
    if version is None:
        raise not_found("表单版本不存在", ErrorCode.NOT_FOUND)
    item = (
        await _get_item(session, instance.task_item_id)
        if instance.task_item_id is not None
        else None
    )
    data = await session.execute(
        select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
    )
    return instance, form, version, item, data.scalar_one_or_none()


async def _ensure_view_rights(
    session: AsyncSession,
    principal: Principal,
    task: ArchiveAnnualTask,
) -> None:
    """查看：复用任务数据范围（组织范围；SELF 仅本人负责项）。

    审核人（`task:review` 的学院/教研室管理员）天然在组织范围内，无需额外分支。
    """
    await task_service.ensure_task_scope(session, principal, task)


def _ensure_edit_rights(principal: Principal, item: ArchiveAnnualTaskItem) -> None:
    """编辑：负责人本人，或持 `form:fill` 的管理员（管理员代填）。

    Phase 23 阶段四 4.3：管理员分支由 `task:manage` 改为 `form:fill`（form:fill 仅授予
    管理角色，教师始终走"负责人本人"分支 → 行为不变）。
    """
    if item.responsible_user_id == principal.user_id:
        return
    if principal.has_permission("form:fill"):
        return
    raise forbidden("只有负责人本人或具备代填权限的管理员可以填写", ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 实例权限
# --------------------------------------------------------------------------- #
async def _ensure_archive_instance_editable(
    session: AsyncSession,
    principal: Principal,
    instance: ArchiveFormInstance,
) -> None:
    # Phase 154 §1.2：**档案审核中（submitted / reviewing）→ 一律拒绝写入**，
    # 对所有身份（含超管、含归档后可直接改的管理员）生效。
    #
    # 这是线上 BUG 的根因所在（archive 699：`PROJECT + submitted + ARCHIVE_SUBMIT`
    # 仍能被改动）：原实现只挡 `archived` / `void`，`submitted` 一路放行，
    # 于是「已提交待审」的项目档案还能直接改表内容 —— 审核人看到的与落库的不一致。
    # 放在函数**最前面**，早于「归档后管理员直改」豁免与维护档案分支，避免任何旁路。
    if instance.archive_id is not None:
        from app.models.archive import Archive as _Archive

        _reviewing = await session.get(_Archive, int(instance.archive_id))
        if _reviewing is not None:
            _review_status = str(
                getattr(getattr(_reviewing, "status", None), "value", getattr(_reviewing, "status", ""))
            )
            if _review_status in ("submitted", "reviewing"):
                raise forbidden(
                    "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
                    ErrorCode.FORBIDDEN,
                )
    # Phase 91b 3：**归档后的项目档案**——超管 / 学院 / 教研**直接可改**
    # （与 project_instance_edit_gate / 删除权分级**同源**，复用同一个学院档判据）。
    # 教师（负责人 / 协作人）归档后仍只读；首次保存自动进「修改中」，
    # 提交后走 amend 审核，**审核通过才是终版**。
    if instance.archive_id is not None:
        from app.models.archive import Archive as _Archive
        from app.services import archive_entry_service as _aes

        _arch = await session.get(_Archive, int(instance.archive_id))
        if _arch is not None:
            _st = str(getattr(getattr(_arch, "status", None), "value", getattr(_arch, "status", "")))
            if _st == "archived" and str(getattr(_arch, "archive_type", "") or "") == str(ArchiveType.PROJECT):
                _college = _aes.can_delete_project_content_directly(principal, _arch)
                _dept = bool(
                    principal.has_permission(
                        "maintenance:override", "maintenance:configure", require_all=False
                    )
                    and _aes._org_scope_ok(
                        principal,
                        college_id=getattr(_arch, "college_id", None),
                        department_id=getattr(_arch, "department_id", None),
                    )
                )
                if _college or _dept:
                    return
    """档案通道实例的归档态校验；按人隔离的写权限由调用方统一负责。"""
    if instance.archive_id is None:
        return
    from app.models.archive import Archive

    archive = await session.get(Archive, int(instance.archive_id))
    if archive is None:
        raise not_found("表单实例所属档案不存在", ErrorCode.NOT_FOUND)
    # Phase 195：项目档案先走实例级统一判据，避免下面的通用归档锁把
    # “本组织管理员可直接修改并进入修改审核”再次挡住。
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.PROJECT):
        editable, reason = await project_instance_edit_gate(
            session, principal=principal, instance=instance, archive=archive
        )
        if editable:
            return
        raise forbidden(
            "该档案当前状态不可修改" if reason != "archive_reviewing" else "档案正在审核中，当前不可修改",
            ErrorCode.FORBIDDEN,
        )
    # Phase 71：维护档案的 `archived` 是**登记态**不是归档锁（建档即 archived、
    # 到期自动归档也写 archived）。可编辑性由 `maintenance_item.status`
    # （draft/finalized 可编辑、cancelled 不可）与 `lifecycle_status`
    # （closed 结束维护）判定，不再读 `archive.status`；
    # 写权归属仍由调用方的实例级校验（成员本人 / can_write_entry）兜底。
    from app.services import archive_entry_service

    if archive_entry_service.is_maintenance_archive(archive):
        if str(getattr(archive, "lifecycle_status", "") or "active") == "closed":
            raise forbidden("该长期档案已结束维护，不能再修改", ErrorCode.FORBIDDEN)
        if await archive_entry_service.archive_has_entries(session, int(archive.id)):
            pair = await archive_entry_service.entry_for_instance(session, int(instance.id))
            if pair is not None:
                # Phase 73：编辑权按**档案归档状态**判（§5.2 状态矩阵）——
                # 已作废 → 403；已归档且**不可编辑者**（负责人 / 无关人）→ 403。
                # Phase 78 §2.3 (B)：归档 + 教研 / 学院 / 超管**可直接改**（首次保存进
                # 「修改中」→ 提交走 `amend-submit` 审核），故此处对他们放行。
                _entry = pair[0]
                _editable, _reason = archive_entry_service.can_edit_maintenance_material(
                    principal, _entry, archive=archive
                )
                if not _editable and _reason == "maintenance_cancelled":
                    raise forbidden(
                        "该材料已作废，不能修改；如需恢复请联系管理员「撤销取消」",
                        ErrorCode.FORBIDDEN,
                    )
                if not _editable and _reason == "maintenance_archived":
                    raise forbidden(
                        "档案已归档，本人不可直接修改；如需变更请联系教研/学院管理员",
                        ErrorCode.FORBIDDEN,
                    )
            return
        # 手工上传等没有年度记录的档案：保持「已归档不可直接改」，落到下方归档锁
    status = str(getattr(archive.status, "value", archive.status))
    if status not in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
        return
    kind = str(getattr(archive.review_kind, "value", archive.review_kind) or "")
    applicant_id = getattr(archive, "review_submitter_id", None)
    being_amended_by_me = (
        kind == "ARCHIVE_AMEND_DRAFT"
        and applicant_id is not None
        and int(applicant_id) == int(principal.user_id)
    )
    if not being_amended_by_me and not principal.is_super:
        raise forbidden(
            "档案已归档，不能直接修改；如需变更请先发起修改申请",
            ErrorCode.FORBIDDEN,
        )


# --------------------------------------------------------------------------- #
# Phase 82 §2.1：项目档案「成员读写权」（单一真源）
# --------------------------------------------------------------------------- #
def _project_scope_form_ids(member: Any) -> set[int]:
    """项目成员 `assigned_scope` 里的 `form_id` 集合（脏值静默跳过）。"""
    ids: set[int] = set()
    for item in getattr(member, "assigned_scope", None) or []:
        if not isinstance(item, dict):
            continue
        try:
            form_id = int(item.get("form_id") or 0)
        except (TypeError, ValueError):
            continue
        if form_id:
            ids.add(form_id)
    return ids


def project_member_can_write_instance(member: Any, instance: Any) -> bool:
    """Phase 82 §2.1：项目成员对这个实例**有没有写权**。

    - **OWNER** → 全档案任何表都可写（`docs/phase82-project-archive-parity.md` §4）；
    - **CONTRIBUTOR** → 仅限实例 `form_id` 在其 `assigned_scope` 里。

    纯函数、**单一真源**：实例写闸（`_assert_instance_visible`）与逐行能力位
    （`project_version_capabilities` → `can_edit_form` / `ArchiveDetail.can_edit_form`）
    都调它，不各写一套判定。
    """
    if member is None:
        return False
    if str(getattr(member, "role", "")) == str(ArchiveMemberRole.OWNER):
        return True
    try:
        form_id = int(getattr(instance, "form_id", 0) or 0)
    except (TypeError, ValueError):
        return False
    return bool(form_id) and form_id in _project_scope_form_ids(member)


async def _project_member_row(
    session: AsyncSession, *, archive_id: int, user_id: int
) -> Any | None:
    """取「我」在该项目档案下的成员行（含 `role` / `assigned_scope`）。"""
    from app.models.archive import ArchiveMember

    return await session.scalar(
        select(ArchiveMember)
        .where(
            ArchiveMember.archive_id == int(archive_id),
            ArchiveMember.user_id == int(user_id),
        )
        .limit(1)
    )


async def project_instance_edit_gate(
    session: AsyncSession, *, principal: Principal, instance: Any, archive: Any
) -> tuple[bool, str | None]:
    """Phase 82 §2.1：项目档案实例的**可编辑性**（返回 `(可编辑, 只读原因码)`）。

      1. 非本档案成员 → 沿用档案状态闸门（读早在 `_assert_instance_visible` 拦掉）；
      2. 实例本人（`member_user_id == 我`）→ 沿用档案状态闸门；
      3. 项目 OWNER → 本档案任何表都可写（仍服从档案状态闸门）；
      4. CONTRIBUTOR 且实例 `form_id` 在其 `assigned_scope` → 可写；
      5. 其余（协作人看别人的表 / 范围外的表）→ `(False, 'project_scope_denied')` ——
         **只读但可查看**（Phase 82：协作人对全档案可读）。

    新原因码 `project_scope_denied` 与后端 `readonly_reason` 框架一致，
    前端 `utils/formReadonlyReason.ts` 只渲染不推断。
    """
    editable, reason = _archive_status_gate(archive, principal)
    # Phase 91b 3：**归档后的项目档案**编辑权分级（用户拍板）——
    #   超管 / 学院 / 教研 → **直接可改**（不再要求已在「修改中」；首次保存由 save 路径
    #   自动置 ARCHIVE_AMEND_DRAFT，提交后走审核，**审核通过才是终版**）；
    #   教师（负责人 / 协作人）→ 归档后只读。
    # 判据与 phase90 2.7 删除权分级**同源**（复用同一个学院档判据），不新造一套。
    if archive is not None and not editable:
        from app.services import archive_entry_service as _aes

        _status = str(
            getattr(getattr(archive, "status", None), "value", getattr(archive, "status", ""))
        )
        if _status == "archived":
            _college_tier = _aes.can_delete_project_content_directly(principal, archive)
            _dept_tier = bool(
                principal.has_permission(
                    "maintenance:override", "maintenance:configure", require_all=False
                )
                and _aes._org_scope_ok(
                    principal,
                    college_id=getattr(archive, "college_id", None),
                    department_id=getattr(archive, "department_id", None),
                )
            )
            if _college_tier or _dept_tier:
                editable, reason = True, None
    if archive is None:
        return editable, reason
    member = await _project_member_row(
        session,
        archive_id=int(getattr(archive, "id", 0) or 0),
        user_id=int(principal.user_id),
    )
    if member is None:
        return editable, reason
    if int(getattr(instance, "member_user_id", 0) or 0) == int(principal.user_id):
        return editable, reason
    if project_member_can_write_instance(member, instance):
        return editable, reason
    return False, "project_scope_denied"


async def project_version_capabilities(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Any,
    versions: list[Any],
) -> dict[int, bool]:
    """Phase 82 §2.4：项目档案「表格清单」逐行的 `can_edit_form`。

    返回 `{form_instance_id: 可编辑}`（无 `form_instance_id` 的行不出现 → 前端按
    `false` 渲染「修改」不可用）。**与实例写闸同源**（都走 `project_instance_edit_gate`），
    前端只读这个能力位显隐，不拼角色 / 不猜状态。
    """
    from app.models.form import ArchiveFormInstance

    ids = sorted(
        {
            int(v.form_instance_id)
            for v in versions
            if getattr(v, "form_instance_id", None)
        }
    )
    if not ids:
        return {}
    rows = (
        await session.scalars(
            select(ArchiveFormInstance).where(ArchiveFormInstance.id.in_(ids))
        )
    ).all()
    out: dict[int, bool] = {}
    for row in rows:
        editable, _reason = await project_instance_edit_gate(
            session, principal=principal, instance=row, archive=archive
        )
        out[int(row.id)] = bool(editable)
    return out


async def project_can_edit_any_form(
    session: AsyncSession, *, principal: Principal, archive: Any
) -> bool:
    """项目档案：能否编辑**至少一张**表（档案级 `can_edit_form`）。

    与逐行能力位同源（都调 `project_instance_edit_gate`）；项目档案的实例数很小
    （成员 × 表），单次全量判定代价可接受。
    """
    from app.models.form import ArchiveFormInstance

    rows = (
        await session.scalars(
            select(ArchiveFormInstance).where(
                ArchiveFormInstance.archive_id == int(getattr(archive, "id", 0) or 0)
            )
        )
    ).all()
    for row in rows:
        editable, _reason = await project_instance_edit_gate(
            session, principal=principal, instance=row, archive=archive
        )
        if editable:
            return True
    return False


async def _assert_instance_visible(
    session: AsyncSession,
    *,
    principal: Principal,
    instance: ArchiveFormInstance,
    for_write: bool = False,
    item: ArchiveAnnualTaskItem | None = None,
    task: ArchiveAnnualTask | None = None,
) -> None:
    """统一实例级权限。

    读：本人实例、项目 OWNER、维护管理员（override/configure）、超管；
    写：仅实例本人或超管（任务通道历史实例仍按任务负责人本人判断）。
    """
    if principal.is_super:
        # Phase 154 §1.2：超管也要过档案状态闸 —— 审核中（submitted / reviewing）
        # 一律只读。此前这里直接 return，是「提交后仍可改」的一条旁路。
        # 归档态不受影响：`_ensure_archive_instance_editable` 对超管照旧放行。
        if for_write:
            await _ensure_archive_instance_editable(session, principal, instance)
        return

    # Phase 346（2026-12-09）：档案检查员**只读**放行。
    #
    # 为什么必须单独一条：检查员要把某份档案打成 A/B/C/D，前提是能把里面的在线表格
    # 打开看一遍。但他没有 `maintenance:override/configure`（不在维护链管理位），
    # 也不是 `archive_member`（不是负责人/协作人），所以下面每条分支都不命中 ——
    # 项目档案会一路掉到函数末尾 40302「无权访问该表格实例」，
    # 前端显示成「无权限访问该资源」（用户实景截图里那条红色提示）。
    #
    # 两道约束保证不会放大权限：
    # ① **只有读**（`for_write` 走原路，检查员本来就没有任何写能力位，写必 403）；
    # ② 仍受 `_org_scope_ok` 收敛 —— 只能看本院 / 本室的档案（COLLEGE 范围内）。
    if (
        not for_write
        and instance.archive_id is not None
        and principal.has_permission("archive:check")
    ):
        from app.models.archive import Archive as _Archive
        from app.services import archive_entry_service as _aes

        _check_archive = await session.get(_Archive, int(instance.archive_id))
        if _check_archive is not None and _aes._org_scope_ok(
            principal,
            college_id=_check_archive.college_id,
            department_id=_check_archive.department_id,
        ):
            return

    member_user_id = getattr(instance, "member_user_id", None)
    if member_user_id is not None and int(member_user_id) == int(principal.user_id):
        if for_write:
            await _ensure_archive_instance_editable(session, principal, instance)
        return

    if instance.task_item_id is not None:
        loaded_item = item or await _get_item(session, instance.task_item_id)
        if for_write:
            if int(loaded_item.responsible_user_id) != int(principal.user_id):
                raise forbidden(
                    "只能修改分配给本人的在线表格",
                    ErrorCode.PERMISSION_DENIED,
                )
            return
        loaded_task = task or await task_repository.get_task_by_id(session, loaded_item.task_id)
        if loaded_task is None:
            raise not_found("任务不存在", ErrorCode.NOT_FOUND)
        await _ensure_view_rights(session, principal, loaded_task)
        return

    if instance.archive_id is None:
        raise not_found("表单实例未关联档案", ErrorCode.NOT_FOUND)

    from app.models.archive import Archive

    archive = await session.get(Archive, int(instance.archive_id))
    if archive is None:
        raise not_found("表单实例所属档案不存在", ErrorCode.NOT_FOUND)

    archive_type = str(getattr(archive, "archive_type", "") or "")
    if archive_type == str(ArchiveType.PROJECT):
        # Phase 82 §2.1（2026-10-07）：项目档案实例**读写分权** ——
        # 读：本档案**任何成员**（OWNER / CONTRIBUTOR）都可读，不再只放行负责人；
        # 写：OWNER 全可；CONTRIBUTOR 仅限 `ArchiveMember.assigned_scope` 覆盖的 `form_id`
        #     （范围外的表**只读**，越界写 → 403）。归档态仍由 `_ensure_archive_instance_editable`
        #     的 amend 两段式把关。
        # 注：实例本人（`member_user_id == 我`）在上面已 return，不走本分支。
        member = await _project_member_row(
            session, archive_id=int(archive.id), user_id=int(principal.user_id)
        )
        if member is not None:
            if not for_write:
                # Phase 100 §3：**协作人**不得查看其他成员的表格实例（负责人全可读）。
                # 实例本人（`member_user_id == 我`）已在函数前段 return，不会走到这里。
                _inst_owner: Any = getattr(instance, "member_user_id", None)
                if (
                    str(getattr(member, "role", "")) == "CONTRIBUTOR"
                    and _inst_owner is not None
                    and int(_inst_owner) != int(principal.user_id)
                ):
                    raise forbidden(
                        "协作人只能查看自己负责的表格", ErrorCode.DATA_SCOPE_DENIED
                    )
                return
            if project_member_can_write_instance(member, instance):
                await _ensure_archive_instance_editable(session, principal, instance)
                return
            raise forbidden(
                "只能修改分配给你的表格，其余表格只读", ErrorCode.DATA_SCOPE_DENIED
            )
        # Phase 95 §2：**非成员的管理员档**（超管 / 学院 override 本院 / 教研 configure 本室）
        # 必须能打开原表 —— 归档后的「修改」正是这条路（详情页 `can_edit_form` 放行 →
        # 填报页 `GET /archive-forms/instances/{id}` 读实例）。此前 PROJECT 分支只放行
        # `archive_member` 成员，学院管理员不是成员 → 穿透到函数末尾 40302
        # 「无权访问该表格实例」→ 前端显示成「无权限访问该资源」。
        # 判据与 `project_instance_edit_gate` 的 `_college_tier` / `_dept_tier` **同源**，不新造规则。
        from app.services import archive_entry_service as _aes

        _college_id = getattr(archive, "college_id", None)
        _college_tier = _aes.can_delete_project_content_directly(principal, archive)
        _dept_tier = bool(
            _college_id is not None
            and principal.has_permission(
                "maintenance:override", "maintenance:configure", require_all=False
            )
            and _aes._org_scope_ok(
                principal,
                college_id=_college_id,
                department_id=getattr(archive, "department_id", None),
            )
        )
        if _college_tier or _dept_tier:
            if not for_write:
                return
            # 写：与逐行能力位**同一个真源**（`project_instance_edit_gate`）——
            # `editable` 为真才放行，否则拒绝（避免「按钮不能点但接口能调」的反向错配）。
            _editable, _reason = await project_instance_edit_gate(
                session, principal=principal, instance=instance, archive=archive
            )
            if _editable:
                await _ensure_archive_instance_editable(session, principal, instance)
                return
            raise forbidden("该档案当前状态不可修改", ErrorCode.FORBIDDEN)

    # Phase 71：维护档案（archive_type=MAINTENANCE）的实例读写权按**年度记录**判定
    # （负责人 / override / configure / 超管），并强制组织数据范围；
    # 未回链年度记录的实例（新增表格 / 手工上传档案）查不到 pair，落到下方
    # 管理员只读兜底 —— 写路径仍由 `_ensure_archive_instance_editable` 把关。
    from app.services import archive_entry_service

    if archive_entry_service.is_maintenance_archive(archive):
        pair = await archive_entry_service.entry_for_instance(session, int(instance.id))
        if pair is not None:
            entry, _entry_archive = pair
            allowed = (
                archive_entry_service.can_write_entry(principal, entry, archive)
                if for_write
                else archive_entry_service.can_read_entry(principal, entry, archive)
            )
            if allowed:
                return
            if for_write:
                raise forbidden("无权限修改该年度记录", ErrorCode.PERMISSION_DENIED)
            raise forbidden("超出数据范围，无法查看该年度记录", ErrorCode.DATA_SCOPE_DENIED)

    if archive_type == str(ArchiveType.MAINTENANCE) and principal.has_permission(
        "maintenance:override", "maintenance:configure", require_all=False
    ):
        if not for_write:
            return

    raise forbidden("无权访问该表格实例", ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 目录与详情
# --------------------------------------------------------------------------- #
async def _read_with_topics(session: AsyncSession, form: Any) -> FormRead:
    """目录行 + 推导出的主题（写操作返回体也带，前端不必再拉一次）。"""
    read = FormRead.model_validate(form)
    read.topics = (await topics_of_forms(session, [form])).get(form.id, [])
    return read


async def list_forms(
    session: AsyncSession,
    *,
    form_type: str | None = None,
    status: int | None = None,
    keyword: str | None = None,
) -> list[FormRead]:
    stmt = select(ArchiveForm).order_by(ArchiveForm.form_no.asc())
    if form_type:
        stmt = stmt.where(ArchiveForm.form_type == form_type)
    if status is not None:
        stmt = stmt.where(ArchiveForm.status == status)
    if keyword:
        # Phase 283（2026-12-03 用户反馈「表格配置里看不到」）：搜索框写的是
        # 「栏目编号 T01 / 表号 S1-1 / 表名」，可这里**只按表名匹配** —— 搜 "S4-1"、"T23"
        # 都返回空，用户以为新补的表没进去。改成四路都认：
        #   表名 / 内部表号（form_no）/ 展示表号（theme_code + '-' + theme_seq）/ 所属栏目编号或名称
        from app.models.category import ArchiveCategory  # noqa: PLC0415

        like = f"%{keyword.strip()}%"
        searchable = [
            ArchiveForm.name.ilike(like),
            ArchiveForm.form_no.ilike(like),
            func.concat(
                func.coalesce(ArchiveForm.theme_code, ''),
                '-',
                func.coalesce(func.cast(ArchiveForm.theme_seq, String), ''),
            ).ilike(like),
            ArchiveForm.category_id.in_(
                select(ArchiveCategory.id).where(
                    or_(
                        ArchiveCategory.code.ilike(like),
                        ArchiveCategory.name.ilike(like),
                    )
                )
            ),
        ]
        stmt = stmt.where(or_(*searchable))
    rows = (await session.execute(stmt)).scalars().all()
    reads = [FormRead.model_validate(row) for row in rows]
    # 2026-11-19：主题按**栏目顶层分类**推导（不再读 `form_catalog_topic`）；
    # 一次查到全部版本再批量装配，避免 N+1。
    topic_map = await topics_of_forms(session, list(rows))
    for read in reads:
        read.topics = topic_map.get(read.id, [])
    return reads


# --------------------------------------------------------------------------- #
# 2026-11-18「表格配置」：表目录行本身可增删改（表号 / 表名 / 类型）
# --------------------------------------------------------------------------- #
#
# 口径（用户裁决）：
# - **表号 / 表名 / 结构类型**三项都可改；
# - 「删除」= **软删**（`status=0`）——表格一旦被档案或材料引用，硬删会让历史档案指向空记录，
#   停用后列表不再出现，但历史档案与已填写的材料照旧可读；
# - 内部 `form_no`（`T01` 这类）**不随表号编辑而变**，历史引用认的是它；
#   只有「本来就没有主题归属」的表，表号变化时同步 form_no（那是它唯一的编号来源）。
#
# 表号的两种形态：
#   `S9-1` → theme_code=S9 + theme_seq=1（主题内序号，界面主显示）
#   `T99`  → 无主题归属，直接落 form_no

# Phase 288：主题码**允许纯数字** —— 库里既有 `14-1` / `14-2` 这种（老数据 theme_code='14'），
# 原来的 `[A-Za-z]+\d+` 只认 `S4-1`，用户照着 `14-1` 的写法新增 `14-3` 会被判"格式不对"。
_THEME_NO_RE = re.compile(r"^([A-Za-z]*\d+)-(\d+)$")
_LITERAL_NO_RE = re.compile(r"^([A-Za-z]+\d+)$")
_FORM_NO_SEQ_RE = re.compile(r"^T(\d+)$")


def parse_display_no(value: str) -> tuple[str | None, int | None]:
    """把界面上的「表号」拆成 `(theme_code, theme_seq)`；无主题形态返回 `(None, None)`。

    不猜：既不是 `S9-1` 也不是 `T99` 的一律 400，避免拼出一个既有主题又对不上序号的半成品。
    """
    text = (value or "").strip()
    theme = _THEME_NO_RE.match(text)
    if theme:
        return theme.group(1).upper(), int(theme.group(2))
    if _LITERAL_NO_RE.match(text):
        return None, None
    # Phase 281：把**实际输入**回显出来 —— 用户最常见的是把"表号 + 表名"一起粘进来
    # （`S2-3 师资队伍`），只说"格式不对"他还会原样再提交一次。
    raise bad_request(
        f"表号「{text}」格式不对：只能填「S9-1」/「14-3」（主题-序号）或「T99」这样的纯表号，"
        "中文名请填到「表名」",
        ErrorCode.INVALID_PARAMETER,
    )


async def _next_form_no(session: AsyncSession) -> str:
    """生成内部表号 `T{序号}`（避开占用，取现有 T 号最大值 +1）。"""
    rows = (await session.scalars(select(ArchiveForm.form_no))).all()
    max_seq = 0
    for value in rows:
        match = _FORM_NO_SEQ_RE.match((value or "").strip())
        if match:
            max_seq = max(max_seq, int(match.group(1)))
    candidate = f"T{max_seq + 1:02d}"
    while True:
        taken = await session.scalar(
            select(ArchiveForm.id).where(ArchiveForm.form_no == candidate)
        )
        if taken is None:
            return candidate
        max_seq += 1
        candidate = f"T{max_seq + 1:02d}"


async def _assert_theme_seq_free(
    session: AsyncSession,
    *,
    theme_code: str,
    theme_seq: int,
    exclude_id: int | None = None,
) -> None:
    stmt = select(ArchiveForm.id).where(
        ArchiveForm.theme_code == theme_code,
        ArchiveForm.theme_seq == theme_seq,
    )
    if exclude_id is not None:
        stmt = stmt.where(ArchiveForm.id != exclude_id)
    if await session.scalar(stmt) is not None:
        raise conflict(
            f"表号 {theme_code}-{theme_seq} 已被占用", ErrorCode.DUPLICATE_KEY
        )


async def _assert_form_no_free(
    session: AsyncSession, *, form_no: str, exclude_id: int | None = None
) -> None:
    stmt = select(ArchiveForm.id).where(ArchiveForm.form_no == form_no)
    if exclude_id is not None:
        stmt = stmt.where(ArchiveForm.id != exclude_id)
    if await session.scalar(stmt) is not None:
        raise conflict(f"表号 {form_no} 已被占用", ErrorCode.DUPLICATE_KEY)


async def _audit_form(
    session: AsyncSession,
    *,
    principal: Principal,
    form: ArchiveForm,
    operation: OperationType,
    detail: dict[str, Any],
    meta: dict[str, Any],
) -> None:
    from app.repositories import audit_repository

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module="form",
        operation_type=operation,
        target_type="archive_form",
        target_id=form.id,
        target_name=f"{form.form_no} {form.name}",
        detail={"form_id": form.id, **detail},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


def _form_snapshot(form: ArchiveForm) -> dict[str, Any]:
    return {
        "display_no": form.display_no,
        "name": form.name,
        "form_type": str(form.form_type),
        "form_frequency": form.form_frequency,
        "status": form.status,
    }


async def create_form(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: FormCreate,
    meta: dict[str, Any],
) -> FormRead:
    """新增一张表（只建目录行，字段定义仍走模板版本，不在本接口范围）。"""
    raw = payload.display_no.strip()
    theme_code, theme_seq = parse_display_no(raw)
    name = payload.name.strip()
    if not name:
        raise bad_request("表名不能为空", ErrorCode.INVALID_PARAMETER)

    if theme_code is None or theme_seq is None:
        form_no = raw.upper()
        await _assert_form_no_free(session, form_no=form_no)
    else:
        await _assert_theme_seq_free(session, theme_code=theme_code, theme_seq=theme_seq)
        form_no = await _next_form_no(session)

    form = ArchiveForm(
        form_no=form_no,
        name=name,
        form_type=str(payload.form_type),
        form_frequency=payload.form_frequency,
        theme_code=theme_code,
        theme_seq=theme_seq,
        # Phase 291：建表时可直接挂栏目（否则一律落「未归类」）
        category_id=int(payload.category_id) if payload.category_id else None,
        status=1,
    )
    session.add(form)
    await session.flush()
    await _audit_form(
        session,
        principal=principal,
        form=form,
        operation=OperationType.CREATE,
        detail={"after": _form_snapshot(form)},
        meta=meta,
    )
    return await _read_with_topics(session, form)


async def update_form(
    session: AsyncSession,
    *,
    principal: Principal,
    form_id: int,
    payload: FormUpdate,
    meta: dict[str, Any],
) -> FormRead:
    """编辑表号 / 表名 / 类型，或切换启用状态。"""
    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)
    before = _form_snapshot(form)
    changes = payload.model_dump(exclude_unset=True)

    if "name" in changes:
        name = (payload.name or "").strip()
        if not name:
            raise bad_request("表名不能为空", ErrorCode.INVALID_PARAMETER)
        form.name = name

    if "form_type" in changes and payload.form_type is not None:
        form.form_type = str(payload.form_type)

    if "form_frequency" in changes and payload.form_frequency is not None:
        form.form_frequency = payload.form_frequency

    if "status" in changes and payload.status is not None:
        form.status = int(payload.status)

    if "display_no" in changes and payload.display_no is not None:
        raw = payload.display_no.strip()
        theme_code, theme_seq = parse_display_no(raw)
        if theme_code is None or theme_seq is None:
            # 改成无主题形态：原本靠 form_no 显示的表，同步 form_no 才能让表号真的变
            if form.theme_code is None:
                await _assert_form_no_free(
                    session, form_no=raw.upper(), exclude_id=form.id
                )
                form.form_no = raw.upper()
            form.theme_code = None
            form.theme_seq = None
        else:
            await _assert_theme_seq_free(
                session,
                theme_code=theme_code,
                theme_seq=theme_seq,
                exclude_id=form.id,
            )
            form.theme_code = theme_code
            form.theme_seq = theme_seq

    await session.flush()
    after = _form_snapshot(form)
    if before != after:
        await _audit_form(
            session,
            principal=principal,
            form=form,
            operation=OperationType.UPDATE,
            detail={"before": before, "after": after},
            meta=meta,
        )
    return await _read_with_topics(session, form)


async def replace_fields(
    session: AsyncSession,
    *,
    principal: Principal,
    form_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> FormDetailRead:
    """改表结构（Phase 294）：整表字段覆盖，**生成新版本**而不是就地改。

    为什么不就地改：字段定义挂在 `archive_form_version` 上，已填报的实例引用的是旧版本
    （`archive_form_instance.version_id`）。就地改会让历史数据的列对不上；新建版本后
    "新填的用新结构、老的照旧"，最安全。
    """
    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)
    fields = list(getattr(payload, "fields", []) or [])
    if not fields:
        raise bad_request("至少要有一个字段", ErrorCode.INVALID_PARAMETER)

    versions = list(
        (
            await session.scalars(
                select(ArchiveFormVersion)
                .where(ArchiveFormVersion.form_id == int(form_id))
                .order_by(ArchiveFormVersion.version_no.desc())
            )
        ).all()
    )
    latest = versions[0] if versions else None
    next_no = (int(latest.version_no) + 1) if latest is not None else 1

    version = ArchiveFormVersion(
        form_id=int(form_id),
        version_no=next_no,
        status=1,
        template_path=getattr(latest, "template_path", None),
        remark=f"Phase 294：{principal.username} 在表格配置里改了字段",
    )
    session.add(version)
    await session.flush()

    for order, spec in enumerate(fields, start=1):
        key = (spec.key or "").strip() or f"f{order}"
        session.add(
            ArchiveFormField(
                version_id=int(version.id),
                key=key,
                label=spec.label.strip(),
                field_type=str(spec.field_type),
                required=bool(spec.required),
                options=spec.options,
                sort_order=order,
            )
        )
    await session.flush()
    await _audit_form(
        session,
        principal=principal,
        form=form,
        operation=OperationType.UPDATE,
        detail={"version_no": next_no, "fields": len(fields)},
        meta=meta,
    )
    return await get_form_detail(session, int(form_id))


async def purge_form(
    session: AsyncSession,
    *,
    principal: Principal,
    form_id: int,
    meta: dict[str, Any],
) -> None:
    """**物理删除**一张表（Phase 290）。

    用户原话：「在表格配置中应该有对表格的增删改功能」——「停用」之外要有真"删"。

    安全前提：**没被任何东西引用**才删。检查：
    `maintenance_item.form_id`（材料）、`archive_form_instance.form_id`（填报实例）、
    `maintenance_assignment.form_id`（分配）、`archive_form_pdf`（归档 PDF，按实例）。
    有引用 → 409，提示改用「停用」，避免历史档案指向空记录。
    """
    from sqlalchemy import delete as sa_delete  # noqa: PLC0415

    from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: PLC0415

    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)

    items = int(
        await session.scalar(
            select(func.count()).select_from(MaintenanceItem).where(
                MaintenanceItem.form_id == int(form_id)
            )
        )
        or 0
    )
    instances = int(
        await session.scalar(
            select(func.count()).select_from(ArchiveFormInstance).where(
                ArchiveFormInstance.form_id == int(form_id)
            )
        )
        or 0
    )
    assignments = int(
        await session.scalar(
            select(func.count()).select_from(MaintenanceAssignment).where(
                MaintenanceAssignment.form_id == int(form_id)
            )
        )
        or 0
    )
    used = items + instances + assignments
    if used:
        raise conflict(
            f"该表已被使用（材料 {items} 条 / 填报 {instances} 份 / 分配 {assignments} 项），"
            "不能删除，只能「停用」——停用后历史档案照旧可读",
            ErrorCode.DUPLICATE_KEY,
        )

    before = _form_snapshot(form)
    version_ids = list(
        (
            await session.scalars(
                select(ArchiveFormVersion.id).where(ArchiveFormVersion.form_id == int(form_id))
            )
        ).all()
    )
    if version_ids:
        await session.execute(
            sa_delete(ArchiveFormField).where(ArchiveFormField.version_id.in_(version_ids))
        )
        await session.execute(
            sa_delete(ArchiveFormVersion).where(ArchiveFormVersion.id.in_(version_ids))
        )
    await session.delete(form)
    await session.flush()
    await _audit_form(
        session,
        principal=principal,
        form=form,
        operation=OperationType.DELETE,
        detail={"before": before, "hard": True},
        meta=meta,
    )


async def deactivate_form(
    session: AsyncSession,
    *,
    principal: Principal,
    form_id: int,
    meta: dict[str, Any],
) -> FormRead:
    """停用（软删）：`status=0`。

    不检查引用 —— 正因为有引用才不能硬删；停用后历史档案与材料仍可读，
    只是目录列表不再出现。
    """
    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)
    if form.status == 0:
        return await _read_with_topics(session, form)
    before = _form_snapshot(form)
    form.status = 0
    await session.flush()
    await _audit_form(
        session,
        principal=principal,
        form=form,
        operation=OperationType.DELETE,
        detail={"before": before, "soft": True},
        meta=meta,
    )
    return await _read_with_topics(session, form)


# --------------------------------------------------------------------------- #
# 6.1 表格库：主题（**由栏目自动带出**，不再逐张表勾选）
# --------------------------------------------------------------------------- #
# 2026-11-19 用户裁定：「主题按照之前分类做就可以，不要每项单独设置」。
#
# 所以主题的唯一口径变成：**表所在栏目的顶层分类（level=1）** ——
# `T02 学院、教研室历届负责人` 挂在 `S1 基本建设` 下，它的主题就是 `S1 基本建设`。
# 读路径一律读这里推导，`form_catalog_topic` 只作为历史数据与旧筛选参数的兼容层保留
# （`replace_form_topics` 仍可写，但界面已下线该入口，写了也不会改变展示）。
def _topic_map_of_categories(
    brief: list[tuple[int, int | None, str, str, int]],
) -> dict[int, FormTopicRead]:
    """`{栏目 id: 顶层主题}` —— 父链在内存里往上走，防环（历史脏数据宁可停住也不死循环）。"""
    by_id = {row[0]: row for row in brief}
    resolved: dict[int, FormTopicRead] = {}
    for cid in by_id:
        cursor: int | None = cid
        seen: set[int] = set()
        while cursor is not None and cursor in by_id and cursor not in seen:
            seen.add(cursor)
            _id, parent_id, code, name, level = by_id[cursor]
            if level <= 1:
                resolved[cid] = FormTopicRead(id=_id, code=code, name=name)
                break
            cursor = parent_id
    return resolved


async def topics_by_category(
    session: AsyncSession, category_ids: list[int]
) -> dict[int, FormTopicRead]:
    """栏目 id → 顶层主题（一张表只属于它所在栏目的顶层分类）。"""
    wanted = {c for c in category_ids if c}
    if not wanted:
        return {}
    brief = await category_repository.list_brief(session)
    resolved = _topic_map_of_categories(brief)
    return {cid: resolved[cid] for cid in wanted if cid in resolved}


async def topics_of_forms(
    session: AsyncSession, forms: list[Any]
) -> dict[int, list[FormTopicRead]]:
    """批量装配表 → 主题（读路径唯一入口，`list_forms` / 详情 / topics 接口都用它）。"""
    mapping = await topics_by_category(
        session, [f.category_id for f in forms if getattr(f, "category_id", None)]
    )
    out: dict[int, list[FormTopicRead]] = {}
    for form in forms:
        topic = mapping.get(getattr(form, "category_id", None))
        out[form.id] = [topic] if topic is not None else []
    return out


async def list_form_topics(session: AsyncSession, form_id: int) -> list[FormTopicRead]:
    """某张表的主题；表不存在 404。**按栏目推导**，不读 `form_catalog_topic`。"""
    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)
    return (await topics_of_forms(session, [form])).get(form_id, [])


def validate_topic_ids(categories: dict[int, Any], topic_ids: list[int]) -> list[int]:
    """纯函数：校验主题集合 —— 存在、未删、必须是顶层主题（level==1）；返回去重保序列表。"""
    ordered = list(dict.fromkeys(topic_ids))
    for topic_id in ordered:
        category = categories.get(topic_id)
        if category is None:
            raise bad_request(f"主题不存在：{topic_id}", ErrorCode.INVALID_PARAMETER)
        if category.deleted_at is not None:
            raise bad_request(f"主题已删除：{category.name}", ErrorCode.INVALID_PARAMETER)
        if category.level != 1:
            raise bad_request(
                f"{category.name} 不是顶层主题（T01–T85 子节点不能作为主题）",
                ErrorCode.INVALID_PARAMETER,
            )
    return ordered


async def replace_form_topics(
    session: AsyncSession,
    *,
    principal: Principal,
    form_id: int,
    topic_ids: list[int],
    meta: dict[str, Any],
) -> list[FormTopicRead]:
    """全量替换表的主题集合（配置中心结构管理，写审计）。"""
    form = await form_catalog_repository.get_form(session, form_id)
    if form is None:
        raise not_found("表不存在", ErrorCode.NOT_FOUND)
    categories = await form_catalog_repository.get_categories_by_ids(session, topic_ids)
    ordered = validate_topic_ids(categories, topic_ids)
    await form_catalog_repository.replace_topics(session, form_id, ordered)
    await _audit_topics(
        session, principal=principal, form=form, topic_ids=ordered, meta=meta
    )
    topics = await form_catalog_repository.list_topics_for_form(session, form_id)
    return [FormTopicRead(id=c.id, code=c.code, name=c.name) for c in topics]


async def _audit_topics(
    session: AsyncSession,
    *,
    principal: Principal,
    form: ArchiveForm,
    topic_ids: list[int],
    meta: dict[str, Any],
) -> None:
    from app.repositories import audit_repository

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module="form",
        operation_type=OperationType.UPDATE,
        target_type="archive_form",
        target_id=form.id,
        target_name=f"{form.form_no} {form.name}",
        detail={"form_id": form.id, "topic_ids": topic_ids},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


async def get_form_detail(session: AsyncSession, form_id: int) -> FormDetailRead:
    form = await _get_form_or_404(session, form_id)
    version = await _active_version(session, form_id)
    fields: list[ArchiveFormField] = []
    version_read: FormVersionRead | None = None
    if version is not None:
        fields = await _fields_of(session, version.id)
        version_read = FormVersionRead.model_validate(version)
    base = FormRead.model_validate(form)
    # 2026-09-30：表格库预览需要展示所属主题；详情接口此前遗漏了主题装配。
    # 2026-11-19：主题改由栏目顶层分类推导（见 `topics_of_forms`）。
    base.topics = (await topics_of_forms(session, [form])).get(form.id, [])
    return FormDetailRead(
        **base.model_dump(),
        version=version_read,
        fields=[FormFieldRead.model_validate(f) for f in fields],
    )


# --------------------------------------------------------------------------- #
# 实例：打开（自动创建）/ 读取 / 保存草稿
# --------------------------------------------------------------------------- #
async def open_instance(
    session: AsyncSession, *, principal: Principal, task_item_id: int
) -> FormInstanceRead:
    """打开任务项的表单实例；不存在则按栏目绑定的表单自动创建并锁定当前启用版本。"""
    item = await _get_item(session, task_item_id)
    task = await task_repository.get_task_by_id(session, item.task_id)
    if task is None:
        raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    await task_service.ensure_task_scope(session, principal, task)

    # 2026-09-30 修复：按**新架构**解析该任务项应使用的表单。
    # 原实现只按 `ArchiveForm.category_id == task.category_id` 查找，而新架构已把
    # 「栏目 → 表单」1:1 绑定改为 `form_catalog_topic`（主题 × 表格 多对多），
    # 并由任务的「应提交清单」（task_required_form）指定表格 —— 于是教师点
    # 「在线填报」必然 404，界面显示「资源不存在或无权查看」。
    # 优先级：① 应提交清单里的表 → ② 任务主题下的表 → ③ 旧 category_id 兼容。
    from app.models.form import FormCatalogTopic
    from app.models.task import TaskRequiredForm

    form: ArchiveForm | None = None
    required_form_ids = (
        await session.execute(
            select(TaskRequiredForm.form_id)
            .where(TaskRequiredForm.task_id == task.id)
            .order_by(TaskRequiredForm.sort.asc(), TaskRequiredForm.form_id.asc())
        )
    ).scalars().all()
    if required_form_ids:
        form = (
            await session.execute(
                select(ArchiveForm)
                .where(
                    ArchiveForm.id.in_(list(required_form_ids)),
                    ArchiveForm.status == 1,
                )
                .order_by(ArchiveForm.id.asc())
            )
        ).scalars().first()

    # 不绑表任务必须由执行人明确选择表格，禁止后端默认挑主题下第一张表。
    if form is None and str(getattr(task, "bind_mode", "NONE") or "NONE") == "NONE":
        raise conflict("该任务未绑定表格，请先选择要填报的表格", ErrorCode.INVALID_PARAMETER)

    if form is None and task.topic_id is not None:
        form = (
            await session.execute(
                select(ArchiveForm)
                .join(FormCatalogTopic, FormCatalogTopic.form_id == ArchiveForm.id)
                .where(
                    FormCatalogTopic.topic_id == task.topic_id,
                    ArchiveForm.status == 1,
                )
                .order_by(ArchiveForm.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if form is None:
        form = (
            await session.execute(
                select(ArchiveForm)
                .where(
                    ArchiveForm.category_id == task.category_id,
                    ArchiveForm.status == 1,
                )
                .order_by(ArchiveForm.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if form is None:
        raise not_found("该任务未配置在线表单，请改用上传附件", ErrorCode.NOT_FOUND)
    version = await _active_version(session, form.id)
    if version is None:
        raise not_found("该表单未配置可用版本", ErrorCode.NOT_FOUND)

    found = await session.execute(
        select(ArchiveFormInstance).where(
            ArchiveFormInstance.task_item_id == task_item_id,
            ArchiveFormInstance.form_id == form.id,
            # 8.12 增补：同表可多份，栏目路径固定取第 1 份
            ArchiveFormInstance.seq == 1,
        )
    )
    instance = found.scalar_one_or_none()
    if instance is None:
        instance = ArchiveFormInstance(
            form_id=form.id,
            version_id=version.id,
            task_item_id=task_item_id,
            year=task.year,
            term=task.term,
            college_id=task.college_id,
            department_id=task.department_id,
            seq=1,
            created_by=principal.user_id,
        )
        session.add(instance)
        await session.flush()

    return await _instance_read(session, instance, form, version, item, principal)


async def open_instance_for_form(
    session: AsyncSession, *, principal: Principal, task_item_id: int, form_id: int, seq: int | None = None
) -> FormInstanceRead:
    """打开/创建任务项上**指定表**的实例（6.6：应提交清单或主题内自主选表）。

    8.12 实施增补（copies>1）：``seq`` 缺省时——存在内容为空的实例则返回它（继续填写），
    否则新建下一份（seq = 已有 max+1）；指定 ``seq`` 则打开/创建该份。
    """
    item = await _get_item(session, task_item_id)
    task = await task_repository.get_task_by_id(session, item.task_id)
    if task is None:
        raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    await task_service.ensure_task_scope(session, principal, task)
    _ensure_edit_rights(principal, item)
    if not is_editable(str(item.status)):
        raise conflict(
            f"当前任务项状态（{item.status}）不允许填写表单",
            ErrorCode.CONFLICT,
        )

    form = await _get_form_or_404(session, form_id)
    if form.status != 1:
        raise conflict("该表单已停用", ErrorCode.CONFLICT)
    version = await _active_version(session, form.id)
    if version is None:
        raise not_found("该表单未配置可用版本", ErrorCode.NOT_FOUND)

    existing = (
        await session.execute(
            select(ArchiveFormInstance)
            .where(
                ArchiveFormInstance.task_item_id == task_item_id,
                ArchiveFormInstance.form_id == form.id,
            )
            .order_by(ArchiveFormInstance.seq.asc(), ArchiveFormInstance.id.asc())
        )
    ).scalars().all()
    instance: ArchiveFormInstance | None = None
    if seq is not None:
        instance = next((e for e in existing if e.seq == seq), None)
    else:
        # 继续填写：第一个尚无内容的实例；否则新建下一份
        done_ids = {
            row[0]
            for row in (
                await session.execute(
                    select(ArchiveFormData.instance_id).join(
                        ArchiveFormInstance,
                        ArchiveFormInstance.id == ArchiveFormData.instance_id,
                    ).where(
                        ArchiveFormInstance.task_item_id == task_item_id,
                        ArchiveFormInstance.form_id == form.id,
                    )
                )
            ).all()
        }
        instance = next((e for e in existing if e.id not in done_ids), None)
    if instance is None:
        next_seq = (max(e.seq for e in existing) + 1) if existing else 1
        if seq is not None:
            next_seq = seq
        instance = ArchiveFormInstance(
            form_id=form.id,
            version_id=version.id,
            task_item_id=task_item_id,
            year=task.year,
            term=task.term,
            college_id=task.college_id,
            department_id=task.department_id,
            seq=next_seq,
            created_by=principal.user_id,
        )
        session.add(instance)
        await session.flush()

    return await _instance_read(session, instance, form, version, item, principal)


async def open_archive_instance(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    form_instance_id: int | None = None,
) -> FormInstanceRead:
    """按档案反查已有表单实例，专供“编辑原表”，不受任务是否绑表影响。

    2026-10-02（在线填表建档）：手工档案**没有任务项**，实例直接挂在 `archive_id` 下
    （迁移 0027）——此时按 `archive_id` 查实例、`item=None`（可编辑性 = 档案仍是草稿）；
    任务通道的档案仍按 `task_item_id` 查。

    2026-10-05（需求）：一个档案可能有多张表 → 传 `form_instance_id` 时打开**指定那张**，
    不传仍取第一张（旧行为不变）。校验该实例确实属于本档案，避免越权打开别的档案的表。
    """
    from app.services import archive_service

    if form_instance_id is not None:
        # Editing an owned material does not require editing the entire archive.
        archive = await archive_service._get_archive(session, archive_id)
    else:
        archive = await archive_service.ensure_can_edit_archive(
            session, principal=principal, archive_id=archive_id
        )
    instance: ArchiveFormInstance | None
    if form_instance_id is not None:
        chosen = await session.get(ArchiveFormInstance, int(form_instance_id))
        if (
            chosen is None
            or getattr(chosen, "deleted_at", None) is not None
            or int(getattr(chosen, "archive_id", 0) or 0) != int(archive.id)
        ):
            raise not_found("该表格不属于本档案", ErrorCode.NOT_FOUND)
        instance = chosen
    else:
        instance = await _first_instance_of_archive(
            session, archive_id=archive.id, task_item_id=archive.task_item_id
        )
    if instance is None:
        # Phase 92 §3：**「没实例」不是「没权限」**。此前这里抛 404，前端 `messageForCode`
        # 再把它显示成「资源不存在或无权查看」一类无信息量文案，用户读成「协作人没权限」。
        # 实际语义是**材料尚未生成可填写实例**（`form_id` 非空、`form_instance_id` 为空 ——
        # 正是 §1 存量回填的目标集合）。改 **400 + 明确文案**：说清状态并给下一步动作，
        # 不落到 403 / 404。
        raise bad_request(
            "该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员",
            ErrorCode.INVALID_PARAMETER,
        )
    form = await _get_form_or_404(session, instance.form_id)
    version = await session.get(ArchiveFormVersion, instance.version_id)
    if version is None:
        raise not_found("该表格版本不存在", ErrorCode.NOT_FOUND)
    item = None if archive.task_item_id is None else await _get_item(session, archive.task_item_id)
    await _assert_instance_visible(
        session, principal=principal, instance=instance, item=item
    )
    return await _instance_read(session, instance, form, version, item, principal)


async def open_manual_instance(
    session: AsyncSession,
    *,
    archive_id: int,
    form_id: int,
    year: int,
    term: int = 0,
    college_id: int | None = None,
    department_id: int | None = None,
    created_by: int,
    member_user_id: int | None = None,
) -> ArchiveFormInstance:
    """为档案开一份**新的空白在线表格实例**。

    2026-10-05 起不再“同表已存在就复用”：同一档案、同一成员、同一张表可以有多份，
    `seq = max(seq) + 1`；未写入 `archive_form_data` 的实例即为空白表。
    """
    form = await _get_form_or_404(session, form_id)
    if int(form.status) != 1:
        raise conflict("该表单已停用", ErrorCode.CONFLICT)
    version = await _active_version(session, form.id)
    if version is None:
        raise not_found("该表单未配置可用版本", ErrorCode.NOT_FOUND)

    seq_stmt = select(func.max(ArchiveFormInstance.seq)).where(
        ArchiveFormInstance.archive_id == int(archive_id),
        ArchiveFormInstance.form_id == int(form.id),
    )
    if member_user_id is None:
        seq_stmt = seq_stmt.where(ArchiveFormInstance.member_user_id.is_(None))
    else:
        seq_stmt = seq_stmt.where(
            ArchiveFormInstance.member_user_id == int(member_user_id)
        )
    max_seq = await session.scalar(seq_stmt)
    next_seq = int(max_seq or 0) + 1

    instance = ArchiveFormInstance(
        form_id=form.id,
        version_id=version.id,
        archive_id=archive_id,
        member_user_id=member_user_id,
        year=year,
        term=term,
        college_id=college_id,
        department_id=department_id,
        seq=next_seq,
        created_by=created_by,
    )
    session.add(instance)
    await session.flush()
    return instance


async def _first_instance_of_archive(
    session: AsyncSession, *, archive_id: int, task_item_id: int | None
) -> ArchiveFormInstance | None:
    """档案对应的第一份表单实例：任务通道取 task_item_id，手工通道取 archive_id。"""
    if task_item_id is not None:
        return (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.task_item_id == task_item_id)
                .order_by(ArchiveFormInstance.seq.asc(), ArchiveFormInstance.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    return (
        await session.execute(
            select(ArchiveFormInstance)
            .where(ArchiveFormInstance.archive_id == archive_id)
            .order_by(ArchiveFormInstance.seq.asc(), ArchiveFormInstance.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()



async def _archive_review_scope_start(
    session: AsyncSession, archive: Any
) -> dt.datetime | None:
    """Phase 90 §2.5.1：本次「归档后修改」的**起始时间**（三级回落；取不到返回 None）。

    1. 该档案最近一条 `review_record`（`action in ('amend_draft','amend_request')`）
       的 `created_at`；**不取 `amend_submit`**：提交时间晚于本次修改，会误筛掉改动表。
    2. `archive.archived_at`；
    3. 该档案最新一条 `archive_version.created_at`。

    ⚠️ 第 1 级**不能**写成 `amend_request` —— 那是 Phase 45 两段式之前的旧字面量，
    现已无人写入（同 `_settle_amend_products` 的死查询，见 phase90 §7-1）。

    `None` = 无从判断 → 调用方**不过滤**（宁可多显示，也不误藏审核人该看的表）。
    """
    from app.models.archive import ArchiveVersion
    from app.models.review import ReviewRecord

    record = (
        await session.scalars(
            select(ReviewRecord)
            .where(
                ReviewRecord.archive_id == int(archive.id),
                ReviewRecord.action.in_(("amend_draft", "amend_request")),
            )
            .order_by(ReviewRecord.id.desc())
            .limit(1)
        )
    ).first()
    if record is not None and record.created_at is not None:
        return record.created_at
    archived_at = getattr(archive, "archived_at", None)
    if archived_at is not None:
        return archived_at
    version = (
        await session.scalars(
            select(ArchiveVersion)
            .where(ArchiveVersion.archive_id == int(archive.id))
            .order_by(ArchiveVersion.id.desc())
            .limit(1)
        )
    ).first()
    return getattr(version, "created_at", None) if version is not None else None


async def _original_revision_map(
    session: AsyncSession, *, archive_id: int, start: dt.datetime | None
) -> dict[int, int]:
    """材料 → **原件 revision id**（`{maintenance_item_id: revision_id}`）。

    「原件」= 该材料在**本轮修改开始之前**最后一次落库的**内容快照**（`archive_revision`）。

    ## 为什么需要它（2026-10-16 回归修复）

    审核比对左栏原先取 `archive_version`（**文件版本**），而它只在 ①「免审直通」的提交、
    ② **审核通过之后** 才产生 ⇒ **审核人打开比对那一刻必然没有**，于是**改过的材料也被判成
    「无原件（新增）」**（线上实测 archive 602：`archive_version` = 0 行，而它的材料有 `submit` 版本
    ⇒ 原件一直在 `archive_revision` 里）。

    `start is None`（判不出本轮起点）→ 返回空 map：调用方按「无原件」渲染（宁可保守，不猜）。
    """
    from app.models.archive import ArchiveRevision

    if start is None:
        return {}
    rows = await session.execute(
        select(ArchiveRevision.maintenance_item_id, func.max(ArchiveRevision.id))
        .where(
            ArchiveRevision.archive_id == int(archive_id),
            ArchiveRevision.maintenance_item_id.is_not(None),
            ArchiveRevision.created_at < start,
        )
        .group_by(ArchiveRevision.maintenance_item_id)
    )
    return {int(item_id): int(revision_id) for item_id, revision_id in rows.all()}


async def _instances_changed_since(
    session: AsyncSession, *, archive_id: int, start: dt.datetime
) -> set[int]:
    """Phase 90 §2.5.1：`archive_form_data.updated_at >= start` 的实例 id 集合。

    `updated_at` 为 `TimestampMixin` 的 `onupdate=func.now()`，保存草稿 / 提交都会刷新。

    ⚠️ 2026-10-17 修（线上实测）：原来用严格 `>`。当「进入修改中」与「首次保存内容」在同一事务里
    完成时，`review_record(amend_draft).created_at` 与 `archive_form_data.updated_at` **完全相等**
    （同一微秒，实例：archive 690）—— 用 `>` 会把这一轮**唯一改动的那张表**排除掉，审核人打开弹窗
    什么都看不到。`>=` 才与该时间锚点的语义一致（锚点本身就是由本次改动写出的）。
    """
    rows = await session.scalars(
        select(ArchiveFormData.instance_id)
        .join(ArchiveFormInstance, ArchiveFormInstance.id == ArchiveFormData.instance_id)
        .where(
            ArchiveFormInstance.archive_id == int(archive_id),
            ArchiveFormData.updated_at >= start,
        )
    )
    return {int(value) for value in rows}


async def list_archive_review_instances(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    only_changed: bool = True,
) -> list[FormInstanceRead]:
    """审核员查看档案下的在线表格（清单口径：一次列出所有表，不是版本链）。

    Phase 90 §2.5.1：默认 `only_changed=True` —— **只列「本次归档后修改动过」的表**
    （判据 `archive_form_data.updated_at > 起始时间`），供前端把「原件 ↔ 修改件」
    按 `form_instance_id` 配成一张表一块并排渲染；未改的表一律不显示。
    `only_changed=False` 退回**全量**（排查 / 兼容用）。
    """
    from app.services import archive_service, form_pdf_service

    archive = await archive_service.ensure_can_review_archive(
        session, principal=principal, archive_id=archive_id
    )
    rows = await form_pdf_service.instances_for_archive(
        session, archive_id=int(archive.id), only_filled=True
    )
    # 原件（= 本轮修改之前的**内容快照**）—— 按材料算一次，与 `only_changed` 无关。
    start = await _archive_review_scope_start(session, archive)
    original_by_item = await _original_revision_map(
        session, archive_id=int(archive.id), start=start
    )
    item_id_by_instance: dict[int, int] = {}
    if original_by_item:
        from app.models.maintenance import MaintenanceItem

        for material in await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.archive_id == int(archive.id),
                MaintenanceItem.form_instance_id.is_not(None),
            )
        ):
            item_id_by_instance[int(material.form_instance_id)] = int(material.id)
    # `start` 已在上面算过（原件那一步要用）—— 这里**复用**，不重复查一次。
    all_rows = rows
    if only_changed and rows and start is not None:
        changed = await _instances_changed_since(
            session, archive_id=int(archive.id), start=start
        )
        filtered = [row for row in rows if int(row.id) in changed]
        # 2026-10-17：筛完**为空** ⇒ 退回全量。审核人「什么都看不到」比「多看到几张没改的表」
        # 严重得多（本函数 docstring 的既有原则：宁可多显示，也不误藏审核人该看的表）。
        # 起点不可信 / 本轮只删了材料 / 只改了附件时都会落到这里。
        rows = filtered or all_rows
    item = (
        None
        if archive.task_item_id is None
        else await _get_item(session, archive.task_item_id)
    )
    result: list[FormInstanceRead] = []
    for row in rows:
        form = await _get_form_or_404(session, int(row.form_id))
        version = await session.get(ArchiveFormVersion, int(row.version_id))
        if version is None:
            continue
        read = await _instance_read(session, row, form, version, item, principal)
        material_id = item_id_by_instance.get(int(row.id))
        original_id = original_by_item.get(material_id) if material_id else None
        result.append(read.model_copy(update={"original_revision_id": original_id}))
    return result


async def get_archive_review_instance(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> FormInstanceRead:
    """审核员查看档案修改后的在线表格内容。"""
    from app.services import archive_service

    archive = await archive_service.ensure_can_review_archive(
        session, principal=principal, archive_id=archive_id
    )
    instance = await _first_instance_of_archive(
        session, archive_id=archive.id, task_item_id=archive.task_item_id
    )
    if instance is None:
        raise not_found("该档案没有可查看的在线表格", ErrorCode.NOT_FOUND)
    form = await _get_form_or_404(session, instance.form_id)
    version = await session.get(ArchiveFormVersion, instance.version_id)
    if version is None:
        raise not_found("该表格版本不存在", ErrorCode.NOT_FOUND)
    item = None if archive.task_item_id is None else await _get_item(session, archive.task_item_id)
    return await _instance_read(session, instance, form, version, item, principal)


async def list_item_instances(
    session: AsyncSession,
    *,
    principal: Principal,
    task_item_id: int,
    only_filled: bool = True,
) -> list[FormInstanceRead]:
    """任务项下的在线表格实例（审核只读查看用；不创建实例）。

    2026-10-01：审核端「查看填报」不再跳转填报页，改为弹窗只读渲染；
    一个任务项可能有多张表 / 多份实例（选表任务、copies>1）。

    `only_filled=True`（默认）：**不展示空表** —— 不绑表任务可以自己挑多张表，
    没填的空表不该出现在提交审核的查看界面里（纯附件实例仍保留，附件单独展示）。
    """
    item = await _get_item(session, task_item_id)
    task = await task_repository.get_task_by_id(session, item.task_id)
    if task is None:
        raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    await task_service.ensure_item_view_rights(session, principal=principal, item=item, task=task)
    rows = (
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.task_item_id == task_item_id)
                .order_by(
                    ArchiveFormInstance.form_id.asc(),
                    ArchiveFormInstance.seq.asc(),
                    ArchiveFormInstance.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    result: list[FormInstanceRead] = []
    for instance in rows:
        form = await session.get(ArchiveForm, instance.form_id)
        version = await session.get(ArchiveFormVersion, instance.version_id)
        if form is None or version is None:
            continue
        if only_filled and not await _instance_has_visible_content(session, instance, form):
            continue
        result.append(await _instance_read(session, instance, form, version, item, principal))
    return result


async def delete_empty_instance(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> None:
    """删除一份**空白的**在线表格实例（填报人自己新增错的那份）。

    2026-10-05：只允许删空白表 —— 已被维护项引用 / 有内容 / 有附件 / 有归档 PDF
    的一律拒绝，避免误删项目必填表或已提交内容。
    """
    from app.models.form import ArchiveFormPdf
    from app.models.maintenance import MaintenanceItem

    instance, form, _version, item, data = await _load_instance(session, instance_id)
    await _assert_instance_visible(
        session, principal=principal, instance=instance, for_write=True, item=item
    )
    if instance.archive_id is None:
        raise bad_request("仅档案下的在线表格支持删除", ErrorCode.INVALID_PARAMETER)
    referenced = await session.scalar(
        select(MaintenanceItem.id)
        .where(MaintenanceItem.form_instance_id == int(instance.id))
        .limit(1)
    )
    if referenced is not None:
        raise bad_request(
            "这份表是维护项指定的填报表，不能删除", ErrorCode.INVALID_PARAMETER
        )
    content = (data.content if data is not None else None) or {}
    if has_content(str(form.form_type), content):
        raise bad_request("表格已有内容，不能删除", ErrorCode.INVALID_PARAMETER)
    attachments = int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveFormAttachment)
            .where(ArchiveFormAttachment.instance_id == int(instance.id))
        )
        or 0
    )
    pdfs = int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveFormPdf)
            .where(ArchiveFormPdf.instance_id == int(instance.id))
        )
        or 0
    )
    if attachments or pdfs:
        raise bad_request(
            "表格已有附件或归档成果，不能删除", ErrorCode.INVALID_PARAMETER
        )
    await session.delete(instance)
    await session.flush()


async def list_instance_siblings(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> list[FormInstanceRead]:
    """同一档案下**本人**的全部在线表格实例（含当前这份）。

    只读用途：审核端 / 任务项查看同一档案下 copies>1 的多份表
    （Phase 92 §H 起填报页「新增表格」入口已下线，本接口仅作只读列举）。
    """
    instance, _form, _version, item, _data = await _load_instance(session, instance_id)
    await _assert_instance_visible(
        session, principal=principal, instance=instance, item=item
    )
    if instance.archive_id is None:
        return []
    # Phase 80：维护档案的填报页**不再平铺**同档案的其他材料（Phase 56「新增表格」遗迹）。
    # 材料化之后，每份材料是独立的一等实例，平铺会把「之前材料」的表格与数据渲染进当前材料页。
    # 这里直接返回 `[]` 做后端兜底；**项目档案保持原口径**（前端仍依赖平铺）。
    from app.models.archive import Archive
    from app.services import archive_entry_service

    archive = await session.get(Archive, int(instance.archive_id))
    if archive is not None and archive_entry_service.is_maintenance_archive(archive):
        return []
    rows = (
        await session.scalars(
            select(ArchiveFormInstance)
            .where(
                ArchiveFormInstance.archive_id == int(instance.archive_id),
                ArchiveFormInstance.member_user_id == int(principal.user_id),
            )
            .order_by(
                ArchiveFormInstance.form_id.asc(),
                ArchiveFormInstance.seq.asc(),
                ArchiveFormInstance.id.asc(),
            )
        )
    ).all()
    result: list[FormInstanceRead] = []
    for row in rows:
        form = await session.get(ArchiveForm, int(row.form_id))
        version = await session.get(ArchiveFormVersion, int(row.version_id))
        if form is None or version is None:
            continue
        result.append(await _instance_read(session, row, form, version, None, principal))
    return result


async def prune_empty_instances(session: AsyncSession, *, task_item_id: int) -> list[int]:
    """删除该任务项下**既没有内容、也没有附件与成果 PDF**的表单实例。

    2026-10-01：不绑表任务可以自己挑多张表，挑开却没填的空表不应进入审核与归档。
    返回被清理的实例 id（写审计用）。
    """
    from app.models.form import ArchiveFormAttachment, ArchiveFormData, ArchiveFormPdf

    rows = list(
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.task_item_id == task_item_id)
                .order_by(ArchiveFormInstance.id.asc())
            )
        )
        .scalars()
        .all()
    )
    removed: list[int] = []
    for instance in rows:
        form = await session.get(ArchiveForm, instance.form_id)
        if form is None:
            continue
        record = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
            )
        ).scalar_one_or_none()
        if has_content(str(form.form_type), record.content if record else None):
            continue
        for model in (ArchiveFormAttachment, ArchiveFormPdf):
            count = await session.scalar(
                select(func.count()).select_from(model).where(model.instance_id == instance.id)
            )
            if count:
                break
        else:
            if record is not None:
                await session.delete(record)
            await session.delete(instance)
            removed.append(instance.id)
    if removed:
        await session.flush()
    return removed


async def _instance_has_visible_content(
    session: AsyncSession,
    instance: ArchiveFormInstance,
    form: ArchiveForm,
) -> bool:
    """实例是否值得展示：有非空内容，或有附件（附件实例不能被隐藏）。"""
    from app.models.form import ArchiveFormAttachment

    record = (
        await session.execute(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
        )
    ).scalar_one_or_none()
    if has_content(str(form.form_type), record.content if record else None):
        return True
    attachment_count = await session.scalar(
        select(func.count())
        .select_from(ArchiveFormAttachment)
        .where(
            ArchiveFormAttachment.instance_id == instance.id,
            # Phase 64：软删除的附件不算「有内容」
            ArchiveFormAttachment.deleted_at.is_(None),
        )
    )
    return bool(attachment_count)


async def get_instance(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> FormInstanceRead:
    instance, form, version, item, _ = await _load_instance(session, instance_id)
    await _assert_instance_visible(
        session,
        principal=principal,
        instance=instance,
        item=item,
    )
    return await _instance_read(session, instance, form, version, item, principal)


async def save_draft(
    session: AsyncSession,
    *,
    principal: Principal,
    instance_id: int,
    payload: DraftSaveRequest,
    archive_id: int | None = None,
) -> DraftSaveResult:
    """保存草稿（宽松校验）。锁定状态 409；类型/选项错误 400；行数超限 400。"""
    instance, form, version, item, data = await _load_instance(session, instance_id)
    task = None
    if item is not None:
        task = await task_repository.get_task_by_id(session, item.task_id)
        if task is None:
            raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    await _assert_instance_visible(
        session,
        principal=principal,
        instance=instance,
        for_write=True,
        item=item,
        task=task,
    )

    archive = None
    if item is not None:
        if not is_editable(str(item.status)):
            raise conflict(
                f"当前任务项状态（{item.status}）不允许修改表单；已提交/审核中/已完成的内容已锁定",
                ErrorCode.CONFLICT,
            )
        if archive_id is not None:
            from app.services import archive_service

            archive = await archive_service.ensure_can_edit_archive(
                session,
                principal=principal,
                archive_id=archive_id,
                task_item_id=item.id,
            )
    elif instance.archive_id is not None:
        # 2026-10-05 修复：这里必须同样导入 archive_service —— 下面第 1260 行左右
        # 会用它（REVIEW_KIND_*），此前只在「任务项 + archive_id」分支导入，
        # 维护档案（无任务项）走本分支时直接 UnboundLocalError → 保存草稿 500。
        from app.models.archive import Archive
        from app.services import archive_service  # noqa: F401

        archive = await session.get(Archive, int(instance.archive_id))
        if archive is None:
            raise not_found("表单实例所属档案不存在", ErrorCode.NOT_FOUND)

    fields = await _fields_of(session, version.id)
    specs = specs_from_fields(fields)
    content = payload.content
    # Phase 22.6：矩阵自动计算——服务端重算合计/百分比（不信任客户端计算结果）
    if str(form.form_type) == str(FormType.MATRIX):
        for field in fields:
            if str(field.field_type) == str(FormFieldType.MATRIX) and (field.options or {}).get(
                "auto_compute"
            ):
                cells = content.get("cells")
                if isinstance(cells, dict):
                    content = {
                        **content,
                        "cells": compute_matrix_cells(field.options or {}, dict(cells)),
                    }
    errors = validate_content(specs, str(form.form_type), content, strict=False)
    if errors:
        raise bad_request("；".join(errors[:5]), ErrorCode.INVALID_PARAMETER)
    content = normalize_date_fields(specs, str(form.form_type), content)
    await _ensure_field_attachments_owned(session, instance_id=int(instance.id), content=content)

    # Phase 64（phase64 §3.5）：维护档案「填报页直接保存」。
    # 写内容 → 新增一条 archive_revision → 重新生成归档 PDF；**不进审核**，
    # 也不再读写 `edit_pdf_dirty` / `review_kind` / `status`。
    from app.services import archive_entry_service

    entry_pair = await archive_entry_service.entry_for_instance(
        session,
        int(instance.id),
        allow_project=True,
    )
    if entry_pair is not None:
        entry, _entry_archive = entry_pair
        saved = await archive_entry_service.save_archive_entry(
            session,
            principal=principal,
            entry_id=int(entry.id),
            content=content,
        )
        return DraftSaveResult(
            instance_id=instance.id,
            editable=True,
            revision_no=int(saved["revision_no"]),
        )

    if data is None:
        data = ArchiveFormData(instance_id=instance.id, content=content, updated_by=principal.user_id)
        session.add(data)
    else:
        data.content = content
        data.updated_by = principal.user_id
    if archive is not None:
        status = str(getattr(archive.status, "value", archive.status))
        kind = str(getattr(archive.review_kind, "value", archive.review_kind) or "")
        # 2026-10-01：只有在线表格内容真的改过，审核通过后才需要重新生成归档 PDF
        archive.edit_pdf_dirty = True
        # Phase 54：已归档档案的「修改中 / 修改审核」态不能被表格保存打回草稿 ——
        # 否则管理员编辑已归档原表时，档案会静默掉回 draft，审核链与状态机全部错位。
        archived_amend = status in (
            str(ArchiveStatus.ARCHIVED),
            str(ArchiveStatus.VOID),
        ) or kind in (
            archive_service.REVIEW_KIND_AMEND_DRAFT,
            archive_service.REVIEW_KIND_AMEND,
        )
        if archived_amend:
            if not kind:
                archive.review_kind = archive_service.REVIEW_KIND_AMEND_DRAFT
                archive.review_submitter_id = principal.user_id
            elif kind == archive_service.REVIEW_KIND_AMEND_DRAFT:
                # 同一轮里由另一名有权限的管理员继续编辑时，把提交权交给实际编辑人，
                # 与 archive_entry_service 的“修改中认领”保持同一口径。
                archive.review_submitter_id = principal.user_id
        else:
            archive.review_kind = archive_service.REVIEW_KIND_EDIT
            # Phase 31：保存草稿只把「非未归档态」（审核中/已归档/已作废）打回草稿；
            # 「已退回 rejected」是退回的既成事实，不能被静默改回草稿，改完仍显示已退回
            if status not in (
                str(ArchiveStatus.DRAFT),
                str(ArchiveStatus.REJECTED),
            ):
                archive.status = str(ArchiveStatus.DRAFT)
    await session.flush()
    return DraftSaveResult(instance_id=instance.id, editable=True)


def _archive_status_gate(
    archive_obj: Any, principal: Principal | None
) -> tuple[bool, str | None]:
    """项目 / 手工上传档案的**档案状态闸门**（Phase 71 从 `_instance_read` 抽出，语义不变）。

    返回 ``(editable, readonly_reason)``：

    - 档案**审核中**（`submitted` / `reviewing`）→ ``(False, "archive_reviewing")``，
      **所有人只读**（Phase 154：含超管。审核期间内容必须冻结，否则审核对象会漂移）；
    - `archived` / `void` → ``(False, "archive_status")``（超管 / 「修改中」申请人除外）。
    """
    archive_status = str(getattr(archive_obj.status, "value", archive_obj.status))
    # Phase 154 §1.1：审核中 → 独立原因码，前端映射专属文案；这种状态**没有豁免**。
    if archive_status in ("submitted", "reviewing"):
        return False, "archive_reviewing"
    review_kind = str(
        getattr(archive_obj, "review_kind", None) or ""
    )
    applicant_id = getattr(archive_obj, "review_submitter_id", None)
    amended_by_me = (
        archive_status == str(ArchiveStatus.ARCHIVED)
        and review_kind == "ARCHIVE_AMEND_DRAFT"
        and applicant_id is not None
        and principal is not None
        and int(applicant_id) == int(principal.user_id)
    )
    editable = bool(
        archive_status not in (
            str(ArchiveStatus.SUBMITTED),
            str(ArchiveStatus.ARCHIVED),
            str(ArchiveStatus.VOID),
        )
        or amended_by_me
        or (principal is not None and principal.is_super)
    )
    return editable, (None if editable else "archive_status")


async def _instance_read(
    session: AsyncSession,
    instance: ArchiveFormInstance,
    form: ArchiveForm,
    version: ArchiveFormVersion,
    # 手工通道（在线填表建档）没有任务项，允许 None：此时可编辑性 = 档案仍为草稿
    item: ArchiveAnnualTaskItem | None = None,
    principal: Principal | None = None,
) -> FormInstanceRead:
    data = await session.execute(
        select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
    )
    record = data.scalar_one_or_none()
    fields = await _fields_of(session, version.id)
    # 前端「生成归档 PDF」重试按钮的显隐：审核权限 + 任务项已通过 + 非本人负责项
    # （手工档案无任务项，该按钮不适用）
    can_generate_pdf = bool(
        principal
        and item is not None
        and principal.has_permission("task:review")
        and str(item.status) == str(TaskItemStatus.COMPLETED)
        and item.responsible_user_id != principal.user_id
    )
    archive_type: str | None = None
    archive_obj: Any | None = None
    if instance.archive_id is not None:
        from app.models.archive import Archive as _Archive

        _archive = await session.get(_Archive, int(instance.archive_id))
        if _archive is not None:
            archive_obj = _archive
            archive_type = str(_archive.archive_type)

    # Phase 73 补丁：维护档案先反查「材料」（`maintenance_item`）—— 一次查询两用：
    # ① 下发 `entry_id`，填报页据此直接 `POST /archive-entries/{id}/submit`；
    # ② 紧接着判可编辑性（原来在这里重复查一次）。
    # 项目 / 手工 / 任务通道不查，`entry_id` 恒为 None（`entry_for_instance` 本身也只认维护档案）。
    entry_pair: tuple[Any, Any] | None = None
    if archive_obj is not None and str(archive_type or "") in (
        str(ArchiveType.MAINTENANCE),
        "MAINTENANCE",
    ):
        from app.services import archive_entry_service

        entry_pair = await archive_entry_service.entry_for_instance(session, int(instance.id))
    entry_id = int(entry_pair[0].id) if entry_pair is not None else None

    # Phase 71：维护档案 `archived` 是登记态，可编辑性不读 `archive.status`
    # （`_archive_status_gate` 只服务项目 / 手工档案）。
    # Phase 72：可编辑性**按截止时间**判（`can_edit_maintenance_material`），
    # `maintenance_item.status` 只表示「有没有提交过」。
    readonly_reason: str | None = None
    if item is not None:
        editable = is_editable(str(item.status))
        if not editable:
            readonly_reason = "task_item_locked"
    elif archive_obj is None:
        editable = True
    elif str(archive_type or "") in (str(ArchiveType.MAINTENANCE), "MAINTENANCE"):
        from app.services import archive_entry_service

        if entry_pair is not None:
            entry, _pair_archive = entry_pair
            if principal is None:  # 防御：无登录上下文按旧口径（仅看状态）
                editable = archive_entry_service.can_edit_entry(entry)
                readonly_reason = None if editable else "maintenance_cancelled"
            else:
                editable, readonly_reason = (
                    archive_entry_service.can_edit_maintenance_material(
                        principal, entry, archive=archive_obj
                    )
                )
        elif await archive_entry_service.archive_has_entries(session, int(archive_obj.id)):
            # Phase 154：新增表格等未回链年度记录的实例 —— 审核中同样只读
            # （否则这条「跟随长期档案」的旁路会让 submitted 档案还能改内容）。
            if archive_entry_service.archive_in_review(archive_obj):
                editable = False
                readonly_reason = archive_entry_service.READONLY_ARCHIVE_REVIEWING
            else:
                # 新增表格等未回链年度记录的实例：跟随长期档案（closed 即只读）
                editable = (
                    str(getattr(archive_obj, "lifecycle_status", "") or "active") != "closed"
                )
                if not editable:
                    readonly_reason = "archive_status"
        else:
            # 手工上传（无年度记录）：回落档案状态闸门，保持原行为
            editable, readonly_reason = _archive_status_gate(archive_obj, principal)
    elif principal is not None and str(archive_type or "") == str(ArchiveType.PROJECT):
        # Phase 82 §2.1：项目档案按**成员范围**判可编辑 ——
        # 本人那份 / OWNER / CONTRIBUTOR 的 `assigned_scope` 内 → 可编辑（再服从档案状态闸门）；
        # 别人的表且不在范围内 → 只读（`project_scope_denied`），**读仍是放行的**。
        editable, readonly_reason = await project_instance_edit_gate(
            session, principal=principal, instance=instance, archive=archive_obj
        )
    else:
        editable, readonly_reason = _archive_status_gate(archive_obj, principal)

    can_submit = True
    member_id: int | None = None
    # Phase 83 §2.3：归档后修改的**提交资格**（「修改中」+ 本人是申请人）——
    # 填报页唯一的「提交审核 / 提交」按钮据此显隐；与档案详情能力位、
    # `archive_service.can_submit_amend()` 闸门三处同源。
    can_submit_amend = False
    if principal is not None and instance.archive_id is not None:
        from app.services import archive_service as _archive_service

        can_submit = await _archive_service.can_submit_archive(
            session,
            principal=principal,
            archive_id=int(instance.archive_id),
        )
        if archive_obj is not None:
            can_submit_amend = _archive_service.can_submit_amend(principal, archive_obj)
        from app.models.archive import ArchiveMember as _Member

        member_id = await session.scalar(
            select(_Member.id)
            .where(
                _Member.archive_id == int(instance.archive_id),
                _Member.user_id == int(principal.user_id),
            )
            .limit(1)
        )

    return FormInstanceRead(
        id=instance.id,
        form_id=form.id,
        version_id=version.id,
        task_item_id=instance.task_item_id,
        archive_id=instance.archive_id,
        entry_id=entry_id,
        member_user_id=instance.member_user_id,
        archive_type=archive_type,
        # Phase 78 §2.4：档案状态（填报页据此判「归档修改走审核」，不再给「保存并提交」）
        archive_status=(
            str(getattr(archive_obj.status, "value", archive_obj.status))
            if archive_obj is not None
            else None
        ),
        year=instance.year,
        term=instance.term,
        form=await _read_with_topics(session, form),
        fields=[FormFieldRead.model_validate(f) for f in fields],
        content=record.content if record else None,
        editable=editable,
        readonly_reason=readonly_reason,
        can_submit=can_submit,
        can_submit_amend=can_submit_amend,
        member_id=int(member_id) if member_id is not None else None,
        item_status=str(item.status) if item is not None else None,
        can_generate_pdf=can_generate_pdf,
        updated_at=record.updated_at if record else None,
    )


# --------------------------------------------------------------------------- #
# 提交前置（供 task_service.submit_item 在「无档案」时调用）
# --------------------------------------------------------------------------- #
async def submit_block_reason(
    session: AsyncSession,
    *,
    task: ArchiveAnnualTask,
    item: ArchiveAnnualTaskItem,
) -> str | None:
    """任务项无档案时，只要任一表格实例填写或任一附件上传即可提交。"""
    instances = list(
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.task_item_id == item.id)
                .order_by(ArchiveFormInstance.seq.asc(), ArchiveFormInstance.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if not instances:
        return "请先上传档案或填写在线表单再提交"

    validation_errors: list[str] = []
    has_filled_instance = False
    for instance in instances:
        form = await session.get(ArchiveForm, instance.form_id)
        if form is None:
            continue
        record = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
            )
        ).scalar_one_or_none()
        attachment_count = await session.scalar(
            select(func.count())
            .select_from(ArchiveFormAttachment)
            .where(
                ArchiveFormAttachment.instance_id == instance.id,
                # Phase 64：软删除的附件不算已填
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
        content = record.content if record else None
        if not has_content(str(form.form_type), content):
            if attachment_count:
                return None
            continue
        has_filled_instance = True
        fields = await _fields_of(session, instance.version_id)
        errors = validate_content(
            specs_from_fields(fields),
            str(form.form_type),
            content,
            strict=True,
        )
        if not errors:
            return None
        validation_errors.extend(errors)

    if validation_errors:
        return "表单尚未填写完整：" + "；".join(validation_errors[:5])
    if not has_filled_instance:
        return "请先上传档案或填写在线表单再提交"
    return None


__all__ = [
    "EDITABLE_ITEM_STATUSES",
    "MAX_ROWS",
    "get_form_detail",
    "get_instance",
    "has_content",
    "is_editable",
    "list_forms",
    "open_instance",
    "save_draft",
    "specs_from_fields",
    "submit_block_reason",
    "validate_content",
]

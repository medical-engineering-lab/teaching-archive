"""材料**文件**校验（Phase 22.6 建立 → Phase 154 收敛）。

产品模型只有两类材料：

- **在线表格材料**：只有表格字段（不再有「任务附件」）；
- **文件材料**：一份材料 = 一个文件（`maintenance_item.form_id IS NULL`
  + 恰好一条 active `archive_form_attachment`）。

因此本模块**只保留底层能力**：

- `allowed_extensions_for_upload` / `validate_upload` —— 扩展白名单 + 50MB 上限，
  **不做内容魔数校验**（与档案主文件的五重校验是两条链路）；
- `ATTACHMENT_OBJECT_PREFIX` —— StorageDriver 存储前缀；
- `GENERAL_ATTACHMENT_KEY` —— 文件材料正文文件在 `field_key` 上的取值。

**Phase 154 第 2 批已下线**：附件挂载的全部用户侧能力
（`upload` / `list_attachments` / `list_attachments_for_task_item` /
`delete_attachment` / `attachment_for_download` / `preview_pdf`）与对应 HTTP 端点。
`archive_form_attachment` 表**保留**：它是文件材料的单文件存储 + 历史版本快照的来源。

扩展白名单**无本模块硬编码**（Phase 116 A1）：读全局配置
`upload.allowed_extensions`，求值复用 `file_service.resolve_allowed_extensions`
（与项目档案主文件同源同函数）。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import system_config_repository
from app.services import file_service

MODULE = "form_attachment"
TARGET_TYPE = "archive_form_attachment"
ATTACHMENT_OBJECT_PREFIX = "form-attachments"
GENERAL_ATTACHMENT_KEY = "__task_attachment__"
# Phase 122 §4：附件「来源」列的显示名（系统附加的通用附件）。
GENERAL_ATTACHMENT_LABEL = "材料附件"
# 2026-12-23 用户口径：「修改上传文件大小限制为 50M」—— 材料 / 表单附件链上限 20MB → 50MB。
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
# Phase 116 A1：材料 / 表单附件链的扩展白名单**唯一来源 = 全局配置**。
# 与项目档案主文件（路径 A）同键、同求值函数 —— 本模块不再持有第二份白名单。
ALLOWED_EXTENSIONS_CONFIG_KEY = "upload.allowed_extensions"
# 2026-12-23：表29「佐证材料」行只收压缩包（zip / rar / 7z）。该白名单独立于全局配置
# （全局里本来只有 .zip），由前端「上传文件」入口按 `entry_purpose=evidence` 取用。
EVIDENCE_EXTENSIONS: tuple[str, ...] = (".zip", ".rar", ".7z")
# 2026-12-23 用户口径：「单文件上限为 100MB」—— 表29 佐证压缩包单独放宽到 100MB
# （材料链其它文件仍走 MAX_ATTACHMENT_BYTES = 50MB）。
EVIDENCE_MAX_BYTES = 100 * 1024 * 1024


def _extension_of(filename: str) -> str:
    return Path(filename).suffix.lower()


async def allowed_extensions_for_upload(session: AsyncSession) -> set[str]:
    """材料文件链的扩展白名单：读**全局** `upload.allowed_extensions`（Phase 116 A1）。

    与项目档案主文件（路径 A）**同源同函数**，唯一差异是此处不传栏目
    （`category_extensions=None`）——「栏目收窄该不该管材料链」属 Q1b，本次不接线。
    库中无该配置行时由仓储回退种子默认（`bootstrap_data.DEFAULT_EXTENSIONS`）。
    """
    config_value = await system_config_repository.get_effective(
        session, ALLOWED_EXTENSIONS_CONFIG_KEY
    )
    return file_service.resolve_allowed_extensions(
        global_extensions=config_value,
        category_extensions=None,
    )


def validate_upload(
    filename: str,
    size: int,
    allowed_extensions: set[str] | None = None,
) -> str | None:
    """上传前置校验（纯函数）：扩展白名单 + 大小上限。返回错误信息或 None。

    `allowed_extensions` 由异步调用方从配置解出（见 `allowed_extensions_for_upload`）；
    **不传**则回退 `settings.allowed_extension_list`（与 `resolve_allowed_extensions`
    的兜底同源），使本函数保持「无会话、可单测」的纯函数形态。
    """
    if allowed_extensions is None:
        allowed_extensions = file_service.resolve_allowed_extensions()
    extension = _extension_of(filename)
    if extension not in allowed_extensions:
        return (
            f"不支持的文件类型「{extension or '无后缀'}」；"
            f"允许：{'/'.join(sorted(allowed_extensions))}"
        )
    if size <= 0:
        return "文件内容为空"
    if size > MAX_ATTACHMENT_BYTES:
        return "文件超过大小上限（50MB）"
    return None


def validate_evidence_upload(filename: str, size: int) -> str | None:
    """佐证材料（压缩包）上传校验：只收 zip / rar / 7z + 100MB 上限（2026-12-23 用户口径）。"""
    extension = _extension_of(filename)
    if extension not in EVIDENCE_EXTENSIONS:
        return (
            f"佐证材料只接受压缩包（{'/'.join(EVIDENCE_EXTENSIONS)}）；"
            f"当前为「{extension or '无后缀'}」"
        )
    if size <= 0:
        return "文件内容为空"
    if size > EVIDENCE_MAX_BYTES:
        return "文件超过大小上限（100MB）"
    return None


__all__ = [
    "ALLOWED_EXTENSIONS_CONFIG_KEY",
    "ATTACHMENT_OBJECT_PREFIX",
    "EVIDENCE_EXTENSIONS",
    "EVIDENCE_MAX_BYTES",
    "GENERAL_ATTACHMENT_KEY",
    "GENERAL_ATTACHMENT_LABEL",
    "MAX_ATTACHMENT_BYTES",
    "MODULE",
    "TARGET_TYPE",
    "allowed_extensions_for_upload",
    "validate_evidence_upload",
    "validate_upload",
]

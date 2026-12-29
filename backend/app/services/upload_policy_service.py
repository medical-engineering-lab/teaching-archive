"""上传策略下发（Phase 116-(b)）：把「扩展名白名单 + 大小上限」从**编译期常量**
改成**后端下发**（单一真源）。

为什么需要它：前端曾各自持一份 **11 项编译期快照**做预检。后端白名单一改
（Phase 116 A1：材料链改读全局配置，11 → 13 项，含 `.gif` / `.jpeg`）就产生
**假拒绝** —— 后端本来接受的文件被挡在浏览器里。本模块按**入口**返回该入口
**真正使用**的那份判据，前端取到后即可「与后端同一份」地做预检与 `accept`；
取不到时前端一律从宽（服务端仍是最终准）。

**按入口返回**（而不是下发一份「全局」）：将来若 Q1b 定「栏目约束材料链」，
**只改本模块的取值，形状不变** —— 前端不必再改。

边界（本批不碰）：栏目收窄（等 Q1b）、50MB 数值、`ArchiveDetailDrawer` 的前端取用。
口径与判据清点见 `docs/api.md` §2.22 与 `docs/phase116-extension-unification.md`。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ErrorCode, bad_request
from app.repositories import system_config_repository
from app.services import archive_service, file_service, form_attachment_service

ENTRY_MATERIAL = "material"
ENTRY_ATTACHMENT = "attachment"
ENTRY_AMEND = "amend"
ENTRIES: tuple[str, ...] = (ENTRY_MATERIAL, ENTRY_ATTACHMENT, ENTRY_AMEND)


async def policy_for(session: AsyncSession, entry: str) -> tuple[list[str], int]:
    """返回该入口的 `(allowed_extensions, max_bytes)`；未知入口 400。

    - `material` / `attachment` —— 材料链与表单附件链共用
      `form_attachment_service.validate_upload`：全局 `upload.allowed_extensions`
      + `MAX_ATTACHMENT_BYTES`（50MB，**代码常量**，Q2 已裁定两层上限合理）。
      两者**当前取值相同**，分开命名是为了将来 Q1b 能只收窄其中一条而形状不变。
    - `amend` —— 归档后修改申请附件走 `archive_service.request_amend` →
      `file_service.store_upload`：全局白名单 + 全局 `upload.max_file_size`
      （与 `request_amend` 的 `int(config.get(...) or 0) or None` 同口径 ——
      缺行 / 非法值回退 `settings.MAX_FILE_SIZE`）。

    返回的 `allowed_extensions` 已规范化（小写、带前导点）并**排序**，便于前端直接
    用作 `accept` 且输出稳定可比对。
    """
    key = (entry or "").strip().lower()
    if key in (ENTRY_MATERIAL, ENTRY_ATTACHMENT):
        allowed = await form_attachment_service.allowed_extensions_for_upload(session)
        return sorted(allowed), form_attachment_service.MAX_ATTACHMENT_BYTES

    if key == ENTRY_AMEND:
        config = await system_config_repository.get_many(
            session,
            [
                archive_service.CONFIG_KEYS["allowed_extensions"],
                archive_service.CONFIG_KEYS["max_file_size"],
            ],
        )
        allowed = file_service.resolve_allowed_extensions(
            global_extensions=config.get(
                archive_service.CONFIG_KEYS["allowed_extensions"]
            ),
            category_extensions=None,
        )
        max_bytes = (
            int(config.get(archive_service.CONFIG_KEYS["max_file_size"]) or 0)
            or get_settings().MAX_FILE_SIZE
        )
        return sorted(allowed), max_bytes

    raise bad_request(
        f"未知的上传入口「{entry}」；允许：{'/'.join(ENTRIES)}",
        ErrorCode.INVALID_PARAMETER,
    )


async def policy_for_purpose(
    session: AsyncSession, purpose: str | None
) -> tuple[list[str], int] | None:
    """按「材料用途」取上传策略（2026-12-23）。

    当前只有 `evidence`（表29 佐证材料行）：只收 zip / rar / 7z，体积上限单独放宽
    （`EVIDENCE_MAX_BYTES` = 100MB，2026-12-23 用户口径：佐证单文件上限 100MB）。
    其它用途返回 None，由上传策略端点回落全局那套。
    """
    key = (purpose or "").strip().lower()
    if key in ("evidence", "evidence_material"):
        return (
            sorted(form_attachment_service.EVIDENCE_EXTENSIONS),
            form_attachment_service.EVIDENCE_MAX_BYTES,
        )
    return None


__all__ = [
    "ENTRIES",
    "ENTRY_AMEND",
    "ENTRY_ATTACHMENT",
    "ENTRY_MATERIAL",
    "policy_for",
    "policy_for_purpose",
]

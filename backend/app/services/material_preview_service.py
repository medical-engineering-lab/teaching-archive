"""文件材料在线预览：原件 → PDF（Phase 155）。

**一句话**：文件材料（`form_id IS NULL`）点「预览」时，后端把该材料唯一的正文文件
转成 PDF 返回，前端统一用 `PdfViewer` 展示；**下载**仍走 `material-file` 拿原件。

为什么需要它：Word / Excel / PPT 浏览器**不能**内联渲染，`window.open(blob)` 只会
触发下载（文件名还是 UUID）。本模块把 Office / 图片 / 文本统一收敛成 PDF，
复用已有的 `conversion_engine` 与 `pdf_render_cache`（与 DR-008 归档件渲染同一条管线）。

⚠️ 不变式：

1. **不产生任何持久化 PDF** —— 不写 `archive_file` / `archive_version` /
   `archive_form_pdf`，不写存储对象；只进 Redis 缓存（24h）。
2. **缓存 key 必须覆盖全部渲染输入**（attachment id / storage_path / file_size /
   uploaded_at / 扩展名）。替换文件 → 新 `attachment.id` → 新 key，这是
   「换文件后预览跟着变」的根据（DR-008 不变式 1 的同一要求）。
3. **转换必须在并发闸内**（`pdf_render_cache.get_or_render` 内部持闸）——
   闸外直接调 `convert_office` 会让 221MB × N 撑爆内存。
4. **临时文件随请求销毁** —— 一律 `tempfile.TemporaryDirectory`，不留残渣。
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode, not_found
from app.core.logging import get_logger
from app.core.storage_drivers import get_storage_driver
from app.models.form import ArchiveFormAttachment
from app.services import conversion_engine, pdf_render_cache

logger = get_logger(__name__)

#: 缓存种类（与 `form-instance` / `entry-attachment` 区分，防串味）
RENDER_KIND = "material-preview"
#: 转换口径版本：换渲染实现 / 换 LibreOffice 大版本时**调这个数**即可整体失效
PREVIEW_CONVERTER_VERSION = 1

_TMP_PREFIX = "tams-preview-"

#: 支持「直读」的类型（不转换）
_DIRECT_PDF = frozenset({".pdf"})

_UNSUPPORTED_MESSAGE = "该文件类型不支持在线预览，请下载原件"
_TOO_MANY_PAGES_MESSAGE = "文件页数过多，请下载原件"


def _unsupported() -> BusinessError:
    return BusinessError(
        ErrorCode.FILE_TYPE_NOT_ALLOWED, _UNSUPPORTED_MESSAGE, status_code=415
    )


def _conversion_failed(message: str) -> BusinessError:
    return BusinessError(ErrorCode.FILE_CONVERSION_FAILED, message, status_code=422)


def preview_available_for(file_name: str | None) -> bool:
    """该文件名对应的类型**是否支持在线预览**（`list_review_materials` 的能力位）。

    口径与真正能渲染的集合**必须同源**：`.pdf` 直读 + `conversion_engine` 能转的。
    前端按它置灰「预览」按钮，避免用户点了才收到 415。
    """
    if not file_name:
        return False
    ext = Path(file_name).suffix.lower()
    return ext in _DIRECT_PDF or conversion_engine.supports_conversion(ext)


def build_preview_key(attachment: ArchiveFormAttachment) -> str:
    """缓存 key —— **覆盖全部影响渲染的输入**。

    ⚠️ 新增任何影响渲染的输入（如转换参数）必须同步加进 `content` / `meta`，
    否则会出现「换了输入预览不变」——DR-008 要消灭的正是这个错。
    """
    return pdf_render_cache.build_render_key(
        kind=RENDER_KIND,
        scope_id=int(attachment.id),
        version_id=None,
        content={
            "storage_path": str(getattr(attachment, "storage_path", "") or ""),
            "file_size": int(getattr(attachment, "file_size", 0) or 0),
            "uploaded_at": str(getattr(attachment, "created_at", None) or ""),
            "ext": Path(str(attachment.file_name or "")).suffix.lower(),
        },
        meta={"converter": "libreoffice", "version": PREVIEW_CONVERTER_VERSION},
    )


def _convert_to_pdf(source: Path, target: Path, *, ext: str) -> int | None:
    """**同步**转换（阻塞）：按扩展名分流，返回页数（解析器缺失时为 None）。

    调用方必须用 `asyncio.to_thread` 包起来 —— soffice 是同步子进程。
    """
    settings = get_settings()
    if ext in _DIRECT_PDF:
        return conversion_engine.validate_pdf(target)
    if ext in conversion_engine.OFFICE_EXTENSIONS:
        conversion_engine.convert_office(
            source, target, timeout=settings.CONVERSION_TIMEOUT
        )
    elif ext in conversion_engine.IMAGE_EXTENSIONS:
        conversion_engine.convert_image(
            source,
            target,
            max_pixels=settings.CONVERSION_MAX_PIXELS,
            max_edge=settings.CONVERSION_IMAGE_MAX_EDGE,
        )
    elif ext in conversion_engine.TEXT_EXTENSIONS:
        conversion_engine.convert_text(source, target)
    else:  # pragma: no cover - 调用方已先判 415，这里只是防御
        raise _unsupported()
    return conversion_engine.validate_pdf(target)


def _render_sync(source_bytes: bytes, *, ext: str, tmp_root: str) -> tuple[bytes, int | None]:
    """同步渲染：把字节写到临时文件 → 转换 → 校验 → 读回 PDF 字节。"""
    workdir = Path(tmp_root)
    source = workdir / f"source{ext}"
    source.write_bytes(source_bytes)
    if ext in _DIRECT_PDF:
        # 原始 PDF：校验后**原样**返回，不做无谓往返
        pages = conversion_engine.validate_pdf(source)
        return source_bytes, pages
    target = workdir / "preview.pdf"
    pages = _convert_to_pdf(source, target, ext=ext)
    return target.read_bytes(), pages


async def render_material_preview_pdf(
    session: AsyncSession, *, principal: Principal, entry_id: int
) -> tuple[bytes, str, bool]:
    """渲染文件材料的预览 PDF。

    返回 `(pdf_bytes, download_name, cache_hit)`；`download_name` = `<材料名>.pdf`。

    **不落持久化文件**（见模块 docstring 不变式 1）。
    """
    from app.services import archive_entry_service

    started = time.perf_counter()
    # 权限 / 「只服务文件材料」/ 「必须有唯一 active 文件」全部由这里统一判
    row = await archive_entry_service.get_material_file(
        session, principal=principal, entry_id=entry_id
    )
    ext = Path(str(row.file_name or "")).suffix.lower()
    if ext not in _DIRECT_PDF and not conversion_engine.supports_conversion(ext):
        logger.info(
            "material_preview_failed",
            extra={"entry_id": int(entry_id), "error": "unsupported_type", "ext": ext},
        )
        raise _unsupported()

    download_name = _pdf_download_name(str(row.file_name or ""), entry_id=entry_id)
    key = build_preview_key(row)
    # 本次渲染的页数（闭包持有，不进模块级状态 —— 并发请求之间不能互相看见）
    pages_holder: list[int | None] = [None]

    async def _render() -> bytes:
        driver = get_storage_driver()
        # 与 `GET /material-file` 同口径：**DB 有附件行但存储对象丢了 → 404**。
        # 不判 exists 会掉进下面的通用 catch，变成一个含糊的 422「预览生成失败」，
        # 用户会以为「转换坏了」而反复重试（实际是文件没了）。
        if not driver.exists(row.storage_path):
            raise not_found("材料文件不存在", ErrorCode.FILE_NOT_FOUND)
        payload = b"".join(driver.open_stream(row.storage_path))
        with tempfile.TemporaryDirectory(prefix=_TMP_PREFIX) as tmp:
            try:
                data, pages = await asyncio.to_thread(
                    _render_sync, payload, ext=ext, tmp_root=tmp
                )
            except conversion_engine.ConversionError as exc:
                raise _map_conversion_error(exc) from exc
            _guard_pages(pages)
            pages_holder[0] = pages
            return data

    try:
        data, hit = await pdf_render_cache.get_or_render(
            key=key,
            render=_render,
            log_extra={"entry_id": int(entry_id), "attachment_id": int(row.id)},
        )
        pages = pages_holder[0]
    except BusinessError as exc:
        logger.info(
            "material_preview_failed",
            extra={
                "entry_id": int(entry_id),
                "attachment_id": int(row.id),
                "error": type(exc).__name__,
                "code": exc.code,
            },
        )
        raise
    except Exception as exc:  # noqa: BLE001 - 存留未知异常也要给稳定文案
        logger.info(
            "material_preview_failed",
            extra={
                "entry_id": int(entry_id),
                "attachment_id": int(row.id),
                "error": type(exc).__name__,
            },
        )
        raise _conversion_failed("预览生成失败，请下载原件") from exc

    logger.info(
        "material_preview_rendered",
        extra={
            "entry_id": int(entry_id),
            "attachment_id": int(row.id),
            "ext": ext,
            "bytes": len(data),
            "pages": pages,
            "cache_hit": hit,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return data, download_name, hit


def _map_conversion_error(exc: conversion_engine.ConversionError) -> BusinessError:
    """把转换引擎的错误码映射为预览端点契约里的 HTTP 状态。"""
    if int(exc.code) == int(ErrorCode.FILE_TOO_LARGE):
        return BusinessError(exc.code, exc.summary, status_code=413)
    if int(exc.code) == int(ErrorCode.FILE_TYPE_NOT_ALLOWED):
        return _unsupported()
    return _conversion_failed(exc.summary or "预览生成失败，请下载原件")


def _guard_pages(pages: int | None) -> None:
    """页数上限：长文档会把并发闸占满，宁可让用户下载原件。"""
    if pages is None:
        return  # 解析器缺失（降级模式）→ 不拦，交给大小上限兜底
    limit = get_settings().MATERIAL_PREVIEW_MAX_PAGES
    if pages > limit:
        raise BusinessError(
            ErrorCode.PREVIEW_TOO_MANY_PAGES,
            _TOO_MANY_PAGES_MESSAGE,
            status_code=422,
        )


def _pdf_download_name(file_name: str, *, entry_id: int) -> str:
    """`张三结题报告.docx` → `张三结题报告.pdf`；无扩展名 / 空名回落 `材料 #id.pdf`。"""
    stem = Path(file_name).stem.strip() if file_name else ""
    return f"{stem or f'材料 #{entry_id}'}.pdf"


__all__ = [
    "PREVIEW_CONVERTER_VERSION",
    "RENDER_KIND",
    "build_preview_key",
    "preview_available_for",
    "render_material_preview_pdf",
]

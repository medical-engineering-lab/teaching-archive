"""预览与打印服务：票据签发、Range 内容流、打印审计与批量 ZIP。

访问判定**复用档案服务**的同一套可见性规则（惰性导入避免循环依赖），
不另起过滤逻辑（`testing.md` §14.5）。

关键语义：
- 预览目标：原文件本身是 PDF → 直接预览；Office → 必须等转换成功（`version.pdf_file_id`），
  未完成时**不签发票据**，仅返回 `pending` 状态。
- 内容接口双路径：有效票据（无需登录）或 `archive:download` 权限 + 资源可见。
- 每次内容请求都重查档案未删除——授权撤销后旧票据最多在 TTL 内有效。
- 打印只记录审计并签发票据，不在服务端控制打印机；统一走 PDF。
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi.responses import Response, StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode, bad_request, forbidden, not_found, unauthorized
from app.core.logging import get_logger
from app.core.tickets import (
    TICKET_ACTION_PREVIEW,
    TICKET_ACTION_PRINT,
    issue_ticket,
    ttl_from_config,
    verify_ticket,
)
from app.models.archive import Archive, ArchiveFile, ArchiveRevision, ArchiveVersion
from app.models.enums import ConversionStatus, OperationType, ResultType
from app.repositories import archive_file_repository, audit_repository, system_config_repository
from app.services import file_service

logger = get_logger(__name__)

MODULE = "file_preview"
TARGET_TYPE = "archive_file"

CONFIG_TICKET_TTL = "security.preview_ticket_ttl"

MAX_BATCH_ARCHIVES = 50

_PREVIEW = "preview"
_PRINT = "print"


@dataclass(frozen=True)
class PreviewTarget:
    """一次预览/打印的目标：可预览的文件与其所属版本。"""

    file: ArchiveFile
    version: ArchiveVersion
    conversion_status: str


@dataclass(frozen=True)
class RangeSpec:
    """解析后的字节区间（闭区间）。"""

    start: int
    end: int


# 不合法/不可满足的区间用同一哨兵表示，接口回 HTTP 416
RANGE_INVALID = RangeSpec(start=-1, end=-1)


def parse_range(header: str | None, size: int) -> RangeSpec | None:
    """解析 `Range` 请求头。

    返回 `None`（无 Range，整文件 200）、`RangeSpec`（206）或 `RANGE_INVALID`（416）。
    """
    if not header:
        return None
    if not header.startswith("bytes=") or "," in header:
        return RANGE_INVALID
    spec = header[len("bytes=") :].strip()
    start_text, dash, end_text = spec.partition("-")
    if not dash:
        return RANGE_INVALID
    start_text = start_text.strip()
    end_text = end_text.strip()
    try:
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0 or size == 0:
                return RANGE_INVALID
            start = max(size - suffix, 0)
            return RangeSpec(start=start, end=size - 1)
        start = int(start_text)
        if start < 0 or start >= size:
            return RANGE_INVALID
        if not end_text:
            return RangeSpec(start=start, end=size - 1)
        end = int(end_text)
        if end < start:
            return RANGE_INVALID
        return RangeSpec(start=start, end=min(end, size - 1))
    except ValueError:
        return RANGE_INVALID


def content_type_for(file_type: str, mime_type: str) -> str:
    if file_type == "pdf":
        return "application/pdf"
    return mime_type or "application/octet-stream"


# --------------------------------------------------------------------------- #
# 装配（惰性导入 archive_service 复用可见性）
# --------------------------------------------------------------------------- #
# Phase 100 §3：项目档案「协作人只能看自己材料」的可见性闸
# --------------------------------------------------------------------------- #
async def _assert_member_can_see_version(
    session: AsyncSession, principal: Any, archive: Any, version_id: int
) -> None:
    """项目档案**协作人**只能看**自己材料**的版本（预览 / 打印 / 下载）。

    判据真源 = `archive_entry_service.project_member_read_scope`（身份）
    —— 该版本经 `archive_revision.pdf_version_id` 反查到材料归属人。
    找不到归属（整档 / 档案级版本）→ 放行，由 §4 的**整档下载闸**另行把关。
    """
    from app.models.maintenance import MaintenanceItem
    from app.services import archive_entry_service as _aes

    if archive is None or not _aes.is_project_archive(archive):
        return
    role, _confirmed = await _aes.project_member_read_scope(session, principal, archive)
    if role != "CONTRIBUTOR":
        return
    owner_id = await session.scalar(
        select(MaintenanceItem.user_id)
        .join(ArchiveRevision, ArchiveRevision.maintenance_item_id == MaintenanceItem.id)
        .where(ArchiveRevision.pdf_version_id == int(version_id))
        .limit(1)
    )
    if owner_id is not None and int(owner_id) != int(principal.user_id):
        raise forbidden("协作人只能查看自己的材料", ErrorCode.DATA_SCOPE_DENIED)


async def _assert_file_not_other_material(
    session: AsyncSession, principal: Any, archive: Any, file_id: int
) -> None:
    """把 `archive_file` 反查到版本，再套用同一条协作人可见性判定（直连下载路径用）。"""
    version_id = await session.scalar(
        select(ArchiveVersion.id)
        .where(
            or_(
                ArchiveVersion.file_id == int(file_id),
                ArchiveVersion.pdf_file_id == int(file_id),
            )
        )
        .limit(1)
    )
    if version_id is None:
        return
    await _assert_member_can_see_version(session, principal, archive, int(version_id))


async def _archive_and_version(
    session: AsyncSession,
    principal: Any,
    *,
    archive_id: int | None,
    version_id: int | None,
    include_deleted: bool = False,
) -> tuple[Archive, ArchiveVersion]:
    from app.services import archive_service

    if version_id is not None:
        version = await archive_file_repository.get_version(session, version_id)
        if version is None:
            raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)
        archive = await archive_service._get_archive(
            session, version.archive_id, include_deleted=True
        )
    elif archive_id is not None:
        archive = await archive_service._get_archive(
            session, archive_id, include_deleted=include_deleted
        )
        version = await archive_file_repository.get_version(
            session, archive.current_version_id or 0
        )
        if version is None:
            raise not_found("档案尚无有效版本", ErrorCode.VERSION_NOT_FOUND)
    else:  # pragma: no cover - 路由层保证二者必有其一
        raise bad_request("缺少档案或版本标识", ErrorCode.INVALID_PARAMETER)

    ctx = await archive_service._context_for(session, principal, archive)
    if not archive_service.can_view(principal, ctx):
        raise forbidden("超出数据范围，无法访问该档案", ErrorCode.DATA_SCOPE_DENIED)
    if archive.deleted_at is not None:
        raise not_found("档案不存在或已删除", ErrorCode.ARCHIVE_NOT_FOUND)
    # Phase 100 §3：协作人不得预览 / 打印**其他成员材料**的版本（负责人 / 管理员不受限）。
    await _assert_member_can_see_version(session, principal, archive, int(version.id))
    return archive, version


async def resolve_preview_target(
    session: AsyncSession, version: ArchiveVersion
) -> PreviewTarget | None:
    """预览目标：Office 必须等转换成功（`pdf_file_id`）；PDF/图片/文本直接用原文件；ZIP 不预览。"""
    original = await archive_file_repository.get_file(session, version.file_id)
    if original is None or original.deleted_at is not None:
        return None
    try:
        spec = file_service.spec_for(f".{original.file_type}")
    except Exception:  # noqa: BLE001 - 未知类型不可预览
        return None

    if spec.needs_conversion:
        if not version.pdf_file_id:
            return None
        pdf = await archive_file_repository.get_file(session, version.pdf_file_id)
        if pdf is None or pdf.deleted_at is not None:
            return None
        return PreviewTarget(
            file=pdf, version=version, conversion_status=original.conversion_status
        )

    if spec.preview_kind == "none":
        return None
    return PreviewTarget(
        file=original, version=version, conversion_status=original.conversion_status
    )


def _content_url(file_id: int, token: str) -> str:
    from urllib.parse import quote

    return f"/api/v1/files/{file_id}/content?ticket={quote(token)}"


async def _ttl_seconds(session: AsyncSession) -> int:
    value = await system_config_repository.get_effective(session, CONFIG_TICKET_TTL)
    return ttl_from_config(value)


# --------------------------------------------------------------------------- #
# 票据签发
# --------------------------------------------------------------------------- #
async def issue_preview_ticket(
    session: AsyncSession,
    *,
    principal: Any,
    archive_id: int | None = None,
    version_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """签发预览票据；Office 未完成转换时返回 pending 而不发票据。"""
    archive, version = await _archive_and_version(
        session, principal, archive_id=archive_id, version_id=version_id
    )
    target = await resolve_preview_target(session, version)
    if target is None:
        return {
            "ticket": None,
            "content_url": None,
            "expires_in": 0,
            "file_type": None,
            "conversion_status": ConversionStatus.PENDING,
            "pending": True,
            "message": "PDF 转换尚未完成，暂不可预览",
        }

    ttl = await _ttl_seconds(session)
    token, payload = issue_ticket(
        file_id=target.file.id,
        archive_id=archive.id,
        version_id=version.id,
        user_id=principal.user_id,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=ttl,
    )
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.PREVIEW,
        target_type=TARGET_TYPE,
        target_id=target.file.id,
        target_name=target.file.original_name,
        detail={"archive_id": archive.id, "version_id": version.id, "action": _PREVIEW},
        request_ip=(meta or {}).get("request_ip"),
        user_agent=(meta or {}).get("user_agent"),
    )
    return {
        "ticket": token,
        "content_url": _content_url(target.file.id, token),
        "expires_in": ttl,
        "file_type": target.file.file_type,
        "conversion_status": ConversionStatus(target.conversion_status),
        "pending": False,
        "message": None,
    }


async def issue_print_ticket(
    session: AsyncSession,
    *,
    principal: Any,
    archive_id: int | None = None,
    version_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """打印审计 + 打印票据；统一走 PDF，Office 原文件没有 PDF 时拒绝。"""
    archive, version = await _archive_and_version(
        session, principal, archive_id=archive_id, version_id=version_id
    )
    target = await resolve_preview_target(session, version)
    if target is None:
        raise bad_request("尚未生成可打印的 PDF", ErrorCode.FILE_NOT_FOUND)

    ttl = await _ttl_seconds(session)
    token, payload = issue_ticket(
        file_id=target.file.id,
        archive_id=archive.id,
        version_id=version.id,
        user_id=principal.user_id,
        action=TICKET_ACTION_PRINT,
        ttl_seconds=ttl,
    )
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.PRINT,
        target_type=TARGET_TYPE,
        target_id=target.file.id,
        target_name=target.file.original_name,
        result=ResultType.SUCCESS,
        detail={
            "archive_id": archive.id,
            "version_id": version.id,
            "action": _PRINT,
            "pages": _pages_of(target.file),
        },
        request_ip=(meta or {}).get("request_ip"),
        user_agent=(meta or {}).get("user_agent"),
    )
    return {
        "ticket": token,
        "content_url": _content_url(target.file.id, token),
        "expires_in": ttl,
        "file_type": target.file.file_type,
        "logged": True,
        "message": None,
    }


def _pages_of(record: ArchiveFile) -> int | None:
    if not isinstance(record.metadata_json, dict):
        return None
    pdf_meta = record.metadata_json.get("pdf")
    if isinstance(pdf_meta, dict) and isinstance(pdf_meta.get("pages"), int):
        return int(pdf_meta["pages"])
    return None


# --------------------------------------------------------------------------- #
# 内容流（票据 或 权限；Range 支持）
# --------------------------------------------------------------------------- #
async def stream_content(
    session: AsyncSession,
    *,
    file_id: int,
    ticket: str | None,
    principal: Any,
    range_header: str | None,
) -> Response:
    """按票据或权限返回文件内容；支持 Range（206/416）。

    访问路径判定先于任何数据库访问：无票据且无有效主体时直接 401，
    不给探测任何数据库往返机会。
    """
    inline = False
    if ticket:
        verify_ticket(ticket, file_id=file_id, action=None)
        inline = True
    else:
        if principal is None:
            raise unauthorized("缺少访问令牌或票据")
        if not principal.has_permission("archive:download"):
            raise forbidden("无下载权限", ErrorCode.PERMISSION_DENIED)

    record = await archive_file_repository.get_file(session, file_id)
    if record is None or record.deleted_at is not None:
        raise not_found("文件不存在", ErrorCode.FILE_NOT_FOUND)
    archive_id = await archive_file_repository.archive_id_for_file(session, file_id)
    if archive_id is None:
        raise not_found("文件未关联任何档案", ErrorCode.FILE_NOT_FOUND)

    from app.services import archive_service

    archive = await archive_service._get_archive(session, archive_id, include_deleted=True)
    # 每次内容请求都重查档案状态：授权撤销/档案删除后立即不可访问
    if archive.deleted_at is not None:
        raise not_found("档案不存在或已删除", ErrorCode.ARCHIVE_NOT_FOUND)

    if not inline:
        ctx = await archive_service._context_for(session, principal, archive)
        if not archive_service.can_download(principal, ctx):
            raise forbidden("超出数据范围，无法下载该文件", ErrorCode.DATA_SCOPE_DENIED)
        # Phase 100 §3：权限直连下载路径同样受「协作人只看自己材料」约束。
        await _assert_file_not_other_material(session, principal, archive, file_id)

    media_type = content_type_for(record.file_type, record.mime_type)
    disposition = "inline" if inline else "attachment"
    etag = f'"{record.md5}"'
    size = int(record.file_size)
    spec = parse_range(range_header, size)

    if spec is RANGE_INVALID:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )

    common_headers = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": (
            # P0（8.16）：文件名须 RFC 5987 percent-encode——中文名未编码会让
            # uvicorn/浏览器解析报错（预览 500）
            f"{disposition}; filename*=UTF-8''{quote(file_service.safe_original_name(record.original_name))}"
        ),
    }

    if spec is None:
        return StreamingResponse(
            _iter_partial(record.storage_path, 0, size),
            media_type=media_type,
            headers={**common_headers, "Content-Length": str(size)},
        )

    length = spec.end - spec.start + 1
    return StreamingResponse(
        _iter_partial(record.storage_path, spec.start, length),
        media_type=media_type,
        status_code=206,
        headers={
            **common_headers,
            "Content-Range": f"bytes {spec.start}-{spec.end}/{size}",
            "Content-Length": str(length),
        },
    )


def _iter_partial(object_key: str, offset: int, length: int):
    from app.core.storage_drivers import get_storage_driver

    yield from get_storage_driver().open_stream(object_key, offset=offset, length=length)


# --------------------------------------------------------------------------- #
# 批量下载（首版同步小批量）
# --------------------------------------------------------------------------- #
def sanitize_zip_name(name: str) -> str:
    """ZIP 条目名安全化：剥离路径片段与非法字符。"""
    cleaned = file_service.safe_original_name(name).replace("\\", "_")
    return cleaned or "file"


def _iter_zip_entries(
    entries: list[tuple[str, Path]],
) -> tuple[bytes, int]:
    buffer = io.BytesIO()
    total_uncompressed = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for arcname, path in entries:
            archive.write(path, arcname=arcname)
            total_uncompressed += path.stat().st_size
    return buffer.getvalue(), total_uncompressed


async def build_batch_zip(
    session: AsyncSession, *, principal: Any, archive_ids: list[int]
) -> tuple[bytes, dict[str, Any]]:
    """同步构建批量 ZIP；逐条鉴权，越权/无文件条目跳过并记录原因。"""
    from app.services import archive_service

    unique_ids = list(dict.fromkeys(a for a in archive_ids if a))
    if not unique_ids:
        raise bad_request("未选择档案", ErrorCode.INVALID_PARAMETER)
    if len(unique_ids) > MAX_BATCH_ARCHIVES:
        raise bad_request(
            f"单次批量下载最多 {MAX_BATCH_ARCHIVES} 份档案", ErrorCode.INVALID_PARAMETER
        )

    items: list[dict[str, Any]] = []
    entries: list[tuple[str, Path]] = []
    used_names: set[str] = set()
    included = 0
    for archive_id in unique_ids:
        archive = await archive_service._get_archive(
            session, archive_id, include_deleted=True
        )
        if archive.deleted_at is not None:
            items.append(
                {"archive_id": archive_id, "archive_no": None, "status": "skipped", "reason": "已删除"}
            )
            continue
        # Phase 100 §4：批量下载同样过**整档下载闸**（填报中 / 已退回 → 跳过），
        # 与单档 download / bundle-download 同源。
        _allowed, _block = await archive_service.can_download_archive(
            session, principal=principal, archive=archive
        )
        if not _allowed:
            items.append(
                {
                    "archive_id": archive_id,
                    "archive_no": archive.archive_no,
                    "status": "skipped",
                    "reason": _block or "无下载权限或超出数据范围",
                }
            )
            continue
        if archive.current_version_id is None:
            items.append(
                {
                    "archive_id": archive_id,
                    "archive_no": archive.archive_no,
                    "status": "skipped",
                    "reason": "无有效版本",
                }
            )
            continue
        version = await archive_file_repository.get_version(session, archive.current_version_id)
        if version is None:
            items.append(
                {
                    "archive_id": archive_id,
                    "archive_no": archive.archive_no,
                    "status": "skipped",
                    "reason": "无有效版本",
                }
            )
            continue
        files = await archive_file_repository.files_by_ids(session, [version.file_id])
        record = files.get(version.file_id)
        if record is None or not file_service.object_exists(record.storage_path):
            items.append(
                {
                    "archive_id": archive_id,
                    "archive_no": archive.archive_no,
                    "status": "skipped",
                    "reason": "文件对象缺失",
                }
            )
            continue

        arcname = sanitize_zip_name(f"{archive.archive_no}_{record.original_name}")
        stem, dot, suffix = arcname.rpartition(".")
        candidate = arcname
        index = 1
        while candidate in used_names:
            candidate = f"{stem}_{index}{dot if dot else suffix}" if dot else f"{arcname}_{index}"
            index += 1
        used_names.add(candidate)
        entries.append((candidate, file_service.open_object_path(record.storage_path)))
        included += 1
        items.append(
            {
                "archive_id": archive_id,
                "archive_no": archive.archive_no,
                "status": "included",
                "reason": None,
            }
        )

    if included == 0:
        raise forbidden("没有可下载的档案", ErrorCode.DATA_SCOPE_DENIED)

    payload, total_size = _iter_zip_entries(entries)
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.DOWNLOAD,
        target_type="archive_batch",
        target_id=None,
        target_name=f"批量下载 {included} 份",
        detail={"included": included, "skipped": len(items) - included, "total_size": total_size},
        request_ip=None,
        user_agent=None,
    )
    summary = {
        "included": included,
        "skipped": len(items) - included,
        "file_name": "archives.zip",
        "total_size": total_size,
        "items": items,
    }
    return payload, summary


# --------------------------------------------------------------------------- #
# Phase 100 §5 / Phase 167：整档 ZIP（当前归档轮次的全部材料，**平铺**）
# --------------------------------------------------------------------------- #
#: manifest 结构版本（Phase 200 §2C：3 → 4）。
#:
#: v4 只动**目录口径**与几个**新增兼容字段**，`groups` 的数组结构一字未改 ——
#: 老客户端按 `groups[]` 读材料仍然可用。
BUNDLE_SCHEMA_VERSION = 4
BUNDLE_ROLE_LABELS = {"OWNER": "负责人", "COLLABORATOR": "协作人"}
#: 全档汇总件目录（v4）：**只有真正汇总了整档材料的那一份 PDF** 才进来。
BUNDLE_AGGREGATE_DIR = "整档归档件"
#: v3 那个「什么档案级文件都往里塞」的目录名 —— Phase 200 §2C 已取消，
#: 保留常量只为在 manifest 的 `layout.removed_dirs` 里把话说明白。
BUNDLE_LEGACY_ARCHIVE_DIR = "档案文件"
#: `manifest.current_version_omitted.reason`（Phase 200 §2C.1）：档案级文件其实是
#: 某份材料的 PDF，材料目录里已经有一模一样的一份 → 不再重复放一份。
BUNDLE_OMIT_DUPLICATE_MATERIAL = "duplicate_material_file"

#: manifest 里 `source` 的三个取值（Phase 167 §5）。
BUNDLE_SOURCE_RENDERED = "RENDERED_PDF"
BUNDLE_SOURCE_LEGACY = "LEGACY_PDF"
BUNDLE_SOURCE_ORIGINAL = "ORIGINAL_FILE"


@dataclass(frozen=True)
class BundleEntry:
    """ZIP 里的一条：要么是**落盘文件**（`path`），要么是**即时渲染的字节**（`data`）。

    Phase 167 起表格材料的 PDF 可能不再有存量文件（新数据 `pdf_version_id` 恒 NULL），
    只能按 revision 内容现渲染 —— 所以条目不能只支持 `Path`。
    """

    arcname: str
    path: Path | None = None
    data: bytes | None = None


def bundle_member_name(
    *, username: str | None, real_name: str | None, user_id: int
) -> str:
    """组目录里的用户名：**真实姓名 → 用户名 → #用户ID**（Phase 167 §2）。"""
    for value in (real_name, username):
        text = str(value or "").strip()
        if text:
            return text
    return f"#{int(user_id)}"


def bundle_group_folder(
    *,
    display_name: str,
    role: str,
    user_id: int,
    taken_names: set[str],
    taken_folders: set[str],
) -> str:
    """组目录 = `用户名_角色`；**同名用户**退化为 `用户名_{用户ID}_角色`。

    去重按**人**（`taken_names`）不按「名字_角色」：同名但角色不同的两个人也得分目录，
    形状对齐 Phase 167 §2 —— `张三_负责人` / `张三_10086_协作人`。
    `taken_folders` 另存已用目录名，兜住「不同名字被 `sanitize_zip_name()` 折叠成同一个」。
    """
    label = BUNDLE_ROLE_LABELS.get(role, role or "成员")
    name = display_name
    if name in taken_names:
        name = f"{display_name}_{int(user_id)}"
    taken_names.add(name)
    candidate = sanitize_zip_name(f"{name}_{label}")
    index = 2
    while candidate in taken_folders:
        candidate = sanitize_zip_name(f"{name}_{label}_{index}")
        index += 1
    taken_folders.add(candidate)
    return candidate


def bundle_split_name(name: str | None) -> tuple[str, str]:
    """拆成 `(stem, ext)`；没有扩展名时 `ext` 为空串（不猜）。"""
    text = str(name or "").strip()
    stem, dot, suffix = text.rpartition(".")
    if dot and stem and suffix and "/" not in suffix and "\\" not in suffix:
        return stem, suffix.lower()
    return text, ""


def bundle_file_name(
    *, stem: str, extension: str, material_id: int, taken: set[str]
) -> str:
    """组目录下的文件名；**同名冲突**加 `_材料{id}` 兜底（Phase 167 §2）。

    `发展史.pdf` + 另一份同名 → `发展史_材料1105.pdf`；仍撞（同一份材料多个文件）再补序号。
    """
    base = sanitize_zip_name(stem)
    ext = str(extension or "").strip().lstrip(".").lower()
    if ext and base.lower().endswith(f".{ext}"):
        base = base[: -(len(ext) + 1)]
    suffix = f".{ext}" if ext else ""
    candidate = f"{base}{suffix}"
    if candidate not in taken:
        taken.add(candidate)
        return candidate
    candidate = f"{base}_材料{int(material_id)}{suffix}"
    index = 2
    while candidate in taken:
        candidate = f"{base}_材料{int(material_id)}_{index}{suffix}"
        index += 1
    taken.add(candidate)
    return candidate


def bundle_archive_file_is_aggregate(*, has_groups: bool, file_name: str | None) -> bool:
    """档案级那一份文件是不是**全档汇总件**（Phase 200 §2C）。

    两条判据都必须成立：

    - 这份档案**有材料组**（`manifest["groups"]` 非空）—— 没有材料就没有「汇总」可言，
      此时档案级文件就是档案自己的正文；
    - 产物是 **PDF** —— 汇总件恒为按内容渲染出的 PDF，docx / zip 原件不是汇总件。

    刻意不看 `archive_type`：维护档案「整档提交」后同样会产出汇总 PDF。
    """
    if not has_groups:
        return False
    _, suffix = bundle_split_name(file_name)
    return suffix == "pdf"


def bundle_archive_file_path(*, root: str, name: str, is_aggregate: bool) -> str:
    """档案级文件在 ZIP 里的路径。

    汇总件 → `{root}/整档归档件/{name}`；其余 → `{root}/{name}` 直接放档案根目录
    （v3 的 `档案文件/` 那一层在 Phase 200 §2C 取消）。
    """
    folder = f"{BUNDLE_AGGREGATE_DIR}/" if is_aggregate else ""
    return f"{root}/{folder}{name}"


def bundle_archive_file_duplicate_material(
    *, source_ref: Any, bundled_instances: dict[int, int]
) -> int | None:
    """档案级文件其实是**某份已打包材料**的 PDF 时，返回那份材料的 id（Phase 200 §2C.1）。

    `archive.current_version` 在生产里常常**不是**整档汇总件：整档提交时选中的是
    「最后一份被渲染的材料」，`source_ref` 里带着它的 `form_instance_id`
    （实测档案 285：`current_version=18` 的 `source_ref.form_instance_id=415`，
    那正是材料 432 的表格实例）。这种情况下材料目录里已经有一模一样的一份，
    再在档案根目录放第二份就是纯重复。

    `bundled_instances` 只收**本次真的写进 ZIP 的材料**（`form_instance_id → material_id`）：
    判据锚在「已落盘」而不是「档案里存在这份材料」，所以材料 PDF 渲染失败时
    档案级文件仍会保留 —— 宁可多一份，也不能让整档变成空的。

    刻意不看 `source_ref.scope`：实测写入方（`form_pdf_service`）只写
    `form_id` / `form_instance_id` / `revision_no`，从不写 `scope`；
    给一个不存在的键写分支只有维护成本。
    """
    if not isinstance(source_ref, dict):
        return None
    raw = source_ref.get("form_instance_id")
    if raw is None:
        return None
    try:
        instance_id = int(raw)
    except (TypeError, ValueError):
        return None
    if instance_id <= 0:
        return None
    return bundled_instances.get(instance_id)


def pick_form_revision(revisions: list[Any]) -> tuple[Any | None, str | None]:
    """表格材料选版本：**最新 submit** → 没有则**最新 save**（Phase 167 §3）。

    返回 `(revision, change_type)`。`change_type == "save"` 表示走的是回退版本
    （manifest 标 `fallback_save`）；`(None, None)` 表示这份材料根本没有可用内容版本。

    为什么不再看 `archive_revision.pdf_version_id`：Phase 154 之后新数据的该字段恒为 NULL，
    拿它当唯一判据会让「只有表格、没有附件」的档案（archive 704 那类）整档 404。
    """
    submits = [r for r in revisions if str(getattr(r, "change_type", "")) == "submit"]
    saves = [r for r in revisions if str(getattr(r, "change_type", "")) == "save"]
    pool, kind = (submits, "submit") if submits else (saves, "save")
    if not pool:
        return None, None
    latest = max(pool, key=lambda r: int(getattr(r, "revision_no", 0) or 0))
    return latest, kind


def build_bundle_payload(
    entries: list[BundleEntry], *, manifest_name: str, manifest_json: str
) -> bytes:
    """把条目 + manifest 压成一个 ZIP（`Path` 直写、`bytes` 直接写入）。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for entry in entries:
            if entry.data is not None:
                bundle.writestr(entry.arcname, entry.data)
            elif entry.path is not None:
                bundle.write(entry.path, arcname=entry.arcname)
        bundle.writestr(manifest_name, manifest_json)
    return buffer.getvalue()


async def build_archive_bundle_zip(
    session: AsyncSession, *, principal: Any, archive_id: int
) -> tuple[bytes, str]:
    """**整档 ZIP**（Phase 100 §5；Phase 167 改为**材料平铺** + manifest v3）。

        {archive_no}_{archive_name}/
          manifest.json
          {用户名}_负责人/发展史.pdf, 项目说明.docx     ← 一份材料 = 组目录下一个文件
          {用户名}_协作人/学院、教研室历届负责人.pdf

    - **不再有 `材料名/` 目录、不再有 `attachments/`**（Phase 167 §2）：
      材料直接落在**组目录**下；表格给 PDF，文件材料给**原始文件**（保留格式与原名）；
    - 表格材料取 PDF 的顺序：最新 `submit` revision 的**存量 PDF** → 没有则
      `form_pdf_service.render_revision_pdf()` **现渲染**；没有 `submit` 则回退最新 `save`
      （manifest 标 `fallback_save`）；都没有 → 记 `missing`；
    - 文件材料（`form_id IS NULL`）= 该材料 `deleted_at IS NULL` 的附件原件；
    - 单条缺失**不阻断**其它材料（写进 `manifest.missing`）；**全部缺失**才抛业务错误
      （前端能展示后端原文，不再是一句「请求失败」）；
    - Phase 200 §2C.1：`archive.current_version` 若是**某份已打包材料的 PDF**
      （`source_ref.form_instance_id` 命中），**整条跳过**并写
      `manifest.current_version_omitted` —— 否则档案 285 那种数据会在材料目录之外
      再出现一份一模一样的副本；
    - 第 1 关仍是 `archive_service.can_download_archive()`（填报中 / 已退回 → 403），
      与 `download` / `batch-download` **同源**；写 `DOWNLOAD` 审计。
    """
    import datetime as dt
    import json

    from app.models.archive import ArchiveMember
    from app.models.form import ArchiveFormAttachment
    from app.models.maintenance import MaintenanceItem
    from app.repositories import user_repository
    from app.services import archive_service, form_pdf_service

    archive = await archive_service._get_archive(session, archive_id)
    allowed, block_reason = await archive_service.can_download_archive(
        session, principal=principal, archive=archive
    )
    if not allowed:
        raise forbidden(block_reason or "无权整档下载", ErrorCode.DATA_SCOPE_DENIED)

    root = sanitize_zip_name(f"{archive.archive_no}_{archive.name}")
    owner_id = await session.scalar(
        select(ArchiveMember.user_id)
        .where(
            ArchiveMember.archive_id == int(archive.id),
            ArchiveMember.role == "OWNER",
        )
        .limit(1)
    )
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.status != "cancelled",
                )
                .order_by(MaintenanceItem.user_id.asc(), MaintenanceItem.id.asc())
            )
        ).all()
    )
    user_ids = {int(i.user_id) for i in items}
    if owner_id is not None:
        user_ids.add(int(owner_id))
    labels = await user_repository.user_labels(session, sorted(user_ids))

    item_ids = [int(i.id) for i in items] or [0]
    attachments: dict[int, list[Any]] = {}
    for row in (
        await session.scalars(
            select(ArchiveFormAttachment).where(
                ArchiveFormAttachment.maintenance_item_id.in_(item_ids),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
    ).all():
        if row.maintenance_item_id is not None:
            attachments.setdefault(int(row.maintenance_item_id), []).append(row)

    # Phase 167：**不再**只看 `pdf_version_id IS NOT NULL` 的 revision ——
    # 新数据该列恒 NULL，必须拿到全部 revision 再由 `pick_form_revision()` 选版本。
    revisions: dict[int, list[Any]] = {}
    for rev in (
        await session.scalars(
            select(ArchiveRevision).where(
                ArchiveRevision.maintenance_item_id.in_(item_ids),
            )
        )
    ).all():
        if rev.maintenance_item_id is not None:
            revisions.setdefault(int(rev.maintenance_item_id), []).append(rev)

    picked: dict[int, tuple[Any | None, str | None]] = {
        item_id: pick_form_revision(list(rows)) for item_id, rows in revisions.items()
    }
    legacy_version_ids = sorted(
        {
            int(rev.pdf_version_id)
            for rev, _kind in picked.values()
            if rev is not None and getattr(rev, "pdf_version_id", None) is not None
        }
    )
    version_rows: dict[int, Any] = {}
    version_files: dict[int, Any] = {}
    if legacy_version_ids:
        for vrow in (
            await session.scalars(
                select(ArchiveVersion).where(ArchiveVersion.id.in_(legacy_version_ids))
            )
        ).all():
            version_rows[int(vrow.id)] = vrow
        if version_rows:
            version_files = await archive_file_repository.files_by_ids(
                session, sorted({int(v.file_id) for v in version_rows.values()})
            )

    groups: dict[int, list[Any]] = {}
    for item in items:
        groups.setdefault(int(item.user_id), []).append(item)

    def _role_of(uid: int) -> str:
        return "OWNER" if owner_id is not None and int(uid) == int(owner_id) else "COLLABORATOR"

    def _display_of(uid: int) -> str:
        pair = labels.get(int(uid)) or (None, None)
        return bundle_member_name(username=pair[0], real_name=pair[1], user_id=uid)

    def _group_sort_key(uid: int) -> tuple[int, str]:
        first = 0 if (owner_id is not None and int(uid) == int(owner_id)) else 1
        return (first, _display_of(uid))

    entries: list[BundleEntry] = []
    missing: list[dict[str, Any]] = []
    manifest_groups: list[dict[str, Any]] = []
    taken_names: set[str] = set()
    taken_folders: set[str] = set()
    #: §2C.1：`form_instance_id → material_id`，**只收真的写进 ZIP 的材料**（见
    #: `bundle_archive_file_duplicate_material()` 的说明）。
    bundled_instances: dict[int, int] = {}

    def _legacy_pdf_path(rev: Any) -> Path | None:
        """存量 PDF：`pdf_version_id` 有值**且**存储对象还在 → 返回落盘路径。"""
        version_id = getattr(rev, "pdf_version_id", None)
        if version_id is None:
            return None
        version = version_rows.get(int(version_id))
        if version is None:
            return None
        record = version_files.get(int(version.file_id))
        if record is None or not file_service.object_exists(record.storage_path):
            return None
        return file_service.open_object_path(record.storage_path)

    for uid in sorted(groups, key=_group_sort_key):
        role = _role_of(uid)
        folder = bundle_group_folder(
            display_name=_display_of(uid),
            role=role,
            user_id=uid,
            taken_names=taken_names,
            taken_folders=taken_folders,
        )
        used: set[str] = set()
        materials: list[dict[str, Any]] = []
        for item in sorted(groups[uid], key=lambda i: int(i.id)):
            material_id = int(item.id)
            title = str(getattr(item, "title", None) or "").strip()
            form_id = getattr(item, "form_id", None)
            item_atts = attachments.get(material_id, [])
            if form_id is not None:
                # ---- 表格材料：最新 submit / save revision → PDF ----
                chosen, chosen_kind = picked.get(material_id, (None, None))
                if chosen is None:
                    missing.append(
                        {
                            "material_id": material_id,
                            "kind": "FORM",
                            "reason": "无 submit/save revision，无法渲染 PDF",
                        }
                    )
                else:
                    file_stem = (
                        title
                        or str(getattr(chosen, "title", "") or "")
                        or f"材料{material_id}"
                    )
                    name = bundle_file_name(
                        stem=file_stem,
                        extension="pdf",
                        material_id=material_id,
                        taken=used,
                    )
                    rel = f"{folder}/{name}"
                    path = _legacy_pdf_path(chosen)
                    data: bytes | None = None
                    if path is None:
                        try:
                            data, _suggested, _hit = await form_pdf_service.render_revision_pdf(
                                session, principal=principal, revision_id=int(chosen.id)
                            )
                        except Exception as exc:  # 单条渲染失败不阻断整档（写 missing 继续下一条）
                            missing.append(
                                {
                                    "material_id": material_id,
                                    "kind": "FORM",
                                    "reason": f"PDF 渲染失败：{exc}",
                                }
                            )
                    if path is not None or data is not None:
                        entries.append(
                            BundleEntry(
                                f"{root}/{rel}",
                                path=path,
                                data=data if path is None else None,
                            )
                        )
                        entry: dict[str, Any] = {
                            "material_id": material_id,
                            "title": getattr(item, "title", None),
                            "kind": "FORM",
                            "revision_id": int(chosen.id),
                            "revision_no": int(getattr(chosen, "revision_no", 0) or 0),
                            "file": rel,
                            "source": BUNDLE_SOURCE_LEGACY
                            if path is not None
                            else BUNDLE_SOURCE_RENDERED,
                        }
                        if chosen_kind == "save":
                            entry["fallback_save"] = True
                        materials.append(entry)
                        # §2C.1：登记「这份材料的 PDF 已经在包里了」，供档案级文件去重判定
                        instance_id = getattr(item, "form_instance_id", None)
                        if instance_id:
                            bundled_instances.setdefault(int(instance_id), material_id)
            else:
                # ---- 文件材料：原始上传文件（保留原名 / 原格式）----
                if not item_atts:
                    missing.append(
                        {"material_id": material_id, "kind": "FILE", "reason": "无非空附件"}
                    )
                for index, att in enumerate(item_atts):
                    storage = getattr(att, "storage_path", None)
                    original = str(getattr(att, "file_name", None) or f"附件{att.id}")
                    if not storage or not file_service.object_exists(storage):
                        missing.append(
                            {
                                "material_id": material_id,
                                "kind": "FILE",
                                "attachment_id": int(att.id),
                                "reason": "文件对象缺失",
                            }
                        )
                        continue
                    att_stem, att_ext = bundle_split_name(original)
                    stem = att_stem if index == 0 else f"{title or att_stem}_附件_{att_stem}"
                    name = bundle_file_name(
                        stem=stem,
                        extension=att_ext,
                        material_id=material_id,
                        taken=used,
                    )
                    rel = f"{folder}/{name}"
                    entries.append(
                        BundleEntry(f"{root}/{rel}", path=file_service.open_object_path(storage))
                    )
                    materials.append(
                        {
                            "material_id": material_id,
                            "title": getattr(item, "title", None),
                            "kind": "FILE",
                            "attachment_id": int(att.id),
                            "file": rel,
                            "source": BUNDLE_SOURCE_ORIGINAL,
                        }
                    )

            # 历史数据里表格材料也可能挂过附件：**平铺**成 `{材料名}_附件_{原名}`，
            # 不恢复 `attachments/` 目录（Phase 167 §4）。
            if form_id is not None:
                for att in item_atts:
                    storage = getattr(att, "storage_path", None)
                    original = str(getattr(att, "file_name", None) or f"附件{att.id}")
                    if not storage or not file_service.object_exists(storage):
                        missing.append(
                            {
                                "material_id": material_id,
                                "kind": "FORM",
                                "attachment_id": int(att.id),
                                "reason": "文件对象缺失",
                            }
                        )
                        continue
                    att_stem, att_ext = bundle_split_name(original)
                    name = bundle_file_name(
                        stem=f"{title or f'材料{material_id}'}_附件_{att_stem}",
                        extension=att_ext,
                        material_id=material_id,
                        taken=used,
                    )
                    rel = f"{folder}/{name}"
                    entries.append(
                        BundleEntry(f"{root}/{rel}", path=file_service.open_object_path(storage))
                    )
                    materials.append(
                        {
                            "material_id": material_id,
                            "title": getattr(item, "title", None),
                            "kind": "FORM",
                            "attachment_id": int(att.id),
                            "file": rel,
                            "source": BUNDLE_SOURCE_ORIGINAL,
                        }
                    )

        manifest_groups.append(
            {
                "user_id": int(uid),
                "user_name": _display_of(uid),
                "role": role,
                "folder": folder,
                "materials": materials,
            }
        )

    # Phase 200 §2C：档案级文件的落点**按它是不是「真正的全档汇总件」分两档** ——
    #
    #   有材料组 + 产物是 PDF → `整档归档件/`：它是把那些材料汇总出来的那一份，
    #                            单独放一层才不会被误当成「某个人的材料」；
    #   其余（无材料的纯文件档 / 非 PDF 原件） → 档案根目录：它就是这份档案的正文，
    #                            没有任何东西可汇总，再套一层 `档案文件/` 只是让人多点两下。
    #
    # v3 的 `档案文件/` 那一层**整体取消**（Phase 167 只取消了「材料名目录」与
    # `attachments/`，这层遗留至今）。
    #
    # Phase 200 §2C.1：`current_version` 如果**本身就是某份材料的 PDF**
    # （`source_ref.form_instance_id` 命中本次已打包的材料），**整条跳过** ——
    # 材料目录里已经有一模一样的一份，再放第二份就是 285 那种「两份重复」。
    current_archive_file: str | None = None
    archive_file_is_aggregate = False
    current_version_omitted: dict[str, Any] | None = None
    current_version_id = getattr(archive, "current_version_id", None)
    if current_version_id:
        version = await archive_file_repository.get_version(session, int(current_version_id))
        if version is not None:
            source_ref = getattr(version, "source_ref", None)
            duplicate_material_id = bundle_archive_file_duplicate_material(
                source_ref=source_ref,
                bundled_instances=bundled_instances,
            )
            if duplicate_material_id is not None:
                ref = source_ref if isinstance(source_ref, dict) else {}
                current_version_omitted = {
                    "version_id": int(version.id),
                    "reason": BUNDLE_OMIT_DUPLICATE_MATERIAL,
                    "material_id": int(duplicate_material_id),
                    "form_instance_id": int(ref.get("form_instance_id", 0) or 0),
                }
            else:
                records = await archive_file_repository.files_by_ids(session, [version.file_id])
                record = records.get(version.file_id)
                if record is not None and file_service.object_exists(record.storage_path):
                    name = sanitize_zip_name(record.original_name or f"archive-{archive.id}.pdf")
                    archive_file_is_aggregate = bundle_archive_file_is_aggregate(
                        has_groups=bool(manifest_groups), file_name=name
                    )
                    arcname = bundle_archive_file_path(
                        root=root, name=name, is_aggregate=archive_file_is_aggregate
                    )
                    entries.append(
                        BundleEntry(arcname, path=file_service.open_object_path(record.storage_path))
                    )
                    current_archive_file = arcname
                else:
                    missing.append(
                        {
                            "kind": "archive_file",
                            "file_id": int(version.file_id),
                            "reason": "文件对象缺失",
                        }
                    )
        else:
            missing.append({"kind": "archive_file", "reason": "当前档案版本不存在"})

    if not entries:
        # 全部缺失 → **明确业务错误**（前端解包后能把这句话原样显示）。
        # 用 `NOT_FOUND`(40400) 而不是 `FILE_NOT_FOUND`(41005)：前端 `messageForCode()`
        # 对 41005 有固定文案「文件不存在或已被清理」，会把下面这句详细原因覆盖掉 ——
        # 而这里的语义是「这份档案没有可下载的归档材料」，不是「文件被清理」。
        detail = "；".join(
            f"材料 {m['material_id']} {m['reason']}"
            for m in missing
            if m.get("material_id") is not None
        )
        raise not_found(
            f"该档案没有可下载的归档材料：{detail}" if detail else "该档案没有可下载的归档材料"
        )

    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "archive_id": int(archive.id),
        "archive_no": archive.archive_no,
        "archive_name": archive.name,
        "archive_type": str(getattr(archive, "archive_type", "") or ""),
        "status": str(getattr(archive.status, "value", archive.status)),
        "generated_at": dt.datetime.now(tz=dt.UTC).isoformat(),
        "groups": manifest_groups,
        # 兼容：v3 客户端读的就是这两个键（v4 语义不变 —— 仍是「档案级那一份文件」的路径）
        "current_archive_file": current_archive_file,
        "archive_file": current_archive_file,
        # v4 新增：这一份到底是不是「全档汇总件」，以及它落在哪
        "archive_file_is_aggregate": archive_file_is_aggregate,
        # §2C.1：档案级文件被判定为「某份材料的副本」而**整条跳过**时的留痕；
        # 正常情况恒为 None（前端与老客户端读到 null 不受影响）。
        "current_version_omitted": current_version_omitted,
        "layout": {
            "version": BUNDLE_SCHEMA_VERSION,
            "people_dirs": "root_level",
            "aggregate_dir": BUNDLE_AGGREGATE_DIR if archive_file_is_aggregate else None,
            "removed_dirs": [BUNDLE_LEGACY_ARCHIVE_DIR],
        },
        "missing": missing,
    }
    payload = build_bundle_payload(
        entries,
        manifest_name=f"{root}/manifest.json",
        manifest_json=json.dumps(manifest, ensure_ascii=False, indent=2),
    )

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.DOWNLOAD,
        target_type="archive_bundle",
        target_id=int(archive.id),
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": "bundle_download",
            "files": len(entries),
            "missing": len(missing),
            "groups": len(manifest_groups),
            "schema_version": BUNDLE_SCHEMA_VERSION,
            # §2C.1：整档下载审计里能直接看出「这次少放了一份、因为它是材料副本」
            "current_version_omitted": current_version_omitted,
        },
        request_ip=None,
        user_agent=None,
    )
    return payload, f"{root}.zip"

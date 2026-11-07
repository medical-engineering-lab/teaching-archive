"""文件存储服务：流式校验、落盘、读取与删除。

Phase 8 提供最小可用上传；Phase 9 在其上完成：
- 读写全部经存储驱动（`app/core/storage_drivers.py`），本地卷与 MinIO 共用一套逻辑；
- 补齐 OLE / OOXML **二级结构检查**（仅凭 `PK` 头不得判定为合法 OOXML）；
- 可疑内容移入 `quarantine/`（不留数据库记录、不暴露路径）；
- MIME 兼容性做**尽力而为**的二次校验（无 libmagic 时降级不阻断）。

本模块不访问数据库，也不做权限决策；对象键一律由服务端生成。
"""

from __future__ import annotations

import hashlib
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from fastapi.responses import FileResponse, Response, StreamingResponse

from app.core import storage, storage_drivers
from app.core.config import get_settings
from app.core.errors import ErrorCode, file_error, not_found
from app.core.logging import get_logger
from app.models.enums import ConversionStatus, FileKind, StorageBackend

logger = get_logger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MiB，分块流式读写，避免一次性载入内存
_HEADER_SIZE = 16  # 魔数探测所需的最大字节数

# OOXML 容器内必须出现的目录前缀（按扩展名）
_OOXML_PREFIXES: dict[str, str] = {
    ".docx": "word/",
    ".xlsx": "xl/",
    ".pptx": "ppt/",
}


class AsyncByteReader(Protocol):
    """`UploadFile` 的最小读取接口，便于测试注入假对象。"""

    filename: str | None

    async def read(self, size: int = -1) -> bytes: ...


@dataclass(frozen=True)
class ExtensionSpec:
    """规范扩展名对应的文件类型、MIME 与预览策略。"""

    file_type: str
    mime_type: str
    needs_conversion: bool
    preview_kind: str  # pdf | image | text | none


# 规范扩展名 -> 规格。`file_type` 落库值为去掉前导点的规范扩展名（如 `docx`）。
EXTENSION_SPECS: dict[str, ExtensionSpec] = {
    ".doc": ExtensionSpec("doc", "application/msword", True, "pdf"),
    ".docx": ExtensionSpec(
        "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        True,
        "pdf",
    ),
    ".xls": ExtensionSpec("xls", "application/vnd.ms-excel", True, "pdf"),
    ".xlsx": ExtensionSpec(
        "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        True,
        "pdf",
    ),
    ".ppt": ExtensionSpec("ppt", "application/vnd.ms-powerpoint", True, "pdf"),
    ".pptx": ExtensionSpec(
        "pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        True,
        "pdf",
    ),
    ".pdf": ExtensionSpec("pdf", "application/pdf", False, "pdf"),
    ".jpg": ExtensionSpec("jpg", "image/jpeg", False, "image"),
    ".jpeg": ExtensionSpec("jpeg", "image/jpeg", False, "image"),
    ".png": ExtensionSpec("png", "image/png", False, "image"),
    ".gif": ExtensionSpec("gif", "image/gif", False, "image"),
    ".txt": ExtensionSpec("txt", "text/plain", False, "text"),
    ".zip": ExtensionSpec("zip", "application/zip", False, "none"),
}

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OLE_EXTENSIONS = frozenset({".doc", ".xls", ".ppt"})
_OOXML_EXTENSIONS = frozenset(_OOXML_PREFIXES)

# 校验阶段判定为「可疑但已完整落盘」时的隔离理由
QUARANTINE_REASON_STRUCTURE = "OOXML_STRUCTURE_INVALID"
QUARANTINE_REASON_OLE = "OLE_STRUCTURE_INVALID"


@dataclass(frozen=True)
class StoredFile:
    """落盘结果。`storage_path` 为相对对象键，绝不保存绝对路径。"""

    original_name: str
    storage_name: str
    storage_path: str
    storage_backend: str
    file_type: str
    mime_type: str
    file_size: int
    md5: str
    sha256: str
    conversion_status: str
    preview_kind: str
    mime_sniffed: str | None = None


# --------------------------------------------------------------------------- #
# 扩展名与内容校验（纯函数，便于单测）
# --------------------------------------------------------------------------- #
def normalize_extension(filename: str) -> str:
    """规范化扩展名：小写、去空白与尾部点，返回带前导点的形式。

    无扩展名或扩展名非法字符时返回空串，由调用方判定为不允许的类型。
    """
    name = Path(filename).name.strip()
    if not name or name.startswith(".") and name.count(".") == 1:
        return ""
    _, dot, suffix = name.rpartition(".")
    if not dot:
        return ""
    cleaned = suffix.strip().strip(".").lower()
    if not cleaned or len(cleaned) > 10 or not cleaned.isalnum():
        return ""
    return f".{cleaned}"


def safe_original_name(filename: str) -> str:
    """仅保留文件名部分，剥离任何目录片段并拒绝空字节，防止路径穿越与伪造路径。"""
    raw = (filename or "").replace("\\", "/").split("/")[-1]
    raw = raw.replace("\x00", "").strip().strip(".")
    return raw or "upload"


def truncate_display_name(name: str, max_length: int | None) -> str:
    """按配置截断展示文件名并保留扩展名。"""
    if not max_length or max_length <= 0 or len(name) <= max_length:
        return name
    suffix = Path(name).suffix
    keep = max_length - len(suffix)
    if keep <= 0:
        return name[-max_length:]
    return name[:keep].rstrip() + suffix


def resolve_allowed_extensions(
    *,
    global_extensions: list[str] | None = None,
    category_extensions: list[str] | str | None = None,
) -> set[str]:
    """求全局白名单与栏目白名单的交集；栏目只能收窄，不能扩大。

    `category_extensions` 对应 `archive_category.allowed_extensions`（JSONB 数组），
    兼容逗号分隔字符串。
    """
    settings = get_settings()
    base = {
        e.lower() if e.startswith(".") else f".{e.lower()}"
        for e in (global_extensions or settings.allowed_extension_list)
    }
    if not category_extensions:
        return base
    raw_items = (
        category_extensions.split(",")
        if isinstance(category_extensions, str)
        else list(category_extensions)
    )
    narrowed: set[str] = set()
    for raw in raw_items:
        text = str(raw).strip()
        if not text:
            continue
        ext = text.lower() if text.startswith(".") else f".{text.lower()}"
        if ext in base:
            narrowed.add(ext)
    # 栏目白名单为空或全部越界时退回全局白名单，避免误禁用上传
    return narrowed or base


def matches_magic(header: bytes, extension: str) -> bool:
    """按扩展名校验文件头魔数；未知扩展名一律拒绝。"""
    ext = extension.lower()
    if ext == ".pdf":
        return header.startswith(b"%PDF-")
    if ext in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    if ext in _OLE_EXTENSIONS:
        return header.startswith(_OLE_MAGIC)
    if ext in _OOXML_EXTENSIONS:
        # OOXML 为 ZIP 容器；二级结构校验见 validate_secondary_structure
        return header.startswith(b"PK\x03\x04")
    if ext == ".zip":
        return header.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))
    if ext == ".txt":
        return _looks_like_text(header)
    return False


def _looks_like_text(header: bytes) -> bool:
    """文本探测：不得包含 NUL，且能按 UTF-8 或 GB18030 解码。

    注意：`header` 只是前 `_HEADER_SIZE` 个字节，含中文的文本很容易在**多字节字符
    中间**被截断（例如「自」= E8 87 AA，只取到 E8 87），整块严格解码就会失败，
    中文 .txt 因而被误判成「文件内容与扩展名不匹配」。这里允许裁掉末尾最多 3 个
    被截断的字节再解码 —— 只有**真实乱码 / 二进制**才会三种裁剪长度全部失败。
    """
    if not header:
        return True
    if b"\x00" in header:
        return False
    for encoding in ("utf-8", "gb18030"):
        for trim in range(0, 4):  # UTF-8 单字符最多 4 字节，GB18030 最多 4 字节
            chunk = header[: len(header) - trim] if trim else header
            if not chunk:
                continue
            try:
                chunk.decode(encoding)
            except UnicodeDecodeError:
                continue
            return True
    return False


def validate_secondary_structure(path: Path, extension: str) -> tuple[bool, str | None]:
    """OLE / OOXML 二级结构检查。

    - OOXML：必须是 ZIP，含 `[Content_Types].xml`，且存在与扩展名匹配的目录
      （`.docx` → `word/`、`.xlsx` → `xl/`、`.pptx` → `ppt/`）。
    - OLE：复检复合文档头（字节序标记、扇区位移、扇区大小字段合法）。

    仅凭 `PK` 头或 OLE 魔数不足以判定合法，返回 `(是否通过, 失败原因)`。
    """
    ext = extension.lower()
    if ext in _OOXML_EXTENSIONS:
        return _validate_ooxml(path, ext)
    if ext in _OLE_EXTENSIONS:
        return _validate_ole(path)
    return True, None


def _validate_ooxml(path: Path, extension: str) -> tuple[bool, str | None]:
    prefix = _OOXML_PREFIXES[extension]
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return False, QUARANTINE_REASON_STRUCTURE
    if "[Content_Types].xml" not in names:
        return False, QUARANTINE_REASON_STRUCTURE
    if not any(name.startswith(prefix) for name in names):
        return False, QUARANTINE_REASON_STRUCTURE
    return True, None


def _validate_ole(path: Path) -> tuple[bool, str | None]:
    try:
        with path.open("rb") as handle:
            head = handle.read(64)
    except OSError:
        return False, QUARANTINE_REASON_OLE
    if len(head) < 32 or not head.startswith(_OLE_MAGIC):
        return False, QUARANTINE_REASON_OLE
    byte_order = head[28:30]
    sector_shift = int.from_bytes(head[30:32], "little")
    if byte_order not in (b"\xfe\xff", b"\xff\xfe"):
        return False, QUARANTINE_REASON_OLE
    if sector_shift not in (9, 12):  # 512B 或 4096B 扇区
        return False, QUARANTINE_REASON_OLE
    return True, None


def sniff_mime(path: Path) -> str | None:
    """libmagic 探测 MIME；默认关闭。

    `python-magic` 依赖系统 libmagic，**导入期**就可能触发不可捕获的崩溃
    （本机 Windows 实测 access violation），因此必须由配置显式开启；
    关闭时绝不 import，返回 None 由调用方降级处理（以魔数与扩展名映射为准）。
    """
    if not get_settings().MIME_SNIFF_ENABLED:
        return None
    try:
        import magic  # 延迟导入：仅在开关开启时才触达系统库
    except Exception:  # noqa: BLE001 - 导入期错误形态取决于平台
        logger.warning("mime_sniff_import_failed")
        return None
    try:
        detected = magic.from_file(str(path), mime=True)
    except Exception:  # noqa: BLE001
        logger.info("mime_sniff_unavailable", extra={"reason": "libmagic_error"})
        return None
    return str(detected) if detected else None


def mime_compatible(expected: str | None, sniffed: str | None) -> bool:
    """MIME 兼容性判断；`sniffed` 为 None 表示探测不可用，一律视为兼容（降级不阻断）。"""
    if not sniffed or not expected:
        return True
    expected_base = expected.split(";")[0].strip().lower()
    sniffed_base = sniffed.split(";")[0].strip().lower()
    if sniffed_base in {"application/octet-stream", "binary"}:
        return True
    if expected_base == sniffed_base:
        return True
    if expected_base.startswith("text/") and sniffed_base.startswith("text/"):
        return True
    # OOXML / ZIP 容器在部分 libmagic 版本下被识别为通用 zip
    if expected_base.endswith("zip") or "openxmlformats" in expected_base or "officedocument" in expected_base:
        return sniffed_base in {"application/zip", "application/x-zip", "application/x-zip-compressed"}
    return False


def spec_for(extension: str) -> ExtensionSpec:
    spec = EXTENSION_SPECS.get(extension.lower())
    if spec is None:
        raise file_error(ErrorCode.FILE_TYPE_NOT_ALLOWED, "不支持的文件类型")
    return spec


# --------------------------------------------------------------------------- #
# 对象键与路径
# --------------------------------------------------------------------------- #
def build_object_key(
    extension: str, *, kind: str = FileKind.ORIGINAL, now: datetime | None = None
) -> str:
    """服务端生成对象键：`{kind}/{year}/{month}/{uuid}.{ext}`。"""
    moment = now or datetime.now(tz=UTC)
    stem = uuid.uuid4().hex
    return f"{kind}/{moment:%Y}/{moment:%m}/{stem}{extension}"


def temp_root() -> Path:
    """本地临时暂存目录（上传先落本地再交给驱动，MinIO 后端同理）。"""
    root = storage.storage_root() / "temp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def list_temp_files() -> list[Path]:
    """本地暂存目录下的残留文件（所有后端共用同一暂存区，供清理任务扫描）。"""
    try:
        return sorted(p for p in temp_root().glob("*") if p.is_file())
    except OSError:  # pragma: no cover - 依赖文件系统状态
        return []


def delete_stale_temp_files(*, age_minutes: int, now: datetime | None = None) -> int:
    """删除超龄本地暂存残留，返回删除数量；幂等，仅作用于 `temp/`。"""
    moment = now or datetime.now(tz=UTC)
    threshold = moment - timedelta(minutes=max(age_minutes, 0))
    removed = 0
    for path in list_temp_files():
        try:
            stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        except OSError:  # pragma: no cover - 依赖文件系统状态
            continue
        if stamp <= threshold:
            _unlink_quietly(path)
            removed += 1
    return removed


# --------------------------------------------------------------------------- #
# 落盘
# --------------------------------------------------------------------------- #
async def store_upload(
    reader: AsyncByteReader,
    *,
    allowed_extensions: set[str] | None = None,
    max_size: int | None = None,
    max_filename_length: int | None = None,
    now: datetime | None = None,
) -> StoredFile:
    """流式保存上传文件；失败时不留下临时或正式对象，可疑内容移入 quarantine。"""
    settings = get_settings()
    allowed = (
        allowed_extensions
        if allowed_extensions is not None
        else set(settings.allowed_extension_list)
    )
    limit = max_size if max_size is not None else settings.MAX_FILE_SIZE

    original_name = truncate_display_name(
        safe_original_name(reader.filename or ""), max_filename_length
    )
    extension = normalize_extension(original_name)
    if not extension:
        raise file_error(ErrorCode.INVALID_FILE_NAME, "文件名缺少合法扩展名")
    if extension not in allowed:
        raise file_error(ErrorCode.FILE_TYPE_NOT_ALLOWED, "该扩展名不在允许范围内")

    temp_path = temp_root() / f"upload-{uuid.uuid4().hex}.part"
    final_key = build_object_key(extension, now=now)
    driver = storage_drivers.get_storage_driver()

    md5 = hashlib.md5(usedforsecurity=False)
    sha256 = hashlib.sha256()
    size = 0
    header = b""
    created = False
    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = await reader.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise file_error(ErrorCode.FILE_TOO_LARGE, "文件超过允许的最大体积")
                if len(header) < _HEADER_SIZE:
                    header += chunk[: _HEADER_SIZE - len(header)]
                md5.update(chunk)
                sha256.update(chunk)
                handle.write(chunk)

        if size == 0:
            raise file_error(ErrorCode.INVALID_FILE_NAME, "文件内容为空")
        if not matches_magic(header, extension):
            raise file_error(ErrorCode.FILE_HEADER_INVALID, "文件内容与扩展名不匹配")

        spec = spec_for(extension)

        # 二级结构检查失败：内容可疑但已完整落盘 → 隔离留证，不入库
        structure_ok, reason = validate_secondary_structure(temp_path, extension)
        if not structure_ok:
            quarantine_key = quarantine_temp(
                temp_path, original_name=original_name, reason=reason or "STRUCTURE_INVALID"
            )
            logger.warning(
                "upload_quarantined",
                extra={"reason": reason, "quarantine_key": quarantine_key},
            )
            raise file_error(ErrorCode.FILE_HEADER_INVALID, "文件结构校验未通过")

        sniffed = sniff_mime(temp_path)
        if not mime_compatible(spec.mime_type, sniffed):
            logger.info(
                "upload_mime_mismatch_allowed",
                extra={"expected": spec.mime_type, "sniffed": sniffed, "ext": extension},
            )

        # 补偿标记必须先于 put_stream 置位：put 成功后的任何失败都要走补偿删除。
        # delete 幂等（不存在返回 False），put 本身失败时多删一次无副作用。
        created = True
        driver.put_stream(temp_path, final_key)
        return StoredFile(
            original_name=original_name,
            storage_name=Path(final_key).name,
            storage_path=final_key,
            storage_backend=driver.backend,
            file_type=spec.file_type,
            mime_type=spec.mime_type,
            file_size=size,
            md5=md5.hexdigest(),
            sha256=sha256.hexdigest(),
            conversion_status=(
                ConversionStatus.PENDING if spec.needs_conversion else ConversionStatus.NOT_REQUIRED
            ),
            preview_kind=spec.preview_kind,
            mime_sniffed=sniffed,
        )
    except Exception:
        _unlink_quietly(temp_path)
        if created:
            driver.delete(final_key)
        raise


def quarantine_temp(temp_path: Path, *, original_name: str, reason: str) -> str:
    """把可疑临时文件移入隔离区，返回隔离对象键（不写数据库、不对外暴露）。"""
    key = storage_drivers.build_quarantine_key(original_name)
    driver = storage_drivers.get_storage_driver()
    driver.put_stream(temp_path, key)
    return key


# --------------------------------------------------------------------------- #
# 读取与删除（经驱动）
# --------------------------------------------------------------------------- #
def object_exists(object_key: str) -> bool:
    return storage_drivers.get_storage_driver().exists(object_key)


def stat_size(object_key: str) -> int:
    return storage_drivers.get_storage_driver().stat_size(object_key)


def read_object(object_key: str) -> bytes:
    """读取完整对象，仅供小文件与测试使用。"""
    driver = storage_drivers.get_storage_driver()
    if not driver.exists(object_key):
        raise not_found("文件对象不存在", ErrorCode.FILE_NOT_FOUND)
    return b"".join(driver.open_stream(object_key))


def delete_object(object_key: str) -> bool:
    """幂等删除对象；失败只记日志，由孤儿清理任务兜底。"""
    return storage_drivers.get_storage_driver().delete(object_key)


def iter_object(object_key: str, chunk_size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """分块读取对象：`length=None` 表示读到末尾，供后续 Range 流式响应复用。"""
    return storage_drivers.get_storage_driver().open_stream(object_key)


def open_object_path(object_key: str) -> Path:
    """本地后端的绝对路径，供 `FileResponse` 使用；对象不存在时报 404。"""
    driver = storage_drivers.get_storage_driver()
    if isinstance(driver, storage_drivers.LocalStorageDriver):
        return driver.absolute_path(object_key)
    raise not_found("当前存储后端不支持本地路径读取", ErrorCode.FILE_NOT_FOUND)


async def iter_object_async(
    object_key: str, chunk_size: int = CHUNK_SIZE
) -> AsyncIterator[bytes]:
    """异步分块读取（供 StreamingResponse 使用）。"""
    for chunk in iter_object(object_key, chunk_size):
        yield chunk


def build_download_response(
    *,
    storage_path: str,
    file_name: str,
    media_type: str,
    inline: bool = False,
) -> Response:
    """构造下载/预览响应：本地后端用 FileResponse，对象存储走流式响应。"""
    driver = storage_drivers.get_storage_driver()
    if driver.backend == StorageBackend.LOCAL:
        return FileResponse(
            path=open_object_path(storage_path),
            filename=file_name,
            media_type=media_type,
            content_disposition_type="inline" if inline else "attachment",
        )
    if not driver.exists(storage_path):
        raise not_found("文件对象不存在", ErrorCode.FILE_NOT_FOUND)
    disposition = "inline" if inline else "attachment"
    return StreamingResponse(
        iter_object(storage_path),
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"{disposition}; filename*=UTF-8''{quote(file_name)}"
            )
        },
    )


def _unlink_quietly(path: Path) -> None:
    try:
        if path.is_file():
            path.unlink()
    except OSError:  # pragma: no cover - 依赖文件系统状态
        logger.warning("storage_cleanup_failed", extra={"name": path.name})


def driver_info() -> dict[str, Any]:
    """存储后端摘要，供健康检查与排障使用（不暴露密钥）。"""
    settings = get_settings()
    driver = storage_drivers.get_storage_driver()
    return {
        "backend": driver.backend,
        "root_configured": bool(settings.STORAGE_ROOT),
        "bucket_configured": bool(settings.MINIO_BUCKET) if driver.backend == "minio" else None,
    }

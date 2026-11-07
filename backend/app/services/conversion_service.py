"""转换领域服务：状态机、租约、幂等、失败重试与投递。

职责：
- **申领**：把 `pending`/`failed` 原子更新为 `processing`（带 Worker 与租约），并发下只有一个
  Worker 能拿到同一文件；租约与尝试次数存 `archive_file.metadata_json.conversion`（不新增列）。
- **幂等**：幂等键 `file_id + target_format + source_sha256`；同源已有成功 PDF 时直接确认成功，
  不重复创建对象。
- **重试**：失败写入稳定错误码、摘要、尝试次数与 `next_retry_at`（指数退避，封顶）；
  由周期任务按 `is_dispatchable` 判定重新投递，**不依赖 Celery 的 retry 语义**，
  Worker 重启后依然可恢复。
- **回收**：`processing` 超过 `conversion.processing_reclaim_seconds` 的任务回到 `pending`。
- **投递**：broker 不可用时只记日志并返回 False，绝不阻塞或回滚上传事务。

本模块只做业务编排与状态流转，具体转换在 `conversion_engine`，存储经 `StorageDriver`。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode, bad_request, conflict, forbidden, not_found
from app.core.logging import get_logger
from app.core.storage_drivers import get_storage_driver
from app.models.archive import ArchiveFile, ArchiveVersion
from app.models.enums import ConversionStatus, FileKind, OperationType, ResultType
from app.repositories import archive_file_repository, audit_repository, system_config_repository
from app.schemas.files import ConversionRetryResult, ConversionStatusRead
from app.services import conversion_engine, file_service

logger = get_logger(__name__)

MODULE = "file_conversion"
TARGET_TYPE = "archive_file"
SYSTEM_USERNAME = "system"

CLAIMABLE_STATUSES = (str(ConversionStatus.PENDING), str(ConversionStatus.FAILED))

DEFAULT_RETRY_BASE_SECONDS = 30
DEFAULT_RETRY_CAP_SECONDS = 1800
CONFIG_MAX_RETRIES = "conversion.max_retries"
CONFIG_ENABLED = "conversion.enabled"
CONFIG_IMAGE_TO_PDF = "conversion.image_to_pdf_enabled"
CONFIG_RECLAIM_SECONDS = "conversion.processing_reclaim_seconds"
CONFIG_TIMEOUT = "conversion.timeout_seconds"


# --------------------------------------------------------------------------- #
# 纯函数：退避、回收与投递判定
# --------------------------------------------------------------------------- #
def next_retry_delay(
    attempt: int, *, base: int = DEFAULT_RETRY_BASE_SECONDS, cap: int = DEFAULT_RETRY_CAP_SECONDS
) -> int:
    """指数退避秒数：`base * 2^(attempt-1)`，封顶 `cap`。"""
    if attempt <= 1:
        return base
    return min(base * (2 ** (attempt - 1)), cap)


def should_reclaim(
    started_at: dt.datetime | None, *, now: dt.datetime, reclaim_seconds: int
) -> bool:
    """`processing` 是否已超出租约应被回收；时间不可知时按不可回收处理（保守）。"""
    if started_at is None:
        return False
    moment = started_at if started_at.tzinfo else started_at.replace(tzinfo=dt.UTC)
    return moment <= now - dt.timedelta(seconds=max(reclaim_seconds, 0))


def is_dispatchable(
    *,
    status: str,
    attempt: int,
    max_retries: int,
    next_retry_at: dt.datetime | None,
    now: dt.datetime,
) -> bool:
    """是否应被重新投递：`pending` 立即投递；`failed` 需在重试上限内且到达重试时间。"""
    if status == str(ConversionStatus.PENDING):
        return True
    if status != str(ConversionStatus.FAILED):
        return False
    if attempt >= max(max_retries, 0):
        return False
    if next_retry_at is None:
        return True
    moment = next_retry_at if next_retry_at.tzinfo else next_retry_at.replace(tzinfo=dt.UTC)
    return moment <= now


def build_error_text(code: ErrorCode | int, summary: str) -> str:
    """稳定错误码 + 友好摘要；不写入服务器路径。"""
    return f"{int(code)}: {summary}"[:500]


def parse_error_code(text: str | None) -> int | None:
    if not text:
        return None
    head, _, _ = text.partition(":")
    head = head.strip()
    return int(head) if head.isdigit() else None


def _as_datetime(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, str):
        try:
            return dt.datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def conversion_meta(record: ArchiveFile) -> dict[str, Any]:
    meta = record.metadata_json or {}
    conversion = meta.get("conversion")
    return dict(conversion) if isinstance(conversion, dict) else {}


def with_conversion_meta(record: ArchiveFile, **fields: Any) -> dict[str, Any]:
    """合并写入 `metadata_json.conversion`，保留其它元数据键。"""
    meta = dict(record.metadata_json or {})
    conversion = conversion_meta(record)
    conversion.update(fields)
    meta["conversion"] = conversion
    return meta


def attempt_of(record: ArchiveFile) -> int:
    return int(conversion_meta(record).get("attempt") or 0)


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
async def load_conversion_config(session: AsyncSession) -> dict[str, Any]:
    return await system_config_repository.get_many(
        session,
        [CONFIG_ENABLED, CONFIG_IMAGE_TO_PDF, CONFIG_MAX_RETRIES, CONFIG_RECLAIM_SECONDS, CONFIG_TIMEOUT],
    )


# --------------------------------------------------------------------------- #
# 申领与状态流转
# --------------------------------------------------------------------------- #
async def claim_file(
    session: AsyncSession, file_id: int, *, worker: str, now: dt.datetime | None = None
) -> ArchiveFile | None:
    """原子申领：仅当当前状态可申领时置为 `processing`，返回最新记录；否则返回 None。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    record = await archive_file_repository.get_file(session, file_id)
    if record is None:
        return None
    meta = with_conversion_meta(
        record,
        attempt=attempt_of(record) + 1,
        worker=worker,
        started_at=moment.isoformat(),
        next_retry_at=None,
        error_code=None,
    )
    stmt = (
        update(ArchiveFile)
        .where(
            ArchiveFile.id == file_id,
            ArchiveFile.conversion_status.in_(CLAIMABLE_STATUSES),
        )
        .values(
            conversion_status=str(ConversionStatus.PROCESSING),
            conversion_error=None,
            metadata_json=meta,
        )
        .returning(ArchiveFile.id)
    )
    claimed_id = await session.scalar(stmt)
    await session.flush()
    if claimed_id is None:
        return None
    return await archive_file_repository.get_file(session, file_id)


async def mark_success(
    session: AsyncSession,
    *,
    original: ArchiveFile,
    version: ArchiveVersion | None,
    storage_path: str,
    storage_backend: str,
    file_size: int,
    md5: str,
    sha256: str,
    pages: int | None,
    now: dt.datetime | None = None,
) -> ArchiveFile:
    """成功：同一事务内建 PDF 文件记录、回写版本 `pdf_file_id` 与原文件状态。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    pdf_file = await archive_file_repository.create_file(
        session,
        original_name=f"{Path(original.original_name).stem}.pdf",
        storage_name=Path(storage_path).name,
        storage_path=storage_path,
        storage_backend=storage_backend,
        file_kind=str(FileKind.PDF),
        source_file_id=original.id,
        file_type="pdf",
        mime_type="application/pdf",
        file_size=file_size,
        md5=md5,
        sha256=sha256,
        conversion_status=str(ConversionStatus.SUCCESS),
        conversion_error=None,
        metadata_json={"pdf": {"pages": pages}} if pages is not None else None,
        uploader_id=original.uploader_id,
        created_at=moment,
    )
    if version is not None:
        version.pdf_file_id = pdf_file.id
    original.conversion_status = str(ConversionStatus.SUCCESS)
    original.conversion_error = None
    original.metadata_json = with_conversion_meta(
        original, error_code=None, next_retry_at=None, finished_at=moment.isoformat()
    )
    await session.flush()
    return pdf_file


async def mark_failed(
    session: AsyncSession,
    *,
    original: ArchiveFile,
    code: ErrorCode | int,
    summary: str,
    attempt: int,
    retry_base: int = DEFAULT_RETRY_BASE_SECONDS,
    retry_cap: int = DEFAULT_RETRY_CAP_SECONDS,
    now: dt.datetime | None = None,
) -> dt.datetime:
    """失败：保留原文件，记录错误码/摘要/尝试次数与下次重试时间，返回该时间。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    next_retry = moment + dt.timedelta(
        seconds=next_retry_delay(attempt, base=retry_base, cap=retry_cap)
    )
    original.conversion_status = str(ConversionStatus.FAILED)
    original.conversion_error = build_error_text(code, summary)
    original.metadata_json = with_conversion_meta(
        original,
        attempt=attempt,
        error_code=int(code),
        next_retry_at=next_retry.isoformat(),
        finished_at=moment.isoformat(),
    )
    await session.flush()
    return next_retry


async def reclaim_stale_processing(
    session: AsyncSession,
    *,
    reclaim_seconds: int,
    limit: int = 200,
    now: dt.datetime | None = None,
) -> int:
    """把超出租约的 `processing` 回收到 `pending`，返回回收数量。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    records = await archive_file_repository.list_processing_files(session, limit=limit)
    reclaimed = 0
    for record in records:
        started = _as_datetime(conversion_meta(record).get("started_at"))
        if not should_reclaim(started, now=moment, reclaim_seconds=reclaim_seconds):
            continue
        record.conversion_status = str(ConversionStatus.PENDING)
        record.metadata_json = with_conversion_meta(
            record, started_at=None, worker=None, reclaimed_at=moment.isoformat()
        )
        reclaimed += 1
    if reclaimed:
        await session.flush()
    return reclaimed


# --------------------------------------------------------------------------- #
# 投递
# --------------------------------------------------------------------------- #
async def enqueue_conversion(file_id: int, *, extension: str) -> bool:
    """把转换任务投递到队列；broker 不可用返回 False，绝不抛出。"""
    try:
        from app.core.celery_app import TASK_CONVERT, celery_app, queue_for_extension

        celery_app.send_task(
            TASK_CONVERT, args=[file_id], queue=queue_for_extension(extension)
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 队列不可用不能阻塞上传
        logger.warning(
            "conversion_enqueue_failed",
            extra={"file_id": file_id, "error": type(exc).__name__},
        )
        return False


async def dispatch_pending(
    session: AsyncSession,
    *,
    max_retries: int,
    limit: int = 200,
    now: dt.datetime | None = None,
) -> list[tuple[int, str]]:
    """返回应投递的 (file_id, 带点扩展名) 列表；由 Worker 逐个投递。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    candidates = await archive_file_repository.list_dispatch_candidates(session, limit=limit)
    dispatchable: list[tuple[int, str]] = []
    for record in candidates:
        extension = f".{(record.file_type or '').lower()}"
        if not conversion_engine.supports_conversion(extension):
            continue
        meta = conversion_meta(record)
        if not is_dispatchable(
            status=record.conversion_status,
            attempt=attempt_of(record),
            max_retries=max_retries,
            next_retry_at=_as_datetime(meta.get("next_retry_at")),
            now=moment,
        ):
            continue
        dispatchable.append((record.id, extension))
    return dispatchable


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ConversionRunResult:
    """一次转换执行的结果，供 Worker 记录与测试断言。"""

    file_id: int
    status: str  # success | already | skipped | failed
    attempt: int = 0
    retryable: bool = False
    next_retry_at: dt.datetime | None = None
    pdf_file_id: int | None = None
    pages: int | None = None
    summary: str | None = None


def _materialize(object_key: str, target: Path) -> None:
    driver = get_storage_driver()
    with target.open("wb") as handle:
        for chunk in driver.open_stream(object_key):
            handle.write(chunk)


def _hash_file(path: Path) -> tuple[str, str, int]:
    md5 = hashlib.md5(usedforsecurity=False)
    sha256 = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest(), size


async def run_conversion(
    file_id: int,
    *,
    worker: str,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> ConversionRunResult:
    """执行一次转换：申领 → 幂等检查 → 转换 → 校验 → 落盘 → 回写 → 审计。"""
    factory = session_factory
    if factory is None:
        from app.core.database import get_session_factory

        factory = get_session_factory()

    now = dt.datetime.now(tz=dt.UTC)
    async with factory() as session:
        config = await load_conversion_config(session)
        max_retries = int(config.get(CONFIG_MAX_RETRIES) or 3)
        timeout = int(config.get(CONFIG_TIMEOUT) or 180)
        if not bool(config.get(CONFIG_ENABLED, True)):
            return ConversionRunResult(file_id=file_id, status="skipped", summary="转换已关闭")

        claimed = await claim_file(session, file_id, worker=worker, now=now)
        if claimed is None:
            await session.commit()
            return ConversionRunResult(file_id=file_id, status="skipped", summary="不可申领")

        attempt = attempt_of(claimed)
        version = await archive_file_repository.version_by_file(session, claimed.id)

        existing = await archive_file_repository.find_successful_pdf(session, claimed.id)
        if existing is not None:
            if version is not None and version.pdf_file_id != existing.id:
                version.pdf_file_id = existing.id
            claimed.conversion_status = str(ConversionStatus.SUCCESS)
            claimed.metadata_json = with_conversion_meta(claimed, error_code=None)
            await session.commit()
            return ConversionRunResult(
                file_id=file_id, status="already", attempt=attempt, pdf_file_id=existing.id
            )

        extension = f".{(claimed.file_type or '').lower()}"
        if extension in conversion_engine.IMAGE_EXTENSIONS and not bool(
            config.get(CONFIG_IMAGE_TO_PDF, True)
        ):
            claimed.conversion_status = str(ConversionStatus.NOT_REQUIRED)
            claimed.conversion_error = None
            await session.commit()
            return ConversionRunResult(
                file_id=file_id,
                status="skipped",
                attempt=attempt,
                summary="图片转 PDF 已关闭",
            )
        driver = get_storage_driver()
        pdf_key: str | None = None
        driver_backend = driver.backend
        try:
            with tempfile.TemporaryDirectory(prefix="tams-conv-") as tmp:
                workdir = Path(tmp)
                source_path = workdir / f"source{extension}"
                _materialize(claimed.storage_path, source_path)
                output_path = workdir / "output.pdf"

                if extension in conversion_engine.OFFICE_EXTENSIONS:
                    conversion_engine.convert_office(
                        source_path, output_path, timeout=timeout
                    )
                elif extension in conversion_engine.IMAGE_EXTENSIONS:
                    settings = get_settings()
                    conversion_engine.convert_image(
                        source_path,
                        output_path,
                        max_pixels=settings.CONVERSION_MAX_PIXELS,
                        max_edge=settings.CONVERSION_IMAGE_MAX_EDGE,
                    )
                elif extension in conversion_engine.TEXT_EXTENSIONS:
                    conversion_engine.convert_text(source_path, output_path)
                else:
                    raise conversion_engine.ConversionError(
                        ErrorCode.FILE_CONVERSION_FAILED, "该类型不需要或暂不支持转换"
                    )

                pages = conversion_engine.validate_pdf(output_path)
                md5, sha256, size = _hash_file(output_path)
                pdf_key = file_service.build_object_key(".pdf", kind=FileKind.PDF)
                driver.put_stream(output_path, pdf_key)

            pdf_file = await mark_success(
                session,
                original=claimed,
                version=version,
                storage_path=pdf_key,
                storage_backend=driver_backend,
                file_size=size,
                md5=md5,
                sha256=sha256,
                pages=pages,
                now=dt.datetime.now(tz=dt.UTC),
            )
            await audit_repository.create_operation_log(
                session,
                user_id=None,
                username=SYSTEM_USERNAME,
                module=MODULE,
                operation_type=OperationType.CONVERSION_SUCCESS,
                target_type=TARGET_TYPE,
                target_id=claimed.id,
                target_name=claimed.original_name,
                result=ResultType.SUCCESS,
                detail={
                    "attempt": attempt,
                    "pages": pages,
                    "pdf_file_id": pdf_file.id,
                    "worker": worker,
                },
            )
            await session.commit()
            return ConversionRunResult(
                file_id=file_id,
                status="success",
                attempt=attempt,
                pdf_file_id=pdf_file.id,
                pages=pages,
            )
        except conversion_engine.ConversionError as exc:
            await session.rollback()
            if pdf_key:
                driver.delete(pdf_key)
            return await _fail(
                factory,
                file_id=file_id,
                code=exc.code,
                summary=exc.summary,
                attempt=attempt,
                max_retries=max_retries,
                worker=worker,
            )
        except Exception as exc:  # noqa: BLE001 - Worker 需要兜住全部异常并落库失败态
            await session.rollback()
            if pdf_key:
                driver.delete(pdf_key)
            logger.warning(
                "conversion_unexpected_error",
                extra={"file_id": file_id, "error": type(exc).__name__},
            )
            return await _fail(
                factory,
                file_id=file_id,
                code=ErrorCode.INTERNAL_ERROR,
                summary="转换过程中发生内部错误",
                attempt=attempt,
                max_retries=max_retries,
                worker=worker,
                unexpected=type(exc).__name__,
            )


async def _fail(
    factory: async_sessionmaker[AsyncSession],
    *,
    file_id: int,
    code: ErrorCode | int,
    summary: str,
    attempt: int,
    max_retries: int,
    worker: str,
    unexpected: str | None = None,
) -> ConversionRunResult:
    """在独立事务中写入失败态（原事务已回滚），保留原文件与重试信息。"""
    async with factory() as session:
        record = await archive_file_repository.get_file(session, file_id)
        if record is None:
            return ConversionRunResult(file_id=file_id, status="skipped", summary="记录不存在")
        next_retry = await mark_failed(
            session, original=record, code=code, summary=summary, attempt=attempt
        )
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=SYSTEM_USERNAME,
            module=MODULE,
            operation_type=OperationType.CONVERSION_RETRY,
            target_type=TARGET_TYPE,
            target_id=file_id,
            target_name=record.original_name,
            result=ResultType.FAILED,
            detail={
                "attempt": attempt,
                "error_code": int(code),
                "worker": worker,
                "unexpected": unexpected,
            },
        )
        await session.commit()
    return ConversionRunResult(
        file_id=file_id,
        status="failed",
        attempt=attempt,
        retryable=attempt < max(max_retries, 0),
        next_retry_at=next_retry,
        summary=summary,
    )


def run_conversion_sync(file_id: int, *, worker: str) -> ConversionRunResult:
    """同步入口，供 Celery 任务调用。

    2026-10-01：改用 `run_sync`（进程内常驻事件循环）——见 `app/core/async_utils.py`，
    否则第二个文件起就会因“连接池跨事件循环”而永远转换失败。
    """
    from app.core.async_utils import run_sync

    return run_sync(run_conversion(file_id, worker=worker))


# --------------------------------------------------------------------------- #
# 查询与手动重试（端点使用）
# --------------------------------------------------------------------------- #
async def _resolve_visible_file(
    session: AsyncSession, principal: Any, file_id: int, *, require_edit: bool = False
) -> tuple[ArchiveFile, int]:
    """定位文件所属档案并复用档案可见性/编辑权判定。

    惰性导入 `archive_service`：避免与档案服务出现模块级循环依赖，
    同时保证**不另起一套过滤逻辑**（`testing.md` §14.5）。
    """
    from app.services import archive_service

    record = await archive_file_repository.get_file(session, file_id)
    if record is None:
        raise not_found("文件不存在", ErrorCode.FILE_NOT_FOUND)
    archive_id = await archive_file_repository.archive_id_for_file(session, file_id)
    if archive_id is None:
        raise not_found("文件未关联任何档案", ErrorCode.FILE_NOT_FOUND)
    archive = await archive_service._get_archive(session, archive_id, include_deleted=True)
    ctx = await archive_service._context_for(session, principal, archive)
    allowed = (
        archive_service.can_edit(principal, ctx)
        if require_edit
        else archive_service.can_view(principal, ctx)
    )
    if not allowed:
        action = "操作" if require_edit else "查看"
        raise forbidden(f"超出数据范围，无法{action}该文件", ErrorCode.DATA_SCOPE_DENIED)
    return record, archive_id


async def get_conversion_status(
    session: AsyncSession, *, principal: Any, file_id: int
) -> ConversionStatusRead:
    """转换状态与错误摘要：资源可见 + `archive:preview`（权限由路由声明）。"""
    record, archive_id = await _resolve_visible_file(session, principal, file_id)
    config = await load_conversion_config(session)
    max_retries = int(config.get(CONFIG_MAX_RETRIES) or 3)
    meta = conversion_meta(record)

    pdf_record = (
        record
        if record.file_kind == str(FileKind.PDF)
        else await archive_file_repository.find_successful_pdf(session, record.id)
    )
    pages: int | None = None
    if pdf_record is not None and isinstance(pdf_record.metadata_json, dict):
        pdf_meta = pdf_record.metadata_json.get("pdf")
        if isinstance(pdf_meta, dict) and isinstance(pdf_meta.get("pages"), int):
            pages = int(pdf_meta["pages"])

    raw_code = meta.get("error_code")
    error_code = (
        int(raw_code) if isinstance(raw_code, int) else parse_error_code(record.conversion_error)
    )
    if record.file_kind == str(FileKind.PDF):
        preview_available = record.conversion_status == str(ConversionStatus.SUCCESS)
    else:
        preview_available = pdf_record is not None

    return ConversionStatusRead(
        file_id=record.id,
        archive_id=archive_id,
        file_kind=record.file_kind,
        file_type=record.file_type,
        conversion_status=ConversionStatus(record.conversion_status),
        conversion_error=record.conversion_error,
        error_code=error_code,
        attempt=attempt_of(record),
        started_at=_as_datetime(meta.get("started_at")),
        next_retry_at=_as_datetime(meta.get("next_retry_at")),
        pdf_file_id=pdf_record.id if pdf_record is not None else None,
        pages=pages,
        preview_available=preview_available,
        retry_allowed=(
            record.file_kind == str(FileKind.ORIGINAL)
            and record.conversion_status in CLAIMABLE_STATUSES
            and attempt_of(record) < max(max_retries, 0) + 1
        ),
        max_retries=max_retries,
    )


async def retry_conversion(
    session: AsyncSession, *, principal: Any, file_id: int, meta: dict[str, Any]
) -> ConversionRetryResult:
    """手动重试：重置为 `pending` 并立即投递；队列不可用返回 503。"""
    record, archive_id = await _resolve_visible_file(
        session, principal, file_id, require_edit=True
    )
    if record.file_kind != str(FileKind.ORIGINAL):
        raise bad_request("仅原始文件可以重新转换", ErrorCode.INVALID_PARAMETER)
    config = await load_conversion_config(session)
    if not bool(config.get(CONFIG_ENABLED, True)):
        raise bad_request("转换功能已关闭", ErrorCode.INVALID_PARAMETER)
    status = record.conversion_status
    if status == str(ConversionStatus.PROCESSING):
        raise conflict("转换正在进行中，请稍后查看状态", ErrorCode.CONFLICT)
    if status == str(ConversionStatus.NOT_REQUIRED):
        raise bad_request("该文件不需要转换", ErrorCode.INVALID_PARAMETER)
    if status == str(ConversionStatus.SUCCESS):
        return ConversionRetryResult(
            file_id=record.id,
            queued=False,
            conversion_status=ConversionStatus.SUCCESS,
            message="已转换成功，无需重试",
        )

    moment = dt.datetime.now(tz=dt.UTC)
    record.conversion_status = str(ConversionStatus.PENDING)
    record.conversion_error = None
    record.metadata_json = with_conversion_meta(
        record, next_retry_at=None, manual_retry_at=moment.isoformat()
    )
    await session.flush()
    await audit_repository.create_operation_log(
        session,
        user_id=getattr(principal, "user_id", None),
        username=getattr(principal, "username", SYSTEM_USERNAME),
        module=MODULE,
        operation_type=OperationType.CONVERSION_RETRY,
        target_type=TARGET_TYPE,
        target_id=record.id,
        target_name=record.original_name,
        detail={"archive_id": archive_id, "manual": True},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )

    queued = await enqueue_conversion(record.id, extension=f".{record.file_type}")
    if not queued:
        raise BusinessError(
            ErrorCode.DEPENDENCY_UNAVAILABLE,
            "转换暂不可用，请稍后重试",
            status_code=503,
        )
    return ConversionRetryResult(
        file_id=record.id,
        queued=True,
        conversion_status=ConversionStatus.PENDING,
        message="已重新投递转换任务",
    )


__all__ = [
    "ConversionRunResult",
    "claim_file",
    "conversion_meta",
    "dispatch_pending",
    "enqueue_conversion",
    "is_dispatchable",
    "load_conversion_config",
    "mark_failed",
    "mark_success",
    "next_retry_delay",
    "reclaim_stale_processing",
    "run_conversion",
    "run_conversion_sync",
    "should_reclaim",
]

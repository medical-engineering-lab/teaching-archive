"""存储驱动抽象：本地受控卷与 MinIO 对象存储共用一套接口。

业务层（`services/file_service.py`）只依赖 `StorageDriver` 协议，不感知后端差异。
对象键一律由服务端生成并相对受控根（本地）或桶内前缀（MinIO）解析；
任何用户提供的路径都不得直接进入本模块。

MinIO SDK 采用**延迟导入**：未安装时只影响选用 minio 后端的部署，本地后端不受影响。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.core import storage
from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode, internal_error, not_found
from app.core.logging import get_logger

logger = get_logger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MiB


class StorageDriver(Protocol):
    """存储驱动协议；本地与对象存储必须通过同一套集成测试。"""

    backend: str

    def put_stream(self, source_path: Path, object_key: str) -> None:
        """把已校验的本地文件写入正式对象（同后端内原子或近原子）。"""
        ...

    def open_stream(
        self, object_key: str, offset: int = 0, length: int | None = None
    ) -> Iterator[bytes]:
        """按偏移与长度流式读取；`length=None` 表示读到末尾。"""
        ...

    def move(self, source_key: str, target_key: str) -> None:
        """对象间移动（本地盘用于 temp -> 正式、正式 -> quarantine）。"""
        ...

    def exists(self, object_key: str) -> bool: ...

    def delete(self, object_key: str) -> bool:
        """幂等删除；不存在返回 False。"""
        ...

    def stat_size(self, object_key: str) -> int: ...

    def last_modified(self, object_key: str) -> datetime | None:
        """对象最后修改时间（用于临时残留超龄判定）；不可知时返回 None。"""
        ...

    def list_keys(self, prefix: str = "") -> Iterator[str]:
        """枚举对象键（供孤儿清理扫描）；只读，不修改任何对象。"""
        ...

    def generate_download_url(self, object_key: str, expires_in: int) -> str:
        """仅对象存储支持；本地驱动必须明确报错而不是返回伪 URL。"""
        ...


class LocalStorageDriver:
    """本地受控卷驱动。根目录由配置解析为绝对路径，所有键都在根内解析。"""

    backend = "local"

    def put_stream(self, source_path: Path, object_key: str) -> None:
        target = storage.resolve_object_key(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(source_path, target)
        except OSError:
            # 跨设备（临时目录在别的卷）时退化为复制后删除
            shutil.move(str(source_path), str(target))

    def open_stream(
        self, object_key: str, offset: int = 0, length: int | None = None
    ) -> Iterator[bytes]:
        path = self._existing_path(object_key)
        with path.open("rb") as handle:
            if offset:
                handle.seek(offset)
            remaining = length
            while True:
                step = CHUNK_SIZE if remaining is None else min(CHUNK_SIZE, remaining)
                if step <= 0:
                    break
                chunk = handle.read(step)
                if not chunk:
                    break
                if remaining is not None:
                    remaining -= len(chunk)
                yield chunk

    def move(self, source_key: str, target_key: str) -> None:
        source = self._existing_path(source_key)
        target = storage.resolve_object_key(target_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)

    def exists(self, object_key: str) -> bool:
        try:
            return storage.resolve_object_key(object_key).is_file()
        except ValueError:
            return False

    def delete(self, object_key: str) -> bool:
        try:
            path = storage.resolve_object_key(object_key)
        except ValueError:
            logger.warning("storage_delete_rejected", extra={"reason": "invalid_key"})
            return False
        if not path.is_file():
            return False
        try:
            path.unlink()
            return True
        except OSError as exc:  # pragma: no cover - 依赖文件系统状态
            logger.warning("storage_delete_failed", extra={"error": type(exc).__name__})
            return False

    def stat_size(self, object_key: str) -> int:
        return self._existing_path(object_key).stat().st_size

    def last_modified(self, object_key: str) -> datetime | None:
        try:
            stamp = self._existing_path(object_key).stat().st_mtime
        except BusinessError:
            return None
        return datetime.fromtimestamp(stamp, tz=UTC)

    def list_keys(self, prefix: str = "") -> Iterator[str]:
        base = storage.storage_root() / prefix.strip("/") if prefix else storage.storage_root()
        if not base.is_dir():
            return
        for path in sorted(base.rglob("*")):
            if path.is_file():
                yield path.relative_to(storage.storage_root()).as_posix()

    def absolute_path(self, object_key: str) -> Path:
        """本地后端的绝对路径；仅服务端使用，绝不返回给客户端。"""
        return self._existing_path(object_key)

    def generate_download_url(self, object_key: str, expires_in: int) -> str:
        raise internal_error("本地存储后端不签发下载 URL")

    def _existing_path(self, object_key: str) -> Path:
        path = storage.resolve_object_key(object_key)
        if not path.is_file():
            raise not_found("文件对象不存在", ErrorCode.FILE_NOT_FOUND)
        return path


class MinioStorageDriver:
    """MinIO / S3 兼容驱动。私有桶 + 最小权限密钥，预签名 URL 用于短时下载。"""

    backend = "minio"

    def __init__(self, client: Any | None = None, bucket: str | None = None) -> None:
        settings = get_settings()
        self._bucket = bucket or settings.MINIO_BUCKET or "tams"
        self._client = client if client is not None else self._build_client()

    @staticmethod
    def _build_client() -> Any:
        settings = get_settings()
        try:
            from minio import Minio
        except ImportError as exc:  # pragma: no cover - 取决于部署是否安装 SDK
            raise internal_error(
                "未安装 minio SDK，无法启用对象存储后端（pip install minio）"
            ) from exc
        if not settings.MINIO_ENDPOINT:
            raise internal_error("MINIO_ENDPOINT 未配置，无法启用对象存储后端")
        return Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY or "",
            secret_key=settings.MINIO_SECRET_KEY or "",
            secure=settings.MINIO_SECURE,
        )

    def put_stream(self, source_path: Path, object_key: str) -> None:
        size = source_path.stat().st_size
        with source_path.open("rb") as handle:
            self._client.put_object(
                self._bucket,
                object_key,
                handle,
                size,
                content_type="application/octet-stream",
            )

    def open_stream(
        self, object_key: str, offset: int = 0, length: int | None = None
    ) -> Iterator[bytes]:
        response = self._client.get_object(
            self._bucket, object_key, offset=offset, length=length or 0
        )
        try:
            yield from response.stream(CHUNK_SIZE)
        finally:
            response.close()
            response.release_conn()

    def move(self, source_key: str, target_key: str) -> None:
        try:
            from minio.commonconfig import CopySource
        except ImportError as exc:  # pragma: no cover - 取决于部署是否安装 SDK
            raise internal_error(
                "未安装 minio SDK，无法执行对象移动（pip install minio）"
            ) from exc
        self._client.copy_object(
            self._bucket, target_key, CopySource(self._bucket, source_key)
        )
        self._client.remove_object(self._bucket, source_key)

    def exists(self, object_key: str) -> bool:
        try:
            self._client.stat_object(self._bucket, object_key)
            return True
        except Exception:  # noqa: BLE001 - SDK 的 S3Error 类型需运行时导入
            return False

    def delete(self, object_key: str) -> bool:
        if not self.exists(object_key):
            return False
        try:
            self._client.remove_object(self._bucket, object_key)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("object_delete_failed", extra={"error": type(exc).__name__})
            return False

    def stat_size(self, object_key: str) -> int:
        info = self._client.stat_object(self._bucket, object_key)
        return int(info.size)

    def last_modified(self, object_key: str) -> datetime | None:
        try:
            info = self._client.stat_object(self._bucket, object_key)
        except Exception:  # noqa: BLE001 - SDK 异常类型需运行时导入
            return None
        stamp = getattr(info, "last_modified", None)
        return stamp if isinstance(stamp, datetime) else None

    def list_keys(self, prefix: str = "") -> Iterator[str]:
        for obj in self._client.list_objects(self._bucket, prefix=prefix, recursive=True):
            name = getattr(obj, "object_name", None)
            if name:
                yield str(name)

    def generate_download_url(self, object_key: str, expires_in: int) -> str:
        from datetime import timedelta

        return str(
            self._client.presigned_get_object(
                self._bucket, object_key, expires=timedelta(seconds=expires_in)
            )
        )


_DRIVERS: dict[str, StorageDriver] = {}


def get_storage_driver() -> StorageDriver:
    """按 `STORAGE_BACKEND` 返回驱动实例；同后端复用同一实例。"""
    backend = get_settings().STORAGE_BACKEND
    driver = _DRIVERS.get(backend)
    if driver is None:
        driver = LocalStorageDriver() if backend == "local" else MinioStorageDriver()
        _DRIVERS[backend] = driver
    return driver


def reset_driver_cache() -> None:
    """测试或配置热更新后清空驱动缓存。"""
    _DRIVERS.clear()


def build_temp_key() -> str:
    """临时对象键：`temp/upload-<uuid>.part`（与 `file-storage.md` §2 一致）。"""
    return f"temp/upload-{uuid.uuid4().hex}.part"


def build_quarantine_key(storage_name: str) -> str:
    """隔离区对象键：`quarantine/<scan-id>/<storage_name>`。"""
    return f"quarantine/{uuid.uuid4().hex}/{Path(storage_name).name}"

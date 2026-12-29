"""统一错误码与业务异常。

所有对外错误都通过 BusinessError 抛出，由异常处理中间件转成统一响应包，
禁止在 API 层直接返回裸 dict 错误。
"""

from __future__ import annotations

from enum import IntEnum
from typing import Any

from fastapi import status


class ErrorCode(IntEnum):
    """业务错误码。HTTP 状态码决定分段，业务码给出具体原因。"""

    SUCCESS = 0

    # 400 参数与业务状态
    BAD_REQUEST = 40000
    INVALID_PARAMETER = 40001
    INVALID_FILE_NAME = 40002
    RESOURCE_DISABLED = 40003
    ACADEMIC_YEAR_NOT_FOUND = 40004

    # 401 认证
    UNAUTHORIZED = 40100
    INVALID_CREDENTIALS = 40101
    TOKEN_EXPIRED = 40102
    TOKEN_REVOKED = 40103
    ACCOUNT_DISABLED = 40104
    LOGIN_LOCKED = 40105
    SESSION_REPLACED = 40106

    # 403 权限与数据范围
    FORBIDDEN = 40300
    PERMISSION_DENIED = 40301
    DATA_SCOPE_DENIED = 40302
    CSRF_FAILED = 40303

    # 404 资源
    NOT_FOUND = 40400
    USER_NOT_FOUND = 40401
    ARCHIVE_NOT_FOUND = 40402
    CATEGORY_NOT_FOUND = 40403
    VERSION_NOT_FOUND = 40404

    # 409 冲突
    CONFLICT = 40900
    DUPLICATE_KEY = 40901
    VERSION_CONFLICT = 40910
    TASK_ITEM_HAS_ARCHIVES = 40902

    # 410 文件错误
    FILE_TOO_LARGE = 41001
    FILE_TYPE_NOT_ALLOWED = 41002
    FILE_MIME_MISMATCH = 41003
    FILE_HEADER_INVALID = 41004
    FILE_NOT_FOUND = 41005
    FILE_STORAGE_ERROR = 41006
    FILE_HASH_MISMATCH = 41007
    FILE_CONVERSION_FAILED = 41008
    PREVIEW_TICKET_INVALID_OR_EXPIRED = 41009
    PREVIEW_TOO_MANY_PAGES = 41010

    # 422 校验
    VALIDATION_ERROR = 42200

    # 500 服务端
    INTERNAL_ERROR = 50000
    DEPENDENCY_UNAVAILABLE = 50001


class BusinessError(Exception):
    """业务异常：携带错误码、HTTP 状态码与可选详情。"""

    def __init__(
        self,
        code: ErrorCode | int,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = message
        self.status_code = status_code
        self.data = data

    def __repr__(self) -> str:  # pragma: no cover - 调试用途
        return (
            f"BusinessError(code={self.code}, "
            f"status={self.status_code}, message={self.message!r})"
        )


def bad_request(
    message: str = "请求参数错误",
    code: ErrorCode = ErrorCode.BAD_REQUEST,
) -> BusinessError:
    return BusinessError(code, message, status.HTTP_400_BAD_REQUEST)


def unauthorized(
    message: str = "未认证或令牌无效",
    code: ErrorCode = ErrorCode.UNAUTHORIZED,
) -> BusinessError:
    return BusinessError(code, message, status.HTTP_401_UNAUTHORIZED)


def forbidden(message: str = "无权限访问", code: ErrorCode = ErrorCode.FORBIDDEN) -> BusinessError:
    return BusinessError(code, message, status.HTTP_403_FORBIDDEN)


def not_found(message: str = "资源不存在", code: ErrorCode = ErrorCode.NOT_FOUND) -> BusinessError:
    return BusinessError(code, message, status.HTTP_404_NOT_FOUND)


def conflict(message: str = "资源冲突", code: ErrorCode = ErrorCode.CONFLICT) -> BusinessError:
    return BusinessError(code, message, status.HTTP_409_CONFLICT)


def file_error(code: ErrorCode, message: str) -> BusinessError:
    return BusinessError(code, message, status.HTTP_400_BAD_REQUEST)


def internal_error(message: str = "服务内部错误") -> BusinessError:
    return BusinessError(ErrorCode.INTERNAL_ERROR, message, status.HTTP_500_INTERNAL_SERVER_ERROR)


def is_unique_violation(exc: BaseException) -> bool:
    """是否唯一键冲突（`23505`）。

    驱动属性名不同：psycopg2 用 `pgcode`，本项目使用的 asyncpg 用 `sqlstate`
    （实测 `asyncpg.exceptions.UniqueViolationError.sqlstate == "23505"` 且**没有** `pgcode`），
    两个都取一次，避免只在某一种驱动下生效。
    """
    orig = getattr(exc, "orig", None) or exc
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    return code == "23505"


def safe_failure_text(exc: BaseException, *, subject: str = "操作") -> str:
    """把**内部异常**转成可对外的安全文案（绝不回显驱动 / SQL 原文）。

    Phase 62：`pdf_error` / `archive_error` 这类「尽力而为」的失败原因曾直接落
    `str(exc)`，把 SQLAlchemy/asyncpg 原文（含 SQL 与绑定参数）带回前端，绕开了全局脱敏。
    业务异常（文案由本仓库撰写）保留原文；其余按类型给固定人话。
    """
    if isinstance(exc, BusinessError) and exc.message:
        return exc.message
    if is_unique_violation(exc):
        return f"{subject}编号冲突，系统已自动重试；若仍失败请刷新后重试"
    return f"{subject}生成失败，请稍后重试或联系管理员"

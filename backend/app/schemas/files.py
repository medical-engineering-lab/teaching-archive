"""文件转换状态 schema（Phase 10）。"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel

from app.models.enums import ConversionStatus


class ConversionStatusRead(BaseModel):
    """转换状态与错误摘要。不含服务器路径与内部堆栈。"""

    file_id: int
    archive_id: int | None = None
    file_kind: str
    file_type: str
    conversion_status: ConversionStatus
    conversion_error: str | None = None
    error_code: int | None = None
    attempt: int = 0
    started_at: dt.datetime | None = None
    next_retry_at: dt.datetime | None = None
    pdf_file_id: int | None = None
    pages: int | None = None
    preview_available: bool = False
    retry_allowed: bool = False
    max_retries: int = 0


class ConversionRetryResult(BaseModel):
    """手动重试结果。"""

    file_id: int
    queued: bool
    conversion_status: ConversionStatus
    message: str

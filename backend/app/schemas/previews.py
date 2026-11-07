"""预览与打印 schema（Phase 11）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import ConversionStatus


class PreviewTicketRead(BaseModel):
    """预览/打印票据响应。

    Office 原文件尚未转换完成时不签发票据：`pending=True`，`ticket=None`。
    """

    ticket: str | None = None
    content_url: str | None = None
    expires_in: int = 0
    file_type: str | None = None
    conversion_status: ConversionStatus | None = None
    pending: bool = False
    message: str | None = None


class PrintTicketRead(BaseModel):
    """打印票据响应：打印审计已落库并附带票据。"""

    ticket: str | None = None
    content_url: str | None = None
    expires_in: int = 0
    file_type: str | None = None
    logged: bool = False
    message: str | None = None


class BatchDownloadItem(BaseModel):
    """批量下载逐条鉴权结果。"""

    archive_id: int
    archive_no: str | None = None
    status: str  # included | skipped
    reason: str | None = None


class BatchDownloadRequest(BaseModel):
    """批量下载请求体。"""

    archive_ids: list[int] = Field(min_length=1, max_length=100)


class BatchDownloadResult(BaseModel):
    """批量下载结果（ZIP 二进制随响应体返回，本模型用于审计与响应头元数据）。"""

    included: int = 0
    skipped: int = 0
    file_name: str = "archives.zip"
    total_size: int = 0
    items: list[BatchDownloadItem] = Field(default_factory=list)

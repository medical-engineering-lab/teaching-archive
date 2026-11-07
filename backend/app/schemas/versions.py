"""档案版本 schema（Phase 9）。"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from app.schemas.archives import DuplicateHint


class VersionRead(BaseModel):
    """版本列表行。"""

    id: int
    archive_id: int
    version_no: int
    file_name: str
    file_size: int
    file_type: str
    md5: str
    uploader_id: int
    uploader_name: str | None = None
    conversion_status: str | None = None
    pdf_file_id: int | None = None
    is_current: bool = False
    remark: str | None = None
    created_at: dt.datetime


class VersionDetail(VersionRead):
    """版本详情：附带所属档案摘要。"""

    archive_no: str | None = None
    archive_name: str | None = None
    sha256: str | None = None


class VersionCreated(BaseModel):
    """上传新版本返回体。"""

    archive_id: int
    version_id: int
    file_id: int
    version_no: int
    conversion_status: str
    conversion_queued: bool = False
    task_recalculated: bool = False
    duplicate_hint: DuplicateHint | None = None


class VersionListResult(BaseModel):
    """版本列表结果。`total` 与 `items` 同步返回，便于前端直接渲染。"""

    archive_id: int
    current_version_id: int | None = None
    items: list[VersionRead] = Field(default_factory=list)
    total: int = 0

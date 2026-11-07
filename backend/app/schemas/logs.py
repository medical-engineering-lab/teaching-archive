"""审计日志 schema（Phase 13）。

响应字段与 `operation_log` / `sys_login_log` 列一一对应；`detail` 经读侧
兜底脱敏（`log_service.sanitize_detail`）后返回。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel


class OperationLogRead(BaseModel):
    """操作日志条目（列表用，不含 detail）。"""

    id: int
    user_id: int | None = None
    username: str
    module: str
    operation_type: str
    target_type: str | None = None
    target_id: int | None = None
    target_name: str | None = None
    request_ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    result: str
    duration_ms: int | None = None
    created_at: dt.datetime


class OperationLogDetail(OperationLogRead):
    """日志详情：含脱敏后的变更摘要。"""

    detail: dict[str, Any] | None = None


class LoginLogRead(BaseModel):
    """登录日志条目。"""

    id: int
    user_id: int | None = None
    username: str
    event_type: str
    result: str
    failure_reason: str | None = None
    request_ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    created_at: dt.datetime


class LogExportResult(BaseModel):
    """导出结果摘要（实际文件由 StreamingResponse 返回 xlsx）。"""

    operation_rows: int
    login_rows: int
    truncated: bool = False

"""审计日志查询与导出服务（Phase 13）。

职责边界：
- 只读查询面：日志由各业务服务在事务内写入（`audit_repository`），
  本服务不提供任何修改/删除能力（保留策略随 Phase 14 运维处理）。
- 脱敏：写入期已由各服务控制（不含密码/令牌/绝对路径），本服务在
  **读侧再做兜底过滤**（Q22）——`detail` 中疑似敏感键一律剥离，
  防御未来写入方遗漏。
- 权限：`log:view`（超管/学院/教研室管理员）查询；`log:export`（仅超管）导出。
  日志不做行级数据范围过滤（Q22）。
"""

from __future__ import annotations

import datetime as dt
import json
from io import BytesIO
from typing import Any

from fastapi import status as status_module
from openpyxl import Workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessError, ErrorCode, bad_request, not_found
from app.models.log import OperationLog
from app.models.user import LoginLog
from app.repositories import log_repository
from app.schemas.logs import LoginLogRead, OperationLogDetail, OperationLogRead

# 读侧兜底脱敏：detail 中命中这些键名（不区分大小写、含子串）即整体剥离。
# token 覆盖 access_token/refresh_token；secret 覆盖 client_secret；
# credential 覆盖 credential/credentials；cookie 覆盖 cookie/set-cookie。
SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "passwd",
    "token",
    "secret",
    "authorization",
    "credential",
    "cookie",
)

EXPORT_ROW_LIMIT = log_repository.EXPORT_ROW_LIMIT
# 导出边界（Q22 确认版）：行数上限 400；生成耗时与产物大小双保护
EXPORT_TIMEOUT_SECONDS = 30
EXPORT_MAX_BYTES = 20 * 1024 * 1024


def sanitize_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    """读侧兜底脱敏（纯函数）。

    剥离任何键名包含敏感片段的条目；嵌套 dict 递归处理，列表内 dict 同样处理。
    """
    if detail is None:
        return None

    def _clean(value: Any) -> Any:
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            lowered = {str(k).lower(): k for k in value}
            for raw_key, original_key in lowered.items():
                if any(fragment in raw_key for fragment in SENSITIVE_KEY_FRAGMENTS):
                    continue
                cleaned[original_key] = _clean(value[original_key])
            return cleaned
        if isinstance(value, list):
            return [_clean(item) for item in value]
        return value

    cleaned_root = _clean(detail)
    return cleaned_root if isinstance(cleaned_root, dict) else None


def _validate_time_range(
    start_time: dt.datetime | None, end_time: dt.datetime | None
) -> None:
    if start_time is not None and end_time is not None and start_time > end_time:
        raise bad_request("开始时间不能晚于结束时间", ErrorCode.VALIDATION_ERROR)


def _operation_filters(
    *,
    username: str | None,
    module: str | None,
    operation_type: str | None,
    target_type: str | None,
    target_id: int | None,
    result: str | None,
    start_time: dt.datetime | None,
    end_time: dt.datetime | None,
    request_id: str | None,
) -> log_repository.OperationFilters:
    return {
        "username": username,
        "module": module,
        "operation_type": operation_type,
        "target_type": target_type,
        "target_id": target_id,
        "result": result,
        "start_time": start_time,
        "end_time": end_time,
        "request_id": request_id,
    }


def _login_filters(
    *,
    username: str | None,
    event_type: str | None,
    result: str | None,
    start_time: dt.datetime | None,
    end_time: dt.datetime | None,
) -> log_repository.LoginFilters:
    return {
        "username": username,
        "event_type": event_type,
        "result": result,
        "start_time": start_time,
        "end_time": end_time,
    }


def _operation_row(log: OperationLog) -> dict[str, Any]:
    return OperationLogRead.model_validate(log, from_attributes=True).model_dump(mode="json")


def _login_row(log: LoginLog) -> dict[str, Any]:
    return LoginLogRead.model_validate(log, from_attributes=True).model_dump(mode="json")


async def list_operation_logs(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
    username: str | None = None,
    module: str | None = None,
    operation_type: str | None = None,
    target_type: str | None = None,
    target_id: int | None = None,
    result: str | None = None,
    start_time: dt.datetime | None = None,
    end_time: dt.datetime | None = None,
    request_id: str | None = None,
    sort_by: str = "id",
    sort_order: str = "desc",
) -> tuple[list[dict[str, Any]], int]:
    _validate_time_range(start_time, end_time)
    filters = _operation_filters(
        username=username,
        module=module,
        operation_type=operation_type,
        target_type=target_type,
        target_id=target_id,
        result=result,
        start_time=start_time,
        end_time=end_time,
        request_id=request_id,
    )
    total = await log_repository.count_operations(session, filters)
    logs = await log_repository.search_operations(
        session, filters, page=page, page_size=page_size, sort_by=sort_by, sort_order=sort_order
    )
    return [_operation_row(log) for log in logs], total


async def get_operation_log_detail(
    session: AsyncSession, *, log_id: int
) -> dict[str, Any]:
    log = await log_repository.get_operation_log(session, log_id)
    if log is None:
        raise not_found("日志不存在", ErrorCode.NOT_FOUND)
    detail_model = OperationLogDetail.model_validate(log, from_attributes=True)
    data = detail_model.model_dump(mode="json")
    data["detail"] = sanitize_detail(detail_model.detail)
    return data


async def list_login_logs(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
    username: str | None = None,
    event_type: str | None = None,
    result: str | None = None,
    start_time: dt.datetime | None = None,
    end_time: dt.datetime | None = None,
    sort_by: str = "id",
    sort_order: str = "desc",
) -> tuple[list[dict[str, Any]], int]:
    _validate_time_range(start_time, end_time)
    filters = _login_filters(
        username=username,
        event_type=event_type,
        result=result,
        start_time=start_time,
        end_time=end_time,
    )
    total = await log_repository.count_logins(session, filters)
    logs = await log_repository.search_logins(
        session, filters, page=page, page_size=page_size, sort_by=sort_by, sort_order=sort_order
    )
    return [_login_row(log) for log in logs], total


async def export_logs(
    session: AsyncSession,
    *,
    operation_filters: log_repository.OperationFilters,
    login_filters: log_repository.LoginFilters,
) -> tuple[bytes, int, int]:
    """导出双 sheet xlsx（操作日志 + 登录日志）。

    边界（Q22 确认版）：
    - 超过 `EXPORT_ROW_LIMIT` 行 → 400 提示收窄条件；
    - 生成超过 `EXPORT_TIMEOUT_SECONDS` → 400/500 明确失败，不悬挂；
    - 产物超过 `EXPORT_MAX_BYTES` → 拒绝返回；
    - 操作日志「详情」列使用与查询接口**同一个** `sanitize_detail` 脱敏，
      不允许出现「页面已脱敏、Excel 泄露原文」。
    """
    _validate_time_range(
        operation_filters.get("start_time"), operation_filters.get("end_time")
    )
    _validate_time_range(login_filters.get("start_time"), login_filters.get("end_time"))

    operation_total = await log_repository.count_operations(session, operation_filters)
    login_total = await log_repository.count_logins(session, login_filters)
    if operation_total > EXPORT_ROW_LIMIT or login_total > EXPORT_ROW_LIMIT:
        raise BusinessError(
            ErrorCode.VALIDATION_ERROR,
            f"导出数据量超过上限 {EXPORT_ROW_LIMIT} 行，请收窄时间或过滤条件",
            status_code=status_module.HTTP_400_BAD_REQUEST,
        )

    started_at = dt.datetime.now(tz=dt.UTC)

    def _ensure_deadline() -> None:
        elapsed = (dt.datetime.now(tz=dt.UTC) - started_at).total_seconds()
        if elapsed > EXPORT_TIMEOUT_SECONDS:
            raise BusinessError(
                ErrorCode.INTERNAL_ERROR,
                f"日志导出超时（>{EXPORT_TIMEOUT_SECONDS}s），请收窄时间或过滤条件",
                status_code=status_module.HTTP_400_BAD_REQUEST,
            )

    operations = await log_repository.fetch_operations_for_export(session, operation_filters)
    _ensure_deadline()
    logins = await log_repository.fetch_logins_for_export(session, login_filters)
    _ensure_deadline()

    workbook = Workbook()
    operation_sheet = workbook.active
    assert operation_sheet is not None
    operation_sheet.title = "操作日志"
    operation_sheet.append(
        ["ID", "用户", "模块", "动作", "目标类型", "目标ID", "目标名称", "结果", "IP", "请求ID", "耗时(ms)", "详情", "时间"]
    )
    for log in operations:
        sanitized = sanitize_detail(log.detail)
        operation_sheet.append(
            [
                log.id,
                log.username,
                log.module,
                log.operation_type,
                log.target_type or "",
                log.target_id if log.target_id is not None else "",
                log.target_name or "",
                log.result,
                log.request_ip or "",
                log.request_id or "",
                log.duration_ms if log.duration_ms is not None else "",
                _json_for_cell(sanitized),
                log.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )
    _ensure_deadline()

    login_sheet = workbook.create_sheet("登录日志")
    login_sheet.append(
        ["ID", "用户", "事件", "结果", "失败原因", "IP", "请求ID", "时间"]
    )
    for entry in logins:
        login_sheet.append(
            [
                entry.id,
                entry.username,
                entry.event_type,
                entry.result,
                entry.failure_reason or "",
                entry.request_ip or "",
                entry.request_id or "",
                entry.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )
    _ensure_deadline()

    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    _ensure_deadline()
    if len(content) > EXPORT_MAX_BYTES:
        raise BusinessError(
            ErrorCode.INTERNAL_ERROR,
            "导出文件超过大小上限，请收窄时间或过滤条件",
            status_code=status_module.HTTP_400_BAD_REQUEST,
        )
    return content, operation_total, login_total


def _json_for_cell(value: dict[str, Any] | None) -> str:
    """detail 序列化为 xlsx 单元格文本；空值为空串。"""
    if not value:
        return ""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "EXPORT_MAX_BYTES",
    "EXPORT_ROW_LIMIT",
    "EXPORT_TIMEOUT_SECONDS",
    "SENSITIVE_KEY_FRAGMENTS",
    "export_logs",
    "get_operation_log_detail",
    "list_login_logs",
    "list_operation_logs",
    "sanitize_detail",
]

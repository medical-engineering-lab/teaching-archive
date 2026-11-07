"""操作审计仓储：写入不可变操作日志。

日志只保存脱敏后的变更摘要（字段名与关键值），禁止写入密码、令牌或文件绝对路径。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import request_id_var
from app.models.enums import OperationType, ResultType
from app.models.log import OperationLog


async def create_operation_log(
    session: AsyncSession,
    *,
    user_id: int | None,
    username: str,
    module: str,
    operation_type: OperationType | str,
    target_type: str | None = None,
    target_id: int | None = None,
    target_name: str | None = None,
    result: ResultType | str = ResultType.SUCCESS,
    detail: dict[str, Any] | None = None,
    request_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """追加一条操作日志；由调用方所在事务统一提交。"""
    log = OperationLog(
        user_id=user_id,
        username=username,
        module=module,
        operation_type=str(operation_type),
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        result=str(result),
        detail=detail,
        request_ip=request_ip,
        user_agent=user_agent,
        request_id=request_id_var.get() or None,
    )
    session.add(log)
    await session.flush()

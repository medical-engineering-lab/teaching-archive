"""身份仓储：主体加载、刷新令牌生命周期与登录审计。

只负责持久化与查询，不做权限决策；权限与数据范围解析由 core.auth 完成。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.auth import Principal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode, unauthorized
from app.core.logging import get_logger, request_id_var
from app.models.enums import LoginEventType, ResultType
from app.models.user import LoginLog, RefreshToken, User

logger = get_logger(__name__)

_SUPER_ROLE = "SUPER_ADMIN"


def _password_version(user: User) -> int:
    """密码版本：password_changed_at 的 epoch 秒；未设置时为 0。"""
    if user.password_changed_at is None:
        return 0
    return int(user.password_changed_at.timestamp())


async def get_active_user_by_username(
    session: AsyncSession, username: str
) -> User | None:
    """按用户名加载启用且未删除的用户（含角色与权限）。"""
    stmt = select(User).where(
        User.username == username,
        User.deleted_at.is_(None),
        User.status == 1,
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_user_with_roles_permissions(
    session: AsyncSession, user_id: int
) -> User | None:
    """按 id 加载用户（含角色与权限），用于令牌刷新与主体解析。"""
    stmt = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def load_principal(
    session: AsyncSession, user_id: int, password_version: int
) -> "Principal":
    """加载并解析主体；校验账号状态与令牌密码版本，失败抛出 401。"""
    from app.core.auth import build_principal

    user = await get_user_with_roles_permissions(session, user_id)
    if user is None:
        raise unauthorized("账号不存在或已被删除")
    if user.status != 1:
        raise unauthorized("账号已被禁用", ErrorCode.ACCOUNT_DISABLED)
    if _password_version(user) != password_version:
        raise unauthorized("登录状态已失效，请重新登录", ErrorCode.TOKEN_REVOKED)
    return build_principal(user)


async def create_refresh_token(
    session: AsyncSession,
    *,
    user_id: int,
    token_hash: str,
    expires_at: datetime,
    device_id: str | None,
    request_ip: str | None,
    user_agent: str | None,
) -> RefreshToken:
    """持久化刷新令牌（仅哈希）。"""
    record = RefreshToken(
        user_id=user_id,
        jti=uuid.uuid4(),
        token_hash=token_hash,
        device_id=device_id,
        expires_at=expires_at,
        revoked_at=None,
        request_ip=request_ip,
        user_agent=user_agent,
    )
    session.add(record)
    await session.flush()
    return record


async def get_valid_refresh_token(
    session: AsyncSession, token_hash: str
) -> RefreshToken | None:
    """按哈希取未撤销且未过期的刷新令牌。"""
    now = datetime.now(tz=UTC)
    stmt = select(RefreshToken).where(
        RefreshToken.token_hash == token_hash,
        RefreshToken.revoked_at.is_(None),
        RefreshToken.expires_at > now,
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def revoke_refresh_token(
    session: AsyncSession, record: RefreshToken, *, replaced_by_id: int | None = None
) -> None:
    """撤销单个刷新令牌（支持轮换标记）。"""
    now = datetime.now(tz=UTC)
    record.revoked_at = now
    if replaced_by_id is not None:
        record.replaced_by_id = replaced_by_id
    await session.flush()


async def revoke_all_user_refresh_tokens(
    session: AsyncSession, user_id: int, except_jti: str | None = None
) -> int:
    """撤销用户全部刷新令牌（改密时强制重新登录）。返回撤销数量。"""
    now = datetime.now(tz=UTC)
    stmt = select(RefreshToken).where(
        RefreshToken.user_id == user_id,
        RefreshToken.revoked_at.is_(None),
    )
    result = await session.execute(stmt)
    records = result.scalars().all()
    count = 0
    for record in records:
        if except_jti is not None and str(record.jti) == str(except_jti):
            continue
        record.revoked_at = now
        count += 1
    await session.flush()
    return count


async def create_login_log(
    session: AsyncSession,
    *,
    event_type: LoginEventType | str,
    result: ResultType | str,
    username: str,
    user_id: int | None = None,
    failure_reason: str | None = None,
    request_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """写入登录/刷新/退出审计；失败日志可能没有 user_id。"""
    log = LoginLog(
        user_id=user_id,
        username=username,
        event_type=str(event_type),
        result=str(result),
        failure_reason=failure_reason,
        request_ip=request_ip,
        user_agent=user_agent,
        request_id=request_id_var.get(),
    )
    session.add(log)
    await session.flush()


async def count_recent_login_failures(
    session: AsyncSession, *, username: str, since: datetime
) -> int:
    """统计锁定窗口内某用户名的失败登录次数。"""
    stmt = (
        select(func.count())
        .select_from(LoginLog)
        .where(
            LoginLog.username == username,
            LoginLog.event_type == str(LoginEventType.LOGIN),
            LoginLog.result == str(ResultType.FAILED),
            LoginLog.created_at >= since,
        )
    )
    return int(await session.scalar(stmt) or 0)

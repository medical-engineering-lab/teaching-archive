"""认证服务：登录、刷新轮换、退出与改密。

严格事务边界：令牌行与登录日志在数据库事务内持久化，提交后由依赖关闭会话。
禁止在 Service 内直接返回明文密码或令牌原始密钥以外的敏感信息。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, build_principal
from app.core.config import get_settings
from app.core.errors import ErrorCode, bad_request, unauthorized
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    generate_csrf_token,
    generate_refresh_secret,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.enums import LoginEventType, ResultType
from app.repositories import identity_repository as repo
from app.services import system_config_service
from app.core.session_store import (
    current_session,
    bind_refresh_jti,
    bind_session,
    clear_refresh_jti,
    clear_session,
    new_session_id,
    session_of_refresh,
    touch_session,
)

logger = get_logger(__name__)


@dataclass
class LoginResult:
    access_token: str
    expires_in: int
    token_type: str
    principal: Principal
    refresh_secret: str
    csrf_token: str


@dataclass
class RefreshResult:
    access_token: str
    expires_in: int
    token_type: str
    refresh_secret: str
    csrf_token: str


def _now() -> datetime:
    return datetime.now(tz=UTC)


async def authenticate(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    request_scope: dict,
    device_id: str | None = None,
) -> LoginResult:
    """用户名密码登录：校验后签发 Access 与可轮换 Refresh 令牌。"""
    settings = get_settings()
    ip = request_scope.get("request_ip")
    ua = request_scope.get("user_agent")

    user = await repo.get_active_user_by_username(session, username)
    if user is not None:
        failure_limit, lock_seconds = await system_config_service.login_policy(session)
        recent_failures = await repo.count_recent_login_failures(
            session,
            username=username,
            since=_now() - timedelta(seconds=lock_seconds),
        )
        if recent_failures >= failure_limit:
            await repo.create_login_log(
                session,
                event_type=LoginEventType.LOGIN,
                result=ResultType.FAILED,
                username=username,
                user_id=user.id,
                failure_reason="LOGIN_LOCKED",
                request_ip=ip,
                user_agent=ua,
            )
            minutes = max(1, lock_seconds // 60)
            raise unauthorized(
                f"登录失败次数过多，请约 {minutes} 分钟后再试",
                ErrorCode.LOGIN_LOCKED,
            )
    if user is None or not verify_password(password, user.password_hash):
        await repo.create_login_log(
            session,
            event_type=LoginEventType.LOGIN,
            result=ResultType.FAILED,
            username=username,
            failure_reason="INVALID_CREDENTIALS",
            request_ip=ip,
            user_agent=ua,
        )
        raise unauthorized("用户名或密码错误", ErrorCode.INVALID_CREDENTIALS)

    principal = build_principal(user)

    # 单点登录：新登录先撤销该用户全部旧会话，再登记新的 sid。
    # 旧 Access Token 因 sid 与 Redis 当前值不符立即失效（旧 Refresh 也已撤销）。
    await repo.revoke_all_user_refresh_tokens(session, user.id)
    await clear_session(user.id)

    session_id = new_session_id()
    session_ttl = settings.REFRESH_TOKEN_EXPIRE + 86400

    secret = generate_refresh_secret()
    expires_at = _now() + timedelta(seconds=settings.REFRESH_TOKEN_EXPIRE)
    record = await repo.create_refresh_token(
        session,
        user_id=user.id,
        token_hash=hash_refresh_token(secret),
        expires_at=expires_at,
        device_id=device_id,
        request_ip=ip,
        user_agent=ua,
    )
    access_token = create_access_token(
        user_id=user.id,
        password_version=principal.password_version,
        session_id=session_id,
    )
    await bind_session(
        user_id=user.id,
        session_id=session_id,
        refresh_jti=str(record.jti),
        ttl=session_ttl,
    )
    user.last_login_at = _now()
    await session.flush()

    await repo.create_login_log(
        session,
        event_type=LoginEventType.LOGIN,
        result=ResultType.SUCCESS,
        username=username,
        user_id=user.id,
        request_ip=ip,
        user_agent=ua,
    )

    return LoginResult(
        access_token=access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE,
        token_type="bearer",
        principal=principal,
        refresh_secret=secret,
        csrf_token=generate_csrf_token(),
    )


async def refresh(
    session: AsyncSession,
    *,
    refresh_secret: str,
    request_scope: dict,
    device_id: str | None = None,
) -> RefreshResult:
    """轮换 Refresh 令牌并签发新 Access 令牌；旧令牌标记撤销，防止重放。"""
    settings = get_settings()
    ip = request_scope.get("request_ip")
    ua = request_scope.get("user_agent")

    record = await repo.get_valid_refresh_token(session, hash_refresh_token(refresh_secret))
    if record is None:
        await repo.create_login_log(
            session,
            event_type=LoginEventType.REFRESH,
            result=ResultType.FAILED,
            username="-",
            failure_reason="INVALID_REFRESH_TOKEN",
            request_ip=ip,
            user_agent=ua,
        )
        raise unauthorized("刷新令牌无效或已失效", ErrorCode.TOKEN_REVOKED)

    user = await repo.get_user_with_roles_permissions(session, record.user_id)
    if user is None or user.status != 1 or user.deleted_at is not None:
        await repo.revoke_refresh_token(session, record)
        raise unauthorized("账号不可用", ErrorCode.ACCOUNT_DISABLED)

    # 单点登录：Refresh 也必须属于当前会话，否则被新登录挤掉的旧终端
    # 不能靠 Cookie 悄悄续命。轮换时沿用同一个 sid，避免同终端多标签页互相踢。
    session_id = await session_of_refresh(str(record.jti))
    active = await current_session(user.id)
    if session_id and active and active != session_id:
        raise unauthorized("该账号已在其他终端登录，请重新登录", ErrorCode.SESSION_REPLACED)
    session_ttl = settings.REFRESH_TOKEN_EXPIRE + 86400
    if not session_id:
        session_id = new_session_id()  # 上线前的旧 Refresh：本次轮换后纳入单点管理

    principal = build_principal(user)
    access_token = create_access_token(
        user_id=user.id,
        password_version=principal.password_version,
        session_id=session_id,
    )

    new_secret = generate_refresh_secret()
    new_expires = _now() + timedelta(seconds=settings.REFRESH_TOKEN_EXPIRE)
    new_record = await repo.create_refresh_token(
        session,
        user_id=user.id,
        token_hash=hash_refresh_token(new_secret),
        expires_at=new_expires,
        device_id=device_id,
        request_ip=ip,
        user_agent=ua,
    )
    await repo.revoke_refresh_token(session, record, replaced_by_id=new_record.id)
    await session.flush()
    await bind_refresh_jti(
        refresh_jti=str(new_record.jti), session_id=session_id, ttl=session_ttl
    )
    await touch_session(user_id=user.id, session_id=session_id, ttl=session_ttl)
    await clear_refresh_jti(str(record.jti))

    await repo.create_login_log(
        session,
        event_type=LoginEventType.REFRESH,
        result=ResultType.SUCCESS,
        username=user.username,
        user_id=user.id,
        request_ip=ip,
        user_agent=ua,
    )

    return RefreshResult(
        access_token=access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE,
        token_type="bearer",
        refresh_secret=new_secret,
        csrf_token=generate_csrf_token(),
    )


async def logout(
    session: AsyncSession,
    *,
    refresh_secret: str,
    request_scope: dict,
) -> None:
    """撤销当前 Refresh 令牌并记录退出。"""
    ip = request_scope.get("request_ip")
    ua = request_scope.get("user_agent")
    record = await repo.get_valid_refresh_token(session, hash_refresh_token(refresh_secret))
    username = "-"
    user_id = None
    if record is not None:
        await repo.revoke_refresh_token(session, record)
        session_id = await session_of_refresh(str(record.jti))
        await clear_refresh_jti(str(record.jti))
        # 只清「本终端」的会话：若账号已被新登录挤掉，不要误清新会话。
        if session_id and await current_session(record.user_id) == session_id:
            await clear_session(record.user_id)
        user = await repo.get_user_with_roles_permissions(session, record.user_id)
        if user is not None:
            username = user.username
            user_id = user.id
    await session.flush()
    await repo.create_login_log(
        session,
        event_type=LoginEventType.LOGOUT,
        result=ResultType.SUCCESS,
        username=username,
        user_id=user_id,
        request_ip=ip,
        user_agent=ua,
    )


async def change_password(
    session: AsyncSession,
    *,
    principal: Principal,
    old_password: str,
    new_password: str,
) -> None:
    """修改本人密码：校验旧密码后重哈希，并撤销全部会话强制重新登录。"""
    min_length = await system_config_service.password_min_length(session)
    if not new_password or len(new_password) < min_length:
        raise bad_request(
            f"新密码长度不能少于 {min_length} 位", ErrorCode.INVALID_PARAMETER
        )
    if old_password == new_password:
        raise bad_request("新密码不能与旧密码相同", ErrorCode.INVALID_PARAMETER)

    user = await repo.get_user_with_roles_permissions(session, principal.user_id)
    if user is None:
        raise unauthorized("账号不存在")
    if not verify_password(old_password, user.password_hash):
        raise unauthorized("旧密码错误", ErrorCode.INVALID_CREDENTIALS)

    user.password_hash = hash_password(new_password)
    user.password_changed_at = _now()
    # 本人已完成修改，清除“强制修改”标记。
    user.must_change_password = False
    await session.flush()

    # 撤销全部刷新令牌：旧 Access 令牌因密码版本不符也将被拒绝。
    revoked = await repo.revoke_all_user_refresh_tokens(session, principal.user_id)
    await clear_session(principal.user_id)
    logger.info(
        "password_changed",
        extra={"user_id": principal.user_id, "revoked_sessions": revoked},
    )

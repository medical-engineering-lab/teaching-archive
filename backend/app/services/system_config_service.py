"""系统配置管理服务（Phase 15 收尾，api.md §2.14）。

边界（Q24）：
- 只允许修改 `bootstrap_data.SYSTEM_CONFIGS` 已声明的键——**密钥、连接串、
  对象存储凭据一律走环境变量，禁止进入配置表**（黑名单由「未知键拒绝」实现）。
- 值类型按种子声明的 `value_type` 校验（int/bool/string/array/json）。
- 批量更新在同一事务内全部成功才提交；每次变更审计 `CONFIG_CHANGE`，
  detail 记录旧值与新值（配置值本身非敏感，可留痕）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.bootstrap_data import SYSTEM_CONFIGS
from app.core.errors import bad_request, not_found
from app.core.errors import ErrorCode
from app.models.enums import ConfigValueType, OperationType
from app.repositories import audit_repository, system_config_repository
from app.schemas.system_configs import (
    ConfigBatchUpdate,
    ConfigUpdateResult,
    SystemConfigRead,
)

MODULE = "system"
TARGET_TYPE = "system_config"

_SEEDS: dict[str, Any] = {seed.config_key: seed for seed in SYSTEM_CONFIGS}

PASSWORD_MIN_LENGTH_KEY = "security.password_min_length"
DEFAULT_PASSWORD_MIN_LENGTH = 10
LOGIN_FAILURE_LIMIT_KEY = "security.login_failure_limit"
LOGIN_LOCK_SECONDS_KEY = "security.login_lock_seconds"
DEFAULT_LOGIN_FAILURE_LIMIT = 5
DEFAULT_LOGIN_LOCK_SECONDS = 900
PAGE_SIZE_DEFAULT_KEY = "system.default_page_size"
PAGE_SIZE_MAX_KEY = "system.max_page_size"
DEFAULT_PAGE_SIZE = 20
DEFAULT_MAX_PAGE_SIZE = 100
BUSINESS_TIMEZONE_KEY = "system.business_timezone"
DEFAULT_BUSINESS_TIMEZONE = "Asia/Shanghai"


def _bounded_int(raw: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


async def password_min_length(session: AsyncSession) -> int:
    """读取运行时密码最小长度；非法配置回退默认值 10，并限制在 1..128。"""
    raw = await system_config_repository.get_effective(session, PASSWORD_MIN_LENGTH_KEY)
    return _bounded_int(raw, DEFAULT_PASSWORD_MIN_LENGTH, minimum=1, maximum=128)


async def login_policy(session: AsyncSession) -> tuple[int, int]:
    """登录失败阈值与锁定时长（秒）。"""
    values = await system_config_repository.get_many(
        session, [LOGIN_FAILURE_LIMIT_KEY, LOGIN_LOCK_SECONDS_KEY]
    )
    limit = _bounded_int(
        values.get(LOGIN_FAILURE_LIMIT_KEY), DEFAULT_LOGIN_FAILURE_LIMIT, minimum=1, maximum=100
    )
    seconds = _bounded_int(
        values.get(LOGIN_LOCK_SECONDS_KEY), DEFAULT_LOGIN_LOCK_SECONDS, minimum=1, maximum=86400
    )
    return limit, seconds


async def page_size_policy(session: AsyncSession) -> tuple[int, int]:
    """列表默认分页大小与分页上限。"""
    values = await system_config_repository.get_many(
        session, [PAGE_SIZE_DEFAULT_KEY, PAGE_SIZE_MAX_KEY]
    )
    maximum = _bounded_int(
        values.get(PAGE_SIZE_MAX_KEY), DEFAULT_MAX_PAGE_SIZE, minimum=1, maximum=500
    )
    default = _bounded_int(
        values.get(PAGE_SIZE_DEFAULT_KEY), DEFAULT_PAGE_SIZE, minimum=1, maximum=maximum
    )
    return default, maximum


async def business_today(session: AsyncSession) -> dt.date:
    """按 system.business_timezone 计算业务日期；非法时区回退 Asia/Shanghai。"""
    return (await business_now(session)).date()


async def business_now(session: AsyncSession) -> dt.datetime:
    """按 system.business_timezone 计算业务时区当前时间；非法时区回退 Asia/Shanghai。

    Phase 72：材料编号 `{工号}-{yyyyMMdd-HHmm}` 与自动提交去重都按业务时区取本地时间。
    """
    raw = await system_config_repository.get_effective(session, BUSINESS_TIMEZONE_KEY)
    timezone_name = str(raw or DEFAULT_BUSINESS_TIMEZONE)
    try:
        timezone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001 - 非法时区配置回退默认值
        timezone = ZoneInfo(DEFAULT_BUSINESS_TIMEZONE)
    return dt.datetime.now(timezone)


def validate_value(value_type: str, value: Any) -> Any:
    """按声明类型校验配置值；返回规范化后的值。"""
    if value_type == ConfigValueType.INT:
        if isinstance(value, bool) or not isinstance(value, int):
            raise bad_request("该配置项要求整数", ErrorCode.INVALID_PARAMETER)
        return value
    if value_type == ConfigValueType.BOOL:
        if not isinstance(value, bool):
            raise bad_request("该配置项要求布尔值", ErrorCode.INVALID_PARAMETER)
        return value
    if value_type == ConfigValueType.STRING:
        if not isinstance(value, str):
            raise bad_request("该配置项要求字符串", ErrorCode.INVALID_PARAMETER)
        return value
    if value_type == ConfigValueType.ARRAY:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise bad_request("该配置项要求字符串数组", ErrorCode.INVALID_PARAMETER)
        return value
    if value_type == ConfigValueType.JSON:
        if not isinstance(value, (dict, list)):
            raise bad_request("该配置项要求 JSON 对象或数组", ErrorCode.INVALID_PARAMETER)
        return value
    raise bad_request("未知的配置值类型", ErrorCode.INVALID_PARAMETER)


async def reset_one(
    session: AsyncSession,
    *,
    principal: Principal,
    config_key: str,
    meta: dict[str, Any],
) -> SystemConfigRead:
    """恢复默认（8.16 体验项 6）：删除配置行，生效值回落到种子默认；写审计。"""
    seed = _SEEDS.get(config_key)
    if seed is None:
        raise not_found("配置项不存在", ErrorCode.NOT_FOUND)
    old_value = await system_config_repository.get_effective(session, config_key)
    await system_config_repository.delete_row(session, key=config_key)
    await _audit(
        session,
        principal,
        config_key=config_key,
        old_value=old_value,
        new_value=seed.value,
        meta={**meta, "action": "reset_default"},
    )
    return SystemConfigRead(
        config_key=seed.config_key,
        value=seed.value,
        default_value=seed.value,
        value_type=str(seed.value_type),
        config_group=str(seed.group),
        description=seed.description,
        is_public=seed.is_public,
        overridden=False,
        updated_at=None,
    )


async def list_configs(session: AsyncSession) -> list[dict[str, Any]]:
    """全部配置项：库中行 + 仅存在于种子的默认项（overridden=False）。"""
    rows = {row.config_key: row for row in await system_config_repository.list_rows(session)}
    result: list[dict[str, Any]] = []
    for seed in SYSTEM_CONFIGS:
        row = rows.get(seed.config_key)
        if row is not None and isinstance(row.config_value, dict) and "value" in row.config_value:
            effective = row.config_value["value"]
            # 8.16 体验修正（假"已覆盖"）：库中行存在但值等于种子默认 → 未覆盖；
            # init_db 会把全部种子写库，行存在本身不代表用户改过。
            overridden = effective != seed.value
            updated_at = row.updated_at if overridden else None
        else:
            effective = seed.value
            overridden = False
            updated_at = None
        result.append(
            SystemConfigRead(
                config_key=seed.config_key,
                value=effective,
                default_value=seed.value,
                value_type=str(seed.value_type),
                config_group=str(seed.group),
                description=seed.description,
                is_public=seed.is_public,
                overridden=overridden,
                updated_at=updated_at,
            ).model_dump(mode="json")
        )
    return result


async def update_one(
    session: AsyncSession,
    *,
    principal: Principal,
    config_key: str,
    value: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    seed = _SEEDS.get(config_key)
    if seed is None:
        raise not_found("配置项不存在", ErrorCode.NOT_FOUND)
    old_value = await system_config_repository.get_effective(session, config_key)
    normalized = validate_value(str(seed.value_type), value)
    row = await system_config_repository.upsert(
        session,
        key=config_key,
        value=normalized,
        value_type=str(seed.value_type),
        updated_by=principal.user_id,
    )
    await _audit(
        session,
        principal,
        config_key=config_key,
        old_value=old_value,
        new_value=normalized,
        meta=meta,
    )
    return SystemConfigRead(
        config_key=config_key,
        value=normalized,
        default_value=seed.value,
        value_type=str(seed.value_type),
        config_group=str(seed.group),
        description=seed.description,
        is_public=seed.is_public,
        overridden=True,
        updated_at=row.updated_at or dt.datetime.now(tz=dt.UTC),
    ).model_dump(mode="json")


async def update_many(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: ConfigBatchUpdate,
    meta: dict[str, Any],
) -> ConfigUpdateResult:
    """事务批量更新：任一键非法即整体拒绝，不产生部分写入。"""
    for item in payload.items:
        if item.config_key not in _SEEDS:
            raise not_found(f"配置项不存在：{item.config_key}", ErrorCode.NOT_FOUND)
    updated: list[str] = []
    for item in payload.items:
        await update_one(session, principal=principal, config_key=item.config_key, value=item.value, meta=meta)
        updated.append(item.config_key)
    return ConfigUpdateResult(updated=updated, count=len(updated))


async def _audit(
    session: AsyncSession,
    principal: Principal,
    *,
    config_key: str,
    old_value: Any,
    new_value: Any,
    meta: dict[str, Any],
) -> None:
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.CONFIG_CHANGE,
        target_type=TARGET_TYPE,
        target_name=config_key,
        detail={"old": old_value, "new": new_value},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


__all__ = [
    "BUSINESS_TIMEZONE_KEY",
    "DEFAULT_BUSINESS_TIMEZONE",
    "DEFAULT_LOGIN_FAILURE_LIMIT",
    "DEFAULT_LOGIN_LOCK_SECONDS",
    "DEFAULT_MAX_PAGE_SIZE",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_PASSWORD_MIN_LENGTH",
    "LOGIN_FAILURE_LIMIT_KEY",
    "LOGIN_LOCK_SECONDS_KEY",
    "PAGE_SIZE_DEFAULT_KEY",
    "PAGE_SIZE_MAX_KEY",
    "PASSWORD_MIN_LENGTH_KEY",
    "business_now",
    "business_today",
    "list_configs",
    "login_policy",
    "page_size_policy",
    "password_min_length",
    "update_many",
    "update_one",
    "validate_value",
]

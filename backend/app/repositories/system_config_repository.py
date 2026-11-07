"""系统配置仓储：键值读取与默认值回退。

`system_config.config_value` 以 `{"value": ...}` 结构保存；读取时优先取库中值，
缺行时回退 `bootstrap_data.SYSTEM_CONFIGS` 的默认值，保证无数据库环境下逻辑可预测。
敏感配置（JWT、数据库、对象存储密钥）禁止走此表。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.bootstrap_data import SYSTEM_CONFIGS
from app.models.system import SystemConfig

_DEFAULTS: dict[str, Any] = {seed.config_key: seed.value for seed in SYSTEM_CONFIGS}


def default_for(key: str) -> Any:
    """返回配置项的初始化默认值；未知键返回 None。"""
    return _DEFAULTS.get(key)


async def get_effective(session: AsyncSession, key: str) -> Any:
    """读取配置：库中值优先，缺失时回退默认值。"""
    stmt = select(SystemConfig.config_value).where(SystemConfig.config_key == key)
    value = await session.scalar(stmt)
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return default_for(key)


async def get_many(session: AsyncSession, keys: list[str]) -> dict[str, Any]:
    """批量读取配置，返回 key -> 生效值。"""
    if not keys:
        return {}
    stmt = select(SystemConfig.config_key, SystemConfig.config_value).where(
        SystemConfig.config_key.in_(keys)
    )
    rows = (await session.execute(stmt)).all()
    resolved: dict[str, Any] = {key: default_for(key) for key in keys}
    for config_key, config_value in rows:
        if isinstance(config_value, dict) and "value" in config_value:
            resolved[config_key] = config_value["value"]
    return resolved


async def list_rows(session: AsyncSession) -> list[SystemConfig]:
    """全部已落库配置行（按分组与键排序）。"""
    stmt = select(SystemConfig).order_by(SystemConfig.config_group, SystemConfig.config_key)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_row(session: AsyncSession, key: str) -> SystemConfig | None:
    result = await session.execute(
        select(SystemConfig).where(SystemConfig.config_key == key)
    )
    return result.scalar_one_or_none()


async def upsert(
    session: AsyncSession,
    *,
    key: str,
    value: Any,
    value_type: str,
    updated_by: int | None,
) -> SystemConfig:
    """写入或更新配置值（`config_value` 统一为 `{"value": ...}` 结构）。"""
    row = await get_row(session, key)
    payload: dict[str, Any] = {"value": value}
    if row is None:
        seed = next((s for s in SYSTEM_CONFIGS if s.config_key == key), None)
        row = SystemConfig(
            config_key=key,
            config_value=payload,
            value_type=value_type,
            config_group=str(seed.group) if seed else "system",
            description=seed.description if seed else None,
            is_public=seed.is_public if seed else False,
            updated_by=updated_by,
        )
        session.add(row)
    else:
        row.config_value = payload
        row.value_type = value_type
        row.updated_by = updated_by
    await session.flush()
    # P0 修复：flush 后 server_default/onupdate 列（updated_at）被标记为过期，
    # 若调用方在同步上下文读取（system_config_service.update_one 构造 SystemConfigRead），
    # 会触发懒加载 IO → MissingGreenlet → 「保存系统配置」500。显式 refresh 放回异步上下文。
    await session.refresh(row)
    return row

async def delete_row(session: AsyncSession, *, key: str) -> bool:
    """删除配置行（恢复默认语义：生效值回落到种子默认）。返回是否删除了行。"""
    result = await session.execute(
        sa_delete(SystemConfig).where(SystemConfig.config_key == key)
    )
    # SQLAlchemy's generic Result type does not expose rowcount, while the
    # DELETE execution result does on supported drivers.  Use getattr so the
    # repository remains compatible with async drivers that omit it.
    return bool(getattr(result, "rowcount", 0) or 0)

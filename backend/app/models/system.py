"""系统配置模型。

敏感配置（数据库、JWT Secret、Redis、对象存储密钥）禁止写入此表，只允许环境变量。
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class SystemConfig(Base, TimestampMixin):
    """键值配置。`config_value` 用 JSONB 保存结构化值。"""

    __tablename__ = "system_config"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    config_key: Mapped[str] = mapped_column(String(100), nullable=False)
    config_value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    value_type: Mapped[str] = mapped_column(String(20), nullable=False, default="string")
    config_group: Mapped[str] = mapped_column(String(50), nullable=False, default="system")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "value_type IN ('string','int','bool','json','array')", name="ck_config_value_type"
        ),
        CheckConstraint(
            "config_group IN ('upload','conversion','archive','security','system','notify')",
            name="ck_config_group",
        ),
        Index("uq_config_key", "config_key", unique=True),
        Index("ix_config_group", "config_group"),
    )

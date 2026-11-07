"""健康检查响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class DependencyStatus(BaseModel):
    """依赖可用性。匿名访问只暴露布尔值，不含连接串或路径。"""

    postgres: bool = False
    redis: bool = False
    storage: bool = False


class HealthOut(BaseModel):
    """健康检查结果。"""

    status: str = Field(description="ready 或 degraded")
    environment: str
    version: str
    time: str
    dependencies: DependencyStatus
    errors: dict[str, str] | None = Field(
        default=None, description="仅 DEBUG 模式返回，避免泄露内部细节"
    )

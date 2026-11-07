"""端点包：按领域划分，每个模块只负责参数解析与响应封装。"""

from app.api.v1.endpoints import health

__all__ = ["health"]

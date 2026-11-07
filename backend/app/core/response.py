"""统一响应包。

成功：{"code": 0, "message": "success", "data": {}}
分页：data 包含 items / total / page / page_size 四个字段
失败：{"code": 40001, "message": "...", "data": null}
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageData(BaseModel, Generic[T]):
    """分页数据体。"""

    items: list[T] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class ApiResponse(BaseModel, Generic[T]):
    """统一响应外包装，仅用于 OpenAPI 文档与类型约束。"""

    code: int = 0
    message: str = "success"
    data: T | None = None


class PagedResponse(ApiResponse[PageData[T]], Generic[T]):
    """分页响应用于路由 response_model。"""


def success(data: Any = None, message: str = "success") -> dict[str, Any]:
    """构造成功响应。None 会被保留为 null，与失败响应的 data 字段保持一致。"""
    return {"code": 0, "message": message, "data": data}


def paginated(
    items: list[Any],
    total: int,
    page: int,
    page_size: int,
    message: str = "success",
) -> dict[str, Any]:
    """构造分页响应。"""
    return {
        "code": 0,
        "message": message,
        "data": {"items": items, "total": total, "page": page, "page_size": page_size},
    }


def build_page_params(page: int, page_size: int, max_page_size: int = 100) -> tuple[int, int]:
    """规范化分页参数，超过上限按上限处理。"""
    safe_page = max(page, 1)
    safe_size = min(max(page_size, 1), max_page_size)
    return safe_page, safe_size

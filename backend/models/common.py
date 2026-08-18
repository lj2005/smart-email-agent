"""
通用 Pydantic 模型：统一响应结构。
所有 API 都返回 ApiResponse<T>，方便前端统一处理。
"""

from typing import Any, Generic, Optional, TypeVar

try:
    from pydantic import BaseModel, Field
except ImportError:
    raise RuntimeError("请先安装依赖：pip install fastapi pydantic uvicorn")


T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """统一响应结构。"""
    code: int = 0                        # 0=成功，非0=错误码
    message: str = "ok"
    data: Optional[T] = None
    timestamp: Optional[float] = None   # 服务端时间戳（自动注入）


class PaginationMeta(BaseModel):
    """分页元数据。"""
    total: int = 0
    page: int = 1
    page_size: int = 20
    has_more: bool = False


def ok(data: Any = None, message: str = "ok") -> ApiResponse:
    """生成成功响应。"""
    import time
    return ApiResponse[Any](
        code=0, message=message, data=data, timestamp=time.time()
    )


def fail(code: int, message: str, data: Any = None) -> ApiResponse:
    """生成失败响应。"""
    import time
    return ApiResponse[Any](
        code=code, message=message, data=data, timestamp=time.time()
    )

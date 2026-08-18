"""
通用响应模型。

覆盖：搜索结果、同步结果、记忆查询结果、健康检查、分页响应等场景。
引用 common.py 中的 PaginationMeta 作为分页元数据。
"""

from typing import Any, Dict, List, Generic, Optional, TypeVar

try:
    from pydantic import BaseModel, Field
except ImportError:
    raise RuntimeError("请先安装依赖：pip install fastapi pydantic uvicorn")

from backend.models.common import PaginationMeta


T = TypeVar("T")


# ==========================================================================
# 搜索结果
# ==========================================================================

class SearchResult(BaseModel):
    """邮件搜索响应（含 LLM 生成的回答）。"""
    answer: str = Field("", description="LLM 基于搜索结果生成的自然语言回答")
    emails: List[Dict[str, Any]] = Field(
        default_factory=list, description="命中的邮件列表（含元信息与正文片段）"
    )
    source: str = Field(
        "vector", description="结果来源：vector=向量检索，gmail=Gmail 原生搜索，hybrid=混合"
    )
    count: int = Field(0, description="实际命中的邮件数量")


# ==========================================================================
# 邮件同步结果
# ==========================================================================

class SyncResult(BaseModel):
    """邮件同步响应（Gmail → 向量库）。"""
    total: int = Field(0, description="本次扫描到的邮件总数")
    newly_added: int = Field(0, description="新写入向量库的邮件数")
    updated: int = Field(0, description="更新（向量重新生成）的邮件数")
    failed: int = Field(0, description="处理失败的邮件数")


# ==========================================================================
# 记忆查询结果
# ==========================================================================

class MemoryResult(BaseModel):
    """记忆系统查询响应。"""
    memories: List[Dict[str, Any]] = Field(
        default_factory=list, description="命中的记忆条目列表"
    )
    summary: str = Field("", description="对命中记忆的汇总摘要（LLM 生成）")
    context_text: str = Field("", description="可直接注入 Prompt 的上下文字符串")


# ==========================================================================
# 健康检查结果
# ==========================================================================

class HealthResult(BaseModel):
    """服务健康检查响应。"""
    status: str = Field("ok", description="整体状态：ok / warning / error")
    version: str = Field("", description="服务版本号")
    modules: Dict[str, bool] = Field(
        default_factory=dict,
        description="各模块健康状态，键为模块名（gmail/llm/vector_store 等），值为 True/False",
    )
    uptime_seconds: float = Field(0.0, description="服务已运行秒数")


# ==========================================================================
# 通用分页响应
# ==========================================================================

class PagedResponse(BaseModel, Generic[T]):
    """通用分页响应，T 为条目类型。"""
    items: List[T] = Field(default_factory=list, description="当前页的条目列表")
    meta: PaginationMeta = Field(
        default_factory=PaginationMeta, description="分页元数据（总数/页码/每页数量等）"
    )

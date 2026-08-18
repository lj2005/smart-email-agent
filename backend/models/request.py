"""
通用请求模型。

覆盖：搜索、同步、记忆查询、批量标记、草稿发送/创建等场景。
基于 pydantic BaseModel，与 email.py 中的 ProcessBatchRequest 等保持风格一致。
"""

from typing import List, Optional
from typing import Literal

try:
    from pydantic import BaseModel, Field
except ImportError:
    raise RuntimeError("请先安装依赖：pip install fastapi pydantic uvicorn")


# ==========================================================================
# 搜索请求
# ==========================================================================

class SearchRequest(BaseModel):
    """邮件搜索请求。"""
    query: str = Field(..., description="搜索关键词或自然语言问题")
    top_k: int = Field(5, ge=1, le=50, description="返回结果数量")


# ==========================================================================
# 邮件同步请求
# ==========================================================================

class SyncRequest(BaseModel):
    """邮件同步请求（从 Gmail 拉取并写入向量库）。"""
    mode: Literal["incremental", "full"] = Field(
        "incremental", description="同步模式：incremental=增量（仅新邮件），full=全量重建"
    )
    label_name: str = Field("INBOX", description="Gmail 标签名，如 INBOX / UNREAD")


# ==========================================================================
# 记忆查询请求
# ==========================================================================

class MemoryRequest(BaseModel):
    """记忆系统查询请求。"""
    email_id: Optional[str] = Field(None, description="按邮件 ID 查询关联记忆")
    query: Optional[str] = Field(None, description="自然语言查询关键词")
    top_k: int = Field(5, ge=1, le=50, description="返回记忆条目数量")


# ==========================================================================
# 批量标记请求
# ==========================================================================

class BatchMarkRequest(BaseModel):
    """批量标记邮件请求（已读/未读/删除）。"""
    ids: List[str] = Field(..., description="要操作的邮件 ID 列表")
    action: Literal["read", "unread", "delete"] = Field(
        ..., description="操作类型：read=标记已读，unread=标记未读，delete=删除"
    )


# ==========================================================================
# 草稿发送请求
# ==========================================================================

class SendDraftRequest(BaseModel):
    """发送草稿请求。"""
    draft_id: str = Field(..., description="草稿 ID")
    dry_run: bool = Field(False, description="True=仅预览不实际发送")


# ==========================================================================
# 草稿创建请求
# ==========================================================================

class DraftCreateRequest(BaseModel):
    """创建/更新草稿请求。"""
    subject: str = Field(..., description="邮件主题")
    to: str = Field(..., description="收件人（多个用逗号分隔）")
    body: str = Field(..., description="邮件正文")
    cc: str = Field("", description="抄送（多个用逗号分隔）")
    tone: str = Field("", description="语气风格，如 formal/ friendly/ concise")
    source_email_id: Optional[str] = Field(
        None, description="来源邮件 ID（用于回复/转发场景关联原始邮件）"
    )

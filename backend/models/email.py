"""
邮件相关 Pydantic 模型。
覆盖：邮件读取请求、处理请求、草稿 CRUD、发送请求、任务查询。
"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# ==========================================================================
# 邮件读取
# ==========================================================================

class EmailItem(BaseModel):
    """单封邮件（Gmail 读取 / 编排器输入）。"""
    id: Optional[str] = None
    subject: str = "(无主题)"
    sender: Optional[str] = Field(None, alias="from")
    to: Optional[str] = None
    date: Optional[str] = None
    body: str = ""
    snippet: Optional[str] = None
    is_unread: bool = False
    label_ids: List[str] = []

    class Config:
        populate_by_name = True        # 同时支持 from 和 sender 字段
        extra = "allow"                # 允许额外字段


class EmailListResponse(BaseModel):
    """邮件列表响应。"""
    emails: List[EmailItem]
    count: int = 0


# ==========================================================================
# 邮件处理（编排器）
# ==========================================================================

class ProcessBatchRequest(BaseModel):
    """批量处理请求（读 Gmail 后处理）。"""
    max_results: int = Field(5, ge=1, le=50, description="读取邮件数量")
    label_name: Optional[str] = Field("INBOX", description="Gmail 标签名，如 INBOX")
    label_ids: Optional[List[str]] = Field(None, description="Gmail 标签ID列表（优先）")
    query: Optional[str] = Field(None, description="Gmail 搜索语法，如 is:unread")


class ProcessOneRequest(BaseModel):
    """单封处理请求（直接传入邮件内容）。"""
    subject: str = "(无主题)"
    sender: str = Field(..., alias="from")
    body: str = ""
    snippet: Optional[str] = None
    date: Optional[str] = None

    class Config:
        populate_by_name = True


class ProcessSelectedRequest(BaseModel):
    """批量处理选中的邮件（传入邮件内容列表）。"""
    emails: List[ProcessOneRequest] = Field(..., description="要处理的邮件列表")


class ProcessResult(BaseModel):
    """单封邮件的处理结果。"""
    email_id: str = ""
    subject: str = ""
    sender: str = ""
    date: str = ""
    status: str = "ok"                   # ok / error
    error: str = ""
    classification: Optional[Dict[str, Any]] = None
    summary: Optional[Dict[str, Any]] = None
    actions: Optional[Dict[str, Any]] = None
    draft: Optional[Dict[str, Any]] = None
    elapsed_ms: int = 0


class ProcessSummary(BaseModel):
    """批量处理汇总。"""
    total: int = 0
    successful: int = 0
    failed: int = 0
    drafted: int = 0
    skipped: int = 0
    mode_distribution: Dict[str, int] = {}
    category_distribution: Dict[str, int] = {}
    avg_time_ms: int = 0


class ProcessBatchResponse(BaseModel):
    """批量处理响应（异步完成后的最终结果）。"""
    results: List[ProcessResult]
    summary: ProcessSummary


# ==========================================================================
# 异步任务
# ==========================================================================

TASK_PENDING = "pending"
TASK_PROCESSING = "processing"
TASK_COMPLETED = "completed"
TASK_FAILED = "failed"


class TaskResponse(BaseModel):
    """任务响应（创建任务时返回）。"""
    task_id: str
    status: str = TASK_PENDING
    created_at: float = 0.0


class TaskStatusResponse(BaseModel):
    """任务状态（轮询接口）。"""
    task_id: str
    status: str                           # pending / processing / completed / failed
    progress: int = 0                     # 0~100
    total: int = 0                        # 邮件总数
    processed: int = 0                    # 已处理数量
    message: str = ""
    result: Optional[ProcessBatchResponse] = None   # 完成后才有值
    error: Optional[str] = None


# ==========================================================================
# 草稿
# ==========================================================================

class DraftItem(BaseModel):
    """草稿。"""
    draft_id: str
    subject: str
    to: str
    cc: str = ""
    body: str = ""
    tone: str = ""
    key_points_addressed: List[str] = []
    mode: str = ""                       # simple / tool / auto-skip
    source_email_id: Optional[str] = None
    source_subject: str = ""
    source_sender: str = ""
    confidence_score: Optional[int] = None
    created_at: float = 0.0
    updated_at: float = 0.0


class DraftListResponse(BaseModel):
    drafts: List[DraftItem]
    total: int = 0


class SendRequest(BaseModel):
    """发送请求（支持 dry_run 预览）。"""
    to: str
    subject: str
    body: str
    cc: str = ""
    bcc: str = ""
    reply_to_message_id: Optional[str] = None
    dry_run: bool = Field(False, description="True=仅预览不发送")


class SendResponse(BaseModel):
    status: str                           # preview / sent / error
    message_id: Optional[str] = None
    timestamp: float = 0.0
    preview: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


# ==========================================================================
# 统计
# ==========================================================================

class AgentStats(BaseModel):
    total_calls: int = 0
    total_tokens: int = 0
    total_errors: int = 0
    mode_usage: Dict[str, int] = {}


class StatsResponse(BaseModel):
    classifier: AgentStats
    summarizer: AgentStats
    action_extractor: AgentStats
    drafter: AgentStats
    total_tokens: int = 0

from backend.models.common import ApiResponse, PaginationMeta, ok, fail
from backend.models.email import (
    EmailItem, EmailListResponse,
    ProcessBatchRequest, ProcessOneRequest,
    ProcessResult, ProcessSummary, ProcessBatchResponse,
    TaskResponse, TaskStatusResponse,
    TASK_PENDING, TASK_PROCESSING, TASK_COMPLETED, TASK_FAILED,
    DraftItem, DraftListResponse,
    SendRequest, SendResponse,
    AgentStats, StatsResponse,
)

__all__ = [
    "ApiResponse", "PaginationMeta", "ok", "fail",
    "EmailItem", "EmailListResponse",
    "ProcessBatchRequest", "ProcessOneRequest",
    "ProcessResult", "ProcessSummary", "ProcessBatchResponse",
    "TaskResponse", "TaskStatusResponse",
    "TASK_PENDING", "TASK_PROCESSING", "TASK_COMPLETED", "TASK_FAILED",
    "DraftItem", "DraftListResponse",
    "SendRequest", "SendResponse",
    "AgentStats", "StatsResponse",
]

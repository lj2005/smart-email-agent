"""
任务看板相关 Pydantic 模型。

TaskCard：由 action_extractor 自动生成，或用户手动创建。
数据字段对齐：action/deadline/priority/assignee 来自 LLM 提取结果，
source_email 用于卡片上点击跳回原邮件详情。
"""

from typing import Optional
from pydantic import BaseModel, Field


class TaskSourceEmail(BaseModel):
    """来源邮件摘要（用于卡片显示和跳转）。"""
    id: str
    subject: str = ""
    sender: str = ""
    date: str = ""


class TaskCard(BaseModel):
    """任务看板上的单张卡片。"""
    id: str                                          # UUID
    action: str = Field(..., min_length=1)            # 行动描述
    deadline: Optional[str] = None                    # YYYY-MM-DD HH:MM 或 None
    priority: str = "medium"                          # high / medium / low
    assignee: str = "待定"                            # 负责人
    source_email: Optional[TaskSourceEmail] = None    # 来源邮件
    source_text: str = ""                             # 邮件原文片段
    note: str = ""                                    # 备注（≤20字）
    completed: bool = False                           # 是否已完成
    completed_at: Optional[float] = None              # 完成时间戳
    created_at: float = 0.0                           # 创建时间戳
    updated_at: float = 0.0                           # 更新时间戳


class TaskCreateRequest(BaseModel):
    """写入新任务卡片（智能处理完成后自动调用）。"""
    action: str
    deadline: Optional[str] = None
    priority: str = "medium"
    assignee: str = "待定"
    source_email: Optional[TaskSourceEmail] = None
    source_text: str = ""


class TaskUpdateRequest(BaseModel):
    """前端 PATCH 更新：切换完成 / 修改备注（两种互不影响）。"""
    completed: Optional[bool] = None
    note: Optional[str] = None


class TaskListResponse(BaseModel):
    tasks: list[TaskCard]

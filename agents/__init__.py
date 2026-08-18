"""
Agent 模块总入口。

导出：
    BaseAgent       —— 所有 Agent 的基类（Simple / Plan-and-Solve + Tool 模式）
    WorkingMemory   —— 工作记忆（短期，单次邮件处理生命周期）
    EpisodicMemory  —— 情节记忆（长期，历史处理记录持久化）
    MemoryManager   —— 记忆管理器（统一管理 Working + Episodic）
    MemoryTool      —— 记忆工具（供 Agent 作为工具查询记忆）
"""

from agents.base_agent import BaseAgent
from agents.memory import WorkingMemory, EpisodicMemory, MemoryManager, MemoryTool

__all__ = [
    "BaseAgent",
    "WorkingMemory",
    "EpisodicMemory",
    "MemoryManager",
    "MemoryTool",
]

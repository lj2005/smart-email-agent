"""
记忆系统 —— 邮件智能代理的记忆模块

模块组成：
    WorkingMemory    工作记忆（短期）：存储当前会话上下文，生命周期跟随单次邮件处理流程
    EpisodicMemory   情节记忆（长期）：存储历史邮件处理记录，持久化到 JSON 文件
    MemoryManager    记忆管理器：统一管理 WorkingMemory 和 EpisodicMemory
    MemoryTool       记忆工具：作为 Agent 的工具接口，让 Agent 能查询记忆

典型用法：
    from agents.memory import MemoryManager

    manager = MemoryManager(llm_client)
    manager.start_session(email)
    context = manager.build_context(email)   # 构建含历史经验的上下文
    # ... Agent 处理邮件 ...
    manager.record_result(result)            # 处理完成后记录
    manager.end_session()
"""

from agents.memory.working_memory import WorkingMemory
from agents.memory.episodic_memory import EpisodicMemory
from agents.memory.memory_manager import MemoryManager
from agents.memory.memory_tool import MemoryTool

__all__ = [
    "WorkingMemory",
    "EpisodicMemory",
    "MemoryManager",
    "MemoryTool",
]

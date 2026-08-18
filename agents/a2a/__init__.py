"""
A2A（Agent-to-Agent）子模块 —— 标准 Agent 间通信协议实现。

导出：
    AgentCard  —— Agent 元信息描述（名称/能力/版本/接入地址等）
    A2AClient  —— A2A 协议客户端，用于向其他 Agent 发请求
    A2AServer  —— A2A 协议服务端，用于接收并处理其他 Agent 的请求
"""

from agents.a2a.agent_card import AgentCard
from agents.a2a.a2a_client import A2AClient
from agents.a2a.a2a_server import A2AServer

__all__ = [
    "AgentCard",
    "A2AClient",
    "A2AServer",
]

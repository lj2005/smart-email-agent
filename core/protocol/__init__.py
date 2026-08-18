"""
协议适配子模块 —— A2A 与 MCP 两种标准协议的适配层。

导出：
    A2AAdapter —— Agent-to-Agent 通信适配器（send/receive/handler 注册）
    MCPAdapter —— Model Context Protocol 适配器（工具注册/列举/执行/序列化）
"""

from core.protocol.a2a_adapter import A2AAdapter
from core.protocol.mcp_adapter import MCPAdapter

__all__ = [
    "A2AAdapter",
    "MCPAdapter",
]

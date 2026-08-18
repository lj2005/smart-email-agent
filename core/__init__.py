"""
核心（Core）模块总入口 —— 会话管理与协议适配。

导出：
    SessionManager —— 会话管理器（创建/查询/更新/销毁用户会话）
    A2AAdapter     —— A2A 通信适配器（Agent 间消息传递，内存级轻量实现）
    MCPAdapter     —— MCP 协议适配器（把内部工具封装为 MCP 标准形态）
"""

from core.session.session_manager import SessionManager
from core.protocol.a2a_adapter import A2AAdapter
from core.protocol.mcp_adapter import MCPAdapter

__all__ = [
    "SessionManager",
    "A2AAdapter",
    "MCPAdapter",
]

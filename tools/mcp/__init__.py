"""
MCP（Model Context Protocol）工具封装子模块。

导出：
    MCPCalendarTool —— 日历工具的 MCP 协议适配层
    MCPGmailTool    —— Gmail 工具的 MCP 协议适配层
    MCPManager      —— MCP 工具管理器（统一注册/列举/执行 MCP 工具）
"""

from tools.mcp.mcp_calendar import MCPCalendarTool
from tools.mcp.mcp_gmail import MCPGmailTool
from tools.mcp.mcp_manager import MCPManager

__all__ = [
    "MCPCalendarTool",
    "MCPGmailTool",
    "MCPManager",
]

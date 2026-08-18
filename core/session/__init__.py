"""
会话管理子模块。

导出：
    SessionManager —— 会话管理器（创建/获取/更新/销毁/列举会话，内存态实现）
"""

from core.session.session_manager import SessionManager

__all__ = [
    "SessionManager",
]

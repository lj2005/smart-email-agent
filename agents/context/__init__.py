"""
agents.context —— 上下文构建模块

聚合导出：
    ContextConfig  上下文配置
    ContextPacket  上下文数据包
    ContextBuilder 上下文构建器

典型用法：
    from agents.context import ContextBuilder, ContextConfig

    builder = ContextBuilder(ContextConfig(include_email_body=True))
    packet = builder.build(email, history=[...])
    prompt = packet.to_prompt()
"""

from agents.context.context_config import ContextConfig
from agents.context.context_packet import ContextPacket
from agents.context.context_builder import ContextBuilder

__all__ = ["ContextConfig", "ContextPacket", "ContextBuilder"]

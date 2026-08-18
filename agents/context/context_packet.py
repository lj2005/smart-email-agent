"""
ContextPacket —— 上下文数据包

设计目标：
    封装一次 Agent 调用所需的完整上下文：当前邮件、历史处理记录、相关记忆、
    系统提示词、用户提示词以及额外元数据。提供统一的序列化与打包方法，
    便于在 Agent 之间传递或直接喂给 LLM。

    与 MemoryManager.build_context 的关系：
    MemoryManager 输出的是一段纯文本提示词，ContextPacket 进一步结构化，
    拆分为 system_prompt / user_prompt 等字段，并支持 to_prompt() 一键打包。

典型用法：
    from agents.context import ContextPacket

    packet = ContextPacket(
        email={"id": "e1", "subject": "周报提醒", ...},
        history=[...],
        memories=[...],
        system_prompt="你是邮件助手...",
        user_prompt="请处理以下邮件...",
    )
    prompt = packet.to_prompt()
    est = packet.estimate_tokens()
"""

import json
import logging
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("context_packet")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# ContextPacket —— 上下文数据包
# ----------------------------------------------------------------------------
@dataclass
class ContextPacket:
    """
    上下文数据包（dataclass）。

    封装一次 Agent 调用所需的完整上下文。

    属性：
        email:         当前邮件字典
        history:       历史处理记录列表
        memories:      相关记忆列表
        system_prompt: 系统提示词（定义 Agent 角色）
        user_prompt:   用户提示词（任务描述 + 数据）
        metadata:      额外元数据（如 token 估算、来源标识等）
    """

    email: Dict[str, Any] = field(default_factory=dict)
    history: List[Dict[str, Any]] = field(default_factory=list)
    memories: List[Dict[str, Any]] = field(default_factory=list)
    system_prompt: str = ""
    user_prompt: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # 打包成完整提示词
    # ------------------------------------------------------------------
    def to_prompt(self) -> str:
        """
        将上下文打包成完整提示词（system + user + 上下文附件）。

        返回格式：
            [SYSTEM]
            {system_prompt}

            [USER]
            {user_prompt}

            [CONTEXT]
            - 邮件：{email}
            - 历史记录：{history}
            - 相关记忆：{memories}

        Returns:
            拼接好的完整提示词字符串
        """
        parts: List[str] = []

        if self.system_prompt:
            parts.append("[SYSTEM]")
            parts.append(self.system_prompt.strip())

        if self.user_prompt:
            parts.append("[USER]")
            parts.append(self.user_prompt.strip())

        # 上下文附件：仅在存在时附加
        context_lines: List[str] = []
        if self.email:
            context_lines.append(
                "- 邮件：" + json.dumps(self.email, ensure_ascii=False, default=str)
            )
        if self.history:
            context_lines.append(
                "- 历史记录：" + json.dumps(
                    self.history, ensure_ascii=False, default=str
                )
            )
        if self.memories:
            context_lines.append(
                "- 相关记忆：" + json.dumps(
                    self.memories, ensure_ascii=False, default=str
                )
            )
        if context_lines:
            parts.append("[CONTEXT]")
            parts.append("\n".join(context_lines))

        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # token 估算（按字符数 / 3 粗略估算）
    # ------------------------------------------------------------------
    def estimate_tokens(self) -> int:
        """
        估算整个上下文数据包的 token 数。

        简单策略：中文约 1 字符 ≈ 1 token，英文约 3 字符 ≈ 1 token。
        这里取折中：字符数 / 3 作为下限估算，再加 4（每条消息固定开销近似）。

        Returns:
            估算的 token 数（整数）
        """
        text = self.to_prompt()
        # 中文+英文混合场景下，字符数/3 是一个较保守的下界估算
        est = max(1, len(text) // 3)
        return est

    # ------------------------------------------------------------------
    # 序列化 / 反序列化
    # ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典。"""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ContextPacket":
        """
        从字典反序列化构建 ContextPacket。

        Args:
            data: to_dict() 产生的字典

        Returns:
            ContextPacket 实例
        """
        data = data or {}
        return cls(
            email=dict(data.get("email") or {}),
            history=list(data.get("history") or []),
            memories=list(data.get("memories") or []),
            system_prompt=data.get("system_prompt", "") or "",
            user_prompt=data.get("user_prompt", "") or "",
            metadata=dict(data.get("metadata") or {}),
        )

    def __repr__(self) -> str:
        return (
            f"ContextPacket(email_subject={self._email_subject()!r}, "
            f"history={len(self.history)}, "
            f"memories={len(self.memories)}, "
            f"tokens~={self.estimate_tokens()})"
        )

    def _email_subject(self) -> str:
        """获取邮件主题用于 repr。"""
        if not self.email:
            return ""
        return str(self.email.get("subject", ""))[:30]


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("ContextPacket 自测")
    print("=" * 60)

    # 1. 构造
    packet = ContextPacket(
        email={
            "id": "e1",
            "subject": "项目周报提醒",
            "from": "boss@company.com",
            "body": "请在本周五前提交周报",
        },
        history=[
            {"email_id": "h1", "category": "work"},
            {"email_id": "h2", "category": "personal"},
        ],
        memories=[
            {"subject": "上周周报", "category": "work"},
        ],
        system_prompt="你是一个邮件智能助手，请根据邮件内容完成任务。",
        user_prompt="请处理以上邮件：分类 + 摘要 + 提取行动项。",
        metadata={"source": "gmail", "trace_id": "t-001"},
    )
    print(f"\n数据包：{packet}")
    assert packet.email["id"] == "e1"
    assert len(packet.history) == 2
    assert len(packet.memories) == 1

    # 2. to_prompt
    prompt = packet.to_prompt()
    print(f"\n--- to_prompt 输出 ({len(prompt)} 字符) ---")
    print(prompt)
    assert "[SYSTEM]" in prompt
    assert "[USER]" in prompt
    assert "[CONTEXT]" in prompt
    assert "项目周报提醒" in prompt

    # 3. estimate_tokens
    tokens = packet.estimate_tokens()
    print(f"\n估算 token 数：{tokens}")
    assert tokens > 0

    # 4. 空包也能正常工作
    empty = ContextPacket()
    assert empty.to_prompt() == ""
    assert empty.estimate_tokens() >= 1
    print(f"空包：{empty}，prompt={empty.to_prompt()!r}")

    # 5. 序列化 / 反序列化
    data = packet.to_dict()
    print(f"\n序列化字段：{list(data.keys())}")
    assert data["email"]["id"] == "e1"

    packet2 = ContextPacket.from_dict(data)
    assert packet2.email["subject"] == "项目周报提醒"
    assert len(packet2.history) == 2
    assert packet2.system_prompt == packet.system_prompt
    assert packet2.metadata["trace_id"] == "t-001"
    print(f"反序列化后：{packet2}")

    # 6. from_dict 容错
    packet3 = ContextPacket.from_dict(None)
    assert packet3.email == {}
    assert packet3.history == []
    print(f"None 反序列化：{packet3}")

    print("\n✅ ContextPacket 自测通过")

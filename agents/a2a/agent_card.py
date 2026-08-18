"""
A2A (Agent-to-Agent) 协议 Agent 卡片模块。

定义 AgentCard 数据类，用于描述 Agent 的元数据信息，
包括唯一标识、名称、能力列表、通信端点、输入输出 Schema 等。
"""

try:
    from dataclasses import dataclass, field
except ImportError:
    raise ImportError("dataclasses 模块不可用，需要 Python 3.7+")

try:
    from typing import Any, Dict, List
except ImportError:
    from typing_extensions import Any, Dict, List

try:
    import logging
except ImportError:
    raise ImportError("logging 模块不可用")

logger = logging.getLogger("a2a_agent_card")


@dataclass
class AgentCard:
    """
    Agent 元数据卡片，遵循 A2A 协议标准定义。

    用于描述一个 Agent 的基本信息、能力范围、接入方式等，
    供服务注册、发现和匹配使用。

    Attributes:
        agent_id: Agent 全局唯一标识符
        name: Agent 显示名称
        description: Agent 功能描述
        version: 版本号，默认 0.1.0
        capabilities: 能力标签列表，如 ["email_classification", "email_summary"]
        endpoints: 通信端点字典，如 {"http": "http://...", "queue": "a2a.classifier"}
        input_schema: 输入参数 JSON Schema
        output_schema: 输出结果 JSON Schema
        tags: 分类标签列表
        status: 运行状态，active/inactive/maintenance
    """

    agent_id: str
    name: str
    description: str
    version: str = "0.1.0"
    capabilities: List[str] = field(default_factory=list)
    endpoints: Dict[str, str] = field(default_factory=dict)
    input_schema: Dict[str, Any] = field(default_factory=dict)
    output_schema: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    status: str = "active"

    def to_dict(self) -> Dict[str, Any]:
        """
        将 AgentCard 序列化为字典。

        Returns:
            包含所有字段的字典对象
        """
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "capabilities": list(self.capabilities),
            "endpoints": dict(self.endpoints),
            "input_schema": dict(self.input_schema),
            "output_schema": dict(self.output_schema),
            "tags": list(self.tags),
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentCard":
        """
        从字典反序列化为 AgentCard 实例。

        Args:
            data: 包含 AgentCard 字段的字典

        Returns:
            新构造的 AgentCard 实例
        """
        return cls(
            agent_id=data.get("agent_id", ""),
            name=data.get("name", ""),
            description=data.get("description", ""),
            version=data.get("version", "0.1.0"),
            capabilities=list(data.get("capabilities", [])),
            endpoints=dict(data.get("endpoints", {})),
            input_schema=dict(data.get("input_schema", {})),
            output_schema=dict(data.get("output_schema", {})),
            tags=list(data.get("tags", [])),
            status=data.get("status", "active"),
        )

    def is_capable(self, capability: str) -> bool:
        """
        检查 Agent 是否支持指定能力。

        Args:
            capability: 能力标签字符串

        Returns:
            True 表示支持该能力，否则 False
        """
        return capability in self.capabilities

    def matches(self, query: str) -> float:
        """
        简单关键词匹配，计算查询字符串与 Agent 信息的匹配度。

        匹配范围：name、description、capabilities、tags
        匹配度 0.0 ~ 1.0，越高表示越相关。

        Args:
            query: 查询关键词字符串

        Returns:
            匹配度得分 (0.0 ~ 1.0)
        """
        if not query or not isinstance(query, str):
            return 0.0

        query_lower = query.lower().strip()
        if not query_lower:
            return 0.0

        query_tokens = [t for t in query_lower.split() if t]
        if not query_tokens:
            return 0.0

        search_fields = [
            self.name.lower(),
            self.description.lower(),
            " ".join(self.capabilities).lower(),
            " ".join(self.tags).lower(),
        ]
        search_text = " ".join(search_fields)

        matched_tokens = sum(1 for token in query_tokens if token in search_text)
        score = matched_tokens / len(query_tokens)

        if query_lower in self.name.lower():
            score = min(1.0, score + 0.3)
        if query_lower in " ".join(self.capabilities).lower():
            score = min(1.0, score + 0.2)

        return round(score, 3)

    def __str__(self) -> str:
        """
        返回友好的可读字符串表示。

        Returns:
            格式化的 AgentCard 信息字符串
        """
        caps = ", ".join(self.capabilities) if self.capabilities else "(无)"
        tags = ", ".join(self.tags) if self.tags else "(无)"
        return (
            f"AgentCard[{self.agent_id}]\n"
            f"  名称: {self.name} (v{self.version})\n"
            f"  状态: {self.status}\n"
            f"  描述: {self.description}\n"
            f"  能力: {caps}\n"
            f"  标签: {tags}\n"
            f"  端点: {self.endpoints}"
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s - %(levelname)s - %(message)s")

    print("=== AgentCard 自测 ===")

    card = AgentCard(
        agent_id="agent-email-classifier-001",
        name="邮件分类器",
        description="对邮件进行自动分类，支持工作/私人/垃圾等类别",
        version="1.2.0",
        capabilities=["email_classification", "text_analysis"],
        endpoints={"http": "http://localhost:8080/a2a", "queue": "a2a.classifier"},
        input_schema={"type": "object", "properties": {"content": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"category": {"type": "string"}}},
        tags=["email", "nlp", "classification"],
        status="active",
    )

    print("\n1. 基本信息打印:")
    print(card)

    print("\n2. to_dict() 序列化:")
    card_dict = card.to_dict()
    print(f"  agent_id: {card_dict['agent_id']}")
    print(f"  capabilities数量: {len(card_dict['capabilities'])}")

    print("\n3. from_dict() 反序列化:")
    card2 = AgentCard.from_dict(card_dict)
    print(f"  名称一致: {card.name == card2.name}")
    print(f"  能力一致: {card.capabilities == card2.capabilities}")

    print("\n4. is_capable() 能力检查:")
    print(f"  支持 email_classification: {card.is_capable('email_classification')}")
    print(f"  支持 email_summary: {card.is_capable('email_summary')}")

    print("\n5. matches() 关键词匹配:")
    print(f"  '邮件 分类' 匹配度: {card.matches('邮件 分类')}")
    print(f"  'email classification' 匹配度: {card.matches('email classification')}")
    print(f"  'image' 匹配度: {card.matches('image')}")
    print(f"  空字符串匹配度: {card.matches('')}")

    print("\n=== AgentCard 自测完成 ===")

"""
ContextConfig —— 上下文构建配置

设计目标：
    统一描述 ContextBuilder 在构建上下文包（ContextPacket）时的所有可调参数，
    包括历史/记忆条数上限、是否包含邮件正文/摘要/行动项、token 预算等。
    避免在构建逻辑中硬编码常量，方便从外部（配置文件、API 请求）注入。

典型用法：
    from agents.context import ContextConfig

    # 默认配置
    config = ContextConfig()
    # 自定义配置
    config = ContextConfig(max_history_items=10, include_email_body=True)
    # 序列化 / 反序列化
    data = config.to_dict()
    config2 = ContextConfig.from_dict(data)
"""

import logging
from dataclasses import dataclass, field, asdict
from typing import Any, Dict


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("context_config")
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
# ContextConfig —— 上下文配置
# ----------------------------------------------------------------------------
@dataclass
class ContextConfig:
    """
    上下文构建配置（dataclass）。

    属性：
        max_history_items:     历史处理记录最大条数
        max_memory_items:      相关记忆最大条数
        include_email_body:    是否包含完整邮件正文
        include_summary:       是否包含摘要
        include_actions:       是否包含行动项
        token_budget:          上下文 token 预算（用于截断超长文本）
        system_prompt_template: 系统提示词模板（可用 {subject} 等占位符）
    """

    max_history_items: int = 5
    max_memory_items: int = 3
    include_email_body: bool = False
    include_summary: bool = True
    include_actions: bool = True
    token_budget: int = 2000
    system_prompt_template: str = ""

    # ------------------------------------------------------------------
    # 序列化 / 反序列化
    # ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典。"""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ContextConfig":
        """
        从字典反序列化构建 ContextConfig。

        Args:
            data: to_dict() 产生的字典（允许部分字段缺失，使用默认值）

        Returns:
            ContextConfig 实例
        """
        data = data or {}
        # 只取已知字段，避免传入未知字段报错
        known = {
            k: data[k] for k in cls.__dataclass_fields__  # type: ignore[attr-defined]
            if k in data
        }
        return cls(**known)

    def __repr__(self) -> str:
        return (
            f"ContextConfig(history={self.max_history_items}, "
            f"memory={self.max_memory_items}, "
            f"body={self.include_email_body}, "
            f"summary={self.include_summary}, "
            f"actions={self.include_actions}, "
            f"budget={self.token_budget})"
        )


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("ContextConfig 自测")
    print("=" * 60)

    # 1. 默认配置
    config = ContextConfig()
    print(f"\n默认配置：{config}")
    assert config.max_history_items == 5
    assert config.max_memory_items == 3
    assert config.include_email_body is False
    assert config.include_summary is True
    assert config.include_actions is True
    assert config.token_budget == 2000

    # 2. 自定义配置
    config2 = ContextConfig(
        max_history_items=10,
        include_email_body=True,
        token_budget=4000,
    )
    print(f"自定义配置：{config2}")
    assert config2.max_history_items == 10
    assert config2.include_email_body is True
    assert config2.token_budget == 4000

    # 3. 序列化 / 反序列化
    data = config2.to_dict()
    print(f"\n序列化结果：{data}")
    assert data["max_history_items"] == 10
    assert data["include_email_body"] is True

    config3 = ContextConfig.from_dict(data)
    assert config3.max_history_items == config2.max_history_items
    assert config3.token_budget == config2.token_budget
    print(f"反序列化后：{config3}")

    # 4. from_dict 容错：部分字段
    config4 = ContextConfig.from_dict({"token_budget": 8000})
    assert config4.token_budget == 8000
    assert config4.max_history_items == 5  # 缺失字段使用默认值
    print(f"部分字段反序列化：{config4}")

    # 5. from_dict 容错：空字典 / None
    config5 = ContextConfig.from_dict(None)
    assert config5.max_history_items == 5
    print(f"None 反序列化：{config5}")

    print("\n✅ ContextConfig 自测通过")

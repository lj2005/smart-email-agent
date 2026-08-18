"""
MemoryTool —— 记忆工具

设计目标：
    作为 Agent 工具系统的接口，让 Agent 能通过统一的工具协议查询记忆。
    适配 agents.base_agent.Tool 的工具描述规范（name / description / execute / schema）。

职责：
    - 包装 MemoryManager.get_relevant_memories，把检索结果格式化为文本
    - 提供 name / description / get_schema 元信息，供 BaseAgent 工具系统注册

典型用法：
    from agents.memory import MemoryManager, MemoryTool

    manager = MemoryManager(llm_client)
    tool = MemoryTool(manager)

    # Agent 直接调用
    print(tool.execute("上周的周报"))

    # 或注册到 BaseAgent 的工具系统
    from agents.base_agent import Tool
    base_tool = Tool(
        name=tool.name,
        description=tool.description,
        func=lambda query: tool.execute(query),
    )
    agent.add_tool(base_tool)

依赖：
    agents.memory.memory_manager.MemoryManager
"""

import sys
import logging
from pathlib import Path
from typing import Any, Dict

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from agents.memory.memory_manager import MemoryManager


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("memory_tool")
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
# MemoryTool —— 记忆工具
# ----------------------------------------------------------------------------
class MemoryTool:
    """
    记忆工具：让 Agent 能查询历史邮件处理记忆。

    通过包装 MemoryManager.get_relevant_memories，把检索结果格式化为
    文本返回，供 Agent（LLM）直接阅读。

    属性：
        memory_manager: 关联的 MemoryManager 实例
    """

    def __init__(self, memory_manager: MemoryManager):
        """
        初始化记忆工具。

        Args:
            memory_manager: MemoryManager 实例
        """
        self.memory_manager = memory_manager
        logger.debug("MemoryTool 初始化完成")

    # ------------------------------------------------------------------
    # 工具元信息
    # ------------------------------------------------------------------
    @property
    def name(self) -> str:
        """工具名称。"""
        return "memory_search"

    @property
    def description(self) -> str:
        """工具描述。"""
        return "搜索历史邮件处理记忆，获取相关经验和上下文"

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def execute(self, query: str) -> str:
        """
        执行记忆搜索，返回格式化的结果文本。

        Args:
            query: 查询文本（如邮件主题、关键词、发件人等）

        Returns:
            格式化的历史记忆文本；无结果时返回提示信息
        """
        if not query:
            return "查询为空，未检索到历史记忆。"

        try:
            memories = self.memory_manager.get_relevant_memories(query, top_k=5)
        except Exception as e:
            logger.error("记忆搜索失败：%s", e)
            return f"记忆搜索出错：{e}"

        if not memories:
            return f"未检索到与 '{query}' 相关的历史记忆。"

        lines = [f"检索到 {len(memories)} 条相关历史记忆："]
        for i, m in enumerate(memories, 1):
            lines.append(
                f"[{i}] 主题：{m.get('subject', '')} | "
                f"发件人：{m.get('sender', '')} | "
                f"类别：{m.get('category', '')} | "
                f"优先级：{m.get('priority', '')} | "
                f"时间：{m.get('timestamp', '')}"
            )
            if m.get("summary"):
                lines.append(f"    摘要：{m['summary']}")
            actions = m.get("actions") or []
            if actions:
                actions_str = "; ".join(
                    self._format_action(a) for a in actions
                )
                lines.append(f"    行动项：{actions_str}")

        result = "\n".join(lines)
        logger.info("记忆搜索完成：query=%r, 命中 %d 条", query[:30], len(memories))
        return result

    @staticmethod
    def _format_action(action: Any) -> str:
        """格式化单条行动项为字符串。"""
        if isinstance(action, dict):
            return str(
                action.get("description")
                or action.get("action")
                or action.get("text")
                or action
            )
        return str(action)

    # ------------------------------------------------------------------
    # 工具描述 schema（供 BaseAgent 工具系统使用）
    # ------------------------------------------------------------------
    def get_schema(self) -> Dict[str, Any]:
        """
        返回工具描述 schema（供 BaseAgent 工具系统使用）。

        Returns:
            {
                "name":        工具名,
                "description": 工具描述,
                "parameters":  参数定义（JSON Schema 风格）,
            }
        """
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "查询文本，如邮件主题、关键词或发件人",
                    },
                },
                "required": ["query"],
            },
        }


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    import os
    import tempfile

    print("=" * 60)
    print("MemoryTool 自测（不依赖 LLM）")
    print("=" * 60)

    from agents.memory.memory_manager import MemoryManager

    with tempfile.TemporaryDirectory() as tmpdir:
        manager = MemoryManager(llm_client=None)
        manager.episodic_memory.store_path = os.path.join(tmpdir, "episodic_memory.json")

        # 预置历史记忆
        manager.episodic_memory.store("h1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2025-08-10",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报"]},
        })

        tool = MemoryTool(manager)

        # 1. 元信息
        print(f"\n工具名：{tool.name}")
        print(f"工具描述：{tool.description}")
        assert tool.name == "memory_search"

        # 2. schema
        schema = tool.get_schema()
        print(f"schema：{schema}")
        assert schema["name"] == "memory_search"
        assert "query" in schema["parameters"]["properties"]

        # 3. execute 命中
        result = tool.execute("周报")
        print("\n--- execute('周报') 结果 ---")
        print(result)
        assert "周报" in result

        # 4. execute 未命中
        result_empty = tool.execute("不存在的关键词xyz")
        print("\n--- execute('不存在的关键词xyz') 结果 ---")
        print(result_empty)
        assert "未检索到" in result_empty

        # 5. execute 空查询
        result_blank = tool.execute("")
        print(f"\n--- execute('') 结果 ---")
        print(result_blank)
        assert "查询为空" in result_blank

    print("\n✅ MemoryTool 自测通过")

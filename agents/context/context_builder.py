"""
ContextBuilder —— 上下文构建器

设计目标：
    根据配置（ContextConfig）将邮件 + 历史 + 相关记忆组装成 ContextPacket，
    供 Agent 在执行时使用。统一上下文构建逻辑，避免每个 Agent 各自拼装。

    与 MemoryManager.build_context 的关系：
    MemoryManager.build_context 返回一段纯文本提示词（含历史经验），
    ContextBuilder 进一步结构化：拆分为 system_prompt / user_prompt，
    并按 token_budget 做截断，输出 ContextPacket。

典型用法：
    from agents.context import ContextBuilder, ContextConfig

    builder = ContextBuilder(ContextConfig(include_email_body=True))
    packet = builder.build(email, history=[...])
    prompt = packet.to_prompt()
"""

import json
import sys
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from agents.context.context_config import ContextConfig
from agents.context.context_packet import ContextPacket


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("context_builder")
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
# 默认系统提示词模板（可被 ContextConfig.system_prompt_template 覆盖）
# ----------------------------------------------------------------------------
DEFAULT_SYSTEM_PROMPT_TEMPLATE = (
    "你是一个智能邮件助手，请根据提供的邮件信息、历史处理记录和相关记忆，"
    "完成用户指定的任务（如分类、摘要、行动项提取、起草回复等）。"
    "当前邮件主题：{subject}，发件人：{sender}。"
)


# ----------------------------------------------------------------------------
# ContextBuilder —— 上下文构建器
# ----------------------------------------------------------------------------
class ContextBuilder:
    """
    上下文构建器。

    根据配置构建 ContextPacket：
        1. 截取历史记录到 max_history_items 条
        2. 若有 memory_manager，检索相关记忆，截取到 max_memory_items 条
        3. 根据配置决定是否包含邮件正文/摘要/行动项
        4. 生成 system_prompt 和 user_prompt
        5. 按 token_budget 截断最终提示词

    属性：
        config:          ContextConfig 实例
        memory_manager:  可选的 MemoryManager 实例
    """

    def __init__(
        self,
        config: Optional[ContextConfig] = None,
        memory_manager: Optional[Any] = None,
    ):
        """
        初始化上下文构建器。

        Args:
            config:         上下文配置，None 时使用默认 ContextConfig()
            memory_manager: 可选的记忆管理器，传入后会查询相关记忆
        """
        self.config = config or ContextConfig()
        self.memory_manager = memory_manager

        logger.info(
            "ContextBuilder 初始化：history=%d, memory=%d, body=%s, budget=%d",
            self.config.max_history_items,
            self.config.max_memory_items,
            self.config.include_email_body,
            self.config.token_budget,
        )

    # ------------------------------------------------------------------
    # 构建上下文包
    # ------------------------------------------------------------------
    def build(
        self,
        email: Dict[str, Any],
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> ContextPacket:
        """
        根据配置构建上下文包。

        Args:
            email:   当前邮件字典 {id, subject, from, date, body, snippet, ...}
            history: 历史处理记录列表（None 时尝试从 memory_manager 获取）

        Returns:
            ContextPacket 实例
        """
        email = email or {}
        history = list(history) if history else []

        # 1. 截取历史记录
        max_hist = self.config.max_history_items
        if max_hist > 0 and len(history) > max_hist:
            history = history[-max_hist:]
            logger.debug("历史记录截取到最近 %d 条", max_hist)

        # 2. 检索相关记忆
        memories: List[Dict[str, Any]] = []
        if self.memory_manager is not None:
            try:
                query = self._build_query(email)
                all_memories = self.memory_manager.get_relevant_memories(
                    query, top_k=self.config.max_memory_items
                )
                memories = list(all_memories)[: self.config.max_memory_items]
                logger.info("检索到 %d 条相关记忆", len(memories))
            except Exception as e:
                logger.warning("检索记忆失败，将忽略记忆：%s", e)
                memories = []

        # 3. 根据配置裁剪邮件字段（决定是否包含完整正文）
        pruned_email = self._prune_email(email)

        # 4. 生成提示词
        system_prompt = self._build_system_prompt(pruned_email)
        user_prompt = self._build_user_prompt(pruned_email, history, memories)

        # 5. 按 token 预算截断 user_prompt
        user_prompt = self._truncate_to_budget(user_prompt)

        packet = ContextPacket(
            email=pruned_email,
            history=history,
            memories=memories,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            metadata={
                "config": self.config.to_dict(),
                "history_count": len(history),
                "memory_count": len(memories),
            },
        )

        logger.info(
            "上下文构建完成：subject=%s, tokens~=%d",
            (pruned_email.get("subject", ""))[:30],
            packet.estimate_tokens(),
        )
        return packet

    # ------------------------------------------------------------------
    # 构建系统提示词
    # ------------------------------------------------------------------
    def _build_system_prompt(self, email: Dict[str, Any]) -> str:
        """
        构建系统提示词。

        优先使用 ContextConfig.system_prompt_template；
        若为空，使用内置默认模板；模板支持 {subject} / {sender} 占位符。

        Args:
            email: 邮件字典

        Returns:
            系统提示词字符串
        """
        template = (
            self.config.system_prompt_template
            or DEFAULT_SYSTEM_PROMPT_TEMPLATE
        )
        subject = email.get("subject", "") or "(无主题)"
        sender = email.get("from") or email.get("sender") or "(未知)"
        try:
            return template.format(subject=subject, sender=sender)
        except (KeyError, IndexError):
            # 模板里有未知占位符，直接返回原模板
            return template

    # ------------------------------------------------------------------
    # 构建用户提示词
    # ------------------------------------------------------------------
    def _build_user_prompt(
        self,
        email: Dict[str, Any],
        history: List[Dict[str, Any]],
        memories: List[Dict[str, Any]],
    ) -> str:
        """
        构建用户提示词：当前邮件信息 + 历史记录 + 相关记忆。

        根据 ContextConfig 决定是否包含摘要/行动项等。

        Args:
            email:    邮件字典（可能已被裁剪）
            history:  历史处理记录
            memories: 相关记忆

        Returns:
            用户提示词字符串
        """
        lines: List[str] = []

        # 当前邮件信息
        lines.append("===== 当前邮件 =====")
        lines.append(f"主题：{email.get('subject', '') or '(无主题)'}")
        lines.append(f"发件人：{email.get('from') or email.get('sender') or '(未知)'}")
        if email.get("date"):
            lines.append(f"日期：{email['date']}")
        snippet = email.get("snippet", "")
        if snippet:
            lines.append(f"摘要片段：{snippet}")
        if self.config.include_email_body and email.get("body"):
            lines.append(f"正文：{email['body']}")

        # 历史处理记录
        if history:
            lines.append("")
            lines.append("===== 历史处理记录 =====")
            for i, h in enumerate(history, 1):
                lines.append(f"[{i}] {self._format_history(h)}")

        # 相关记忆
        if memories:
            lines.append("")
            lines.append("===== 相关记忆 =====")
            for i, m in enumerate(memories, 1):
                lines.append(f"[{i}] {self._format_memory(m)}")

        # 任务说明
        lines.append("")
        lines.append("请基于以上信息完成邮件处理任务。")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 按 token 预算截断
    # ------------------------------------------------------------------
    def _truncate_to_budget(self, text: str) -> str:
        """
        按 token 预算截断文本。

        简单策略：token ≈ 字符数 / 3，超过预算则按字符截断并追加省略号。

        Args:
            text: 原始文本

        Returns:
            截断后的文本
        """
        if not text:
            return ""
        budget = self.config.token_budget
        if budget <= 0:
            return text
        max_chars = budget * 3  # token -> 字符数近似
        if len(text) <= max_chars:
            return text
        truncated = text[:max_chars]
        logger.info(
            "文本超长，截断 %d -> %d 字符（budget=%d tokens）",
            len(text), len(truncated), budget,
        )
        return truncated + "\n...(已截断)"

    # ------------------------------------------------------------------
    # 内部工具方法
    # ------------------------------------------------------------------
    @staticmethod
    def _build_query(email: Dict[str, Any]) -> str:
        """用主题 + 发件人 + 摘要组合作为记忆检索 query。"""
        parts = [
            str(email.get("subject", "") or ""),
            str(email.get("from") or email.get("sender") or ""),
            str(email.get("snippet", "") or ""),
        ]
        return " ".join(p for p in parts if p)

    def _prune_email(self, email: Dict[str, Any]) -> Dict[str, Any]:
        """
        根据配置裁剪邮件字段。

        include_email_body=False 时移除 body（保留 snippet），
        避免 token 浪费。

        Args:
            email: 原始邮件字典

        Returns:
            裁剪后的邮件字典（副本）
        """
        pruned = dict(email)
        if not self.config.include_email_body:
            pruned.pop("body", None)
        return pruned

    def _format_history(self, h: Dict[str, Any]) -> str:
        """格式化一条历史记录为字符串。"""
        parts = []
        if h.get("email_id"):
            parts.append(f"id={h['email_id']}")
        if h.get("subject"):
            parts.append(f"主题={h['subject']}")
        if h.get("category"):
            parts.append(f"类别={h['category']}")

        # 摘要 / 行动项：按配置决定是否包含
        if self.config.include_summary:
            summary = h.get("summary")
            summary_text = self._extract_summary_text(summary)
            if summary_text:
                parts.append(f"摘要={summary_text}")

        if self.config.include_actions:
            actions_text = self._extract_actions_text(h.get("actions"))
            if actions_text:
                parts.append(f"行动项={actions_text}")

        return " | ".join(parts) if parts else "(空记录)"

    def _format_memory(self, m: Dict[str, Any]) -> str:
        """格式化一条相关记忆为字符串。"""
        parts = []
        if m.get("subject"):
            parts.append(f"主题={m['subject']}")
        if m.get("sender"):
            parts.append(f"发件人={m['sender']}")
        if m.get("category"):
            parts.append(f"类别={m['category']}")
        if m.get("priority"):
            parts.append(f"优先级={m['priority']}")
        if m.get("timestamp"):
            parts.append(f"时间={m['timestamp']}")

        if self.config.include_summary:
            summary_text = self._extract_summary_text(m.get("summary"))
            if summary_text:
                parts.append(f"摘要={summary_text}")

        if self.config.include_actions:
            actions_text = self._extract_actions_text(m.get("actions"))
            if actions_text:
                parts.append(f"行动项={actions_text}")

        return " | ".join(parts) if parts else "(空记忆)"

    @staticmethod
    def _extract_summary_text(summary: Any) -> str:
        """从 summary 字段中提取摘要文本（兼容 dict / str）。"""
        if not summary:
            return ""
        if isinstance(summary, dict):
            return (
                summary.get("text")
                or summary.get("summary")
                or summary.get("content")
                or ""
            )
        return str(summary)

    @staticmethod
    def _extract_actions_text(actions: Any) -> str:
        """从 actions 字段中提取行动项文本（兼容 dict / list）。"""
        if not actions:
            return ""
        items: List[Any] = []
        if isinstance(actions, dict):
            items = (
                actions.get("items")
                or actions.get("actions")
                or actions.get("action_items")
                or []
            )
        elif isinstance(actions, list):
            items = actions
        if not items:
            return ""
        parts = []
        for a in items:
            if isinstance(a, dict):
                parts.append(
                    str(
                        a.get("description")
                        or a.get("action")
                        or a.get("text")
                        or a
                    )
                )
            else:
                parts.append(str(a))
        return "; ".join(parts)


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("ContextBuilder 自测")
    print("=" * 60)

    # 1. 默认配置构建
    builder = ContextBuilder()
    email = {
        "id": "e1",
        "subject": "项目周报提交提醒",
        "from": "boss@company.com",
        "date": "2025-08-14",
        "body": "请在本周五前提交项目A的周报。" * 50,  # 超长正文
        "snippet": "请在本周五前提交项目A的周报",
    }
    history = [
        {"email_id": "h1", "subject": "上周周报", "category": "work",
         "summary": {"text": "提醒上周周报"}, "actions": {"items": ["提交周报"]}},
        {"email_id": "h2", "subject": "月度总结", "category": "work"},
        {"email_id": "h3", "subject": "聚餐通知", "category": "personal"},
    ]

    packet = builder.build(email, history=history)
    print(f"\n--- 默认配置 ---")
    print(f"数据包：{packet}")
    assert packet.email["id"] == "e1"
    # include_email_body=False → body 被裁剪
    assert "body" not in packet.email
    # max_history_items=5 → 全部 3 条保留
    assert len(packet.history) == 3
    assert packet.system_prompt != ""
    assert "项目周报提交提醒" in packet.user_prompt
    print(f"\nsystem_prompt:\n{packet.system_prompt}")
    print(f"\nuser_prompt (前 300 字符):\n{packet.user_prompt[:300]}...")

    # 2. include_email_body=True
    builder2 = ContextBuilder(ContextConfig(include_email_body=True))
    packet2 = builder2.build(email, history=history)
    assert "body" in packet2.email
    print(f"\n--- include_email_body=True ---")
    print(f"邮件字段：{list(packet2.email.keys())}")

    # 3. 历史截断
    builder3 = ContextBuilder(ContextConfig(max_history_items=1))
    packet3 = builder3.build(email, history=history)
    assert len(packet3.history) == 1
    assert packet3.history[0]["email_id"] == "h3"  # 保留最近一条
    print(f"\n--- max_history_items=1 ---")
    print(f"历史条数：{len(packet3.history)}")

    # 4. token 预算截断
    builder4 = ContextBuilder(ContextConfig(
        include_email_body=True, token_budget=50,  # 很小的预算触发截断
    ))
    packet4 = builder4.build(email)
    # 截断后字符数应不超过 budget*3 + 省略号长度
    assert len(packet4.user_prompt) <= 50 * 3 + 20
    print(f"\n--- token_budget=50 截断 ---")
    print(f"user_prompt 长度：{len(packet4.user_prompt)}")

    # 5. 自定义系统提示词模板
    builder5 = ContextBuilder(ContextConfig(
        system_prompt_template="自定义助手 - 邮件主题：{subject}",
    ))
    packet5 = builder5.build(email)
    assert packet5.system_prompt == "自定义助手 - 邮件主题：项目周报提交提醒"
    assert "项目周报提交提醒" in packet5.system_prompt
    print(f"\n--- 自定义模板 ---")
    print(f"system_prompt: {packet5.system_prompt}")

    # 6. 搭配 memory_manager（不依赖 LLM）
    try:
        from agents.memory.memory_manager import MemoryManager
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmpdir:
            mm = MemoryManager(llm_client=None)
            mm.episodic_memory.store_path = os.path.join(tmpdir, "epi.json")
            # 预置一条历史
            mm.episodic_memory.store("m1", {
                "subject": "项目周报提交提醒",
                "sender": "boss@company.com",
                "date": "2025-08-07",
            }, {
                "classification": {"category": "work", "priority": "high"},
                "summary": {"text": "上周周报提醒"},
                "actions": {"items": ["提交上周周报"]},
            })

            builder6 = ContextBuilder(
                config=ContextConfig(max_memory_items=2),
                memory_manager=mm,
            )
            packet6 = builder6.build(email, history=[])
            print(f"\n--- 搭配 memory_manager ---")
            print(f"相关记忆条数：{len(packet6.memories)}")
            assert len(packet6.memories) >= 1
            assert "周报" in packet6.user_prompt
    except ImportError as e:
        print(f"\n跳过 memory_manager 测试（缺少依赖）：{e}")

    print("\n✅ ContextBuilder 自测通过")

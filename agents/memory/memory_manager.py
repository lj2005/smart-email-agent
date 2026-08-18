"""
MemoryManager —— 记忆管理器

设计目标：
    统一管理 WorkingMemory（短期）和 EpisodicMemory（长期），
    为 Agent 提供一站式记忆接口：会话管理、结果记录、历史检索、上下文构建。

核心流程：
    start_session(email)     开始处理新邮件 → 写入工作记忆
        ↓
    build_context(email)     构建上下文提示词（当前邮件 + 相关历史经验）
        ↓
    （Agent 用该上下文处理邮件）
        ↓
    record_result(result)    记录处理结果 → 工作记忆 + 情节记忆
        ↓
    end_session()            结束会话 → 清空工作记忆

智能检索：
    若传入 llm_client，get_relevant_memories 会先用 LLM 从自然语言查询中
    提取关键词，再做检索；未传入时回退到简单的分词检索。

典型用法：
    from agents.memory import MemoryManager

    manager = MemoryManager(llm_client)
    manager.start_session(email)
    context = manager.build_context(email)   # 含历史经验的提示词
    # ... Agent 处理邮件 ...
    manager.record_result(result)
    manager.end_session()

依赖：
    agents.memory.working_memory.WorkingMemory
    agents.memory.episodic_memory.EpisodicMemory
    可选 external.llm_client.LLMClient（用于智能检索，不传也能用）
"""

import os
import re
import sys
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from agents.memory.working_memory import WorkingMemory
from agents.memory.episodic_memory import EpisodicMemory


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("memory_manager")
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
# MemoryManager —— 记忆管理器
# ----------------------------------------------------------------------------
class MemoryManager:
    """
    记忆管理器：统一管理短期工作记忆与长期情节记忆。

    属性：
        working_memory:  WorkingMemory 实例（会话级）
        episodic_memory: EpisodicMemory 实例（持久化）
        llm_client:      可选 LLM 客户端，用于智能检索（关键词抽取）
    """

    # 上下文提示词中最多引用的历史记忆条数
    DEFAULT_TOP_K = 5

    def __init__(self, llm_client: Optional[Any] = None):
        """
        初始化记忆管理器。

        Args:
            llm_client: 可选 LLM 客户端实例，传入后启用智能检索（关键词抽取）
        """
        self.working_memory = WorkingMemory()
        self.episodic_memory = EpisodicMemory()
        self.llm_client = llm_client

        logger.info(
            "MemoryManager 初始化：llm=%s, 历史记录=%d",
            "已启用" if llm_client else "未启用", self.episodic_memory.count(),
        )

    # ------------------------------------------------------------------
    # 会话管理
    # ------------------------------------------------------------------
    def start_session(self, email: Dict[str, Any]) -> None:
        """
        开始处理新邮件：设置工作记忆的当前邮件。

        Args:
            email: 邮件字典 {id, subject, sender/from, date, body, snippet, ...}
        """
        self.working_memory.set_current(email)
        logger.info(
            "会话开始：subject=%s",
            (email or {}).get("subject", "")[:40],
        )

    def end_session(self) -> None:
        """结束会话：清空工作记忆。情节记忆保留（持久化）。"""
        self.working_memory.clear()
        logger.info("会话结束，工作记忆已清空")

    # ------------------------------------------------------------------
    # 记录处理结果
    # ------------------------------------------------------------------
    def record_result(self, result: Dict[str, Any]) -> None:
        """
        记录处理结果到工作记忆和情节记忆。

        会从 result 中提取邮件信息（email_id/subject/sender/date）和处理产物
        （classification/summary/actions），兼容 EmailOrchestrator 的输出结构。

        Args:
            result: 处理结果字典
        """
        result = result or {}
        # 1. 写入工作记忆（当前会话历史）
        self.working_memory.add_to_history(result)

        # 2. 写入情节记忆（持久化）
        email_id = result.get("email_id") or result.get("id") or ""
        email_data = {
            "subject": result.get("subject", ""),
            "sender": result.get("sender") or result.get("from") or "",
            "date": result.get("date", ""),
        }
        try:
            self.episodic_memory.store(email_id, email_data, result)
            self.episodic_memory.save()
            logger.info("处理结果已记录：email_id=%s", email_id)
        except Exception as e:
            logger.error("写入情节记忆失败：%s", e)

    # ------------------------------------------------------------------
    # 检索相关历史记忆
    # ------------------------------------------------------------------
    def get_relevant_memories(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
    ) -> List[Dict[str, Any]]:
        """
        获取与查询相关的历史记忆。

        若启用 LLM，先用 LLM 从自然语言查询中抽取关键词，再做检索；
        否则按空格/标点分词后检索。最后按命中次数聚合、去重，取 top_k。

        Args:
            query:  查询文本（如邮件主题、发件人、正文片段）
            top_k:  返回的最大条数

        Returns:
            相关历史记录列表（按命中次数降序，其次按时间倒序）
        """
        if not query:
            return []

        keywords = self._extract_keywords(query)
        logger.debug("检索关键词：%s", keywords)

        # 多关键词命中聚合：以 email_id 为主键去重，累加命中次数
        scored: Dict[str, Dict[str, Any]] = {}
        for kw in keywords:
            for r in self.episodic_memory.search_by_keyword(kw):
                # 主键：优先 email_id，缺失则用 subject 兜底，再缺失用 id()
                eid = r.get("email_id") or r.get("subject") or str(id(r))
                if eid in scored:
                    scored[eid]["score"] += 1
                else:
                    scored[eid] = {"record": r, "score": 1}

        # 按命中次数降序，其次按时间倒序
        ranked = sorted(
            scored.values(),
            key=lambda x: (x["score"], x["record"].get("timestamp", "")),
            reverse=True,
        )
        results = [item["record"] for item in ranked[:top_k]]
        logger.info("检索到 %d 条相关记忆（top_k=%d）", len(results), top_k)
        return results

    def _extract_keywords(self, query: str) -> List[str]:
        """
        从查询中提取关键词。

        启用 LLM 时用 chat_json 抽取；失败或未启用时回退到简单分词。

        Args:
            query: 查询文本

        Returns:
            关键词列表
        """
        if not query:
            return []

        # 优先用 LLM 抽取关键词
        if self.llm_client is not None:
            try:
                result = self.llm_client.chat_json(
                    message=(
                        f"请从下面这段文本中提取 3-5 个用于检索历史邮件记录的关键词，"
                        f"返回 JSON。\n文本：{query}"
                    ),
                    system_prompt="你是一个关键词抽取助手，只返回 JSON。",
                    schema={"keywords": "list[str]，3-5 个关键词"},
                    temperature=0.1,
                )
                kws = result.get("keywords", []) if isinstance(result, dict) else []
                if kws:
                    keywords = [str(k).strip() for k in kws if str(k).strip()]
                    if keywords:
                        return keywords
            except Exception as e:
                logger.warning("LLM 关键词抽取失败，回退分词：%s", e)

        # 回退：简单分词（按空格和常见标点切分，保留长度>=2 的片段）
        tokens = re.split(r"[\s,，。、;；:：!！?？()（）]+", query)
        return [t for t in tokens if len(t) >= 2]

    # ------------------------------------------------------------------
    # 构建上下文提示词
    # ------------------------------------------------------------------
    def build_context(self, email: Dict[str, Any]) -> str:
        """
        构建上下文提示词：当前邮件信息 + 相关历史处理经验。

        用 主题 + 发件人 + 摘要 组合作为 query 检索历史记忆，
        然后把当前邮件信息和历史经验格式化为文本，可直接拼入 Agent 的 prompt。

        Args:
            email: 邮件字典

        Returns:
            格式化的上下文文本
        """
        email = email or {}
        subject = email.get("subject", "") or "(无主题)"
        sender = email.get("sender") or email.get("from") or "(未知)"
        date = email.get("date", "") or "(未知)"
        snippet = email.get("snippet", "") or ""
        body = email.get("body", "") or ""

        # 用主题 + 发件人 + 摘要作为检索 query
        query = " ".join([subject, sender, snippet])

        memories = self.get_relevant_memories(query, top_k=self.DEFAULT_TOP_K)

        lines = []
        lines.append("===== 当前邮件信息 =====")
        lines.append(f"主题：{subject}")
        lines.append(f"发件人：{sender}")
        lines.append(f"日期：{date}")
        if snippet:
            lines.append(f"摘要：{snippet}")
        if body:
            # 正文截断，避免上下文过长
            truncated = body[:500] + ("..." if len(body) > 500 else "")
            lines.append(f"正文：{truncated}")

        lines.append("")
        lines.append("===== 相关历史处理经验 =====")
        if memories:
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
        else:
            lines.append("（暂无相关历史记录）")

        context = "\n".join(lines)
        logger.debug("构建上下文：%d 字符，引用 %d 条历史", len(context), len(memories))
        return context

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
    # 记忆系统摘要
    # ------------------------------------------------------------------
    def get_summary(self) -> Dict[str, Any]:
        """
        获取记忆系统摘要。

        Returns:
            {
                "working_memory": 工作记忆状态（当前邮件+历史）,
                "episodic_stats": 情节记忆统计,
            }
        """
        return {
            "working_memory": self.working_memory.get_context(),
            "episodic_stats": self.episodic_memory.get_stats(),
        }


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("MemoryManager 自测（不依赖 LLM）")
    print("=" * 60)

    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        # 用临时存储路径，避免污染默认数据文件
        manager = MemoryManager(llm_client=None)
        # 替换 episodic_memory 的存储路径到临时目录
        manager.episodic_memory.store_path = os.path.join(tmpdir, "episodic_memory.json")

        # 1. 预置几条历史记忆
        manager.episodic_memory.store("h1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2025-08-10",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报"]},
        })
        manager.episodic_memory.store("h2", {
            "subject": "周末爬山约伴",
            "sender": "friend@gmail.com",
            "date": "2025-08-09",
        }, {
            "classification": {"category": "personal", "priority": "low"},
            "summary": {"text": "约周末爬香山"},
            "actions": [],
        })

        # 2. 开始会话
        email = {
            "id": "e-new",
            "subject": "项目A周报提交提醒",
            "sender": "boss@company.com",
            "date": "2025-08-14",
            "body": "请在本周五前提交项目A的周报。",
            "snippet": "请在本周五前提交项目A的周报",
        }
        manager.start_session(email)
        print(f"\n工作记忆：{manager.working_memory}")

        # 3. 构建上下文（应检索到 h1 周报相关历史）
        context = manager.build_context(email)
        print("\n--- 构建的上下文 ---")
        print(context)
        assert "周报" in context, "上下文应包含历史周报记忆"

        # 4. 检索相关记忆
        memories = manager.get_relevant_memories("周报 boss", top_k=3)
        print(f"\n检索到 {len(memories)} 条相关记忆")
        assert len(memories) >= 1

        # 5. 记录处理结果
        manager.record_result({
            "email_id": "e-new",
            "subject": "项目A周报提交提醒",
            "sender": "boss@company.com",
            "date": "2025-08-14",
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交项目A周报"},
            "actions": {"items": ["周五前提交周报"]},
        })
        assert manager.working_memory.get_context()["history_count"] == 1

        # 6. 摘要
        summary = manager.get_summary()
        print(f"\n记忆系统摘要：episodic total={summary['episodic_stats']['total']}")
        assert summary["episodic_stats"]["total"] >= 3  # h1 + h2 + 新记录

        # 7. 结束会话
        manager.end_session()
        assert manager.working_memory.current_email is None
        print(f"\n会话结束后工作记忆：{manager.working_memory}")

    print("\n✅ MemoryManager 自测通过")

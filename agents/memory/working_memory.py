"""
WorkingMemory —— 工作记忆（短期记忆）

设计目标：
    存储当前会话的上下文信息，生命周期跟随单次邮件处理流程。
    会话开始时写入，会话结束（end_session）时清空，不持久化。

职责：
    - 保存当前正在处理的邮件
    - 记录当前会话中已处理的邮件结果（供同会话内后续步骤参考）
    - 提供受限的上下文窗口（最近 N 条历史），避免上下文膨胀

与 EpisodicMemory 的区别：
    WorkingMemory  → 内存态、会话级、不持久化
    EpisodicMemory → 持久化、跨会话、JSON 文件存储

典型用法：
    wm = WorkingMemory()
    wm.set_current(email)
    wm.add_to_history(result)
    context = wm.get_context()   # {"current_email": ..., "recent_history": [...]}
    wm.clear()
"""

import logging
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("working_memory")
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
# WorkingMemory —— 工作记忆（短期）
# ----------------------------------------------------------------------------
class WorkingMemory:
    """
    工作记忆（短期记忆）。

    生命周期跟随单次邮件处理流程：会话开始时写入，会话结束时清空。
    仅存在于内存，不做持久化。

    属性：
        current_email:      当前正在处理的邮件（dict 或 None）
        processing_history: 当前会话中已处理的邮件记录列表
        context_window:     上下文窗口大小（get_context 返回最近 N 条历史）
    """

    def __init__(self, context_window: int = 10):
        """
        初始化工作记忆。

        Args:
            context_window: 上下文窗口大小，控制 get_context 返回的历史条数
        """
        self.current_email: Optional[Dict[str, Any]] = None
        self.processing_history: List[Dict[str, Any]] = []
        self.context_window: int = context_window

        logger.debug(
            "WorkingMemory 初始化：context_window=%d", self.context_window
        )

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def set_current(self, email: Dict[str, Any]) -> None:
        """
        设置当前正在处理的邮件。

        Args:
            email: 邮件字典，结构 {id, subject, sender, date, body, snippet, ...}
        """
        self.current_email = dict(email) if email else None
        logger.debug(
            "设置当前邮件：subject=%s",
            (email or {}).get("subject", "")[:40],
        )

    def add_to_history(self, result: Dict[str, Any]) -> None:
        """
        添加一条处理结果到当前会话历史。

        Args:
            result: 处理结果字典（分类、摘要、行动项、草稿等）
        """
        if not result:
            return
        self.processing_history.append(dict(result))
        logger.debug(
            "添加处理记录到历史（累计 %d 条）", len(self.processing_history)
        )

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def get_context(self) -> Dict[str, Any]:
        """
        获取当前上下文：当前邮件 + 最近 N 条历史记录。

        N 由 context_window 控制，避免上下文过长。

        Returns:
            {
                "current_email":   当前邮件 dict 或 None,
                "recent_history":  最近 N 条处理记录列表,
                "history_count":   当前会话历史总数,
            }
        """
        if self.context_window > 0:
            recent = self.processing_history[-self.context_window:]
        else:
            recent = []
        return {
            "current_email": self.current_email,
            "recent_history": recent,
            "history_count": len(self.processing_history),
        }

    # ------------------------------------------------------------------
    # 清空
    # ------------------------------------------------------------------
    def clear(self) -> None:
        """清空工作记忆（当前邮件 + 处理历史）。"""
        self.current_email = None
        self.processing_history = []
        logger.debug("WorkingMemory 已清空")

    # ------------------------------------------------------------------
    # 序列化 / 反序列化（便于跨进程传递或调试导出）
    # ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典。"""
        return {
            "current_email": self.current_email,
            "processing_history": self.processing_history,
            "context_window": self.context_window,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkingMemory":
        """
        从字典反序列化构建 WorkingMemory。

        Args:
            data: to_dict() 产生的字典
        """
        data = data or {}
        obj = cls(context_window=data.get("context_window", 10))
        obj.current_email = data.get("current_email")
        obj.processing_history = list(data.get("processing_history", []) or [])
        return obj

    def __repr__(self) -> str:
        return (
            f"WorkingMemory(current={'有' if self.current_email else '无'}, "
            f"history={len(self.processing_history)}, "
            f"window={self.context_window})"
        )


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("WorkingMemory 自测")
    print("=" * 60)

    wm = WorkingMemory(context_window=3)

    # 1. 设置当前邮件
    wm.set_current({
        "id": "e1",
        "subject": "项目周报提醒",
        "sender": "boss@company.com",
        "date": "2025-08-14",
        "body": "请在周五前提交周报",
        "snippet": "请在周五前提交周报",
    })
    print(f"\n当前邮件：{wm.current_email['subject']}")

    # 2. 添加历史记录（超过 context_window 测试截断）
    for i in range(5):
        wm.add_to_history({"email_id": f"h{i}", "category": "work", "priority": "medium"})

    # 3. 获取上下文
    ctx = wm.get_context()
    print(f"历史总数：{ctx['history_count']}")
    print(f"上下文窗口内历史条数：{len(ctx['recent_history'])}")
    assert ctx["history_count"] == 5
    assert len(ctx["recent_history"]) == 3, "上下文窗口截断失败"

    # 4. 序列化 / 反序列化
    data = wm.to_dict()
    wm2 = WorkingMemory.from_dict(data)
    assert wm2.context_window == 3
    assert len(wm2.processing_history) == 5
    assert wm2.current_email is not None
    print(f"反序列化后历史条数：{len(wm2.processing_history)}，当前邮件：{wm2.current_email['subject']}")

    # 5. 清空
    wm.clear()
    assert wm.current_email is None
    assert len(wm.processing_history) == 0
    print(f"清空后：{wm}")

    print("\n✅ WorkingMemory 自测通过")

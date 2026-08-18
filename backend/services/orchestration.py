"""
OrchestrationService —— 编排服务层（业务级编排封装）。

在 OrchestratorService（异步任务 + 单例管理）之上，面向业务场景提供：
- process_batch：批量处理邮件 + 写入记忆系统
- process_one：  单封处理 + 写入记忆系统
- get_pipeline_status：获取编排管道整体运行状态
- get_processing_history：从记忆系统查询历史处理记录

与 agents/orchestrator/EmailOrchestrator 的关系：
    EmailOrchestrator 负责"处理单封邮件的 pipeline"（分类→摘要→抽取→起草），
    OrchestrationService 负责"多封邮件的批量调度 + 与记忆系统的联动"。

依赖：
    agents.orchestrator.EmailOrchestrator
    agents.memory.MemoryManager
"""

import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ==========================================================================
# OrchestrationService
# ==========================================================================

class OrchestrationService:
    """
    编排服务层（业务级封装）。

    组合 EmailOrchestrator（邮件处理 pipeline）与 MemoryManager（记忆系统），
    提供批量处理、状态查询、历史回溯等能力。

    参数：
        email_orchestrator: EmailOrchestrator 实例（可选，None 时延迟创建）
        memory_manager:     MemoryManager 实例（可选，None 时跳过记忆写入）
    """

    def __init__(
        self,
        email_orchestrator: Optional[Any] = None,
        memory_manager: Optional[Any] = None,
    ):
        """
        初始化编排服务。

        Args:
            email_orchestrator: 邮件编排器实例（可选）
            memory_manager:     记忆管理器实例（可选，用于记录处理结果）
        """
        self.email_orchestrator = email_orchestrator
        self.memory_manager = memory_manager

        # 简单的运行时状态（统计 + 最近处理列表）
        self._status: Dict[str, Any] = {
            "pipeline": "idle",        # idle / running / error
            "last_started_at": 0.0,
            "last_finished_at": 0.0,
            "last_error": "",
            "batches_processed": 0,
            "emails_processed": 0,
            "emails_failed": 0,
        }
        self._history: List[Dict[str, Any]] = []   # 进程内简版历史
        self._max_history = 100

        logger.info(
            "OrchestrationService 初始化：orchestrator=%s, memory_manager=%s",
            type(email_orchestrator).__name__ if email_orchestrator else "None",
            type(memory_manager).__name__ if memory_manager else "None",
        )

    # ------------------------------------------------------------------
    # 内部辅助：获取/懒加载编排器
    # ------------------------------------------------------------------
    def _get_orchestrator(self) -> Any:
        """获取 EmailOrchestrator，未注入时按默认参数延迟创建。"""
        if self.email_orchestrator is None:
            try:
                from agents.orchestrator import EmailOrchestrator
                self.email_orchestrator = EmailOrchestrator()
                logger.info("OrchestrationService: EmailOrchestrator 延迟创建完成")
            except Exception as e:
                logger.error("EmailOrchestrator 创建失败：%s", e)
                raise
        return self.email_orchestrator

    # ------------------------------------------------------------------
    # 批量处理
    # ------------------------------------------------------------------
    def process_batch(self, emails: List[Any]) -> Dict[str, Any]:
        """
        批量处理邮件列表：逐个调用 orchestrator，并写入记忆系统。

        Args:
            emails: 邮件列表（每个元素为 dict 或 EmailItem-like 对象）

        Returns:
            {
                "total": 总数,
                "successful": 成功数,
                "failed": 失败数,
                "results": [单封处理结果...],
            }
        """
        self._status["pipeline"] = "running"
        self._status["last_started_at"] = time.time()
        self._status["last_error"] = ""

        total = len(emails or [])
        logger.info("开始批量处理：共 %d 封邮件", total)

        results: List[Dict[str, Any]] = []
        successful = 0
        failed = 0

        try:
            orch = self._get_orchestrator()

            for idx, email in enumerate(emails or [], 1):
                try:
                    logger.info("处理第 %d/%d 封邮件", idx, total)
                    result = self.process_one(email)
                    results.append(result)
                    if result.get("status") == "error":
                        failed += 1
                    else:
                        successful += 1
                except Exception as e:
                    failed += 1
                    logger.error("第 %d 封邮件处理异常：%s", idx, e)
                    results.append({
                        "email_id": str(getattr(email, "id", None) or (email if isinstance(email, dict) else {}).get("id", "")),
                        "subject": str(getattr(email, "subject", None) or (email if isinstance(email, dict) else {}).get("subject", "")),
                        "status": "error",
                        "error": str(e),
                    })

        except Exception as e:
            self._status["last_error"] = str(e)
            self._status["pipeline"] = "error"
            logger.error("批量处理过程异常：%s", e)
        else:
            self._status["pipeline"] = "idle"

        # 更新状态
        self._status["last_finished_at"] = time.time()
        self._status["batches_processed"] += 1
        self._status["emails_processed"] += successful
        self._status["emails_failed"] += failed

        summary = {
            "total": total,
            "successful": successful,
            "failed": failed,
            "results": results,
        }
        logger.info(
            "批量处理完成：total=%d, successful=%d, failed=%d",
            total, successful, failed,
        )
        return summary

    # ------------------------------------------------------------------
    # 单封处理 + 记忆写入
    # ------------------------------------------------------------------
    def process_one(self, email: Any) -> Dict[str, Any]:
        """
        处理单封邮件，并写入记忆系统（如果配置了 MemoryManager）。

        Args:
            email: 单封邮件（dict 或 EmailItem-like 对象）

        Returns:
            处理结果 dict（结构同 ProcessResult）
        """
        orch = self._get_orchestrator()

        # dict 化：兼容 pydantic model / plain dict
        if isinstance(email, dict):
            email_dict = dict(email)
        elif hasattr(email, "model_dump"):
            email_dict = email.model_dump()
        elif hasattr(email, "dict"):
            email_dict = email.dict()
        else:
            email_dict = {"id": getattr(email, "id", None),
                          "subject": getattr(email, "subject", ""),
                          "sender": getattr(email, "sender", None) or getattr(email, "from", None),
                          "body": getattr(email, "body", ""),
                          "date": getattr(email, "date", "")}

        logger.info(
            "处理单封邮件：subject=%r, id=%s",
            email_dict.get("subject") or "(无主题)",
            email_dict.get("id") or "(无ID)",
        )

        # 1) 记忆：开始 session（如果有 MemoryManager）
        if self.memory_manager is not None:
            try:
                start_fn = getattr(self.memory_manager, "start_session", None)
                if callable(start_fn):
                    start_fn(email_dict)
            except Exception as e:
                logger.warning("记忆 start_session 失败：%s", e)

        # 2) 调用编排器处理
        try:
            # 支持 process_one(email) 或 process(email) 两种接口
            if hasattr(orch, "process_one"):
                result_raw = orch.process_one(email_dict)
            elif hasattr(orch, "process"):
                result_raw = orch.process(email_dict)
            else:
                raise RuntimeError("EmailOrchestrator 无 process_one / process 方法")
        except Exception as e:
            logger.error("编排器处理失败：%s", e)
            result_raw = {
                "status": "error",
                "error": str(e),
            }

        # 规范化结果
        if isinstance(result_raw, dict):
            result = dict(result_raw)
        elif hasattr(result_raw, "model_dump"):
            result = result_raw.model_dump()
        elif hasattr(result_raw, "dict"):
            result = result_raw.dict()
        else:
            result = {"status": "ok", "raw": str(result_raw)}

        # 补齐必要字段
        result.setdefault("email_id", email_dict.get("id", ""))
        result.setdefault("subject", email_dict.get("subject", ""))
        result.setdefault("sender", email_dict.get("sender") or email_dict.get("from", ""))
        result.setdefault("date", email_dict.get("date", ""))
        result.setdefault("status", "ok")

        # 3) 记忆：记录结果 + 结束 session
        if self.memory_manager is not None:
            try:
                record_fn = getattr(self.memory_manager, "record_result", None)
                if callable(record_fn):
                    record_fn(result)
                end_fn = getattr(self.memory_manager, "end_session", None)
                if callable(end_fn):
                    end_fn()
            except Exception as e:
                logger.warning("记忆 record_result/end_session 失败：%s", e)

        # 4) 记录进程内历史（供 get_processing_history 使用）
        self._append_history({
            "email_id": result.get("email_id", ""),
            "subject": result.get("subject", ""),
            "sender": result.get("sender", ""),
            "status": result.get("status", ""),
            "processed_at": time.time(),
            "classification": result.get("classification"),
            "summary": result.get("summary"),
        })

        return result

    # ------------------------------------------------------------------
    # 获取管道状态
    # ------------------------------------------------------------------
    def get_pipeline_status(self) -> Dict[str, Any]:
        """
        获取编排管道整体运行状态。

        Returns:
            {
                "pipeline": idle/running/error,
                "batches_processed": 已处理批次数,
                "emails_processed":  已处理邮件总数,
                "emails_failed":     失败邮件总数,
                "last_started_at":   最近一次开始时间戳,
                "last_finished_at":  最近一次完成时间戳,
                "last_error":        最近一次错误信息,
                "orchestrator_stats": EmailOrchestrator.get_stats()（若可用）,
            }
        """
        status = dict(self._status)

        # 尝试拼接编排器的详细统计
        if self.email_orchestrator is not None:
            try:
                get_stats_fn = getattr(self.email_orchestrator, "get_stats", None)
                if callable(get_stats_fn):
                    status["orchestrator_stats"] = get_stats_fn()
            except Exception as e:
                logger.warning("获取编排器统计失败：%s", e)

        return status

    # ------------------------------------------------------------------
    # 获取处理历史
    # ------------------------------------------------------------------
    def get_processing_history(self, limit: int = 10) -> List[Dict[str, Any]]:
        """
        获取最近的处理历史记录。

        优先级：
            1) 记忆系统（MemoryManager）的历史记录（若可用）
            2) 进程内简版历史 _history

        Args:
            limit: 返回条目数上限（默认 10）

        Returns:
            历史记录列表（最近的在前）
        """
        limit = max(1, int(limit))

        # 1) 优先从 MemoryManager 获取
        if self.memory_manager is not None:
            try:
                # 兼容多种方法名
                for method_name in ("get_history", "get_processing_history", "list_history",
                                    "retrieve_history", "search"):
                    fn = getattr(self.memory_manager, method_name, None)
                    if callable(fn):
                        try:
                            result = fn(limit=limit)
                        except TypeError:
                            try:
                                result = fn(query="", top_k=limit)
                            except Exception:
                                continue
                        if isinstance(result, list) and result:
                            logger.info("从记忆系统获取历史：%d 条", len(result))
                            return result[:limit]
            except Exception as e:
                logger.warning("从记忆系统获取历史失败，回退进程内历史：%s", e)

        # 2) 回退：进程内简版历史
        return list(self._history[:limit])

    # ------------------------------------------------------------------
    # 内部辅助：维护进程内历史
    # ------------------------------------------------------------------
    def _append_history(self, entry: Dict[str, Any]) -> None:
        """把一条记录插入历史（头部插入，保持上限）。"""
        self._history.insert(0, entry)
        if len(self._history) > self._max_history:
            self._history = self._history[: self._max_history]

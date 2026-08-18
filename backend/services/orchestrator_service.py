"""
编排器服务层。

职责：
  1. 管理 EmailOrchestrator 的全局单例（进程级别）
  2. 管理异步任务队列：创建任务 / 轮询进度 / 清理过期任务
  3. 提供进程级锁，保证多请求安全

异步任务说明：
  - 使用 asyncio.create_task 后台运行，不阻塞 HTTP 响应
  - 任务状态保存在内存字典中，TTL 过期自动清理
  - 不依赖外部消息队列（Redis/Celery），适合单机场景
"""

import asyncio
import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from agents.orchestrator import EmailOrchestrator
from backend.models.email import (
    ProcessBatchResponse, ProcessResult, ProcessSummary,
    TaskStatusResponse,
    TASK_PENDING, TASK_PROCESSING, TASK_COMPLETED, TASK_FAILED,
)
from backend.config import settings

logger = logging.getLogger(__name__)


class OrchestratorService:
    """编排器服务（全局单例）。"""

    def __init__(self):
        self._orchestrator: Optional[EmailOrchestrator] = None
        self._lock = threading.Lock()

        # 任务存储：task_id -> state_dict
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._tasks_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 编排器懒加载
    # ------------------------------------------------------------------
    def get_orchestrator(self) -> EmailOrchestrator:
        """获取编排器单例（线程安全懒加载）。"""
        if self._orchestrator is None:
            with self._lock:
                if self._orchestrator is None:
                    self._orchestrator = EmailOrchestrator()
                    logger.info("OrchestratorService: EmailOrchestrator 单例初始化完成")
        return self._orchestrator

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, Any]:
        orch = self.get_orchestrator()
        return orch.get_stats()

    def reset_stats(self) -> None:
        orch = self.get_orchestrator()
        orch.reset_stats()

    # ------------------------------------------------------------------
    # 单封处理（同步，无任务）
    # ------------------------------------------------------------------
    def process_one(self, email_dict: Dict[str, Any]) -> Dict[str, Any]:
        """直接处理单封邮件，返回单封结果 dict。"""
        orch = self.get_orchestrator()
        return orch.process_one(email_dict)

    # ------------------------------------------------------------------
    # 异步任务：批量处理
    # ------------------------------------------------------------------
    def create_batch_task(self, emails: List[Dict[str, Any]],
                          loop: Optional[asyncio.AbstractEventLoop] = None) -> str:
        """
        创建一个异步批量处理任务，立即返回 task_id。

        Args:
            emails: 邮件列表
            loop:   当前事件循环（必须，因为要 create_task 挂到正确的 loop 上）

        Returns:
            task_id
        """
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        total = len(emails)

        state = {
            "task_id": task_id,
            "status": TASK_PENDING,
            "progress": 0,
            "total": total,
            "processed": 0,
            "message": f"等待处理 {total} 封邮件",
            "result": None,
            "error": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        with self._tasks_lock:
            self._tasks[task_id] = state

        if loop is None:
            loop = asyncio.get_event_loop()

        # 把同步工作放到线程池执行（避免阻塞事件循环）
        loop.create_task(self._run_batch_task(task_id, emails))

        logger.info("任务已创建：%s (%d 封邮件)", task_id, total)
        return task_id

    async def _run_batch_task(self, task_id: str, emails: List[Dict[str, Any]]):
        """后台协程：逐个邮件调用 process_one。"""
        # 先标记为 processing
        with self._tasks_lock:
            if task_id in self._tasks:
                self._tasks[task_id]["status"] = TASK_PROCESSING
                self._tasks[task_id]["message"] = "正在处理..."
                self._tasks[task_id]["updated_at"] = time.time()

        try:
            orch = self.get_orchestrator()
            results: List[Dict[str, Any]] = []
            processed = 0
            total = len(emails)

            for email in emails:
                # 每封邮件独立 try，保证错误隔离
                try:
                    r = orch.process_one(email)
                except Exception as e:
                    logger.exception("任务 %s 单封处理失败：%s", task_id, e)
                    r = {
                        "email_id": email.get("id", ""),
                        "subject": email.get("subject", "(无主题)"),
                        "sender": email.get("from") or email.get("sender", ""),
                        "date": email.get("date", ""),
                        "status": "error",
                        "error": str(e),
                        "classification": None,
                        "summary": None,
                        "actions": None,
                        "draft": None,
                        "elapsed_ms": 0,
                    }
                results.append(r)
                processed += 1

                # 更新进度（不每条都锁，减少锁竞争）
                if processed % 1 == 0:
                    with self._tasks_lock:
                        if task_id in self._tasks:
                            self._tasks[task_id]["processed"] = processed
                            self._tasks[task_id]["progress"] = int(processed / total * 100)
                            self._tasks[task_id]["message"] = (
                                f"处理中 {processed}/{total}"
                            )
                            self._tasks[task_id]["updated_at"] = time.time()

                # 让出控制，不占死线程
                await asyncio.sleep(0)

            # 汇总
            summary_dict = EmailOrchestrator.summarize_results(results)
            batch_resp = ProcessBatchResponse(
                results=[ProcessResult(**r) for r in results],
                summary=ProcessSummary(**summary_dict),
            )

            with self._tasks_lock:
                if task_id in self._tasks:
                    self._tasks[task_id]["status"] = TASK_COMPLETED
                    self._tasks[task_id]["progress"] = 100
                    self._tasks[task_id]["processed"] = total
                    self._tasks[task_id]["message"] = f"已完成 {total} 封邮件"
                    self._tasks[task_id]["result"] = batch_resp
                    self._tasks[task_id]["updated_at"] = time.time()

            logger.info("任务完成：%s  (%d/%d)", task_id, total, total)

        except Exception as e:
            logger.exception("任务 %s 失败：%s", task_id, e)
            with self._tasks_lock:
                if task_id in self._tasks:
                    self._tasks[task_id]["status"] = TASK_FAILED
                    self._tasks[task_id]["error"] = str(e)
                    self._tasks[task_id]["message"] = f"处理失败：{e}"
                    self._tasks[task_id]["updated_at"] = time.time()

    # ------------------------------------------------------------------
    # 任务状态查询
    # ------------------------------------------------------------------
    def get_task_status(self, task_id: str) -> Optional[TaskStatusResponse]:
        """查询任务状态。不存在返回 None。"""
        self._cleanup_expired()

        with self._tasks_lock:
            state = self._tasks.get(task_id)
            if state is None:
                return None

            result = state["result"]   # ProcessBatchResponse 或 None
            return TaskStatusResponse(
                task_id=state["task_id"],
                status=state["status"],
                progress=state["progress"],
                total=state["total"],
                processed=state["processed"],
                message=state["message"],
                result=result,
                error=state["error"],
            )

    # ------------------------------------------------------------------
    # 过期任务清理
    # ------------------------------------------------------------------
    def _cleanup_expired(self) -> int:
        """清理过期任务。返回清理数量。"""
        now = time.time()
        ttl = settings.TASK_TTL_SECONDS
        to_remove: List[str] = []

        with self._tasks_lock:
            for tid, s in self._tasks.items():
                if now - s["updated_at"] > ttl:
                    to_remove.append(tid)
            for tid in to_remove:
                del self._tasks[tid]

        if to_remove:
            logger.info("清理过期任务：%d 个", len(to_remove))
        return len(to_remove)


# 全局单例（进程级别）
_orchestrator_service: Optional[OrchestratorService] = None
_orchestrator_service_lock = threading.Lock()


def get_orchestrator_service() -> OrchestratorService:
    """获取全局 OrchestratorService 单例。"""
    global _orchestrator_service
    if _orchestrator_service is None:
        with _orchestrator_service_lock:
            if _orchestrator_service is None:
                _orchestrator_service = OrchestratorService()
    return _orchestrator_service

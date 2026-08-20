"""
Benchmark Runner —— 开发集调优评测执行器

设计目标：
    调用 orchestrator.process_one() 处理开发集邮件，
    记录SQLite状态变化，计算开发集调优指标，汇总结果。

流程：
    1. 清理数据库旧记录
    2. 逐封处理开发集邮件
    3. 模拟API路由层存储写入
    4. 每封处理后记录数据库状态
    5. 计算指标（分类/摘要/行动项/草稿/分层/状态/延迟）
    6. 汇总输出结构化结果

典型用法：
    from evaluation.benchmark_runner import BenchmarkRunner

    runner = BenchmarkRunner(orchestrator)
    results = runner.run_batch(DEV_SET)  # 开发集
"""

import json
import logging
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 独立运行时把 smart_email_agent 根目录加入 sys.path
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from evaluation.benchmark_metrics import (
    compute_action_f1,
    check_format_compliance,
    check_layer_decision,
    check_state_changes,
    check_confidence_range,
    check_summary_coverage,
    check_draft_keywords,
    check_needs_reply,
)
from backend.services.draft_service import DraftService
from external.task_store import TaskStore

# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("benchmark_runner")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)


# ----------------------------------------------------------------------------
# BenchmarkRunner —— 评测执行器
# ----------------------------------------------------------------------------
class BenchmarkRunner:
    """
     Benchmark开发集调优评测执行器。

    负责：
        1. 调用 orchestrator.process_one() 处理开发集邮件
        2. 模拟API路由层存储写入
        3. 记录数据库状态变化
        4. 计算所有开发集调优指标
        5. 汇总输出结果


    属性：
        orchestrator: EmailOrchestrator 实例
        drafts_db_path: drafts.db 路径
        tasks_db_path: tasks.db 路径
    """

    def __init__(
        self,
        orchestrator,
        drafts_db_path: Optional[str] = None,
        tasks_db_path: Optional[str] = None,
    ):
        """
        初始化评测执行器。

        Args:
            orchestrator: EmailOrchestrator 实例
            drafts_db_path: 草稿数据库路径（默认 data/drafts.db）
            tasks_db_path: 任务数据库路径（默认 data/tasks.db）
        """
        self.orchestrator = orchestrator

        # 数据库路径
        data_dir = Path(_ROOT) / "data"
        self.drafts_db_path = drafts_db_path or str(data_dir / "drafts.db")
        self.tasks_db_path = tasks_db_path or str(data_dir / "tasks.db")

        logger.info(
            "BenchmarkRunner 初始化：drafts=%s, tasks=%s",
            self.drafts_db_path, self.tasks_db_path,
        )

    # ------------------------------------------------------------------
    # 数据库状态快照
    # ------------------------------------------------------------------
    def _count_drafts(self, source_email_id: str) -> int:
        """
        查询指定邮件ID对应的草稿数。

        Args:
            source_email_id: 来源邮件ID

        Returns:
            草稿数
        """
        try:
            conn = sqlite3.connect(self.drafts_db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM drafts WHERE source_email_id = ?",
                (source_email_id,),
            )
            count = cursor.fetchone()[0]
            conn.close()
            return count
        except Exception as e:
            logger.warning("查询草稿数失败：%s", e)
            return -1

    def _count_tasks(self, source_email_id: str) -> int:
        """
        查询指定邮件ID对应的任务数。

        Args:
            source_email_id: 来源邮件ID

        Returns:
            任务数
        """
        try:
            conn = sqlite3.connect(self.tasks_db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM tasks WHERE source_email_id = ?",
                (source_email_id,),
            )
            count = cursor.fetchone()[0]
            conn.close()
            return count
        except Exception as e:
            logger.warning("查询任务数失败：%s", e)
            return -1

    def _clear_email_records(self, source_email_id: str) -> None:
        """
        清除指定邮件的草稿和任务记录（跑单条用例前调用，确保干净状态）。

        Args:
            source_email_id: 来源邮件ID
        """
        try:
            conn = sqlite3.connect(self.drafts_db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM drafts WHERE source_email_id = ?",
                (source_email_id,),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning("清理草稿失败：%s", e)

        try:
            conn = sqlite3.connect(self.tasks_db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM tasks WHERE source_email_id = ?",
                (source_email_id,),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning("清理任务失败：%s", e)

    def _persist_results(self, email: Dict[str, Any], result: Dict[str, Any]) -> None:
        """
        模拟API路由层的存储写入逻辑。
        把处理结果写入 drafts.db 和 tasks.db。

        Args:
            email: 输入邮件
            result: process_one() 的返回结果
        """
        email_id = email.get("id", "")

        # 写入草稿
        try:
            draft_service = DraftService()
            created_draft = draft_service.create_from_process_result(result)
            if created_draft:
                logger.debug("草稿写入成功：draft_id=%s", created_draft.draft_id)
            else:
                logger.debug("草稿跳过写入（skip或无草稿）")
        except Exception as e:
            logger.warning("草稿写入失败：%s", e)

        # 写入任务
        actions = result.get("actions") or {}
        action_items = actions.get("action_items", []) or []
        if action_items:
            try:
                task_store = TaskStore()
                source_email = {
                    "id": email_id,
                    "subject": email.get("subject", ""),
                    "sender": email.get("from", ""),
                    "date": email.get("date", ""),
                }
                for item in action_items:
                    task_store.add(
                        action=item.get("action", ""),
                        deadline=item.get("deadline"),
                        priority=item.get("priority", "medium"),
                        assignee=item.get("assignee", "待定"),
                        source_email=source_email,
                        source_text=item.get("source_text", ""),
                    )
                logger.debug("任务写入成功：%d条", len(action_items))
            except Exception as e:
                logger.warning("任务写入失败：%s", e)

    # ------------------------------------------------------------------
    # 单条用例评测
    # ------------------------------------------------------------------
    def run_single_case(self, case: Dict[str, Any]) -> Dict[str, Any]:
        """
        评测单条测试用例。

        Args:
            case: 测试用例 {"id", "difficulty", "email", "expected"}

        Returns:
            完整评测结果（包含所有指标和中间输出）
        """
        case_id = case.get("id", "?")
        email = case.get("email", {})
        expected = case.get("expected", {})
        email_id = email.get("id", "")

        logger.info("开始评测：%s - %s", case_id, email.get("subject", ""))

        # 1. 清理该邮件的旧记录（确保干净状态）
        self._clear_email_records(email_id)

        # 2. 记录处理前数据库状态
        pre_drafts = self._count_drafts(email_id)
        pre_tasks = self._count_tasks(email_id)

        # 3. 调用 orchestrator.process_one()
        start_time = time.time()
        try:
            agent_output = self.orchestrator.process_one(email)
            latency_ms = int((time.time() - start_time) * 1000)
            status = "ok"
            error = ""
        except Exception as e:
            latency_ms = int((time.time() - start_time) * 1000)
            agent_output = None
            status = "error"
            error = str(e)
            logger.error("处理失败：%s - %s", case_id, e)
        # 3.5 模拟API路由层的存储写入
        if agent_output is not None and agent_output.get("status") == "ok":
            self._persist_results(email, agent_output)

        # 4. 记录处理后数据库状态
        post_drafts = self._count_drafts(email_id)
        post_tasks = self._count_tasks(email_id)

        # 5. 提取各模块输出
        classification = (agent_output or {}).get("classification") or {}
        summary = (agent_output or {}).get("summary") or {}
        actions = (agent_output or {}).get("actions") or {}
        draft = (agent_output or {}).get("draft") or {}

        # 6. 计算指标
        metrics = self._compute_metrics(
            case=case,
            agent_output=agent_output,
            classification=classification,
            summary=summary,
            actions=actions,
            draft=draft,
            pre_drafts=pre_drafts,
            pre_tasks=pre_tasks,
            post_drafts=post_drafts,
            post_tasks=post_tasks,
            latency_ms=latency_ms,
            status=status,
            error=error,
        )

        return {
            "case_id": case_id,
            "difficulty": case.get("difficulty", ""),
            "email_subject": email.get("subject", ""),
            "status": status,
            "error": error,
            "latency_ms": latency_ms,
            "agent_output": agent_output,
            "pre_state": {"drafts": pre_drafts, "tasks": pre_tasks},
            "post_state": {"drafts": post_drafts, "tasks": post_tasks},
            "metrics": metrics,
        }

    # ------------------------------------------------------------------
    # 批量评测
    # ------------------------------------------------------------------
    def run_batch(self, cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        批量评测测试用例。

        Args:
            cases: 测试用例列表

        Returns:
            评测结果列表
        """
        results = []
        total = len(cases)

        for idx, case in enumerate(cases, 1):
            logger.info("[%d/%d] 评测中...", idx, total)
            result = self.run_single_case(case)
            results.append(result)

            # 打印简洁进度
            case_id = result["case_id"]
            status_icon = "✅" if result["status"] == "ok" else "❌"
            metrics = result["metrics"]
            print(f"  [{idx}/{total}] {status_icon} {case_id} "
                  f"分类={'✅' if metrics['category_match'] else '❌'} "
                  f"分层={'✅' if metrics['layer_match'] else '❌'} "
                  f"F1={metrics['action_f1']:.2f} "
                  f"状态={'✅' if metrics['state_match'] else '❌'} "
                  f"({result['latency_ms']}ms)")

        return results

    # ------------------------------------------------------------------
    # 汇总结果
    # ------------------------------------------------------------------
    def summarize(self, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        汇总批量评测结果。

        Args:
            results: run_batch() 返回的结果列表

        Returns:
            汇总统计dict
        """
        total = len(results)
        if total == 0:
            return {"total": 0}

        # 统计各项指标
        successful = sum(1 for r in results if r["status"] == "ok")
        failed = total - successful

        category_correct = sum(1 for r in results if r["metrics"].get("category_match", False))
        needs_reply_correct = sum(1 for r in results if r["metrics"].get("needs_reply_match", False))
        format_correct = sum(1 for r in results if r["metrics"].get("format_compliance", False))
        layer_correct = sum(1 for r in results if r["metrics"].get("layer_match", False))
        state_correct = sum(1 for r in results if r["metrics"].get("state_match", False))

        action_f1_scores = [r["metrics"].get("action_f1", 0.0) for r in results]
        avg_action_f1 = sum(action_f1_scores) / total if total else 0.0

        summary_coverage_scores = [r["metrics"].get("summary_coverage", 0.0) for r in results]
        avg_summary_coverage = sum(summary_coverage_scores) / total if total else 0.0

        draft_keyword_scores = [r["metrics"].get("draft_keyword_coverage", 0.0) for r in results]
        avg_draft_keyword = sum(draft_keyword_scores) / total if total else 0.0

        latencies = [r["latency_ms"] for r in results if r["latency_ms"] > 0]
        avg_latency = sum(latencies) / len(latencies) if latencies else 0

        return {
            "total": total,
            "successful": successful,
            "failed": failed,
            "task_completion_rate": successful / total if total else 0.0,
            "category_accuracy": category_correct / total if total else 0.0,
            "needs_reply_accuracy": needs_reply_correct / total if total else 0.0,
            "format_compliance_rate": format_correct / total if total else 0.0,
            "layer_decision_accuracy": layer_correct / total if total else 0.0,
            "state_match_rate": state_correct / total if total else 0.0,
            "avg_action_f1": round(avg_action_f1, 4),
            "avg_summary_coverage": round(avg_summary_coverage, 4),
            "avg_draft_keyword_coverage": round(avg_draft_keyword, 4),
            "avg_latency_ms": int(avg_latency),
        }

    # ------------------------------------------------------------------
    # 指标计算
    # ------------------------------------------------------------------
    def _compute_metrics(
        self,
        case: Dict[str, Any],
        agent_output: Optional[Dict[str, Any]],
        classification: Dict[str, Any],
        summary: Dict[str, Any],
        actions: Dict[str, Any],
        draft: Dict[str, Any],
        pre_drafts: int,
        pre_tasks: int,
        post_drafts: int,
        post_tasks: int,
        latency_ms: int,
        status: str,
        error: str,
    ) -> Dict[str, Any]:
        """
        计算单条用例的所有指标。

        Returns:
            指标dict
        """
        expected = case.get("expected", {})

        # 1. 分类准确率
        pred_category = str(classification.get("category", "")).strip()
        truth_category = str(expected.get("category", "")).strip()
        category_match = pred_category == truth_category

        # 2. needs_reply 正确率
        pred_needs_reply = classification.get("needs_reply", None)
        truth_needs_reply = expected.get("needs_reply", None)
        needs_reply_match = check_needs_reply(pred_needs_reply, truth_needs_reply) if truth_needs_reply is not None else True

        # 3. 格式合规
        format_compliance = status == "ok" and bool(classification)

        # 4. 摘要覆盖率
        summary_text = str(summary.get("summary", ""))
        summary_keywords = expected.get("summary_keywords", [])
        summary_coverage, matched_summary_kw = check_summary_coverage(summary_text, summary_keywords)

        # 5. 行动项F1
        pred_actions = actions.get("action_items", []) or []
        truth_actions = expected.get("action_items", []) or []
        action_f1_result = compute_action_f1(pred_actions, truth_actions)
        action_f1 = action_f1_result["f1"]

        # 6. 草稿格式合规
        draft_format_ok, draft_format_errors = check_format_compliance(draft) if status == "ok" else (False, ["处理失败"])

        # 7. 分层决策
        expected_layer = expected.get("expected_layer", "")
        layer_match, actual_layer = check_layer_decision(draft, expected_layer) if status == "ok" else (False, "error")

        # 8. 状态匹配
        expected_drafts = expected.get("state_changes", {}).get("drafts_count", 0)
        expected_tasks = expected.get("state_changes", {}).get("tasks_count", 0)
        state_match, state_detail = check_state_changes(
            post_drafts, post_tasks, expected_drafts, expected_tasks,
        )

        # 9. 置信度范围
        confidence = classification.get("confidence", None)
        confidence_ok, confidence_msg = check_confidence_range(confidence)

        # 10. 草稿关键词覆盖率
        draft_body = str(draft.get("body", ""))
        draft_keywords = expected.get("draft_keywords", [])
        draft_keyword_coverage, matched_draft_kw = check_draft_keywords(draft_body, draft_keywords)

        return {
            # 分类
            "category_match": category_match,
            "pred_category": pred_category,
            "truth_category": truth_category,
            # needs_reply
            "needs_reply_match": needs_reply_match,
            "pred_needs_reply": pred_needs_reply,
            "truth_needs_reply": truth_needs_reply,
            # 格式
            "format_compliance": format_compliance,
            # 摘要
            "summary_coverage": summary_coverage,
            "matched_summary_keywords": matched_summary_kw,
            # 行动项
            "action_f1": action_f1,
            "action_f1_detail": action_f1_result,
            # 草稿格式
            "draft_format_compliance": draft_format_ok,
            "draft_format_errors": draft_format_errors,
            # 分层
            "layer_match": layer_match,
            "actual_layer": actual_layer,
            "expected_layer": expected_layer,
            # 状态
            "state_match": state_match,
            "state_detail": state_detail,
            # 置信度
            "confidence_ok": confidence_ok,
            "confidence_msg": confidence_msg,
            # 草稿关键词
            "draft_keyword_coverage": draft_keyword_coverage,
            "matched_draft_keywords": matched_draft_kw,
            # 其他
            "status": status,
            "error": error,
        }


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("BenchmarkRunner 自测")
    print("=" * 60)

    from evaluation.benchmark_cases import SMOKE_CASES

    # 注意：这里需要真实的 orchestrator 实例
    # 自测时如果没有LLM配置，可以先只测试数据库查询功能
    print("\n测试数据库查询功能...")

    runner = BenchmarkRunner.__new__(BenchmarkRunner)  # 不初始化orchestrator
    runner.drafts_db_path = str(Path(_ROOT) / "data" / "drafts.db")
    runner.tasks_db_path = str(Path(_ROOT) / "data" / "tasks.db")

    # 测试数据库连接
    try:
        drafts_count = runner._count_drafts("test-nonexistent")
        tasks_count = runner._count_tasks("test-nonexistent")
        print(f"查询不存在的邮件：drafts={drafts_count}, tasks={tasks_count}")
    except Exception as e:
        print(f"数据库查询失败（可能db文件不存在）：{e}")

    print("\n✅ BenchmarkRunner 自测完成（数据库查询功能）")
    print("注意：完整评测需要真实orchestrator，请通过 run_benchmark.py 运行")
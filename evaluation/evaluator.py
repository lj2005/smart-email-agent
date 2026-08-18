"""
Evaluator —— 评估器

设计目标：
    把 EvaluationDataset（评估数据集）与 Metrics（指标计算）组合起来，
    对单个或多个 Agent 进行评估，输出可比较的结构化结果。

    评估项约定结构：
        {
            "email": {...},            # 输入邮件
            "expected": {              # 期望输出
                "category": "work",
                "summary": "...",
                ...
            }
        }

    Agent 调用接口：Evaluator 通过 agent.process(email) 或 agent.run(email)
    获取 Agent 输出，再与 expected 比对计算指标。

典型用法：
    from evaluation.dataset import EvaluationDataset
    from evaluation.metrics import Metrics
    from evaluation.evaluator import Evaluator

    evaluator = Evaluator(dataset, Metrics())
    results = evaluator.evaluate(agent)
    comparison = evaluator.compare({"agent_a": agent_a, "agent_b": agent_b})
"""

import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# 独立运行时把 smart_email_agent 根目录加入 sys.path
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from evaluation.dataset import EvaluationDataset
from evaluation.metrics import Metrics


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("evaluator")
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
# Evaluator —— 评估器
# ----------------------------------------------------------------------------
class Evaluator:
    """
    评估器。

    组合 dataset 和 metrics，对 Agent 进行批量评估，
    支持多 Agent 对比。

    属性：
        dataset: 评估数据集
        metrics:  指标计算器
    """

    def __init__(self, dataset: EvaluationDataset, metrics: Metrics):
        """
        初始化评估器。

        Args:
            dataset: 评估数据集（应已 load）
            metrics: 指标计算器
        """
        self.dataset = dataset
        self.metrics = metrics
        logger.info(
            "Evaluator 初始化：dataset=%d 项",
            len(dataset) if dataset else 0,
        )

    # ------------------------------------------------------------------
    # 批量评估
    # ------------------------------------------------------------------
    def evaluate(
        self,
        agent: Any,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        批量评估 Agent。

        Args:
            agent: 待评估的 Agent（需有 process(email) 或 run(email) 方法）
            items: 可选，指定评估项列表；None 时使用 dataset 的全部项

        Returns:
            {
                "total": int,
                "predictions": [...],        # 每项的预测结果
                "ground_truths": [...],      # 每项的期望结果
                "metrics": {...},            # 分类报告
                "elapsed_ms": int,
                "errors": [...],             # 失败项的错误信息
            }
        """
        if items is None:
            items = self.dataset.get_items() if self.dataset else []

        predictions: List[Any] = []
        ground_truths: List[Any] = []
        errors: List[Dict[str, Any]] = []
        start = time.time()

        for i, item in enumerate(items, 1):
            email = (item or {}).get("email", {})
            expected = (item or {}).get("expected", {})
            try:
                pred = self._invoke_agent(agent, email)
                predictions.append(pred)
                ground_truths.append(expected)
                logger.debug("[%d/%d] 评估完成", i, len(items))
            except Exception as e:
                errors.append({
                    "index": i - 1,
                    "email_id": email.get("id", ""),
                    "error": str(e),
                })
                logger.error("[%d/%d] 评估失败：%s", i, len(items), e)

        # 计算分类指标（用 category 字段比对）
        pred_labels = [self._extract_label(p) for p in predictions]
        truth_labels = [self._extract_label(t) for t in ground_truths]

        report = self.metrics.classification_report(pred_labels, truth_labels)

        elapsed_ms = int((time.time() - start) * 1000)
        result = {
            "total": len(items),
            "successful": len(predictions),
            "failed": len(errors),
            "predictions": predictions,
            "ground_truths": ground_truths,
            "metrics": report,
            "elapsed_ms": elapsed_ms,
            "errors": errors,
        }
        logger.info(
            "评估完成：total=%d, success=%d, fail=%d, accuracy=%.4f, %dms",
            result["total"], result["successful"], result["failed"],
            report.get("accuracy", 0.0), elapsed_ms,
        )
        return result

    # ------------------------------------------------------------------
    # 单项评估
    # ------------------------------------------------------------------
    def evaluate_single(self, agent: Any, item: Dict[str, Any]) -> Dict[str, Any]:
        """
        单项评估。

        Args:
            agent: 待评估的 Agent
            item:  评估项 {"email": ..., "expected": ...}

        Returns:
            {
                "email_id": str,
                "prediction": ...,
                "expected": ...,
                "correct": bool,        # 分类标签是否匹配
                "elapsed_ms": int,
                "error": str,            # 失败时填充
            }
        """
        item = item or {}
        email = item.get("email", {})
        expected = item.get("expected", {})
        email_id = email.get("id", "")

        start = time.time()
        try:
            pred = self._invoke_agent(agent, email)
            elapsed_ms = int((time.time() - start) * 1000)

            pred_label = self._extract_label(pred)
            truth_label = self._extract_label(expected)
            correct = pred_label == truth_label

            return {
                "email_id": email_id,
                "prediction": pred,
                "expected": expected,
                "pred_label": pred_label,
                "truth_label": truth_label,
                "correct": correct,
                "elapsed_ms": elapsed_ms,
                "error": "",
            }
        except Exception as e:
            elapsed_ms = int((time.time() - start) * 1000)
            logger.error("单项评估失败：email_id=%s, error=%s", email_id, e)
            return {
                "email_id": email_id,
                "prediction": None,
                "expected": expected,
                "pred_label": "",
                "truth_label": self._extract_label(expected),
                "correct": False,
                "elapsed_ms": elapsed_ms,
                "error": str(e),
            }

    # ------------------------------------------------------------------
    # 多 Agent 对比
    # ------------------------------------------------------------------
    def compare(self, agents: Dict[str, Any]) -> Dict[str, Any]:
        """
        对比多个 Agent 在同一数据集上的表现。

        Args:
            agents: {agent_name: agent, ...}

        Returns:
            {
                agent_name: evaluate() 返回的评估结果,
                ...
            }
        """
        results: Dict[str, Any] = {}
        for name, agent in agents.items():
            logger.info("开始评估 Agent：%s", name)
            results[name] = self.evaluate(agent)

        # 汇总对比
        summary = {
            name: {
                "total": r["total"],
                "successful": r["successful"],
                "failed": r["failed"],
                "accuracy": r["metrics"].get("accuracy", 0.0),
                "macro_f1": r["metrics"].get("macro_f1", 0.0),
                "elapsed_ms": r["elapsed_ms"],
            }
            for name, r in results.items()
        }
        results["_summary"] = summary
        logger.info("对比完成：%d 个 Agent", len(agents))
        return results

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _invoke_agent(agent: Any, email: Dict[str, Any]) -> Any:
        """调用 Agent（process 优先，run 备用）。"""
        process_fn = getattr(agent, "process", None)
        if callable(process_fn):
            return process_fn(email)
        run_fn = getattr(agent, "run", None)
        if callable(run_fn):
            return run_fn(email)
        raise AttributeError(
            "Agent 必须有 process(email) 或 run(email) 方法"
        )

    @staticmethod
    def _extract_label(obj: Any) -> str:
        """从对象中提取分类标签（兼容 dict / 标量）。"""
        if obj is None:
            return ""
        if isinstance(obj, dict):
            # 优先 classification.category，其次 category，其次 label
            cls = obj.get("classification")
            if isinstance(cls, dict):
                return str(cls.get("category", "") or "")
            return str(obj.get("category") or obj.get("label") or "")
        return str(obj)


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("Evaluator 自测")
    print("=" * 60)

    # 1. 构造 mock Agent 和数据集
    class MockAgent:
        """根据 email id 返回固定分类的 mock Agent"""
        def __init__(self, accuracy_map=None):
            # accuracy_map: {email_id: 是否预测正确}
            self.accuracy_map = accuracy_map or {}

        def process(self, email):
            eid = email.get("id", "")
            expected = email.get("_expected_category", "work")
            # 根据 accuracy_map 决定返回正确还是错误标签
            if self.accuracy_map.get(eid, True):
                return {"classification": {"category": expected}}
            return {"classification": {"category": "spam"}}

    # 构造数据集
    dataset = EvaluationDataset()
    for i in range(4):
        cat = "work" if i % 2 == 0 else "personal"
        dataset.add_item({
            "email": {"id": f"e{i}", "subject": f"邮件 {i}",
                      "_expected_category": cat},
            "expected": {"category": cat},
        })

    metrics = Metrics()
    evaluator = Evaluator(dataset, metrics)

    # 2. 单项评估
    print("\n--- 单项评估 ---")
    single = evaluator.evaluate_single(MockAgent(), dataset.items[0])
    print(f"单项结果：correct={single['correct']}, pred={single['pred_label']}, "
          f"truth={single['truth_label']}")
    assert single["correct"] is True
    assert single["pred_label"] == "work"

    # 3. 批量评估（全部正确）
    print("\n--- 批量评估（全对）---")
    agent_perfect = MockAgent(accuracy_map={"e0": True, "e1": True, "e2": True, "e3": True})
    result = evaluator.evaluate(agent_perfect)
    print(f"total={result['total']}, success={result['successful']}, "
          f"accuracy={result['metrics']['accuracy']}")
    assert result["total"] == 4
    assert result["successful"] == 4
    assert result["metrics"]["accuracy"] == 1.0

    # 4. 批量评估（部分错误）
    print("\n--- 批量评估（部分错）---")
    agent_partial = MockAgent(accuracy_map={"e0": True, "e1": False, "e2": True, "e3": False})
    result2 = evaluator.evaluate(agent_partial)
    print(f"accuracy={result2['metrics']['accuracy']}, macro_f1={result2['metrics']['macro_f1']}")
    assert result2["metrics"]["accuracy"] == 0.5
    # 分类报告应包含 work 和 personal
    assert "work" in result2["metrics"]["per_class"]
    assert "personal" in result2["metrics"]["per_class"]
    print(f"per_class: {list(result2['metrics']['per_class'].keys())}")

    # 5. 多 Agent 对比
    print("\n--- 多 Agent 对比 ---")
    comparison = evaluator.compare({
        "perfect": agent_perfect,
        "partial": agent_partial,
    })
    summary = comparison["_summary"]
    for name, s in summary.items():
        print(f"  {name}: accuracy={s['accuracy']}, macro_f1={s['macro_f1']}")
    assert summary["perfect"]["accuracy"] == 1.0
    assert summary["partial"]["accuracy"] == 0.5
    assert summary["perfect"]["accuracy"] > summary["partial"]["accuracy"]

    # 6. 自定义 items
    print("\n--- 自定义 items ---")
    custom_items = [
        {"email": {"id": "c1", "_expected_category": "spam"},
         "expected": {"category": "spam"}},
    ]
    result3 = evaluator.evaluate(agent_perfect, items=custom_items)
    assert result3["total"] == 1
    assert result3["metrics"]["accuracy"] == 1.0
    print(f"自定义 items 评估：accuracy={result3['metrics']['accuracy']}")

    # 7. Agent 异常容错
    print("\n--- Agent 异常容错 ---")
    class FailAgent:
        def process(self, email):
            raise RuntimeError("故意失败")

    result4 = evaluator.evaluate(FailAgent())
    print(f"failed={result4['failed']}, errors={len(result4['errors'])}")
    assert result4["failed"] == 4
    assert len(result4["errors"]) == 4
    assert "故意失败" in result4["errors"][0]["error"]

    print("\n✅ Evaluator 自测通过")

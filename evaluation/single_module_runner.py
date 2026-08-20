"""
Single Module Runner —— 单模块调优评测执行器

设计目标：
    单独评测4个Agent模块，不依赖流水线其他环节。
    用于隔离变量，定位问题出在哪个Agent。

用法：
    from evaluation.single_module_runner import SingleModuleRunner

    runner = SingleModuleRunner(orchestrator)
    results = runner.run_classifier(DEV_SET)
    results = runner.run_action_extractor(DEV_SET)
"""

import json
import logging
import time
from typing import Any, Dict, List
import sys
from pathlib import Path

# 独立运行时把 smart_email_agent 根目录加入 sys.path
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from evaluation.benchmark_metrics import (
    compute_action_f1,
    check_format_compliance,
    check_layer_decision,
    check_confidence_range,
    check_summary_coverage,
    check_draft_keywords,
    check_needs_reply,
)

logger = logging.getLogger(__name__)


class SingleModuleRunner:
    """
    单模块调优评测器。

    对每个Agent单独评测，不依赖前序Agent的输出。
    """

    def __init__(self, orchestrator):
        self.orchestrator = orchestrator
        self.classifier = orchestrator.classifier
        self.summarizer = orchestrator.summarizer
        self.action_extractor = orchestrator.action_extractor
        self.drafter = orchestrator.drafter

    # ------------------------------------------------------------------
    # 分类器单独评测
    # ------------------------------------------------------------------
    def run_classifier(self, cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """只测分类器"""
        results = []
        for case in cases:
            email = case["email"]
            expected = case["expected"]

            start = time.time()
            try:
                cls = self.classifier.classify(
                    subject=email.get("subject", ""),
                    sender=email.get("from", ""),
                    body=email.get("body", ""),
                    snippet=email.get("snippet", ""),
                    date=email.get("date", ""),
                )
                latency = int((time.time() - start) * 1000)

                # 计算指标
                category_match = str(cls.get("category", "")) == str(expected.get("category", ""))
                needs_reply_match = check_needs_reply(cls.get("needs_reply"), expected.get("needs_reply"))
                confidence_ok, confidence_msg = check_confidence_range(cls.get("confidence"))

                results.append({
                    "case_id": case["id"],
                    "module": "classifier",
                    "category_match": category_match,
                    "needs_reply_match": needs_reply_match,
                    "confidence_ok": confidence_ok,
                    "confidence_msg": confidence_msg,
                    "pred_category": cls.get("category", ""),
                    "truth_category": expected.get("category", ""),
                    "latency_ms": latency,
                })
            except Exception as e:
                results.append({
                    "case_id": case["id"],
                    "module": "classifier",
                    "error": str(e),
                })

        return results

    # ------------------------------------------------------------------
    # 摘要器单独评测
    # ------------------------------------------------------------------
    def run_summarizer(self, cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """只测摘要器"""
        results = []
        for case in cases:
            email = case["email"]
            expected = case["expected"]

            start = time.time()
            try:
                summary = self.summarizer.summarize(
                    subject=email.get("subject", ""),
                    sender=email.get("from", ""),
                    body=email.get("body", ""),
                    snippet=email.get("snippet", ""),
                    date=email.get("date", ""),
                )
                latency = int((time.time() - start) * 1000)

                summary_text = str(summary.get("summary", ""))
                keywords = expected.get("summary_keywords", [])
                coverage, matched = check_summary_coverage(summary_text, keywords)

                results.append({
                    "case_id": case["id"],
                    "module": "summarizer",
                    "summary_coverage": coverage,
                    "matched_keywords": matched,
                    "summary_text": summary_text[:100],
                    "latency_ms": latency,
                })
            except Exception as e:
                results.append({
                    "case_id": case["id"],
                    "module": "summarizer",
                    "error": str(e),
                })

        return results

    # ------------------------------------------------------------------
    # 行动项提取器单独评测
    # ------------------------------------------------------------------
    def run_action_extractor(self, cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """只测行动项提取器"""
        results = []
        for case in cases:
            email = case["email"]
            expected = case["expected"]

            start = time.time()
            try:
                actions = self.action_extractor.extract(
                    subject=email.get("subject", ""),
                    sender=email.get("from", ""),
                    body=email.get("body", ""),
                    snippet=email.get("snippet", ""),
                    date=email.get("date", ""),
                )
                latency = int((time.time() - start) * 1000)

                pred_items = actions.get("action_items", []) or []
                truth_items = expected.get("action_items", []) or []
                f1_result = compute_action_f1(pred_items, truth_items)

                results.append({
                    "case_id": case["id"],
                    "module": "action_extractor",
                    "action_f1": f1_result["f1"],
                    "precision": f1_result["precision"],
                    "recall": f1_result["recall"],
                    "matched": f1_result["matched"],
                    "predicted_count": f1_result["predicted"],
                    "expected_count": f1_result["expected"],
                    "latency_ms": latency,
                })
            except Exception as e:
                results.append({
                    "case_id": case["id"],
                    "module": "action_extractor",
                    "error": str(e),
                })

        return results

    # ------------------------------------------------------------------
    # 起草器单独评测
    # ------------------------------------------------------------------
    def run_drafter(self, cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """只测起草器（用测试用例的expected作为上下文输入）"""
        results = []
        for case in cases:
            email = case["email"]
            expected = case["expected"]

            # 起草器需要classification/summary/actions作为输入
            # 单模块测试时，用expected构造"正确的"上下文
            mock_classification = {
                "category": expected.get("category", "work"),
                "needs_reply": expected.get("needs_reply", True),
                "priority": "medium",
                "confidence": 0.9,
            }
            mock_actions = {
                "has_action_items": len(expected.get("action_items", [])) > 0,
                "action_items": expected.get("action_items", []),
            }

            start = time.time()
            try:
                draft = self.drafter.draft_reply(
                    subject=email.get("subject", ""),
                    sender=email.get("from", ""),
                    body=email.get("body", ""),
                    classification=mock_classification,
                    summary={"summary": ""},
                    actions=mock_actions,
                    snippet=email.get("snippet", ""),
                    date=email.get("date", ""),
                )
                latency = int((time.time() - start) * 1000)

                # 格式合规
                format_ok, format_errors = check_format_compliance(draft)

                # 分层决策
                expected_layer = expected.get("expected_layer", "")
                layer_match, actual_layer = check_layer_decision(draft, expected_layer)

                # 草稿关键词
                draft_body = str(draft.get("body", ""))
                keywords = expected.get("draft_keywords", [])
                keyword_coverage, matched_kw = check_draft_keywords(draft_body, keywords)

                results.append({
                    "case_id": case["id"],
                    "module": "drafter",
                    "format_compliance": format_ok,
                    "layer_match": layer_match,
                    "actual_layer": actual_layer,
                    "expected_layer": expected_layer,
                    "draft_keyword_coverage": keyword_coverage,
                    "matched_keywords": matched_kw,
                    "latency_ms": latency,
                })
            except Exception as e:
                results.append({
                    "case_id": case["id"],
                    "module": "drafter",
                    "error": str(e),
                })

        return results

    # ------------------------------------------------------------------
    # 汇总单模块结果
    # ------------------------------------------------------------------
    def summarize_module(self, results: List[Dict[str, Any]], module: str) -> Dict[str, Any]:
        """汇总单模块评测结果"""
        total = len(results)
        if total == 0:
            return {"module": module, "total": 0}

        if module == "classifier":
            category_correct = sum(1 for r in results if r.get("category_match", False))
            needs_reply_correct = sum(1 for r in results if r.get("needs_reply_match", False))
            confidence_ok = sum(1 for r in results if r.get("confidence_ok", False))
            return {
                "module": "classifier",
                "total": total,
                "category_accuracy": category_correct / total,
                "needs_reply_accuracy": needs_reply_correct / total,
                "confidence_ok_rate": confidence_ok / total,
            }

        elif module == "summarizer":
            coverages = [r.get("summary_coverage", 0.0) for r in results]
            return {
                "module": "summarizer",
                "total": total,
                "avg_summary_coverage": round(sum(coverages) / total, 4),
            }

        elif module == "action_extractor":
            f1_scores = [r.get("action_f1", 0.0) for r in results]
            return {
                "module": "action_extractor",
                "total": total,
                "avg_action_f1": round(sum(f1_scores) / total, 4),
            }

        elif module == "drafter":
            format_ok = sum(1 for r in results if r.get("format_compliance", False))
            layer_match = sum(1 for r in results if r.get("layer_match", False))
            return {
                "module": "drafter",
                "total": total,
                "format_compliance_rate": format_ok / total,
                "layer_decision_accuracy": layer_match / total,
            }

        return {"module": module, "total": total}


# ----------------------------------------------------------------------------
# 命令行入口
# ----------------------------------------------------------------------------
# ----------------------------------------------------------------------------
# 命令行入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from agents.orchestrator import EmailOrchestrator
    from evaluation.benchmark_cases import TEST_SET

    # 关掉中间日志，只保留汇总输出
    logging.basicConfig(
        level=logging.WARNING,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    orchestrator = EmailOrchestrator()
    runner = SingleModuleRunner(orchestrator)

    print("=" * 60)
    print("  单模块测试（Test集50条）")
    print("=" * 60)

    # 1. 分类器
    print("\n--- 分类器 ---")
    cls_results = runner.run_classifier(TEST_SET)
    cls_summary = runner.summarize_module(cls_results, "classifier")
    print(json.dumps(cls_summary, ensure_ascii=False, indent=2))

    # 2. 行动项提取器
    print("\n--- 行动项提取器 ---")
    act_results = runner.run_action_extractor(TEST_SET)
    act_summary = runner.summarize_module(act_results, "action_extractor")
    print(json.dumps(act_summary, ensure_ascii=False, indent=2))

    # 3. 起草器
    print("\n--- 起草器 ---")
    draft_results = runner.run_drafter(TEST_SET)
    draft_summary = runner.summarize_module(draft_results, "drafter")
    print(json.dumps(draft_summary, ensure_ascii=False, indent=2))

    # 最终汇总
    print("\n" + "=" * 60)
    print("  📊 单模块测试汇总（Test集50条）")
    print("=" * 60)
    print(f"  分类器准确率：{cls_summary['category_accuracy']:.1%}")
    print(f"  needs_reply正确率：{cls_summary['needs_reply_accuracy']:.1%}")
    print(f"  行动项平均F1：{act_summary['avg_action_f1']:.2f}")
    print(f"  起草器格式合规率：{draft_summary['format_compliance_rate']:.1%}")
    print(f"  起草器分层决策正确率：{draft_summary['layer_decision_accuracy']:.1%}")
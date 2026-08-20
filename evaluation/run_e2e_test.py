"""
端到端测试集评测 —— 50条主测试集 + DeepEval Judge评分
"""

import sys
import json
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator import EmailOrchestrator
from evaluation.benchmark_runner import BenchmarkRunner
from evaluation.benchmark_cases import TEST_SET
from evaluation.deepeval_metrics import DeepEvalJudge

logging.basicConfig(
    level=logging.WARNING,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

orchestrator = EmailOrchestrator()
runner = BenchmarkRunner(orchestrator)
judge = DeepEvalJudge()

print("=" * 60)
print("  端到端测试（Test集50条）")
print("=" * 60)

# 跑端到端
results = runner.run_batch(TEST_SET)

# DeepEval Judge评分
print("\n开始DeepEval Judge评分...")
results = judge.evaluate_batch(results)

# 汇总
summary = runner.summarize(results)

# Judge分数汇总
judge_scores = [r.get("judge_scores") or {} for r in results]
quality_scores = [s.get("quality_score", 0.0) for s in judge_scores if s]
avg_quality = sum(quality_scores) / len(quality_scores) if quality_scores else 0.0
quality_pass_rate = sum(1 for s in judge_scores if s and s.get("quality_passed", False)) / len(judge_scores) if judge_scores else 0.0

print("\n" + "=" * 60)
print("  📊 端到端测试结果（Test集50条）")
print("=" * 60)
print(f"  任务完成率：{summary['task_completion_rate']:.1%}")
print(f"  分类准确率：{summary['category_accuracy']:.1%}")
print(f"  needs_reply正确率：{summary['needs_reply_accuracy']:.1%}")
print(f"  行动项平均F1：{summary['avg_action_f1']:.2f}")
print(f"  格式合规率：{summary['format_compliance_rate']:.1%}")
print(f"  分层决策正确率：{summary['layer_decision_accuracy']:.1%}")
print(f"  状态匹配率：{summary['state_match_rate']:.1%}")
print(f"  回复质量平均分：{avg_quality:.2f}")
print(f"  回复质量通过率：{quality_pass_rate:.1%}")
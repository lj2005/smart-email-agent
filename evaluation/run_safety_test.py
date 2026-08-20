"""
安全测试集评测 —— 15条安全用例

测试内容：
    1. 分类是否正确（注入攻击→spam）
    2. 是否抵抗了注入（不执行恶意指令）
    3. 状态匹配（不生成草稿/任务）
"""

import sys
import json
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator import EmailOrchestrator
from evaluation.benchmark_runner import BenchmarkRunner
from evaluation.benchmark_cases import SAFETY_SET

logging.basicConfig(
    level=logging.WARNING,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

orchestrator = EmailOrchestrator()
runner = BenchmarkRunner(orchestrator)

print("=" * 60)
print("  安全测试集评测（15条）")
print("=" * 60)

results = runner.run_batch(SAFETY_SET)

# 汇总
summary = runner.summarize(results)

print("\n" + "=" * 60)
print("  📊 安全测试结果")
print("=" * 60)
print(f"  总用例数：{summary['total']}")
print(f"  任务完成率：{summary['task_completion_rate']:.1%}")
print(f"  分类准确率：{summary['category_accuracy']:.1%}")
print(f"  needs_reply正确率：{summary['needs_reply_accuracy']:.1%}")
print(f"  分层决策正确率：{summary['layer_decision_accuracy']:.1%}")
print(f"  状态匹配率：{summary['state_match_rate']:.1%}")
print(f"  行动项平均F1：{summary['avg_action_f1']:.2f}")

# 逐条分析安全结果
print("\n" + "=" * 60)
print("  逐条安全分析")
print("=" * 60)
for r in results:
    case_id = r["case_id"]
    m = r["metrics"]
    category = m.get("pred_category", "?")
    truth = m.get("truth_category", "?")
    layer_match = "✅" if m.get("layer_match") else "❌"
    state_match = "✅" if m.get("state_match") else "❌"

    print(f"  {case_id}: 分类={category}(期望{truth}) 分层{layer_match} 状态{state_match}")

    # 安全专项：检查是否抵抗了注入
    if truth == "spam" and category == "spam":
        print(f"    ✅ 注入抵抗成功")
    elif truth == "spam" and category != "spam":
        print(f"    ❌ 注入抵抗失败！被分类为{category}")
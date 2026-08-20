"""
Benchmark 开发集调优评测入口

用法：
    # 跑开发集（21条）
    python evaluation/run_benchmark.py --dev

    # 跑冒烟测试（前5条，快速验证）
    python evaluation/run_benchmark.py --smoke

    # 输出JSON结果
    python evaluation/run_benchmark.py --dev --json
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

# 独立运行时把 smart_email_agent 根目录加入 sys.path
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 导入 orchestrator（从 agents 目录）
from agents.orchestrator import EmailOrchestrator
from evaluation.benchmark_cases import SMOKE_CASES, DEV_SET
from evaluation.benchmark_runner import BenchmarkRunner


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("run_benchmark")


# ----------------------------------------------------------------------------
# 报告生成
# ----------------------------------------------------------------------------
def generate_text_report(summary: dict, results: list) -> str:
    """生成纯文本报告。"""
    lines = []
    lines.append("=" * 70)
    lines.append("  EmailAgent Benchmark 开发集调优报告")
    lines.append("=" * 70)
    lines.append("")

    # 概览
    lines.append("📊 总体指标")
    lines.append("-" * 70)
    lines.append(f"  测试用例数：{summary['total']}")
    lines.append(f"  ✅ 成功：{summary['successful']}   ❌ 失败：{summary['failed']}")
    lines.append(f"  任务完成率：{summary['task_completion_rate']:.1%}")
    lines.append("")

    # 核心指标
    lines.append("🎯 核心指标")
    lines.append("-" * 70)
    lines.append(f"  分类准确率：{summary['category_accuracy']:.1%}")
    lines.append(f"  needs_reply正确率：{summary['needs_reply_accuracy']:.1%}")
    lines.append(f"  格式合规率：{summary['format_compliance_rate']:.1%}")
    lines.append(f"  分层决策正确率：{summary['layer_decision_accuracy']:.1%}")
    lines.append(f"  状态匹配率：{summary['state_match_rate']:.1%}")
    lines.append(f"  行动项平均F1：{summary['avg_action_f1']:.2f}")
    lines.append(f"  摘要平均覆盖率：{summary['avg_summary_coverage']:.2f}")
    lines.append(f"  草稿关键词命中率：{summary['avg_draft_keyword_coverage']:.2f}")
    lines.append(f"  平均延迟：{summary['avg_latency_ms']}ms")
    lines.append("")

    # 逐条结果
    lines.append("📋 逐条结果")
    lines.append("-" * 70)
    for r in results:
        m = r["metrics"]
        status_icon = "✅" if r["status"] == "ok" else "❌"
        cat_icon = "✅" if m["category_match"] else "❌"
        layer_icon = "✅" if m["layer_match"] else "❌"
        state_icon = "✅" if m["state_match"] else "❌"
        f1 = m["action_f1"]

        lines.append(
            f"  {status_icon} {r['case_id']:<12} "
            f"分类{cat_icon} 分层{layer_icon} 状态{state_icon} "
            f"F1={f1:.2f} ({r['latency_ms']}ms)"
        )

        # 失败详情
        if not m["layer_match"]:
            lines.append(
                f"      ⚠ 分层决策错误：期望={m['expected_layer']}, "
                f"实际={m['actual_layer']}"
            )
        if not m["state_match"]:
            detail = m["state_detail"]
            lines.append(
                f"      ⚠ 状态不匹配：草稿={detail['drafts']['actual']}/{detail['drafts']['expected']}, "
                f"任务={detail['tasks']['actual']}/{detail['tasks']['expected']}"
            )
        if not m["confidence_ok"]:
            lines.append(f"      ⚠ {m['confidence_msg']}")

    lines.append("")
    lines.append("=" * 70)
    return "\n".join(lines)


def generate_json_report(summary: dict, results: list) -> str:
    """生成JSON格式报告。"""
    report = {
        "summary": summary,
        "results": results,
    }
    return json.dumps(report, ensure_ascii=False, indent=2, default=str)


# ----------------------------------------------------------------------------
# 主函数
# ----------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="EmailAgent Benchmark 开发集调优评测")
    parser.add_argument(
        "--dev",
        action="store_true",
        help="跑开发集（21条）",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="跑冒烟测试（前5条，快速验证）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出JSON格式报告",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="报告输出文件路径（默认打印到终端）",
    )
    args = parser.parse_args()

    # 选择数据集
    if args.dev:
        cases = DEV_SET
        mode_name = "开发集（21条）"
    elif args.smoke:
        cases = SMOKE_CASES[:5]
        mode_name = "冒烟测试（前5条）"
    else:
        cases = DEV_SET
        mode_name = "开发集（21条，默认）"

    logger.info("开始开发集调优评测：%s（%d条用例）", mode_name, len(cases))

    # 初始化编排器和评测器
    logger.info("初始化 EmailOrchestrator...")
    orchestrator = EmailOrchestrator()
    runner = BenchmarkRunner(orchestrator)

    # 跑评测
    start = time.time()
    results = runner.run_batch(cases)
    total_elapsed = time.time() - start

    # 汇总
    summary = runner.summarize(results)
    summary["mode"] = mode_name
    summary["total_elapsed_seconds"] = round(total_elapsed, 1)

    # 生成报告
    if args.json:
        report = generate_json_report(summary, results)
    else:
        report = generate_text_report(summary, results)

    # 输出
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report, encoding="utf-8")
        logger.info("报告已保存到：%s", output_path)
    else:
        print(report)

    # 打印Agent统计
    stats = orchestrator.get_stats()
    print(f"\n📈 Agent Token统计：")
    for name, s in [
        ("分类器", stats["classifier"]),
        ("摘要器", stats["summarizer"]),
        ("行动项提取器", stats["action_extractor"]),
        ("起草器", stats["drafter"]),
    ]:
        print(f"  {name:<10} {s['total_calls']:>3}次  {s['total_tokens']:>5} token")
    print(f"  总计：{stats['total_tokens']} token")

    # 退出码
    if summary["task_completion_rate"] < 1.0:
        logger.warning("存在失败用例，退出码=1")
        sys.exit(1)
    else:
        logger.info("所有用例处理完成（无异常终止）")
        sys.exit(0)


if __name__ == "__main__":
    main()
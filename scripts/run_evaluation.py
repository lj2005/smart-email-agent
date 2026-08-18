"""
端到端评估运行脚本

功能：
1. argparse 参数解析：
   - --agents: 默认全部（classifier,summarizer,action_extractor,drafter）逗号分隔
   - --emails: 默认 10，从 Gmail 读取邮件数量用于评估
   - --output: 默认 data/evaluation_report.md，输出报告路径
   - --format: text/markdown/json，默认 markdown
2. 从 Gmail 读取 N 封真实邮件作为数据集
3. 初始化 LLMClient
4. 对每封邮件运行所选 Agent，记录结果
5. 用 Metrics 计算指标（无需 ground_truth 时，输出统计摘要）
6. 用 ReportGenerator 生成报告，写入指定路径
7. 控制台打印报告摘要
8. 最后打印报告文件路径

运行方式：
    python scripts/run_evaluation.py
    python scripts/run_evaluation.py --agents classifier,summarizer --emails 5
    python scripts/run_evaluation.py --format json --output data/eval.json
"""

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import argparse
import json
import time
from collections import Counter
from typing import Any, Dict, List, Tuple


def parse_args() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="Smart Email Agent 端到端评估脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例：
  # 完整评估（全部 4 个 Agent，10 封邮件，Markdown 报告）
  python scripts/run_evaluation.py

  # 仅评估分类器和摘要器，用 5 封邮件
  python scripts/run_evaluation.py --agents classifier,summarizer --emails 5

  # JSON 格式输出
  python scripts/run_evaluation.py --format json --output data/eval_result.json
        """,
    )

    parser.add_argument(
        "--agents",
        type=str,
        default="classifier,summarizer,action_extractor,drafter",
        help="要评估的 Agent，逗号分隔，可选：classifier,summarizer,action_extractor,drafter（默认全部）",
    )

    parser.add_argument(
        "--emails",
        type=int,
        default=10,
        help="从 Gmail 读取的邮件数量（默认 10）",
    )

    parser.add_argument(
        "--output",
        type=str,
        default="data/evaluation_report.md",
        help="评估报告输出路径（默认 data/evaluation_report.md）",
    )

    parser.add_argument(
        "--format",
        type=str,
        choices=["text", "markdown", "json"],
        default="markdown",
        help="报告格式：text/markdown/json（默认 markdown）",
    )

    return parser.parse_args()


def print_banner(args: argparse.Namespace) -> None:
    """打印启动横幅"""
    print("=" * 70)
    print("  Smart Email Agent —— 端到端评估")
    print("=" * 70)
    print(f"  评估 Agent:    {args.agents}")
    print(f"  邮件数量:      {args.emails} 封")
    print(f"  报告格式:      {args.format}")
    print(f"  输出路径:      {args.output}")
    print("=" * 70)
    print()


def parse_agent_list(agents_str: str) -> List[str]:
    """解析 Agent 列表字符串并校验

    Args:
        agents_str: 逗号分隔的 Agent 名称

    Returns:
        List[str]: 合法的 Agent 名称列表
    """
    VALID_AGENTS = {"classifier", "summarizer", "action_extractor", "drafter"}
    names = [s.strip() for s in agents_str.split(",") if s.strip()]
    invalid = [n for n in names if n not in VALID_AGENTS]
    if invalid:
        print(f"❌ 无效的 Agent 名称：{invalid}")
        print(f"   可选值：{sorted(VALID_AGENTS)}")
        sys.exit(1)
    if not names:
        print("❌ 未指定任何 Agent")
        sys.exit(1)
    return names


def load_emails_from_gmail(count: int) -> List[Dict[str, Any]]:
    """从 Gmail 读取真实邮件作为评估数据集

    Args:
        count: 读取邮件数量

    Returns:
        List[Dict]: 邮件列表
    """
    print(f"[1/5] 从 Gmail 读取 {count} 封真实邮件 ...")

    from external.gmail_client import GmailClient, GmailClientError

    try:
        client = GmailClient(auto_auth=True)
    except GmailClientError as e:
        print(f"❌ GmailClient 初始化失败：{e}")
        print("\n【解决建议】")
        print("  1. 先运行 python scripts/setup_gmail.py 完成授权")
        print("  2. 检查 credentials.json 和 token.json 是否存在")
        print("  3. 检查代理配置")
        sys.exit(1)

    try:
        emails = client.read_emails(limit=count, include_body=True)
        print(f"✅ 成功读取 {len(emails)} 封邮件")
        for i, e in enumerate(emails[:5], 1):
            subj = e.get("subject", "(无主题)") or "(无主题)"
            if len(subj) > 55:
                subj = subj[:52] + "..."
            print(f"  [{i}] {subj}")
        if len(emails) > 5:
            print(f"  ... 还有 {len(emails) - 5} 封")
        return emails
    except Exception as e:
        print(f"❌ 读取邮件失败：{e}")
        sys.exit(1)
    finally:
        client.close()


def init_llm_client():
    """初始化 LLMClient

    Returns:
        LLMClient 实例
    """
    print("\n[2/5] 初始化 LLM 客户端 ...")
    from external.llm_client import LLMClient, LLMClientError

    try:
        llm = LLMClient()
        print(f"✅ LLM 客户端初始化成功：")
        print(f"   Provider: {llm.provider}")
        print(f"   Model:    {llm.model}")
        print(f"   Base URL: {llm.base_url}")
        return llm
    except LLMClientError as e:
        print(f"❌ LLM 客户端初始化失败：{e}")
        print("\n【解决建议】")
        print("  - 检查 .env 中 DASHSCOPE_API_KEY 是否正确")
        print("  - 或配置 LLM_PROVIDER=local 使用本地 Ollama")
        sys.exit(1)
    except Exception as e:
        print(f"❌ LLM 客户端初始化异常：{e}")
        sys.exit(1)


def init_agents(
    llm_client,
    agent_names: List[str],
) -> Dict[str, Any]:
    """根据名称列表初始化对应的 Agent 实例

    Args:
        llm_client: LLMClient 实例
        agent_names: Agent 名称列表

    Returns:
        Dict: {agent_name: agent_instance}
    """
    print(f"\n[3/5] 初始化 Agent：{agent_names} ...")

    instances = {}

    for name in agent_names:
        try:
            if name == "classifier":
                from agents.classifiers.email_classifier import EmailClassifier
                instances[name] = EmailClassifier(llm_client)
            elif name == "summarizer":
                from agents.summarizers.email_summarizer import EmailSummarizer
                instances[name] = EmailSummarizer(llm_client)
            elif name == "action_extractor":
                from agents.action_extractors.action_extractor import ActionExtractor
                instances[name] = ActionExtractor(llm_client)
            elif name == "drafter":
                from agents.drafters.email_drafter import EmailDrafter
                instances[name] = EmailDrafter(llm_client)
            print(f"  ✅ {name} 初始化成功")
        except Exception as e:
            print(f"  ❌ {name} 初始化失败：{e}")

    if not instances:
        print("❌ 没有成功初始化的 Agent，终止")
        sys.exit(1)

    return instances


def run_agents_on_emails(
    agents: Dict[str, Any],
    emails: List[Dict[str, Any]],
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, Any]]:
    """对所有邮件运行所有选中的 Agent

    Args:
        agents: {agent_name: agent_instance}
        emails: 邮件列表

    Returns:
        (results, stats):
            results: {agent_name: [result_per_email, ...]}
            stats: {agent_name: {total, success, failed, elapsed_ms, ...}}
    """
    print(f"\n[4/5] 运行 Agent（共 {len(agents)} 个 × {len(emails)} 封邮件）...")

    results: Dict[str, List[Dict[str, Any]]] = {name: [] for name in agents}
    stats: Dict[str, Any] = {name: {
        "total": len(emails),
        "success": 0,
        "failed": 0,
        "elapsed_ms": 0,
        "errors": [],
    } for name in agents}

    for agent_name, agent in agents.items():
        agent_start = time.time()
        print(f"\n  --- Agent: {agent_name} ---")

        # drafter 需要其他 Agent 的上下文，先保存前面的结果
        prev_results: Dict[str, List] = {}

        for email_idx, email in enumerate(emails, 1):
            subject = email.get("subject", "") or ""
            sender = email.get("from", "") or ""
            body = email.get("body", email.get("snippet", "")) or ""
            snippet = email.get("snippet", "")
            date = email.get("date", "")
            email_id = email.get("id", f"email_{email_idx}")

            try:
                t0 = time.time()

                if agent_name == "classifier":
                    res = agent.classify(
                        subject=subject, sender=sender, body=body,
                        snippet=snippet, date=date,
                    )
                elif agent_name == "summarizer":
                    res = agent.summarize(
                        subject=subject, sender=sender, body=body,
                        snippet=snippet, date=date,
                    )
                elif agent_name == "action_extractor":
                    res = agent.extract(
                        subject=subject, sender=sender, body=body,
                        snippet=snippet, date=date,
                    )
                elif agent_name == "drafter":
                    classification = None
                    summary = None
                    actions = None
                    if "classifier" in results and results["classifier"]:
                        classification = results["classifier"][email_idx - 1]
                    if "summarizer" in results and results["summarizer"]:
                        summary = results["summarizer"][email_idx - 1]
                    if "action_extractor" in results and results["action_extractor"]:
                        actions = results["action_extractor"][email_idx - 1]

                    res = agent.draft_reply(
                        subject=subject, sender=sender, body=body,
                        classification=classification, summary=summary, actions=actions,
                        snippet=snippet, date=date,
                    )
                else:
                    res = {"error": f"未知 Agent: {agent_name}"}

                elapsed = int((time.time() - t0) * 1000)
                result_entry = {
                    "email_id": email_id,
                    "email_index": email_idx,
                    "subject": subject[:80],
                    "result": res,
                    "elapsed_ms": elapsed,
                    "success": True,
                }
                results[agent_name].append(result_entry)
                stats[agent_name]["success"] += 1

                status_icon = "✓"
                if email_idx <= 3 or email_idx == len(emails):
                    print(f"    [{email_idx}/{len(emails)}] {status_icon} {subject[:45]}"
                          f"{'...' if len(subject) > 45 else ''} ({elapsed}ms)")

            except Exception as e:
                elapsed = int((time.time() - t0) * 1000) if "t0" in locals() else 0
                result_entry = {
                    "email_id": email_id,
                    "email_index": email_idx,
                    "subject": subject[:80],
                    "result": {"error": str(e)},
                    "elapsed_ms": elapsed,
                    "success": False,
                }
                results[agent_name].append(result_entry)
                stats[agent_name]["failed"] += 1
                stats[agent_name]["errors"].append({
                    "email_index": email_idx,
                    "subject": subject[:80],
                    "error": str(e),
                })
                print(f"    [{email_idx}/{len(emails)}] ✗ 失败：{str(e)[:60]}")

        stats[agent_name]["elapsed_ms"] = int((time.time() - agent_start) * 1000)
        print(f"  {agent_name} 完成：成功 {stats[agent_name]['success']}/"
              f"{stats[agent_name]['total']}，"
              f"耗时 {stats[agent_name]['elapsed_ms']}ms")

    return results, stats


def compute_statistics(
    results: Dict[str, List[Dict[str, Any]]],
    stats: Dict[str, Any],
) -> Dict[str, Any]:
    """计算统计指标（无需 ground truth，输出聚合统计摘要）

    Args:
        results: {agent_name: [result_per_email, ...]}
        stats: 基础统计（total/success/failed/elapsed）

    Returns:
        Dict: 完整评估结果，可传入 ReportGenerator
    """
    print("\n[5/5] 计算评估指标 ...")
    from evaluation.metrics import Metrics

    metrics_calc = Metrics()
    full_results: Dict[str, Any] = {}

    per_agent_eval = {}

    for agent_name, agent_results in results.items():
        agent_stat = stats[agent_name]
        predictions = []
        ground_truths = []
        agent_metrics_extra: Dict[str, Any] = {}

        # --- Agent 特有的聚合统计 ---
        if agent_name == "classifier":
            categories = Counter()
            priorities = Counter()
            needs_reply_count = 0
            confidences = []
            for r in agent_results:
                if not r["success"]:
                    continue
                res = r["result"]
                cat = res.get("category", "unknown")
                pri = res.get("priority", "medium")
                categories[cat] += 1
                priorities[pri] += 1
                if res.get("needs_reply"):
                    needs_reply_count += 1
                conf = res.get("confidence", 0.5)
                try:
                    confidences.append(float(conf))
                except (TypeError, ValueError):
                    pass
                # 伪 ground_truth 标签（用于 metrics 输出结构，无实际真值）
                predictions.append({"category": cat})
                ground_truths.append({"category": cat})

            agent_metrics_extra = {
                "category_distribution": dict(categories),
                "priority_distribution": dict(priorities),
                "needs_reply_count": needs_reply_count,
                "needs_reply_ratio": round(
                    needs_reply_count / max(agent_stat["success"], 1), 4
                ),
                "avg_confidence": round(
                    sum(confidences) / max(len(confidences), 1), 4
                ),
            }

        elif agent_name == "summarizer":
            sentiments = Counter()
            compression_ratios = []
            for r in agent_results:
                if not r["success"]:
                    continue
                res = r["result"]
                sent = res.get("sentiment", "neutral")
                sentiments[sent] += 1
                cr = res.get("compression_ratio")
                if cr is not None:
                    try:
                        compression_ratios.append(float(cr))
                    except (TypeError, ValueError):
                        pass
                label = sent
                predictions.append({"category": label})
                ground_truths.append({"category": label})

            agent_metrics_extra = {
                "sentiment_distribution": dict(sentiments),
                "avg_compression_ratio": round(
                    sum(compression_ratios) / max(len(compression_ratios), 1), 4
                ),
            }

        elif agent_name == "action_extractor":
            has_action_count = 0
            total_action_items = 0
            priorities = Counter()
            next_deadlines = []
            for r in agent_results:
                if not r["success"]:
                    continue
                res = r["result"]
                has_ai = res.get("has_action_items", False)
                items = res.get("action_items", []) or []
                if has_ai:
                    has_action_count += 1
                total_action_items += len(items)
                for it in items:
                    pr = it.get("priority", "medium")
                    priorities[pr] += 1
                nd = res.get("next_deadline", "")
                if nd:
                    next_deadlines.append(nd)

                label = f"has_{len(items)}_items" if len(items) <= 5 else "has_5+_items"
                predictions.append({"category": label})
                ground_truths.append({"category": label})

            agent_metrics_extra = {
                "has_action_items_count": has_action_count,
                "has_action_items_ratio": round(
                    has_action_count / max(agent_stat["success"], 1), 4
                ),
                "total_action_items": total_action_items,
                "avg_action_items_per_email": round(
                    total_action_items / max(agent_stat["success"], 1), 2
                ),
                "action_priority_distribution": dict(priorities),
                "emails_with_deadline": len(next_deadlines),
            }

        elif agent_name == "drafter":
            tones = Counter()
            skipped_count = 0
            points_counts = []
            for r in agent_results:
                if not r["success"]:
                    continue
                res = r["result"]
                tone = res.get("tone", "正式")
                tones[tone] += 1
                if res.get("skipped"):
                    skipped_count += 1
                kps = res.get("key_points_addressed", []) or []
                points_counts.append(len(kps))

                label = "skipped" if res.get("skipped") else tone
                predictions.append({"category": label})
                ground_truths.append({"category": label})

            agent_metrics_extra = {
                "tone_distribution": dict(tones),
                "skipped_count": skipped_count,
                "skipped_ratio": round(
                    skipped_count / max(agent_stat["success"], 1), 4
                ),
                "avg_key_points": round(
                    sum(points_counts) / max(len(points_counts), 1), 2
                ),
            }

        else:
            for r in agent_results:
                predictions.append({"category": "unknown"})
                ground_truths.append({"category": "unknown"})

        # 用 Metrics 计算 classification_report（即使无真值，也能输出分布结构）
        if predictions and ground_truths:
            report = metrics_calc.classification_report(predictions, ground_truths)
        else:
            report = {
                "per_class": {},
                "micro": {"precision": 0.0, "recall": 0.0, "f1": 0.0},
                "accuracy": 0.0,
                "macro_f1": 0.0,
                "total": 0,
            }

        per_agent_eval[agent_name] = {
            "total": agent_stat["total"],
            "successful": agent_stat["success"],
            "failed": agent_stat["failed"],
            "elapsed_ms": agent_stat["elapsed_ms"],
            "metrics": {
                **report,
                "custom": agent_metrics_extra,
            },
            "errors": agent_stat["errors"],
            "per_email_results": agent_results,
        }

    # 构建对比 summary
    summary = {
        name: {
            "total": r["total"],
            "successful": r["successful"],
            "failed": r["failed"],
            "accuracy": r["metrics"].get("accuracy", 0.0),
            "macro_f1": r["metrics"].get("macro_f1", 0.0),
            "elapsed_ms": r["elapsed_ms"],
        }
        for name, r in per_agent_eval.items()
    }
    per_agent_eval["_summary"] = summary

    full_results = per_agent_eval
    print("✅ 指标计算完成")
    return full_results


def generate_and_save_report(
    eval_results: Dict[str, Any],
    output_path_str: str,
    fmt: str,
) -> Path:
    """生成报告并保存到文件

    Args:
        eval_results: 评估结果
        output_path_str: 输出路径
        fmt: 格式 text/markdown/json

    Returns:
        Path: 实际写入的文件路径
    """
    from evaluation.report_generator import ReportGenerator

    output_path = Path(output_path_str)
    if not output_path.is_absolute():
        output_path = Path(_ROOT) / output_path

    output_path.parent.mkdir(parents=True, exist_ok=True)

    gen = ReportGenerator()
    report_content = gen.generate(eval_results, format=fmt)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report_content)

    return output_path


def print_console_summary(
    eval_results: Dict[str, Any],
    stats: Dict[str, Any],
    output_path: Path,
) -> None:
    """在控制台打印评估摘要"""
    print("\n" + "=" * 70)
    print("  📊 评估完成 —— 摘要")
    print("=" * 70)

    summary = eval_results.get("_summary", {})
    if summary:
        print(f"\n{'Agent':<20} {'成功':<8} {'失败':<8} {'耗时(ms)':<12} {'准确率(注)':<12}")
        print("-" * 70)
        for name, s in summary.items():
            print(
                f"  {name:<18} {s.get('successful', 0):<8} "
                f"{s.get('failed', 0):<8} {s.get('elapsed_ms', 0):<12} "
                f"{s.get('accuracy', 0.0):<12}"
            )

    for agent_name, agent_eval in eval_results.items():
        if agent_name == "_summary":
            continue
        custom = agent_eval.get("metrics", {}).get("custom", {})
        if not custom:
            continue
        print(f"\n  📌 [{agent_name}] 额外统计：")
        for k, v in custom.items():
            if isinstance(v, dict):
                print(f"    - {k}:")
                for sk, sv in v.items():
                    print(f"        {sk}: {sv}")
            else:
                print(f"    - {k}: {v}")

    print("\n" + "-" * 70)
    print("  注：由于使用真实邮件无 ground truth，")
    print("      '准确率'反映同分布自洽性（predictions==自身），仅供参考。")
    print("      关注 custom 字段的业务统计更有意义。")

    print(f"\n📄 报告已保存至：{output_path}")
    print(f"   文件大小：{output_path.stat().st_size / 1024:.1f} KB")
    print("=" * 70)


def main():
    args = parse_args()
    print_banner(args)

    # 解析 Agent 列表
    agent_names = parse_agent_list(args.agents)

    # 步骤 1：读取 Gmail 邮件
    emails = load_emails_from_gmail(args.emails)
    if not emails:
        print("❌ 未读取到任何邮件，终止评估")
        sys.exit(1)

    # 步骤 2：初始化 LLM
    llm = init_llm_client()

    # 步骤 3：初始化 Agent
    agents = init_agents(llm, agent_names)

    # 步骤 4：运行 Agent
    results, run_stats = run_agents_on_emails(agents, emails)

    # 步骤 5：计算指标
    eval_results = compute_statistics(results, run_stats)

    # 步骤 6：生成报告
    output_path = generate_and_save_report(eval_results, args.output, args.format)

    # 步骤 7：控制台摘要 + 报告路径
    print_console_summary(eval_results, run_stats, output_path)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠  用户中断评估")
        sys.exit(130)
    except Exception as e:
        print(f"\n❌ 评估运行异常：{e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

"""
Gmail + 分类 + 摘要 完整流程集成测试

从 Gmail 读取真实邮件，依次调用分类器和摘要器，
模拟 Orchestrator 的编排流程（当前用代码硬编码，0 token 规划成本）。

流程：
    Gmail API → 读取邮件 → 分类器 → 摘要器 → 汇总输出

运行：
    cd smart_email_agent
    $env:PYTHONPATH="."; python tests/test_gmail_full_pipeline.py
"""

import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from external.gmail_client import create_client_from_env
from external.llm_client import create_client_from_env as create_llm
from agents.classifiers.email_classifier import EmailClassifier
from agents.summarizers.email_summarizer import EmailSummarizer


def main():
    print("=" * 70)
    print("  Gmail + 分类 + 摘要 完整流程测试")
    print("=" * 70)

    # 1. 初始化所有组件（Gmail + LLM + 分类器 + 摘要器）
    print("\n【步骤 0】初始化组件...")
    gmail = create_client_from_env()
    llm = create_llm()
    classifier = EmailClassifier(llm)
    summarizer = EmailSummarizer(llm)
    print("  Gmail    连接成功")
    print("  LLM      初始化成功")
    print("  分类器   初始化成功")
    print("  摘要器   初始化成功")

    # 2. 读取 Gmail 真实邮件
    print("\n【步骤 1】从 Gmail 读取最近 3 封邮件...")
    emails = gmail.read_emails(limit=3, include_body=True)
    print(f"  读取到 {len(emails)} 封邮件")

    if not emails:
        print("  收件箱为空，测试结束")
        return

    # 3. 逐封处理：分类 + 摘要
    print("\n【步骤 2】逐封邮件执行：分类 → 摘要")
    results = []
    for idx, email in enumerate(emails, 1):
        subject = email.get("subject", "(无主题)")
        sender = email.get("from", "(未知)")
        body = email.get("body", email.get("snippet", ""))
        date = email.get("date", "")

        print(f"\n{'─' * 70}")
        print(f"  邮件 {idx}/{len(emails)}")
        print(f"  主题：{subject}")
        print(f"  发件人：{sender}")
        print(f"  日期：{date}")
        print(f"  正文长度：{len(body)} 字符")
        print(f"{'─' * 70}")

        # 2a. 分类
        print(f"\n  ▶ 分类中...")
        classify_result = classifier.classify(
            subject=subject,
            sender=sender,
            body=body,
            snippet=email.get("snippet"),
            date=date,
        )
        print(f"    类别：{classify_result['category']}")
        print(f"    优先级：{classify_result['priority']}")
        print(f"    置信度：{classify_result['confidence']}")
        print(f"    需要回复：{classify_result['needs_reply']}")
        print(f"    标签：{classify_result['tags']}")

        # 2b. 摘要
        print(f"\n  ▶ 摘要中...")
        summary_result = summarizer.summarize(
            subject=subject,
            sender=sender,
            body=body,
            snippet=email.get("snippet"),
            date=date,
        )
        print(f"    摘要：{summary_result['summary']}")
        print(f"    关键要点：")
        for i, point in enumerate(summary_result["key_points"], 1):
            print(f"      {i}. {point}")
        print(f"    情感：{summary_result['sentiment']}")
        print(f"    压缩比：{summary_result['word_count_original']} → "
              f"{summary_result['word_count_summary']} 字符 "
              f"({summary_result['compression_ratio']*100:.1f}%)")

        # 汇总此封邮件的完整结果
        results.append({
            "email_id": email.get("id", ""),
            "subject": subject,
            "sender": sender,
            "date": date,
            "classification": classify_result,
            "summary": summary_result,
        })

    # 4. 最终统计
    print(f"\n{'=' * 70}")
    print("  最终统计")
    print(f"{'=' * 70}")

    print(f"\n  处理邮件数：{len(results)}")
    print(f"\n  分类器统计：")
    print(f"    {json.dumps(classifier.get_stats(), ensure_ascii=False, indent=4)}")
    print(f"\n  摘要器统计：")
    print(f"    {json.dumps(summarizer.get_stats(), ensure_ascii=False, indent=4)}")
    print(f"\n  LLM 总统计：{llm.get_stats()}")

    # 成本估算
    total_tokens = llm.get_stats()["total_tokens"]
    print(f"\n  成本估算：")
    print(f"    LLM token 总消耗：{total_tokens}")
    print(f"    Gmail API 单位：约 {len(emails) * 5} 单位")
    print(f"    规则层省下的 token：分类器规则命中不计入 LLM 消耗")

    # 5. 打印汇总表格
    print(f"\n{'=' * 70}")
    print("  邮件处理汇总")
    print(f"{'=' * 70}")
    print(f"  {'#':<3} {'类别':<14} {'优先级':<8} {'情感':<10} {'主题'}")
    print(f"  {'─'*67}")
    for i, r in enumerate(results, 1):
        cat = r["classification"]["category"]
        pri = r["classification"]["priority"]
        sent = r["summary"]["sentiment"]
        subj = r["subject"][:30]
        print(f"  {i:<3} {cat:<14} {pri:<8} {sent:<10} {subj}")


if __name__ == "__main__":
    main()

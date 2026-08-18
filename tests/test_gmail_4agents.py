"""
Gmail + 分类 + 摘要 + 行动项 4 步串联集成测试

流程：
    Gmail API → 读取邮件 → 分类器 → 摘要器 → 行动项提取器 → 汇总输出

运行：
    cd smart_email_agent
    $env:PYTHONPATH="."; python tests/test_gmail_4agents.py
"""

import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from external.gmail_client import create_client_from_env
from external.llm_client import create_client_from_env as create_llm
from agents.classifiers.email_classifier import EmailClassifier
from agents.summarizers.email_summarizer import EmailSummarizer
from agents.action_extractors.action_extractor import ActionExtractor


def main():
    print("=" * 72)
    print("  Gmail → 分类 → 摘要 → 行动项  4 步串联集成测试")
    print("=" * 72)

    # 1. 初始化组件
    print("\n【步骤 0】初始化 4 个组件...")
    gmail = create_client_from_env()
    llm = create_llm()
    classifier = EmailClassifier(llm)
    summarizer = EmailSummarizer(llm)
    action_extractor = ActionExtractor(llm)
    print("  Gmail     连接成功")
    print("  LLM       初始化成功")
    print("  分类器     初始化成功")
    print("  摘要器     初始化成功")
    print("  行动项提取器 初始化成功")

    # 2. 读取邮件
    print("\n【步骤 1】读取 Gmail 最近 3 封邮件...")
    emails = gmail.read_emails(limit=3, include_body=True)
    print(f"  读取到 {len(emails)} 封邮件")
    if not emails:
        print("  收件箱为空，测试结束")
        return

    # 3. 处理每封邮件
    all_results = []
    print("\n【步骤 2-4】逐封邮件：分类 → 摘要 → 行动项提取")
    for idx, email in enumerate(emails, 1):
        subject = email.get("subject", "(无主题)")
        sender = email.get("from", "(未知)")
        body = email.get("body", email.get("snippet", ""))
        date = email.get("date", "")

        print(f"\n{'═' * 72}")
        print(f"  邮件 {idx}/{len(emails)}")
        print(f"  主题：{subject}")
        print(f"  发件人：{sender}")
        print(f"  日期：{date}")
        print(f"  正文长度：{len(body)} 字符")
        print(f"{'═' * 72}")

        # 2a. 分类
        print(f"\n  ▶ 【分类】")
        c = classifier.classify(
            subject=subject, sender=sender, body=body,
            snippet=email.get("snippet"), date=date,
        )
        cat_color = {
            "work": "💼", "personal": "👤", "notification": "🔔",
            "spam": "🗑️", "urgent": "🚨", "unknown": "❓",
        }.get(c["category"], "❓")
        pri_text = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(c["priority"], "⚪")
        print(f"    {cat_color} 类别：{c['category']}")
        print(f"    {pri_text} 优先级：{c['priority']}   置信度：{c['confidence']}")
        print(f"    🏷  标签：{c['tags']}")
        print(f"    {'✅' if c['needs_reply'] else '❌'} 需要回复：{c['needs_reply']}")
        if c.get("deadline_hint"):
            print(f"    ⏰ 截止暗示：{c['deadline_hint']}")

        # 2b. 摘要
        print(f"\n  ▶ 【摘要】")
        s = summarizer.summarize(
            subject=subject, sender=sender, body=body,
            snippet=email.get("snippet"), date=date,
        )
        sent_icon = {"positive": "😊", "neutral": "😐", "negative": "😠"}.get(s["sentiment"], "😐")
        print(f"    {sent_icon} 情感：{s['sentiment']}")
        print(f"    📊 压缩比：{s['word_count_original']} → {s['word_count_summary']} 字符 "
              f"({s['compression_ratio']*100:.1f}%)")
        print(f"    📝 摘要：{s['summary']}")
        if s["key_points"]:
            print(f"    🔑 关键要点：")
            for j, pt in enumerate(s["key_points"], 1):
                print(f"       {j}. {pt[:80]}")

        # 2c. 行动项
        print(f"\n  ▶ 【行动项】")
        a = action_extractor.extract(
            subject=subject, sender=sender, body=body,
            snippet=email.get("snippet"), date=date,
        )
        print(f"    📋 有行动项：{'是' if a['has_action_items'] else '否'}")
        print(f"    💬 总结：{a['summary']}")
        if a["next_deadline"]:
            print(f"    ⏰ 最近截止：{a['next_deadline']}")
        if a["action_items"]:
            print(f"    📝 行动项列表：")
            for j, item in enumerate(a["action_items"], 1):
                pri_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(item["priority"], "⚪")
                print(f"       {j}. {pri_icon} [{item['priority']}] {item['action'][:60]}")
                print(f"          截止：{item['deadline'] or '未提及'}   负责人：{item['assignee']}")

        all_results.append({
            "email_id": email.get("id", ""),
            "subject": subject,
            "sender": sender,
            "date": date,
            "classification": c,
            "summary": s,
            "actions": a,
        })

    # 4. 最终统计
    print(f"\n{'=' * 72}")
    print("  统计汇总")
    print(f"{'=' * 72}")
    print(f"\n  处理邮件数：{len(all_results)}")
    print(f"\n  分类器   统计：")
    print(f"    调用数：{classifier.get_stats()['total_calls']} 次，"
          f"token：{classifier.get_stats()['total_tokens']}")
    print(f"  摘要器   统计：")
    print(f"    调用数：{summarizer.get_stats()['total_calls']} 次，"
          f"token：{summarizer.get_stats()['total_tokens']}")
    print(f"  行动项提取器 统计：")
    print(f"    调用数：{action_extractor.get_stats()['total_calls']} 次，"
          f"token：{action_extractor.get_stats()['total_tokens']}")
    llm_stats = llm.get_stats()
    print(f"\n  LLM 总消耗：{llm_stats['total_calls']} 次调用，"
          f"{llm_stats['total_tokens']} token")
    print(f"  Gmail API：约 {len(emails) * 5} 单位")

    # 5. 横向汇总表
    print(f"\n{'=' * 72}")
    print("  邮件横向汇总")
    print(f"{'=' * 72}")
    header = f"  {'#':<2} {'类别':<14} {'优先级':<8} {'情感':<10} {'行动项':<6} {'主题':<30}"
    print(header)
    print(f"  {'─' * 70}")
    for i, r in enumerate(all_results, 1):
        cat = r["classification"]["category"]
        pri = r["classification"]["priority"]
        sent = r["summary"]["sentiment"]
        act_count = len(r["actions"]["action_items"])
        subj = r["subject"][:30]
        print(f"  {i:<2} {cat:<14} {pri:<8} {sent:<10} {act_count:<6} {subj}")


if __name__ == "__main__":
    main()

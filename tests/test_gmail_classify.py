"""
Gmail + 分类器集成测试

从 Gmail 收件箱读取真实邮件，喂给 EmailClassifier 分类，
验证端到端流程：Gmail API → 邮件数据 → Agent 分类。

运行：
    cd smart_email_agent
    $env:PYTHONPATH="."; python tests/test_gmail_classify.py
"""

import json
import sys
import os

# 添加项目根目录到 path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from external.gmail_client import create_client_from_env
from external.llm_client import create_client_from_env as create_llm
from agents.classifiers.email_classifier import EmailClassifier


def main():
    print("=" * 60)
    print("Gmail + 分类器集成测试")
    print("=" * 60)

    # 1. 连接 Gmail
    print("\n--- 1. 连接 Gmail ---")
    gmail = create_client_from_env()
    print("Gmail 连接成功")

    # 2. 读取最近 3 封邮件（消耗约 15 单位，很省）
    print("\n--- 2. 读取最近 3 封邮件 ---")
    emails = gmail.read_emails(limit=3, include_body=True)
    print(f"读取到 {len(emails)} 封邮件")

    if not emails:
        print("收件箱为空，测试结束")
        return

    # 3. 初始化分类器
    print("\n--- 3. 初始化分类器 ---")
    llm = create_llm()
    classifier = EmailClassifier(llm)

    # 4. 逐封分类
    print("\n--- 4. 逐封分类 ---")
    for idx, email in enumerate(emails, 1):
        subject = email.get("subject", "(无主题)")
        sender = email.get("from", "(未知发件人)")
        body = email.get("body", email.get("snippet", ""))
        date = email.get("date", "")

        print(f"\n{'='*40}")
        print(f"邮件 {idx}:")
        print(f"  主题：{subject}")
        print(f"  发件人：{sender}")
        print(f"  日期：{date}")
        print(f"  正文长度：{len(body)} 字符")

        result = classifier.classify(
            subject=subject,
            sender=sender,
            body=body,
            snippet=email.get("snippet"),
            date=date,
        )

        print(f"\n  分类结果：")
        print(f"    类别：{result['category']}")
        print(f"    优先级：{result['priority']}")
        print(f"    置信度：{result['confidence']}")
        print(f"    需要回复：{result['needs_reply']}")
        print(f"    标签：{result['tags']}")
        if result.get("deadline_hint"):
            print(f"    截止提示：{result['deadline_hint']}")

    # 5. 统计
    print(f"\n{'='*60}")
    print("--- 运行统计 ---")
    agent_stats = classifier.get_stats()
    llm_stats = llm.get_stats()
    print(f"Agent 统计：{json.dumps(agent_stats, ensure_ascii=False, indent=2)}")
    print(f"LLM 统计：{llm_stats}")
    print(f"Gmail 消耗单位：约 {3 * 5} 单位（3 封邮件 × messages.get）")


if __name__ == "__main__":
    main()

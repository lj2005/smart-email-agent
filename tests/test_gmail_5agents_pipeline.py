"""
Gmail + 分类 + 摘要 + 行动项 + 起草  5 Agent 完整串联集成测试

流程（完整 Email Agent 工作流）：
    Gmail API → 读取邮件
        → 分类器 (EmailClassifier)
        → 摘要器 (EmailSummarizer)
        → 行动项提取器 (ActionExtractor)
        → 起草器 (EmailDrafter · 多层防御版 · 含 Tool 模式工具调用)
    → 汇总输出

特点：
    ✅ 真实 Gmail 邮件 + 真实 LLM 调用
    ✅ 起草器启用四层防御：正则模糊捕获 + 置信度打分 + 双重校验 + Prompt 兜底
    ✅ 注册 check_calendar / get_contact_info 模拟工具（真实 Tool 模式触发）
    ✅ 需要回复才起草，通知/垃圾跳过（省 token）
    ✅ 完整统计：每 Agent 的 token 消耗、模式决策明细

运行：
    cd smart_email_agent
    $env:PYTHONPATH="."; python tests/test_gmail_5agents_pipeline.py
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
from agents.drafters.email_drafter import (
    EmailDrafter,
    mock_check_calendar,
    mock_get_contact_info,
)


# ----------------------------------------------------------------------------
# 颜色/图标辅助
# ----------------------------------------------------------------------------
CAT_ICON = {
    "work": "💼", "personal": "👤", "notification": "🔔",
    "spam": "🗑️", "urgent": "🚨", "unknown": "❓",
}
PRI_ICON = {"high": "🔴", "medium": "🟡", "low": "🟢"}
SENT_ICON = {"positive": "😊", "neutral": "😐", "negative": "😠"}


def main():
    print("=" * 72)
    print("  📧 Gmail → 分类 → 摘要 → 行动项 → 起草   5 Agent 串联测试")
    print("  🛡  起草器启用四层防御：正则模糊 + 置信度 + 双重校验 + Prompt 兜底")
    print("=" * 72)

    # ------------------------------------------------------------------
    # 步骤 0：初始化全部组件
    # ------------------------------------------------------------------
    print("\n【步骤 0】初始化 5 个 Agent + 2 个工具...")
    gmail = create_client_from_env()
    llm = create_llm()
    classifier = EmailClassifier(llm)
    summarizer = EmailSummarizer(llm)
    action_extractor = ActionExtractor(llm)
    drafter = EmailDrafter(llm)
    drafter.register_calendar_tool(mock_check_calendar)
    drafter.register_contact_tool(mock_get_contact_info)
    print("  ✅ Gmail          连接成功")
    print("  ✅ LLM            初始化成功")
    print("  ✅ 分类器          初始化成功")
    print("  ✅ 摘要器          初始化成功")
    print("  ✅ 行动项提取器     初始化成功")
    print("  ✅ 起草器(Tool)    初始化成功 (check_calendar + get_contact_info)")

    # ------------------------------------------------------------------
    # 步骤 1：读取邮件
    # ------------------------------------------------------------------
    print("\n【步骤 1】读取 Gmail 最近 3 封邮件（含正文）...")
    emails = gmail.read_emails(limit=3, include_body=True)
    print(f"  📬 读取到 {len(emails)} 封邮件")
    if not emails:
        print("  ⚠ 收件箱为空，测试结束")
        return

    all_results = []

    # ------------------------------------------------------------------
    # 步骤 2-5：逐封邮件处理
    # ------------------------------------------------------------------
    print("\n【步骤 2-5】流水线：分类 → 摘要 → 行动项 → 起草")
    for idx, email in enumerate(emails, 1):
        subject = email.get("subject", "(无主题)")
        sender = email.get("from", "(未知)")
        body = email.get("body", email.get("snippet", ""))
        snippet = email.get("snippet", "")
        date = email.get("date", "")

        print(f"\n{'═' * 72}")
        print(f"  邮件 {idx}/{len(emails)}")
        print(f"  主题：{subject}")
        print(f"  发件人：{sender}")
        print(f"  日期：{date}")
        print(f"  正文长度：{len(body)} 字符（snippet {len(snippet)} 字符）")
        print(f"{'═' * 72}")

        # --- 2a. 分类 ---
        print(f"\n  1️⃣  【分类器】")
        c = classifier.classify(
            subject=subject, sender=sender, body=body,
            snippet=snippet, date=date,
        )
        icon = CAT_ICON.get(c["category"], "❓")
        pri = PRI_ICON.get(c["priority"], "⚪")
        print(f"    {icon} 类别={c['category']}   {pri} 优先级={c['priority']}   "
              f"置信度={c['confidence']}")
        print(f"    标签：{c['tags']}")
        print(f"    {'✅' if c['needs_reply'] else '❌'} 需要回复={c['needs_reply']}")
        if c.get("deadline_hint"):
            print(f"    ⏰ 截止暗示：{c['deadline_hint']}")

        # --- 2b. 摘要 ---
        print(f"\n  2️⃣  【摘要器】")
        s = summarizer.summarize(
            subject=subject, sender=sender, body=body,
            snippet=snippet, date=date,
        )
        s_icon = SENT_ICON.get(s["sentiment"], "😐")
        ratio = s.get("compression_ratio", 0) * 100
        print(f"    {s_icon} 情感={s['sentiment']}   "
              f"压缩比={s.get('word_count_original', 0)}→{s.get('word_count_summary', 0)}字符 ({ratio:.1f}%)")
        print(f"    📝 摘要：{s['summary']}")
        if s["key_points"]:
            print(f"    🔑 要点：{' | '.join(s['key_points'][:3])}")

        # --- 2c. 行动项 ---
        print(f"\n  3️⃣  【行动项提取器】")
        a = action_extractor.extract(
            subject=subject, sender=sender, body=body,
            snippet=snippet, date=date,
        )
        print(f"    📋 有行动项={'是' if a['has_action_items'] else '否'}   "
              f"总数={len(a['action_items'])}")
        print(f"    💬 总结：{a['summary']}")
        if a["next_deadline"]:
            print(f"    ⏰ 最近截止：{a['next_deadline']}")
        for j, item in enumerate(a["action_items"][:3], 1):
            pi = PRI_ICON.get(item["priority"], "⚪")
            print(f"       {j}. {pi} {item['action'][:50]}  "
                  f"(截止={item.get('deadline') or '无'}, 负责人={item.get('assignee')})")

        # --- 2d. 起草（核心：多层防御 + Tool 模式）---
        print(f"\n  4️⃣  【起草器 · 多层防御】")
        if not c["needs_reply"]:
            print("    ⏭  分类器判定无需回复 → 跳过起草（省 token）")
            d = {"skipped": True, "_meta": {"mode": "auto-skip"},
                 "body": "(无需回复)", "tone": "-", "subject": f"Re: {subject}",
                 "to": sender, "cc": "", "key_points_addressed": []}
        else:
            d = drafter.draft_reply(
                subject=subject, sender=sender, body=body,
                classification=c, summary=s, actions=a,
                snippet=snippet, date=date,
            )
            meta = d.get("_meta", {})
            mode = meta.get("mode", "?")
            score = meta.get("confidence_score", -1)
            level = meta.get("confidence_level", "?")
            detail = meta.get("confidence_detail", {}) or {}

            if mode == "skip":
                print(f"    ⏭  起草器判定 skip（{detail.get('decision', '')}）")
            else:
                # 模式图标
                mode_icon = {"simple": "🟢", "tool": "🔵", "fallback": "🟠"}.get(mode, "⚪")
                lvl_color = {"high": "🟥HIGH", "medium": "🟧MEDIUM", "low": "🟩LOW"}.get(level, level.upper())
                print(f"    {mode_icon} 模式={mode.upper()}   "
                      f"📊 置信度={score} 分 [{lvl_color}]")
                print(f"    🧭 决策：{detail.get('decision', '?')}")
                # 命中明细（最多4条）
                hits = [f"{k}={v}" for k, v in detail.items() if k != "decision"]
                if hits:
                    print(f"    🧮 命中明细：")
                    for hit in hits[:4]:
                        print(f"       · {hit}")

        # --- 展示草稿（如果起草了）---
        if not d.get("skipped") and d.get("body") and d["body"] != "(无需回复)":
            print(f"\n    📄 草稿内容：")
            print(f"    主题：{d['subject']}")
            print(f"    收件人：{d['to']}   抄送：{d['cc'] or '(无)'}   语气：{d['tone']}")
            print(f"    ┌{'─' * 66}┐")
            body_lines = d["body"].split("\n")
            preview = body_lines[:12]
            for line in preview:
                print(f"    │ {line:<64} │")
            if len(body_lines) > 12:
                print(f"    │ ...（共{len(body_lines)}行，已截断）{' ' * (44 - len(str(len(body_lines))))} │")
            print(f"    └{'─' * 66}┘")
            if d.get("key_points_addressed"):
                print(f"    🎯 已回应要点：{', '.join(d['key_points_addressed'][:3])}")

        all_results.append({
            "email_id": email.get("id", ""),
            "subject": subject, "sender": sender, "date": date,
            "classification": c, "summary": s, "actions": a, "draft": d,
        })

    # ------------------------------------------------------------------
    # 最终统计
    # ------------------------------------------------------------------
    print(f"\n{'=' * 72}")
    print("  📊 全流程统计")
    print(f"{'=' * 72}")

    total = len(all_results)
    drafted = sum(1 for r in all_results if not r["draft"].get("skipped"))
    skipped = total - drafted
    tool_count = sum(1 for r in all_results
                     if r["draft"].get("_meta", {}).get("mode") == "tool")
    simple_count = sum(1 for r in all_results
                       if r["draft"].get("_meta", {}).get("mode") == "simple")

    print(f"\n  📬 处理邮件数：{total}")
    print(f"  ✍  起草回复：{drafted}   ⏭  跳过：{skipped}")
    print(f"  🟢 Simple 模式：{simple_count}   🔵 Tool 模式：{tool_count}")

    agents_info = [
        ("分类器", classifier),
        ("摘要器", summarizer),
        ("行动项提取器", action_extractor),
        ("起草器", drafter),
    ]
    print(f"\n  各 Agent Token 消耗：")
    agent_tokens = 0
    for name, agent in agents_info:
        stats = agent.get_stats()
        t = stats["total_tokens"]
        agent_tokens += t
        calls = stats["total_calls"]
        mu = stats.get("mode_usage", {})
        mu_str = " ".join(f"{k}={v}" for k, v in mu.items() if v)
        print(f"    {name:<10} {calls:>3} 次调用  {t:>5} token  {mu_str}")

    llm_stats = llm.get_stats()
    print(f"\n  🏷  LLM 总消耗：{llm_stats['total_calls']} 次调用  "
          f"{llm_stats['total_tokens']} token")
    print(f"  🏷  Gmail API：约 {len(emails) * 5} quota units")
    if llm_stats["total_tokens"]:
        print(f"  💡 平均每封邮件（5 Agent）≈ "
              f"{llm_stats['total_tokens'] // max(total, 1)} token")

    # ------------------------------------------------------------------
    # 横向汇总表
    # ------------------------------------------------------------------
    print(f"\n{'=' * 72}")
    print("  📋 邮件处理横向汇总")
    print(f"{'=' * 72}")
    hdr = (f"  {'#':<2} {'分类':<10} {'优先级':<6} {'情感':<8} "
           f"{'行动项':<6} {'模式':<8} {'分数':<5} {'主题':<26}")
    print(hdr)
    print(f"  {'─' * 70}")
    for i, r in enumerate(all_results, 1):
        cat = r["classification"]["category"]
        pri = r["classification"]["priority"]
        sent = r["summary"]["sentiment"]
        acts = len(r["actions"]["action_items"])
        mode = r["draft"].get("_meta", {}).get("mode", "?")
        score = r["draft"].get("_meta", {}).get("confidence_score", "-")
        subj = r["subject"][:26]
        print(f"  {i:<2} {cat:<10} {pri:<6} {sent:<8} "
              f"{acts:<6} {mode:<8} {str(score):<5} {subj}")

    print(f"\n✅ 5 Agent 串联测试结束")


if __name__ == "__main__":
    main()

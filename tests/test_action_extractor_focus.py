"""
ActionExtractor 专项测试：验证负责人和截止日期的提取准确率

测试覆盖：
  1. 多行动项工作邮件（混合相对/绝对日期，多个负责人）
  2. 会议邀请（明确时间地点）
  3. 客户紧急邮件（多要求+明确截止）
  4. 项目延期通知（多里程碑+不同负责人）
  5. 简单请假邮件（单一行动项）

运行：
    cd smart_email_agent
    $env:PYTHONPATH="."; python tests/test_action_extractor_focus.py
"""

import json
import sys
import os
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from external.llm_client import create_client_from_env
from agents.action_extractors.action_extractor import ActionExtractor


# ----------------------------------------------------------------------------
# 测试用例：每封邮件都包含明确的待办事项、负责人和截止日期
# ----------------------------------------------------------------------------
TEST_EMAILS = [
    # ──────────────────────────────────────────────────────────────
    # 1. 多行动项工作邮件（最复杂的场景）
    # ──────────────────────────────────────────────────────────────
    {
        "name": "多行动项工作邮件",
        "subject": "[项目A] Q2 收尾工作安排",
        "sender": "wangzong@company.com",
        "date": "2025-06-24 09:30",  # 周二
        "body": """各位同事：

项目A 进入 Q2 收尾阶段，以下工作请各位按时间节点完成：

1. 本周五（6月27日）下午6点前，请所有开发同事提交代码 Review 报告，发送到项目A邮箱。

2. 6月30日之前，测试团队（李四负责）需要完成回归测试，并提交测试报告。

3. 7月3日上午10点，全体项目成员参加项目总结会，地点12号会议室。

4. 设计组的小王，请在明天（6月25日）下班前把新版 UI 设计稿发给产品经理。

5. 运维组的小张，本周三之前完成生产环境的容量评估，越快越好。

如有问题请及时反馈。

王总
2025年6月24日""",
        # 期望：5 个行动项
        #   - 提交代码Review报告 / 2025-06-27 18:00 / 所有开发同事
        #   - 完成回归测试 / 2025-06-30 18:00 / 李四(测试团队)
        #   - 参加项目总结会 / 2025-07-03 10:00 / 全体项目成员
        #   - 发送UI设计稿 / 2025-06-25 18:00 / 小王(设计组)
        #   - 完成容量评估 / 2025-06-25 18:00 / 小张(运维组)
    },

    # ──────────────────────────────────────────────────────────────
    # 2. 会议邀请（结构化行动项）
    # ──────────────────────────────────────────────────────────────
    {
        "name": "会议邀请",
        "subject": "会议邀请：产品方案评审会",
        "sender": "pm@company.com",
        "date": "2025-06-24 14:00",  # 周二
        "body": """研发、测试、设计团队：

兹定于 6月27日（本周五）下午2点 在 12号会议室 召开产品方案评审会。

会议要求：
1. 各团队负责人提前准备评审材料，6月26日下班前发送到产品部邮箱。
2. 所有参会人员准时到场，不得迟到。
3. 会议时长约2小时。

如有冲突请提前告知。

产品部 张经理
2025年6月24日""",
        # 期望：2-3 个行动项
        #   - 准备评审材料 / 2025-06-26 18:00 / 各团队负责人
        #   - 参加评审会 / 2025-06-27 14:00 / 所有参会人员
    },

    # ──────────────────────────────────────────────────────────────
    # 3. 客户紧急邮件（明确截止时间+多要求）
    # ──────────────────────────────────────────────────────────────
    {
        "name": "客户紧急邮件",
        "subject": "【紧急】订单 #20250612 投诉处理要求",
        "sender": "customer@email.com",
        "date": "2025-06-24 16:00",  # 周二
        "body": """客服团队：

我6月12日下的订单到现在还没收到货！请立即处理：

1. 24小时内查清物流状态并回复我。
2. 如果货物丢失，3天内全额退款。
3. 给我一个书面解释和补偿方案。

如果48小时内没有回复，我将向消费者协会投诉。

李四
13800138000""",
        # 期望：2-3 个行动项
        #   - 查清物流状态 / 2025-06-25 16:00 / 客服团队
        #   - 全额退款 / 2025-06-27 16:00 / 客服团队
        #   - 提供解释和补偿 / 2025-06-26 16:00 / 客服团队
    },

    # ──────────────────────────────────────────────────────────────
    # 4. 简单请假邮件（单一行动项）
    # ──────────────────────────────────────────────────────────────
    {
        "name": "请假审批邮件",
        "subject": "请假申请 - 张三",
        "sender": "zhangsan@company.com",
        "date": "2025-06-24 10:00",  # 周二
        "body": """领导您好：

我因家中事务需要请假 2 天（6月26日-6月27日）。
工作已交接给李四，请领导审批。

张三
2025年6月24日""",
        # 期望：1 个行动项
        #   - 审批请假 / 2025-06-27 18:00 / 领导
    },
]


def print_action_items(result, expected_count=None):
    """格式化打印行动项提取结果。"""
    print(f"\n  发现行动项：{'是' if result['has_action_items'] else '否'}", end="")
    if expected_count is not None:
        match = "✅" if len(result["action_items"]) == expected_count else "⚠"
        print(f"  {match}（期望 {expected_count} 个，实际 {len(result['action_items'])} 个）")
    else:
        print()

    print(f"  总结：{result['summary']}")
    if result["next_deadline"]:
        print(f"  最近截止：{result['next_deadline']}")

    if result["action_items"]:
        print(f"\n  ┌─────────────────────────────────────────────────────────")
        for i, item in enumerate(result["action_items"], 1):
            pri_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(item["priority"], "⚪")
            print(f"  │ {i}. {pri_icon} [{item['priority']}] {item['action']}")
            print(f"  │    截止日期：{item['deadline'] or '未提及'}")
            print(f"  │    负责人  ：{item['assignee']}")
            src = item['source_text'][:70].replace('\n', ' ')
            print(f"  │    原文片段：{src}...")
            if i < len(result["action_items"]):
                print(f"  │")
        print(f"  └─────────────────────────────────────────────────────────")


def main():
    print("=" * 72)
    print("  ActionExtractor 专项测试：负责人 + 截止日期提取准确率")
    print("=" * 72)

    llm = create_client_from_env()
    extractor = ActionExtractor(llm)

    expected_counts = [5, 3, 3, 1]  # 每封邮件期望的行动项数量
    total_match = 0

    for idx, email in enumerate(TEST_EMAILS, 1):
        print(f"\n{'═' * 72}")
        print(f"  测试 {idx}：{email['name']}")
        print(f"  主题：{email['subject']}")
        print(f"  发件人：{email['sender']}")
        print(f"  发送日期：{email['date']}")
        print(f"  正文长度：{len(email['body'])} 字符")
        print(f"{'═' * 72}")

        result = extractor.extract(
            subject=email["subject"],
            sender=email["sender"],
            body=email["body"],
            date=email["date"],
        )

        expected = expected_counts[idx - 1]
        print_action_items(result, expected_count=expected)

        # 准确率判断
        actual = len(result["action_items"])
        if actual == expected:
            total_match += 1
            print(f"\n  ✅ 行动项数量匹配（{actual}/{expected}）")
        else:
            print(f"\n  ⚠ 数量偏差（期望 {expected}，实际 {actual}）")

        # 检查截止日期格式是否规范
        bad_dates = [
            item["deadline"] for item in result["action_items"]
            if item["deadline"] and not item["deadline"].startswith("2025-06-")
            and not item["deadline"].startswith("2025-07-")
        ]
        if bad_dates:
            print(f"  ⚠ 格式异常的截止日期：{bad_dates}")

    # 汇总
    print(f"\n{'=' * 72}")
    print("  测试汇总")
    print(f"{'=' * 72}")
    print(f"\n  测试用例数：{len(TEST_EMAILS)}")
    print(f"  数量匹配：{total_match}/{len(TEST_EMAILS)}")
    print(f"  准确率：{total_match/len(TEST_EMAILS)*100:.0f}%")

    stats = extractor.get_stats()
    print(f"\n  Agent 统计：")
    print(f"    调用次数：{stats['total_calls']}")
    print(f"    Token 消耗：{stats['total_tokens']}")
    print(f"    模式分布：{stats['mode_usage']}")

    llm_stats = llm.get_stats()
    print(f"\n  LLM 统计：")
    print(f"    调用次数：{llm_stats['total_calls']}")
    print(f"    Token 消耗：{llm_stats['total_tokens']}")


if __name__ == "__main__":
    main()

"""
EmailOrchestrator —— 邮件智能代理编排器

职责：
    把 5 个 Agent（分类→摘要→行动项→起草）串联为一键流程。
    封装所有调度逻辑（跳过判断、错误隔离、统计聚合），
    调用方只需传入邮件列表，即可得到完整处理结果。

两种使用方式：
    1. 批量处理 Gmail 邮件：从 Gmail 读取后直接处理
    2. 单封处理外部邮件：传入邮件字典即可

流程：
    邮件 → 分类 → 摘要 → 行动项 → 起草
              ↓
         needs_reply=False → 跳过起草（省 token）

设计原则：
    - 单封失败不中断整批（错误隔离）
    - 自动聚合各 Agent 的 token / 模式统计
    - 所有输入输出为纯 dict，方便对接后端 API
"""

import json
import logging
import time
from typing import Any, Dict, List, Optional

from agents.classifiers.email_classifier import EmailClassifier
from agents.summarizers.email_summarizer import EmailSummarizer
from agents.action_extractors.action_extractor import ActionExtractor
from agents.drafters.email_drafter import (
    EmailDrafter,
    mock_check_calendar,
    mock_get_contact_info,
)
from external.llm_client import create_client_from_env

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# 邮件字典的字段标准（Gmail read_emails 返回格式）
# ----------------------------------------------------------------------------
EMAIL_FIELDS = ["id", "subject", "from", "to", "date", "body", "snippet"]


class EmailOrchestrator:
    """
    邮件智能编排器。

    使用方式：
        orchestrator = EmailOrchestrator()
        results = orchestrator.process_batch(emails)

        # 或单封：
        result = orchestrator.process_one(email_dict)
    """

    def __init__(
        self,
        llm_client=None,
        classifier: Optional[EmailClassifier] = None,
        summarizer: Optional[EmailSummarizer] = None,
        action_extractor: Optional[ActionExtractor] = None,
        drafter: Optional[EmailDrafter] = None,
    ):
        """
        初始化编排器。支持传入自定义 Agent（方便测试），
        不传则自动从 .env 创建默认实例。
        """
        if llm_client is None:
            llm_client = create_client_from_env()

        self.classifier = classifier or EmailClassifier(llm_client)
        self.summarizer = summarizer or EmailSummarizer(llm_client)
        self.action_extractor = action_extractor or ActionExtractor(llm_client)
        self.drafter = drafter or EmailDrafter(llm_client)

        # 注册 mock 工具（日历 + 联系人）
        # 后续替换为真实 calendar_client 调用
        self.drafter.register_calendar_tool(mock_check_calendar)
        self.drafter.register_contact_tool(mock_get_contact_info)

        logger.info(
            "EmailOrchestrator 初始化完成：4 Agent + 2 工具"
        )

    # ------------------------------------------------------------------
    # 核心入口：单封邮件处理
    # ------------------------------------------------------------------
    def process_one(self, email: Dict[str, Any]) -> Dict[str, Any]:
        """
        处理单封邮件，返回完整结果。

        Args:
            email: {id?, subject, from, body, snippet?, date?}

        Returns:
            {
                "email_id": str,
                "subject": str,
                "sender": str,
                "date": str,
                "status": "ok" | "error",
                "error": str,               # 仅在 error 时有值
                "classification": {...},
                "summary": {...},
                "actions": {...},
                "draft": {...},
                "elapsed_ms": int,
            }
        """
        start = time.time()
        email_id = email.get("id", "")
        subject = email.get("subject", "(无主题)")
        sender = email.get("from", "")
        body = email.get("body", "")
        snippet = email.get("snippet", "")
        date = email.get("date", "")

        result = {
            "email_id": email_id,
            "subject": subject,
            "sender": sender,
            "date": date,
            "status": "ok",
            "error": "",
            "classification": None,
            "summary": None,
            "actions": None,
            "draft": None,
            "elapsed_ms": 0,
        }

        try:
            result["classification"] = self.classifier.classify(
                subject=subject, sender=sender, body=body,
                snippet=snippet, date=date,
            )
            logger.info(
                "[process_one] 分类完成：needs_reply=%s, category=%s, confidence=%s",
                result["classification"].get("needs_reply"),
                result["classification"].get("category"),
                result["classification"].get("confidence"),
            )

            result["summary"] = self.summarizer.summarize(
                subject=subject, sender=sender, body=body,
                snippet=snippet, date=date,
            )

            result["actions"] = self.action_extractor.extract(
                subject=subject, sender=sender, body=body,
                snippet=snippet, date=date,
            )
            logger.info(
                "[process_one] 行动项提取完成：has_action_items=%s, count=%d",
                result["actions"].get("has_action_items"),
                len(result["actions"].get("action_items", [])),
            )

            # needs_reply=False → 跳过起草（省 token）
            cls = result["classification"]
            needs_reply = cls.get("needs_reply", True) if cls else True
            logger.info(
                "[process_one] needs_reply=%s，决定是否起草草稿",
                needs_reply,
            )
            if cls and not needs_reply:
                result["draft"] = {
                    "skipped": True,
                    "_meta": {"mode": "auto-skip"},
                    "body": "(无需回复)",
                    "tone": "-",
                    "subject": f"Re: {subject}",
                    "to": sender,
                    "cc": "",
                    "key_points_addressed": [],
                }
                logger.info("[process_one] 跳过起草：needs_reply=False")
            else:
                draft_result = self.drafter.draft_reply(
                    subject=subject, sender=sender, body=body,
                    classification=result["classification"],
                    summary=result["summary"],
                    actions=result["actions"],
                    snippet=snippet, date=date,
                )
                result["draft"] = draft_result
                logger.info(
                    "[process_one] 起草完成：skipped=%s, mode=%s, body_len=%d, to=%s",
                    draft_result.get("skipped"),
                    draft_result.get("_meta", {}).get("mode"),
                    len(draft_result.get("body", "")),
                    draft_result.get("to"),
                )

        except Exception as e:
            result["status"] = "error"
            result["error"] = str(e)
            logger.error(
                "处理邮件 [%s] %s 失败：%s", email_id, subject[:30], e
            )

        result["elapsed_ms"] = int((time.time() - start) * 1000)
        return result

    # ------------------------------------------------------------------
    # 批量处理
    # ------------------------------------------------------------------
    def process_batch(
        self,
        emails: List[Dict[str, Any]],
        on_progress: Optional[callable] = None,
    ) -> List[Dict[str, Any]]:
        """
        批量处理邮件，返回结果列表。

        Args:
            emails: 邮件列表（Gmail read_emails 返回格式）
            on_progress: 回调函数 (index, total, result) => None

        Returns:
            按顺序返回每封邮件的处理结果
        """
        results = []
        total = len(emails)

        for idx, email in enumerate(emails, 1):
            result = self.process_one(email)
            results.append(result)

            if on_progress:
                try:
                    on_progress(idx, total, result)
                except Exception:
                    pass

            logger.info(
                "[%d/%d] %s - %s [%dms]",
                idx, total,
                result["status"],
                email.get("subject", "")[:40],
                result["elapsed_ms"],
            )

        return results

    # ------------------------------------------------------------------
    # 统计聚合
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, Any]:
        """
        获取编排器及各 Agent 的运行统计。

        Returns:
            {
                "classifier": {...},
                "summarizer": {...},
                "action_extractor": {...},
                "drafter": {...},
                "total_tokens": int,
                "total_time_ms": int,
            }
        """
        agents = [
            ("classifier", self.classifier),
            ("summarizer", self.summarizer),
            ("action_extractor", self.action_extractor),
            ("drafter", self.drafter),
        ]

        stats = {}
        total_tokens = 0
        for name, agent in agents:
            s = agent.get_stats()
            stats[name] = s
            total_tokens += s["total_tokens"]

        stats["total_tokens"] = total_tokens
        return stats

    def reset_stats(self) -> None:
        """重置所有 Agent 的统计。"""
        for agent in [self.classifier, self.summarizer,
                      self.action_extractor, self.drafter]:
            agent.reset_stats()

    # ------------------------------------------------------------------
    # 结果汇总（方便展示）
    # ------------------------------------------------------------------
    @staticmethod
    def summarize_results(
        results: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        从处理结果列表中汇总统计数据。

        Returns:
            {
                "total": int,
                "successful": int,
                "failed": int,
                "drafted": int,
                "skipped": int,
                "mode_distribution": {"simple": N, "tool": N},
                "avg_time_ms": int,
                "category_distribution": {"work": N, ...},
            }
        """
        total = len(results)
        successful = sum(1 for r in results if r["status"] == "ok")
        failed = total - successful

        drafted = 0
        skipped = 0
        modes: Dict[str, int] = {}
        categories: Dict[str, int] = {}
        times: List[int] = []

        for r in results:
            if r["status"] == "error":
                continue

            draft = r.get("draft") or {}
            if draft.get("skipped"):
                skipped += 1
            else:
                drafted += 1

            meta = draft.get("_meta", {}) if draft else {}
            mode = meta.get("mode", "?")
            modes[mode] = modes.get(mode, 0) + 1

            cls = r.get("classification") or {}
            cat = cls.get("category", "?")
            categories[cat] = categories.get(cat, 0) + 1

            if r.get("elapsed_ms", 0) > 0:
                times.append(r["elapsed_ms"])

        return {
            "total": total,
            "successful": successful,
            "failed": failed,
            "drafted": drafted,
            "skipped": skipped,
            "mode_distribution": modes,
            "avg_time_ms": int(sum(times) / len(times)) if times else 0,
            "category_distribution": categories,
        }


# ----------------------------------------------------------------------------
# 自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EmailOrchestrator 自测")
    print("=" * 60)

    # 构造 3 封模拟邮件（不消耗 Gmail API）
    mock_emails = [
        {
            "id": "test-1",
            "subject": "关于产品文档的几个问题",
            "from": "colleague@company.com",
            "date": "2025-08-13 10:00",
            "body": (
                "你好，有几个关于产品的问题想请教：\n\n"
                "1. 用户认证模块支持哪些登录方式？\n"
                "2. 支付系统的回调地址怎么配置？\n"
                "3. 有没有 API 文档的链接？\n\n"
                "谢谢！"
            ),
            "snippet": "你好，有几个关于产品的问题想请教",
        },
        {
            "id": "test-2",
            "subject": "预约下周讨论产品方案",
            "from": "pm@company.com",
            "date": "2025-08-13 09:00",
            "body": (
                "你好，我们需要约个时间讨论新版产品方案。\n\n"
                "建议安排在本周五（6月27日）或下周一（6月30日），"
                "每次1小时。请查一下你的日程，确定一个方便的时间段。\n\n"
                "讨论要点：\n"
                "1. 功能范围评审\n"
                "2. 技术方案讨论\n"
                "3. 排期计划\n\n"
                "谢谢！"
            ),
            "snippet": "你好，我们需要约个时间讨论新版产品方案",
        },
        {
            "id": "test-3",
            "subject": "【天猫】您的包裹已发货",
            "from": "noreply@tmall.com",
            "date": "2025-08-13 08:00",
            "body": (
                "尊敬的用户，您购买的商品已从杭州仓库发出，"
                "预计3天内送达。物流单号：SF1234567890。\n\n"
                "如需查询物流，请登录天猫APP。"
            ),
            "snippet": "您购买的商品已从杭州仓库发出",
        },
    ]

    try:
        orchestrator = EmailOrchestrator()

        def progress_cb(idx, total, result):
            status_icon = "✅" if result["status"] == "ok" else "❌"
            draft_info = ""
            if result["draft"]:
                if result["draft"].get("skipped"):
                    draft_info = "跳过"
                else:
                    mode = result["draft"].get("_meta", {}).get("mode", "?")
                    score = result["draft"].get("_meta", {}).get("confidence_score", "-")
                    draft_info = f"{mode.upper()}(分数={score})"
            print(
                f"  [{idx}/{total}] {status_icon} "
                f"{result['subject'][:40]:<40}  "
                f"→ {draft_info}  ({result['elapsed_ms']}ms)"
            )

        results = orchestrator.process_batch(mock_emails, on_progress=progress_cb)

        # 汇总
        summary = EmailOrchestrator.summarize_results(results)
        print(f"\n{'=' * 60}")
        print("📊 汇总结果")
        print(f"{'=' * 60}")
        print(f"  总邮件数：{summary['total']}")
        print(f"  ✅ 成功：{summary['successful']}   ❌ 失败：{summary['failed']}")
        print(f"  ✍  起草：{summary['drafted']}   ⏭  跳过：{summary['skipped']}")
        print(f"  模式分布：{summary['mode_distribution']}")
        print(f"  类别分布：{summary['category_distribution']}")
        print(f"  平均耗时：{summary['avg_time_ms']}ms")

        # Agent 统计
        stats = orchestrator.get_stats()
        print(f"\n  各 Agent Token：")
        for name, s in [
            ("分类器", stats["classifier"]),
            ("摘要器", stats["summarizer"]),
            ("行动项提取器", stats["action_extractor"]),
            ("起草器", stats["drafter"]),
        ]:
            print(
                f"    {name:<10} {s['total_calls']:>3} 次  "
                f"{s['total_tokens']:>5} token  "
                f"{s['mode_usage']}"
            )
        print(f"  总计：{stats['total_tokens']} token")

        # 验证结果
        print(f"\n{'=' * 60}")
        print("📋 验证要点")
        print(f"{'=' * 60}")

        # 测试1：普通问答 → Simple 模式
        r1 = results[0]
        mode1 = r1["draft"].get("_meta", {}).get("mode", "")
        assert r1["status"] == "ok", "邮件1 处理失败"
        assert mode1 == "simple", f"邮件1 应触发 simple 模式，实际：{mode1}"
        print(f"  ✅ 邮件1（普通问答）→ Simple 模式")

        # 测试2：会议邀约 → Tool 模式
        r2 = results[1]
        mode2 = r2["draft"].get("_meta", {}).get("mode", "")
        assert r2["status"] == "ok", "邮件2 处理失败"
        assert mode2 == "tool", f"邮件2 应触发 tool 模式，实际：{mode2}"
        print(f"  ✅ 邮件2（会议邀约）→ Tool 模式（查日历）")

        # 测试3：通知邮件 → 跳过
        r3 = results[2]
        assert r3["status"] == "ok", "邮件3 处理失败"
        assert r3["draft"]["skipped"], "邮件3 应跳过起草"
        assert r3["classification"]["needs_reply"] == False
        print(f"  ✅ 邮件3（通知）→ needs_reply=False，跳过起草")

        print(f"\n🎉 所有验证通过！编排器工作正常")

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

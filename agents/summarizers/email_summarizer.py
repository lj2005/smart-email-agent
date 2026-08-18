"""
EmailSummarizer —— 邮件摘要 Agent

设计目标：
    输入一封邮件（主题、发件人、正文），输出 3-5 句话的核心要点摘要，
    让用户不用读完整个邮件就能快速了解邮件核心内容。

模式选择：Simple（1 次 LLM 调用，token 消耗低）
    邮件摘要是典型的"长文本压缩"任务，一次 LLM 调用即可完成，
    不需要多轮推理，因此用 Simple 模式最省 token。

输出格式：
    {
        "summary": "3-5 句话的中文摘要",
        "key_points": ["要点1", "要点2", "要点3"],
        "sentiment": "neutral",          # positive/neutral/negative
        "word_count_original": 1234,     # 原文词数
        "word_count_summary": 80,        # 摘要词数
        "compression_ratio": 0.06        # 压缩比
    }

典型用法：
    from agents.summarizers.email_summarizer import EmailSummarizer

    summarizer = EmailSummarizer(llm_client)
    result = summarizer.summarize(
        subject="项目周报",
        sender="zhang@company.com",
        body="本周完成了用户登录模块...",
    )
    print(result["summary"])
    print(result["key_points"])

依赖：
    agents.base_agent.BaseAgent
    external.llm_client.LLMClient
"""

import json
import logging
from typing import Any, Dict, List, Optional

from agents.base_agent import BaseAgent, AgentExecutionError


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("email_summarizer")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# EmailSummarizer —— 邮件摘要 Agent
# ----------------------------------------------------------------------------
class EmailSummarizer(BaseAgent):
    """
    邮件摘要 Agent（Simple 模式 + JSON 输出）。

    输入：邮件的 subject / sender / body
    输出：结构化摘要（summary, key_points, sentiment 等）

    设计要点：
        1. 使用 Simple 模式，一次 LLM 调用完成（省 token）
        2. JSON 输出，包含摘要 + 关键要点 + 情感分析
        3. 根据邮件长度智能截断（超长邮件只取前 4000 字符）
        4. 短邮件（<100 字）直接返回原文，跳过 LLM（0 token）
    """

    # 系统提示词模板
    _SYSTEM_PROMPT = """你是一个专业的邮件摘要助手。

你的任务是把邮件内容压缩成简洁的中文摘要，让读者快速了解邮件核心。

要求：
1. summary：用 3-5 句话概括邮件的核心内容，包含：
   - 邮件的主要目的（为什么发这封邮件）
   - 关键信息（时间、地点、人物、数据等）
   - 需要采取的行动（如果有）

2. key_points：提取 3-5 个关键要点，每个要点一句话，用列表形式

3. sentiment：判断邮件的情感倾向
   - positive：积极（感谢、表扬、好消息、邀请）
   - neutral：中性（通知、说明、常规沟通）
   - negative：消极（投诉、警告、坏消息、催促）

摘要原则：
- 保留关键数据和事实（时间、金额、数量、人名）
- 必须彻底去除所有寒暄、套话、问候语（如"大家好""你好""各位""Hi"等）
- 摘要中禁止出现任何问候性语句，直接切入主题
- 用简洁的中文表达，不要逐句翻译原文
- 如果邮件很短，摘要也要相应简短
- 不要添加原文没有的信息（不编造）
"""

    # JSON 输出字段结构
    _JSON_SCHEMA = {
        "summary": "str，3-5 句话的中文摘要",
        "key_points": "list[str]，3-5 个关键要点，每个一句话",
        "sentiment": "str，必须是 positive/neutral/negative 之一",
    }

    def __init__(self, llm_client):
        """
        初始化邮件摘要器。

        Args:
            llm_client: LLM 客户端实例（从外部传入，可被多 Agent 复用）
        """
        super().__init__(
            llm_client=llm_client,
            name="email_summarizer",
            system_prompt=self._SYSTEM_PROMPT,
        )
        logger.debug("EmailSummarizer 初始化完成")

    # ------------------------------------------------------------------
    # 核心摘要方法
    # ------------------------------------------------------------------
    def summarize(
        self,
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str] = None,
        date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        对一封邮件生成摘要，返回结构化结果。

        Args:
            subject: 邮件主题
            sender:  发件人
            body:    邮件正文
            snippet: 邮件预览摘要（可选）
            date:    邮件日期（可选）

        Returns:
            {
                "summary": "3-5 句话摘要",
                "key_points": ["要点1", "要点2", ...],
                "sentiment": "neutral",
                "word_count_original": 1234,
                "word_count_summary": 80,
                "compression_ratio": 0.06
            }
        """
        # 1. 计算原文词数（中文按字符算）
        original_text = body or snippet or ""
        word_count_original = len(original_text)

        # 2. 短邮件快速路径（<100 字，不需要摘要，0 token）
        if word_count_original < 100:
            logger.info("邮件较短（%d 字），跳过 LLM 摘要", word_count_original)
            self.stats["total_calls"] += 1
            self.stats["mode_usage"]["simple"] += 1
            short_summary = self._build_short_summary(subject, sender, original_text)
            # 短路径也做问候语剥离（防止 body 首句含 "大家好" 等）
            short_summary = self._strip_greetings(short_summary)
            if not short_summary:
                short_summary = subject or "（短邮件）"
            return {
                "summary": short_summary,
                "key_points": [short_summary],
                "sentiment": "neutral",
                "word_count_original": word_count_original,
                "word_count_summary": len(short_summary),
                "compression_ratio": round(len(short_summary) / max(word_count_original, 1), 2),
            }

        # 3. 截断过长正文（摘要不需要完整正文，省 token）
        truncated_body = self._truncate_body(body, max_chars=4000)
        input_text = self._build_summary_input(
            subject=subject,
            sender=sender,
            body=truncated_body,
            snippet=snippet,
            date=date,
        )

        logger.info(
            "开始摘要邮件：subject=%s, 原文=%d 字符",
            (subject or "")[:40], word_count_original,
        )
        logger.debug("输入长度：%d 字符", len(input_text))

        # 4. 调用 LLM 摘要（Simple + JSON 模式）
        try:
            result = self.execute(
                input_text=input_text,
                temperature=0.3,    # 摘要用低温度，保证准确
                output_json=True,
                schema=self._JSON_SCHEMA,
            )

            # 5. 输出校验 + 补充统计信息
            result = self._sanitize_result(result)
            summary_text = result["summary"]
            word_count_summary = len(summary_text)

            result["word_count_original"] = word_count_original
            result["word_count_summary"] = word_count_summary
            result["compression_ratio"] = round(
                word_count_summary / max(word_count_original, 1), 4
            )

            logger.info(
                "摘要完成：%d → %d 字符，压缩比 %.1f%%，情感=%s",
                word_count_original, word_count_summary,
                result["compression_ratio"] * 100, result["sentiment"],
            )
            return result

        except AgentExecutionError as e:
            logger.error("摘要失败：%s", e)
            # 兜底：返回截断的原文作为摘要
            fallback = truncated_body[:200] + "..."
            return {
                "summary": fallback,
                "key_points": [fallback],
                "sentiment": "neutral",
                "word_count_original": word_count_original,
                "word_count_summary": len(fallback),
                "compression_ratio": round(len(fallback) / max(word_count_original, 1), 4),
            }

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _truncate_body(body: str, max_chars: int = 4000) -> str:
        """截断过长的正文。摘要任务允许比分类任务保留更多正文。"""
        if not body:
            return ""
        if len(body) <= max_chars:
            return body
        return body[:max_chars] + f"\n...（正文已截断，原长度 {len(body)} 字符）"

    @staticmethod
    def _build_summary_input(
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str],
        date: Optional[str],
    ) -> str:
        """把邮件字段格式化为摘要输入文本。"""
        lines = []
        lines.append(f"邮件主题：{subject or '（空）'}")
        lines.append(f"发件人：{sender or '（空）'}")
        if date:
            lines.append(f"发送时间：{date}")
        if snippet:
            lines.append(f"预览摘要：{snippet}")
        lines.append("邮件正文：")
        lines.append(body if body else "（空）")
        return "\n".join(lines)

    @staticmethod
    def _build_short_summary(subject: str, sender: str, body: str) -> str:
        """对短邮件生成简单摘要（0 token，纯代码拼接）。"""
        parts = []
        if sender:
            # 提取发件人名称（去掉邮箱地址部分）
            sender_name = sender.split("<")[0].strip() or sender
            parts.append(f"来自 {sender_name} 的邮件")
        if subject:
            parts.append(f"主题：{subject}")
        if body:
            # 取正文第一句话或前 100 字，剥离开头的问候语
            first_sentence = body.split("。")[0].split("\n")[0][:100].strip()
            # 清理首句中的问候语
            first_sentence = EmailSummarizer._strip_greetings(first_sentence)
            if first_sentence:
                parts.append(first_sentence)
        return "。".join(parts) if parts else "（空邮件）"

    # 需要从摘要中移除的常见问候/寒暄词（按长度降序排列，避免子串先匹配）
    _GREETING_PATTERNS = [
        "大家好", "各位好", "同志们好", "女士们先生们",
        "你好", "您好", "各位", "同志们",
        "hi there", "hello everyone", "hello", "hi",
    ]

    @classmethod
    def _strip_greetings(cls, text: str) -> str:
        """移除摘要开头及中间位置的问候/寒暄语句。"""
        import re
        cleaned = text.strip()

        # 1) 剥离开头的问候语（最多 3 次）
        for _ in range(3):
            stripped = False
            for pat in cls._GREETING_PATTERNS:
                pattern = rf"^{re.escape(pat)}[\s，。!！?？、]*"
                new_text = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
                if new_text != cleaned:
                    cleaned = new_text.strip()
                    stripped = True
                    break
            if not stripped:
                break

        # 2) 剥离正文中段首的问候语（跟在句号/分号/换行后面的）
        for pat in cls._GREETING_PATTERNS:
            # 匹配：标点 + 问候语 + 可选标点
            pattern = rf"([。；\n])\s*{re.escape(pat)}[\s，。!！?？、]*"
            cleaned = re.sub(pattern, r"\1", cleaned, flags=re.IGNORECASE)

        return cleaned.strip()

    @classmethod
    def _sanitize_result(cls, result: Dict[str, Any]) -> Dict[str, Any]:
        """校验并修正 LLM 的输出。"""
        # summary 校验 + 去除问候语
        summary = str(result.get("summary", "")).strip()
        if not summary:
            summary = "（无法生成摘要）"
        else:
            summary = cls._strip_greetings(summary)
            if not summary:
                summary = "（无法生成摘要）"
        result["summary"] = summary

        # key_points 校验
        key_points = result.get("key_points", [])
        if not isinstance(key_points, list):
            key_points = [str(key_points)] if key_points else []
        # 过滤非字符串，截断到 5 个
        key_points = [str(p).strip() for p in key_points if p][:5]
        if not key_points:
            key_points = [summary]
        result["key_points"] = key_points

        # sentiment 校验
        valid_sentiments = {"positive", "neutral", "negative"}
        sentiment = str(result.get("sentiment", "")).strip().lower()
        if sentiment not in valid_sentiments:
            # 模糊匹配
            if "pos" in sentiment or "积极" in sentiment:
                sentiment = "positive"
            elif "neg" in sentiment or "消极" in sentiment:
                sentiment = "negative"
            else:
                sentiment = "neutral"
        result["sentiment"] = sentiment

        return result

    # ------------------------------------------------------------------
    # 批量摘要
    # ------------------------------------------------------------------
    def summarize_batch(
        self,
        emails: List[Dict[str, str]],
    ) -> List[Dict[str, Any]]:
        """
        批量摘要多封邮件。

        Args:
            emails: 邮件列表，每封包含 subject/sender/body

        Returns:
            摘要结果列表，顺序与输入一致
        """
        results = []
        for i, email in enumerate(emails, 1):
            logger.info("批量摘要进度 %d/%d", i, len(emails))
            result = self.summarize(
                subject=email.get("subject", ""),
                sender=email.get("sender", email.get("from", "")),
                body=email.get("body", email.get("snippet", "")),
                snippet=email.get("snippet"),
                date=email.get("date"),
            )
            if "id" in email:
                result["email_id"] = email["id"]
            results.append(result)
        return results


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EmailSummarizer 自测")
    print("=" * 60)

    from external.llm_client import create_client_from_env

    try:
        llm = create_client_from_env()
        summarizer = EmailSummarizer(llm)

        # 测试邮件：覆盖短邮件（跳过LLM）和长邮件（走LLM）
        test_emails = [
            # 1. 短邮件（<200字，跳过 LLM，0 token）
            {
                "subject": "明天开会",
                "sender": "colleague@company.com",
                "body": "明天上午10点在3号会议室开项目周会，请准时参加。",
            },
            # 2. 长邮件：工作汇报（走 LLM）
            {
                "subject": "[项目A] Q2 季度进度汇报",
                "sender": "pm@company.com",
                "body": """各位领导、同事：

这是项目A 2025年第二季度的进度汇报。

一、本季度完成的工作
1. 用户认证模块：完成了OAuth 2.0集成，支持微信、GitHub登录，上线后用户注册转化率提升了35%。
2. 支付系统：对接了支付宝和微信支付，处理了约12万笔交易，成功率99.7%。
3. 性能优化：数据库查询优化后，首页加载时间从3.2秒降到1.1秒。

二、遇到的问题
1. 第三方API不稳定，导致支付回调偶发延迟，已联系供应商处理。
2. 服务器成本超预算15%，主要因为流量增长超预期。

三、下季度计划
1. 7月15日前完成移动端适配。
2. 8月启动数据分析平台建设。
3. 预计Q3末用户量突破50万。

四、需要支持
1. 需要增加2名后端工程师。
2. 需要运维团队协助做容量规划。

请各位审阅，如有疑问请回复。

项目经理 张三
2025年6月30日""",
            },
            # 3. 长邮件：客户投诉（负面情感）
            {
                "subject": "关于订单 #20250612 的投诉",
                "sender": "customer@email.com",
                "body": """客服团队：

我6月12日下的订单（#20250612）到现在还没收到货！物流信息从6月15日就不更新了，打了3次客服电话都没有解决。

我要求：
1. 立即查清物流状态并回复我
2. 如果货物丢失，3天内全额退款
3. 给我一个合理的解释和补偿

如果48小时内没有回复，我将向消费者协会投诉。

非常失望的客户
李四""",
            },
        ]

        for idx, email in enumerate(test_emails, 1):
            print(f"\n{'='*60}")
            print(f"测试邮件 {idx}：{email['subject']}")
            print(f"正文长度：{len(email['body'])} 字符")
            print(f"{'='*60}")

            result = summarizer.summarize(
                subject=email["subject"],
                sender=email["sender"],
                body=email["body"],
            )

            print(f"\n摘要：{result['summary']}")
            print(f"\n关键要点：")
            for i, point in enumerate(result["key_points"], 1):
                print(f"  {i}. {point}")
            print(f"\n情感倾向：{result['sentiment']}")
            print(f"压缩比：{result['word_count_original']} → {result['word_count_summary']} 字符 "
                  f"({result['compression_ratio']*100:.1f}%)")

        # 统计
        print(f"\n{'='*60}")
        print("--- 运行统计 ---")
        print(json.dumps(summarizer.get_stats(), ensure_ascii=False, indent=2))
        print("LLM 统计：", llm.get_stats())

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

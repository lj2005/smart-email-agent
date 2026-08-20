"""
ActionExtractor —— 邮件行动项提取 Agent

设计目标：
    输入一封邮件（主题、发件人、正文），识别并提取邮件中提到的：
    - 待办事项（Action Items）
    - 截止日期（Deadline）
    - 负责人/执行人（Assignee）

模式选择：Simple（1 次 LLM 调用 + JSON 输出）
    行动项提取本质是结构化信息抽取，一次 LLM 调用即可完成，
    不需要多轮推理，因此用 Simple 模式最省 token。

输出结构（JSON）：
    {
        "has_action_items": true,
        "action_items": [
            {
                "action": "提交项目周报",
                "deadline": "2025-06-27 18:00",
                "assignee": "所有同事",
                "priority": "high",
                "status": "pending",
                "source_text": "请大家在本周五下午6点前提交本周周报"
            },
            ...
        ],
        "summary": "邮件提到 2 个待办事项，最近的截止日期是 2025-06-27",
        "next_deadline": "2025-06-27 18:00"
    }

典型用法：
    from agents.action_extractors.action_extractor import ActionExtractor

    extractor = ActionExtractor(llm_client)
    result = extractor.extract(
        subject="项目周报提交提醒",
        sender="wangzong@company.com",
        body="请大家在本周五下午6点前提交周报...明天10点例会",
    )
    for item in result["action_items"]:
        print(f"{item['deadline']} {item['assignee']} {item['action']}")

依赖：
    agents.base_agent.BaseAgent
    external.llm_client.LLMClient
"""

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from agents.base_agent import BaseAgent, AgentExecutionError


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("action_extractor")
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
# ActionExtractor —— 行动项提取 Agent
# ----------------------------------------------------------------------------
class ActionExtractor(BaseAgent):
    """
    行动项提取 Agent（Simple 模式 + JSON 输出）。

    输入：邮件的 subject / sender / body
    输出：结构化行动项列表（待办、截止日期、负责人等）

    设计要点：
        1. Simple + JSON：1 次 LLM 调用，最省 token
        2. 规则层预提取：用正则提取明显的日期/时间（0 token，减少 LLM 负担）
        3. 输出鲁棒性：_sanitize_result 修正格式漂移
        4. 无行动项邮件：快速返回，不调用 LLM（0 token）
    """

    # 系统提示词模板
    _SYSTEM_PROMPT = """你是一个专业的行动项提取助手。

你的任务是从邮件内容中识别所有待办事项（Action Items），
并提取每一项的：具体行动内容、截止日期、负责人、优先级。

行动项识别原则（要全面，宁多勿漏）：
- 包含"请"、"需要"、"必须"、"应该"、"要求"、"提交"、"完成"、"回复"、"参加"等祈使词
- 提到会议、约会、截止日期、交付物
- 明确或隐含要求某人做某事
- 审批类：包含"审批"、"批准"、"审核"、"确认"、"同意"等词，即使没有明确截止日期也要提取
- 参会类：包含"参加"、"出席"、"到场"、"准时"、"召开"等词，参加会议本身就是行动项
- 反馈类：包含"请反馈"、"请告知"、"请回复"、"如有问题请..."等
- 准备类：包含"提前准备"、"准备好"、"携带"、"带"等
  注意：当邮件一句话里同时包含多个动作时（如"请提前准备材料，收到请回复"），
  需要把它们拆分为**独立**的行动项：①准备材料 ②回复确认
- 安排类：包含"安排"、"准备"、"协调"、"组织"、"预订"等词，安排会议/场地/人员本身就是行动项
  注意：当邮件中同时出现"安排X"和"确认Y"时，这是两个独立行动项：
  ①安排X（如安排会议室、安排人员） ②确认Y（如确认日程、确认时间）
  不要合并！不要遗漏！
- 问答类：邮件中包含疑问句、"请教"、"想问"、"咨询"、"了解"等，回答这些问题/提供信息本身就是行动项
- 信息提供类：收件人需要提供文档、链接、说明、答复等，即使没有明确祈使词也要提取

不要提取为行动项的内容：
- 垃圾/营销/诈骗邮件中的诱导性动作（如"点击链接"、"立即抢购"、"免费领取"）不提取为行动项
- 纯描述性的信息（"我们完成了用户模块" → 是已完成的，不是待办）
- 纯寒暄和问候
- 背景介绍和历史回顾
- 已经过去的事件（如"6月12日下的订单"是历史描述，不是待办）
- 系统通知类邮件（网络维护、系统升级、放假通知等）中的准备性建议（如"请提前做好准备"）不提取为行动项

截止日期处理（极其重要！）：
- 把自然语言日期转换为 ISO 格式（YYYY-MM-DD HH:MM）
- 相对日期（今天、明天、本周五）必须严格以邮件发送日期为基准！
  例子：如果邮件发送于 2025-06-24（周二）：
    "今天"       → 2025-06-24
    "明天"       → 2025-06-25
    "后天"       → 2025-06-26
    "本周五"     → 2025-06-27（这一周的周五）
    "下周一"     → 2025-06-30
    "28号"       → 2025-06-28（同一个月）
  **禁止随意偏移 1 天，禁止把周五算成周六！**
- 如果没有明确时间，默认 18:00（下午6点）
- "下午X点" = 12 + X，例：下午2点=14:00，下午6点=18:00
- "上午X点" = X，例：上午10点=10:00
- 如果完全没有提到截止日期，deadline 填空字符串

优先级判断：
- high：明确提到"紧急/立即/今天/立刻"或包含"high priority/urgent"
- medium：有截止日期但不紧急，或提到"尽快/这几天"
- low：没有明确时间要求，可稍后处理

返回 JSON 格式：
{
    "has_action_items": true 或 false,
    "action_items": [
        {
            "action": "行动描述（一句话，不要包含引号和特殊字符）",
            "deadline": "YYYY-MM-DD HH:MM 格式；如果没有填空字符串",
            "assignee": "负责人名称（如"全体员工"、"张三"、"研发团队"）；如果没提到填"待定"",
            "priority": "high/medium/low",
            "source_text": "邮件中提到该行动项的原文片段（1-2句话）"
        }
    ],
    "summary": "一句话总结所有行动项，如"邮件提到X个待办事项，最近的截止日期是Y"",
    "next_deadline": "所有行动项中最早的截止日期；如果没有填空字符串"
}
"""

    # JSON 输出字段结构
    _JSON_SCHEMA = {
        "has_action_items": "bool，是否提取到行动项",
        "action_items": "list[dict]，行动项列表，每项含 action/deadline/assignee/priority/source_text",
        "summary": "str，行动项总结一句话",
        "next_deadline": "str，最早截止日期（YYYY-MM-DD HH:MM），没有则空字符串",
    }

    def __init__(self, llm_client):
        """
        初始化行动项提取器。

        Args:
            llm_client: LLM 客户端实例
        """
        super().__init__(
            llm_client=llm_client,
            name="action_extractor",
            system_prompt=self._SYSTEM_PROMPT,
        )
        logger.debug("ActionExtractor 初始化完成")

    # ------------------------------------------------------------------
    # 核心提取方法
    # ------------------------------------------------------------------
    def extract(
        self,
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str] = None,
        date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        从邮件中提取行动项，返回结构化结果。

        Args:
            subject: 邮件主题
            sender:  发件人
            body:    邮件正文
            snippet: 预览摘要（可选）
            date:    邮件发送日期（如 "2025-06-24 10:00"，用于计算相对日期）

        Returns:
            {has_action_items, action_items, summary, next_deadline}
        """
        combined_text = (body or snippet or "") + " " + (subject or "")
        word_count = len(combined_text)

        # 0.5 口语化问句快速提取（规则层）
        quick_result = self._quick_question_check(combined_text, subject, sender)
        if quick_result is not None:
            return quick_result


        # 1. 极短邮件（<80 字）+ 无行动关键词 → 快速返回，0 token
        if word_count < 80 and not self._has_action_keywords(combined_text):
            logger.info("邮件较短（%d 字）且无行动关键词，跳过 LLM", word_count)
            self.stats["total_calls"] += 1
            self.stats["mode_usage"]["simple"] += 1
            return {
                "has_action_items": False,
                "action_items": [],
                "summary": "邮件内容简短，未发现明确的待办事项。",
                "next_deadline": "",
            }

        # 2. 截断超长正文（行动项通常在邮件前半部分）
        truncated_body = self._truncate_body(body, max_chars=4000)
        # 邮件日期归一化（用于相对日期计算）
        ref_date = self._parse_reference_date(date)

        # 3. 规则层预提取（辅助 LLM，提高准确率）
        hints = self._extract_rule_hints(combined_text, ref_date)
        logger.debug("规则层预提取提示：%s", hints)

        # 4. 构建输入
        input_text = self._build_extractor_input(
            subject=subject,
            sender=sender,
            body=truncated_body,
            snippet=snippet,
            date=date,
            hints=hints,
        )

        logger.info(
            "开始提取行动项：subject=%s, 正文=%d 字符",
            (subject or "")[:40], word_count,
        )
        logger.debug("输入长度：%d 字符", len(input_text))

        # 5. 调用 LLM（Simple + JSON 模式）
        try:
            result = self.execute(
                input_text=input_text,
                temperature=0.2,  # 结构化抽取用极低温度，保证稳定
                output_json=True,
                schema=self._JSON_SCHEMA,
            )
            # 6. 输出校验 + 修正
            result = self._sanitize_result(result, ref_date)

            items_count = len(result["action_items"])
            logger.info(
                "提取完成：%s 个行动项，最近截止：%s",
                items_count, result["next_deadline"] or "无",
            )
            return result

        except AgentExecutionError as e:
            logger.error("行动项提取失败：%s", e)
            return {
                "has_action_items": False,
                "action_items": [],
                "summary": f"提取失败：{e}",
                "next_deadline": "",
            }

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _truncate_body(body: str, max_chars: int = 4000) -> str:
        """截断过长正文。"""
        if not body:
            return ""
        if len(body) <= max_chars:
            return body
        return body[:max_chars] + f"\n...（正文已截断，原长度 {len(body)} 字符）"

    @staticmethod
    def _has_action_keywords(text: str) -> bool:
        """检查文本中是否存在明显的行动关键词。"""
        keywords = [
            "请", "需要", "必须", "应该", "要求", "提交", "完成",
            "回复", "参加", "出席", "召开", "截止", "尽快", "立即",
            "有空吗", "一起去", "一起", "约", "邀请",
            "投诉", "解决方案", "解决", "处理",
            "确认", "审批", "审阅",
            "什么时候","何时",
            "report", "submit", "deadline", "asap", "urgent",
        ]
        return any(kw in text.lower() for kw in keywords)

    @staticmethod
    def _quick_question_check(combined_text: str, subject: str, sender: str) -> Optional[Dict[str, Any]]:
        """口语化问句快速提取（0 token）"""
        # 匹配"什么时候回家"、"有空吗"等口语化问句
        if any(kw in combined_text for kw in ["什么时候回家", "何时回家", "什么时候有空", "有空吗"]):
            return {
                "has_action_items": True,
                "action_items": [
                    {
                        "action": "回复对方的问题",
                        "deadline": "",
                        "assignee": "待定",
                        "priority": "low",
                        "source_text": combined_text[:50],
                    }
                ],
                "summary": "邮件包含口语化问句，需要回复",
                "next_deadline": "",
            }
        return None

    @staticmethod
    def _parse_reference_date(date_str: Optional[str]) -> datetime:
        """
        解析邮件发送日期，作为相对日期计算的基准。
        解析失败则返回当前时间。
        """
        if not date_str:
            return datetime.now()
        # 尝试多种常见格式
        formats = [
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%a, %d %b %Y %H:%M:%S %z",
            "%a, %d %b %Y %H:%M:%S GMT",
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(date_str.strip(), fmt)
                # 去除时区信息统一比较
                return dt.replace(tzinfo=None)
            except ValueError:
                continue
        return datetime.now()

    @staticmethod
    def _extract_rule_hints(text: str, ref_date: datetime) -> str:
        """
        规则层预提取行动相关的线索（0 token）。
        把这些线索作为"提示"告诉 LLM，帮助它更精准地识别。

        提取内容：
            - 明确的日期时间正则匹配（"6月27日"、"周五下午6点"等）
            - 会议关键词（会议、例会、讨论、review、meeting）
            - 负责人样式的关键词（"请张三"、"研发团队负责"）

        Returns:
            格式化成提示的字符串，如果什么都没提取到返回 ""
        """
        hints = []

        # 1. 日期/时间模式匹配
        date_patterns = [
            r"(\d{1,2})月(\d{1,2})日",
            r"(星期|周)[一二三四五六天日]",
            r"今天|明天|后天|大后天",
            r"(本周|下周)[一二三四五六天日]?",
            r"(\d{1,2})号(之前|以前|前)?",
            r"(\d{1,2})[点时](\d{1,2})?(分)?",
            r"(上午|下午|中午|早上|凌晨)?(\d{1,2})[点时]",
        ]
        found_dates = []
        for pat in date_patterns:
            matches = re.findall(pat, text)
            for m in matches:
                if isinstance(m, tuple):
                    found_dates.append("".join(str(x) for x in m if x))
                else:
                    found_dates.append(m)
        if found_dates:
            unique_dates = list(dict.fromkeys(found_dates))[:8]  # 去重+限数
            hints.append(f"文中提到的时间词：{', '.join(unique_dates)}")

        # 2. 会议关键词
        meeting_kw = ["会议", "例会", "讨论", "评审", "review", "meeting", "standup"]
        found_meeting = [kw for kw in meeting_kw if kw in text.lower()]
        if found_meeting:
            hints.append(f"关键词：疑似会议/讨论：{', '.join(found_meeting)}")

        return "\n".join(f"[提示] {h}" for h in hints) if hints else ""

    def _build_extractor_input(
        self,
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str],
        date: Optional[str],
        hints: str,
    ) -> str:
        """把邮件字段格式化为输入文本。"""
        lines = []
        lines.append(f"邮件主题：{subject or '（空）'}")
        lines.append(f"发件人：{sender or '（空）'}")
        if date:
            ref_date = self._parse_reference_date(date)
            weekday_map = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
            wd = weekday_map[ref_date.weekday()]
            lines.append(
                f"发送时间：{date}（对应星期：{wd}，"
                f"年份：{ref_date.year}，月份：{ref_date.month}，日：{ref_date.day}）"
                f"——所有相对日期以此为基准计算"
            )
        if snippet:
            lines.append(f"预览摘要：{snippet}")
        lines.append("邮件正文：")
        lines.append(body if body else "（空）")
        if hints:
            lines.append("\n" + hints)
            lines.append("（以上是规则层预提取的提示，请结合邮件一起分析）")
        return "\n".join(lines)

    @staticmethod
    def _normalize_deadline(deadline: str, ref_date: datetime) -> str:
        """
        把 LLM 返回的 deadline 格式化为统一的 YYYY-MM-DD HH:MM。
        解析失败或空字符串原样返回（可能是 ""）。
        """
        if not deadline:
            return ""
        deadline = str(deadline).strip()

        # 已经是正确格式直接返回
        if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", deadline):
            return deadline

        # 只有日期没有时间，补 18:00
        if re.match(r"^\d{4}-\d{2}-\d{2}$", deadline):
            return deadline + " 18:00"

        # 常见的 YYYY/MM/DD 等
        try:
            for fmt in ["%Y/%m/%d %H:%M", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S"]:
                try:
                    dt = datetime.strptime(deadline, fmt)
                    if dt.hour == 0 and dt.minute == 0:
                        dt = dt.replace(hour=18, minute=0)
                    return dt.strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    continue
        except Exception:
            pass
        # 实在解析不了，原样返回（_sanitize_result 外层再兜底）
        return deadline

    def _sanitize_result(self, result: Dict[str, Any], ref_date: datetime) -> Dict[str, Any]:
        """校验并修正 LLM 输出格式。"""
        # has_action_items 校验
        has_items = result.get("has_action_items", False)
        if not isinstance(has_items, bool):
            has_items = bool(has_items)
        result["has_action_items"] = has_items

        # action_items 校验
        items = result.get("action_items", [])
        if not isinstance(items, list):
            items = [items] if items else []

        clean_items = []
        for raw_item in items[:10]:  # 最多 10 个
            if not isinstance(raw_item, dict):
                continue
            item = {
                "action": str(raw_item.get("action", "")).strip(),
                "deadline": self._normalize_deadline(
                    str(raw_item.get("deadline", "")).strip(), ref_date
                ),
                "assignee": str(raw_item.get("assignee", "待定")).strip() or "待定",
                "priority": str(raw_item.get("priority", "medium")).strip().lower(),
                "source_text": str(raw_item.get("source_text", "")).strip(),
            }
            # 有效行动项必须有 action 内容
            if not item["action"]:
                continue
            # priority 合法值
            if item["priority"] not in ("high", "medium", "low"):
                item["priority"] = "medium"
            clean_items.append(item)

        # 如果是 has_action_items=true 但 items 为空，设为 false
        if clean_items:
            result["has_action_items"] = True
        else:
            result["has_action_items"] = False
        result["action_items"] = clean_items

        # summary 校验
        summary = str(result.get("summary", "")).strip()
        if not summary:
            if clean_items:
                summary = f"邮件提到 {len(clean_items)} 个待办事项"
            else:
                summary = "未发现明确的待办事项"
        result["summary"] = summary

        # next_deadline 计算（取所有有截止日期项的最早值）
        deadlines = [i["deadline"] for i in clean_items if i["deadline"]]
        if deadlines:
            result["next_deadline"] = sorted(deadlines)[0]
        else:
            result["next_deadline"] = str(result.get("next_deadline", "")).strip()

        return result

    # ------------------------------------------------------------------
    # 批量提取
    # ------------------------------------------------------------------
    def extract_batch(self, emails: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """批量提取多封邮件的行动项。"""
        results = []
        for i, email in enumerate(emails, 1):
            logger.info("批量提取进度 %d/%d", i, len(emails))
            result = self.extract(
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
    print("=" * 70)
    print("  ActionExtractor 自测")
    print("=" * 70)

    from external.llm_client import create_client_from_env

    try:
        llm = create_client_from_env()
        extractor = ActionExtractor(llm)

        # 模拟今天是 2025-06-24（周二），相对日期按此计算
        ref_date_override = datetime(2025, 6, 24, 10, 0, 0)

        test_emails = [
            # 1. 极短邮件（<80字且无行动关键词，跳过 LLM）
            {
                "subject": "你好",
                "sender": "friend@example.com",
                "body": "最近怎么样呀，有空联系。",
                "date": "2025-06-24 09:00",
            },
            # 2. 工作邮件：多行动项（走 LLM）
            {
                "subject": "[项目A] 周报与周三例会",
                "sender": "wangzong@company.com",
                "body": """各位同事：

请大家在本周五下午6点前提交本周周报，发送到项目A邮箱。

另外明天（周三）上午10点在3号会议室有项目例会，请准时参加。
需要汇报内容：
  1. 本周完成的功能
  2. 遇到的问题
  3. 下周计划

另外 28 号之前请把项目文档更新完毕，负责人是李四。

王总
2025年6月24日""",
                "date": "2025-06-24 09:30",
            },
            # 3. 会议邮件（1 个会议行动项）
            {
                "subject": "会议邀请：产品方案评审",
                "sender": "pm@company.com",
                "body": """研发、测试、设计团队：
兹定于 6月27日（周五）下午2点 召开产品方案评审会，地点：12号会议室。
请大家提前准备好评审材料，发送给产品部。谢谢！""",
                "date": "2025-06-24 14:00",
            },
            # 4. 通知类邮件（无行动项）
            {
                "subject": "端午节放假通知",
                "sender": "hr@company.com",
                "body": """全体同事：
根据国务院节假日安排，端午节放假时间为：
  2025年5月31日 - 6月2日，共3天
祝大家节日快乐！""",
                "date": "2025-05-20 10:00",
            },
        ]

        for idx, email in enumerate(test_emails, 1):
            print(f"\n{'='*70}")
            print(f"  测试邮件 {idx}：{email['subject']}")
            print(f"  正文长度：{len(email['body'])} 字符")
            print(f"{'='*70}")

            result = extractor.extract(
                subject=email["subject"],
                sender=email["sender"],
                body=email["body"],
                date=email["date"],
            )

            print(f"\n  发现行动项：{'是' if result['has_action_items'] else '否'}")
            print(f"  总结：{result['summary']}")
            if result["next_deadline"]:
                print(f"  最近截止：{result['next_deadline']}")

            if result["action_items"]:
                print(f"\n  行动项列表：")
                for i, item in enumerate(result["action_items"], 1):
                    print(f"    {i}. [{item['priority']}] {item['action']}")
                    print(f"       截止：{item['deadline'] or '未提及'}")
                    print(f"       负责人：{item['assignee']}")
                    print(f"       来源：{item['source_text'][:60]}...")

        # 统计
        print(f"\n{'='*70}")
        print("  运行统计")
        print(f"{'='*70}")
        print(json.dumps(extractor.get_stats(), ensure_ascii=False, indent=2))
        print("LLM 统计：", llm.get_stats())

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

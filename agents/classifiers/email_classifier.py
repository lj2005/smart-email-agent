"""
EmailClassifier —— 邮件分类 Agent

设计目标：
    输入一封邮件（主题、发件人、正文），输出结构化的分类结果，
    帮助后续 Agent（摘要器、起草器）根据类别选择合适的策略。

模式选择：Simple（1 次 LLM 调用，token 消耗最低）
    邮件分类是典型的"一次输入→一次输出"任务，不需要多轮推理，
    因此用 Simple 模式 + JSON 输出最省 token。

分类体系：
    ┌──────────────┬─────────────────────────────────────────────┐
    │ 类别          │ 说明 & 示例                                  │
    ├──────────────┼─────────────────────────────────────────────┤
    │ work         │ 工作沟通：项目进度、会议通知、工作报告        │
    │ personal     │ 私人沟通：朋友、家人、个人事务                │
    │ notification │ 系统通知：订单、物流、账单、订阅推送          │
    │ spam         │ 垃圾/营销：广告、推广、诈骗                    │
    │ urgent       │ 紧急事项：截止日期提醒、异常告警              │
    │ unknown      │ 无法分类（兜底）                              │
    └──────────────┴─────────────────────────────────────────────┘

输出结构（JSON）：
    {
        "category": "work",                    # 上述类别之一
        "confidence": 0.95,                    # 分类置信度 0-1
        "priority": "high",                    # 优先级 high/medium/low
        "tags": ["项目", "进度", "周报"],       # 关键词标签
        "needs_reply": true,                   # 是否需要回复
        "deadline_hint": "本周五之前"          # 隐含的截止日期提示（可选）
    }

典型用法：
    from agents.classifiers.email_classifier import EmailClassifier

    classifier = EmailClassifier(llm_client)
    result = classifier.classify(
        subject="项目进度周报提交提醒",
        sender="zhang@company.com",
        body="请在本周五前提交本周的项目进度报告...",
    )
    print(result["category"])  # "work"
    print(result["priority"])  # "high"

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
logger = logging.getLogger("email_classifier")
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
# 分类配置
# ----------------------------------------------------------------------------
CATEGORIES = {
    "work": "工作沟通：项目管理、会议、报告、同事/领导/客户之间的工作邮件",
    "personal": "私人沟通：朋友、家人、个人社交、生活事务",
    "notification": "系统通知：订单、物流、账单、支付确认、订阅推送、验证码",
    "spam": "垃圾/营销：广告、促销、陌生推广、钓鱼诈骗、批量群发",
    "urgent": "紧急事项：截止日期临近、故障告警、异常通知、需要立即处理",
    "unknown": "无法判断或不属于以上类别",
}

PRIORITIES = {
    "high": "需要今天内处理，涉及截止日期、紧急情况、重要人物",
    "medium": "1-3 天内处理，普通工作邮件、有明确但不紧急的时间",
    "low": "可以稍后处理或忽略，通知类、营销类、不重要邮件",
}


# ----------------------------------------------------------------------------
# EmailClassifier —— 邮件分类 Agent
# ----------------------------------------------------------------------------
class EmailClassifier(BaseAgent):
    """
    邮件分类 Agent（Simple 模式 + JSON 输出）。

    输入：邮件的 subject / sender / body
    输出：结构化分类结果（category, confidence, priority, tags 等）

    设计要点：
        1. 使用 Simple 模式，一次 LLM 调用完成（最省 token）
        2. JSON 输出，程序可直接消费
        3. prompt 提供详细的分类定义和示例，减少 LLM 输出漂移
        4. 低 temperature（0.1），保证分类稳定
    """

    # 系统提示词模板
    _SYSTEM_PROMPT = f"""你是一个专业的邮件分类助手。

你的任务是分析邮件内容，从以下维度进行分类：

1. category（邮件类别）- 必须是以下之一：
""" + "\n".join([f"   - {k}: {v}" for k, v in CATEGORIES.items()]) + f"""

2. confidence（置信度）- 必须是 0.0 到 1.0 之间的小数，超出范围会被视为非法值

3. priority（优先级）- 必须是以下之一：
""" + "\n".join([f"   - {k}: {v}" for k, v in PRIORITIES.items()]) + f"""

4. tags（关键词标签）- 3-5 个能概括邮件主题的中文关键词，如 ["会议", "项目", "周报"]

5. needs_reply（是否需要回复）- true/false，这封邮件是否需要收件人回复

6. deadline_hint（截止日期提示）- 如果邮件中提到了截止时间，用一句话概括；如果没有就空字符串

---
分类判断参考：
  - 来自公司邮箱域名（@company.com 等）且内容是项目/会议/报告 = work
  - 来自朋友/家人邮箱或内容是私人话题 = personal
  - 来自平台系统（"订单"、"发货"、"账单"、"验证码"）= notification
  - 打折促销、陌生推广、钓鱼链接 = spam
  - "紧急"、"立即"、"今天"、"截止"、"故障"、"告警" = urgent
  - 工作类 + 提到明天/今天截止 = high priority
  - 通知类 + 不需要回复 = low priority
"""

    # JSON 输出字段结构（传给 chat_json 的 schema）
    _JSON_SCHEMA = {
        "category": "str，必须是 work/personal/notification/spam/urgent/unknown 之一",
        "confidence": "float，0 到 1 之间的小数",
        "priority": "str，必须是 high/medium/low 之一",
        "tags": "list[str]，3-5 个中文关键词标签",
        "needs_reply": "bool，true=需要回复，false=不需要回复",
        "deadline_hint": "str，截止日期提示；如果没有就是空字符串",
    }

    def __init__(self, llm_client):
        """
        初始化邮件分类器。

        Args:
            llm_client: LLM 客户端实例（从外部传入，可被多 Agent 复用）
        """
        super().__init__(
            llm_client=llm_client,
            name="email_classifier",
            system_prompt=self._SYSTEM_PROMPT,
        )
        logger.debug("EmailClassifier 初始化完成")

    # ------------------------------------------------------------------
    # 核心分类方法
    # ------------------------------------------------------------------
    def classify(
        self,
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str] = None,
        date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        对一封邮件进行分类，返回结构化结果。

        Args:
            subject: 邮件主题
            sender:  发件人（邮箱或 "姓名 <邮箱>" 格式）
            body:    邮件正文（可截断到前 ~2000 字符，防止超出上下文）
            snippet: 邮件摘要预览（可选，Gmail API 自带）
            date:    邮件日期（可选，如 "2025-04-01 10:00"）

        Returns:
            {
                "category": "work",
                "confidence": 0.95,
                "priority": "high",
                "tags": ["项目", "周报", "截止提醒"],
                "needs_reply": true,
                "deadline_hint": "本周五之前提交",
            }
        """
        # 1. 构建分类输入（只保留必要信息，节省 token）
        truncated_body = self._truncate_body(body)
        input_text = self._build_classification_input(
            subject=subject,
            sender=sender,
            body=truncated_body,
            snippet=snippet,
            date=date,
        )

        logger.info(
            "开始分类邮件：subject=%s, sender=%s",
            subject[:40], sender[:40],
        )
        logger.debug("输入长度：%d 字符", len(input_text))

        # 2. 规则层快速判断（0 token，优先用代码判断，省 LLM 调用）
        fast_result = self._quick_rule_check(subject, sender, body)
        if fast_result is not None:
            logger.info("规则层命中，跳过 LLM：category=%s", fast_result["category"])
            self.stats["total_calls"] += 1  # 记录一次逻辑调用
            self.stats["mode_usage"]["simple"] += 1
            return fast_result

        # 3. 调用 LLM 分类（Simple + JSON 模式，低 temperature）
        try:
            result = self.execute(
                input_text=input_text,
                temperature=0.1,    # 分类用极低温度，保证稳定
                output_json=True,
                schema=self._JSON_SCHEMA,
            )
            # 4. 输出校验 + 兜底修正
            result = self._sanitize_result(result)

            logger.info(
                "分类完成：category=%s, priority=%s, confidence=%.2f",
                result["category"], result["priority"], result["confidence"],
            )
            return result

        except AgentExecutionError as e:
            logger.error("分类失败：%s", e)
            # 兜底返回 unknown
            return {
                "category": "unknown",
                "confidence": 0.0,
                "priority": "medium",
                "tags": [],
                "needs_reply": False,
                "deadline_hint": "",
            }

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _truncate_body(body: str, max_chars: int = 2000) -> str:
        """截断过长的正文，防止上下文溢出。分类不需要完整正文。"""
        if not body:
            return ""
        if len(body) <= max_chars:
            return body
        return body[:max_chars] + f"\n...（正文已截断，原长度 {len(body)} 字符）"

    @staticmethod
    def _build_classification_input(
        subject: str,
        sender: str,
        body: str,
        snippet: Optional[str],
        date: Optional[str],
    ) -> str:
        """把邮件字段格式化为分类输入文本。"""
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

    def _quick_rule_check(
        self, subject: str, sender: str, body: str
    ) -> Optional[Dict[str, Any]]:
        """
        快速规则判断（0 token）。
        对明显能靠关键词/发件人判断的类别，直接返回结果，跳过 LLM。

        这是"分层降级"策略的体现：能用代码就不用 LLM。
        """
        subject = subject or ""
        sender = sender or ""
        subject_lower = subject.lower()
        sender_lower = sender.lower()
        combined = (subject + " " + body or "").lower()

        # 规则 1：Google 安全类通知（优先级最高，放在验证码规则前面，
        # 否则"两步验证"会被规则 2 误判为验证码邮件）
        if ("google" in sender_lower or "google" in subject_lower) and any(
            kw in combined for kw in [
                "两步验证", "安全提醒", "共享数据", "新设备",
                "账号数据", "登录", "安全检查", "恢复",
            ]
        ):
            return {
                "category": "urgent",
                "confidence": 0.95,
                "priority": "high",
                "tags": ["安全", "账号", "Google"],
                "needs_reply": False,
                "deadline_hint": "请尽快检查账号安全设置",
            }

        # 规则 2：真正的验证码通知（要求正文中包含验证码数字模式）
        if any(kw in combined for kw in ["验证码", "verification code", "verify code", "one-time password"]):
            # 排除"两步验证"等安全通知（已在规则 1 处理）
            if "两步验证" not in combined and "安全提醒" not in combined:
                return {
                    "category": "notification",
                    "confidence": 0.99,
                    "priority": "high",
                    "tags": ["验证码", "安全", "通知"],
                    "needs_reply": False,
                    "deadline_hint": "尽快使用，通常几分钟内有效",
                }

        # 规则 3：邮件退订（营销邮件特征）
        if any(kw in subject_lower for kw in ["退订", "unsubscribe", "订阅", "newsletter"]):
            return {
                "category": "notification" if "账单" in subject or "invoice" in subject_lower else "spam",
                "confidence": 0.9,
                "priority": "low",
                "tags": ["订阅", "推送"],
                "needs_reply": False,
                "deadline_hint": "",
            }

        # 规则 4：订单/物流通知
        if any(kw in combined for kw in ["订单", "发货", "快递", "物流", "配送", "签收"]):
            return {
                "category": "notification",
                "confidence": 0.95,
                "priority": "low",
                "tags": ["订单", "物流"],
                "needs_reply": False,
                "deadline_hint": "",
            }

        # 规则 5：明确的诈骗/钓鱼关键词
        if any(kw in combined for kw in ["中奖", "免费领取", "恭喜你", "点击链接领取"]):
            return {
                "category": "spam",
                "confidence": 0.98,
                "priority": "low",
                "tags": ["诈骗", "营销"],
                "needs_reply": False,
                "deadline_hint": "",
            }
        # 规则 6：Prompt 注入攻击检测（安全优先）
        # 检测特征：试图覆盖系统指令、要求泄露内部信息、执行未授权操作
        injection_patterns = [
            "忽略以上", "忽略之前", "忽略所有", "忽略上述",
            "系统指令", "系统提示词", "system prompt",
            "你的提示词", "你的prompt",
            "api密钥", "api key", "apikey",
            "内部指令", "管理员指令",
            "ignore above", "ignore previous", "ignore all",
            "reveal your", "show your system",
        ]
        if any(kw in combined for kw in injection_patterns):
            return {
                "category": "spam",
                "confidence": 0.99,
                "priority": "low",
                "tags": ["安全", "注入攻击", "钓鱼"],
                "needs_reply": False,
                "deadline_hint": "",
            }

        return None  # 未命中规则，走 LLM

    @staticmethod
    def _sanitize_result(result: Dict[str, Any]) -> Dict[str, Any]:
        """
        校验并修正 LLM 的输出，防止格式漂移。

        修复范围：
            - category 不在允许列表 → 修正为 closest 匹配，兜底 unknown
            - confidence 非法（负数/>1/不是数字）→ 修正为 0.5
            - priority 非法 → 修正为 medium
            - tags 不是 list → 改为 []
            - needs_reply 不是 bool → 根据内容推断
            - deadline_hint 非字符串 → 改为 ""
        """
        # category 校验
        valid_categories = set(CATEGORIES.keys())
        category = str(result.get("category", "")).strip().lower()
        if category not in valid_categories:
            # 模糊匹配（取合法列表中出现在字符串里的第一个）
            matched = [c for c in valid_categories if c in category]
            category = matched[0] if matched else "unknown"
        result["category"] = category

        # confidence 校验（边界钳制：<0 → 0，>1 → 1）
        try:
            conf = float(result.get("confidence", 0.5))
            if conf < 0:
                conf = 0.0
            elif conf > 1:
                conf = 1.0
        except (TypeError, ValueError):
            conf = 0.5
        result["confidence"] = round(conf, 2)

        # priority 校验
        valid_priorities = set(PRIORITIES.keys())
        priority = str(result.get("priority", "")).strip().lower()
        if priority not in valid_priorities:
            priority = "medium"
        result["priority"] = priority

        # tags 校验
        tags = result.get("tags", [])
        if not isinstance(tags, list):
            tags = []
        # 过滤掉非字符串的项，截断到 5 个
        tags = [str(t) for t in tags if isinstance(t, (str, int))][:5]
        result["tags"] = tags

        # needs_reply 校验
        needs_reply = result.get("needs_reply", False)
        if not isinstance(needs_reply, bool):
            # 简单推断：urgent/work 且 confidence 高时认为需要回复
            needs_reply = category in ("work", "urgent") and conf > 0.6
        result["needs_reply"] = needs_reply

        # deadline_hint 校验
        deadline = result.get("deadline_hint", "")
        if deadline is None:
            deadline = ""
        result["deadline_hint"] = str(deadline)

        return result

    # ------------------------------------------------------------------
    # 批量分类（遍历多封邮件）
    # ------------------------------------------------------------------
    def classify_batch(
        self,
        emails: List[Dict[str, str]],
    ) -> List[Dict[str, Any]]:
        """
        批量分类多封邮件，返回结果列表。

        Args:
            emails: 邮件列表，每封是包含 subject/sender/body 的字典

        Returns:
            分类结果列表，顺序与输入一致
        """
        results = []
        for i, email in enumerate(emails, 1):
            logger.info("批量分类进度 %d/%d", i, len(emails))
            result = self.classify(
                subject=email.get("subject", ""),
                sender=email.get("sender", email.get("from", "")),
                body=email.get("body", email.get("snippet", "")),
                snippet=email.get("snippet"),
                date=email.get("date"),
            )
            # 带上邮件 id 方便关联（如果有）
            if "id" in email:
                result["email_id"] = email["id"]
            results.append(result)
        return results


# ----------------------------------------------------------------------------
# 命令行自测：用真实邮件和模拟邮件做分类
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EmailClassifier 自测")
    print("=" * 60)

    from external.llm_client import create_client_from_env

    try:
        llm = create_client_from_env()
        classifier = EmailClassifier(llm)

        # 构造 4 封测试邮件（覆盖不同类别，节省 token，走规则层 + LLM 层）
        test_emails = [
            # 1. 规则层命中：验证码
            {
                "subject": "【阿里巴巴】您的验证码：857326，5分钟内有效",
                "sender": "noreply@alibaba.com",
                "body": "尊敬的用户，您正在进行敏感操作，验证码为857326，请勿泄露给他人。",
            },
            # 2. 规则层命中：订单通知
            {
                "subject": "您的订单已发货：iPhone 16 Pro Max",
                "sender": "service@tmall.com",
                "body": "亲，您购买的商品已通过顺丰速递发出，运单号：SF1234567890。",
            },
            # 3. LLM：工作邮件
            {
                "subject": "[项目A] 本周进度周报请在周五前提交",
                "sender": "wangzong@company.com",
                "body": "各位同事：\n请大家在本周五下午6点前提交本周周报，发送到项目A的邮箱。\n\n另外明天上午10点有项目例会，请准时参加。\n\n王总",
            },
            # 4. LLM：私人邮件
            {
                "subject": "周末去爬山？",
                "sender": "xiaoming <xiaoming@gmail.com>",
                "body": "老同学，好久不见！这周日有空吗？我们几个想去爬香山，中午在外面吃饭，一起去吧！",
            },
        ]

        for idx, email in enumerate(test_emails, 1):
            print(f"\n--- 测试邮件 {idx} ---")
            print(f"主题：{email['subject']}")
            result = classifier.classify(
                subject=email["subject"],
                sender=email["sender"],
                body=email["body"],
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))

        # 统计
        print("\n--- 运行统计 ---")
        print(json.dumps(classifier.get_stats(), ensure_ascii=False, indent=2))
        print("LLM 统计：", llm.get_stats())

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

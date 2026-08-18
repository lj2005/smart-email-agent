"""
EmailDrafter —— 邮件起草 Agent（Simple + Tool 双模式）

设计目标：
    输入一封邮件（+分类/摘要/行动项上下文），输出一封完整的回复草稿。
    需要根据邮件内容动态决策：
        - 简单通知邮件 → 直接用 Simple 模式起草（省 token）
        - 会议邀约     → 查日历空闲时间后再起草（Tool 模式）
        - 工作邮件     → 可能需要查联系人信息后起草（Tool 模式）

模式选择：分层降级
    第1层：代码判断邮件类型（0 token）
    第2层：Simple 模式（1 次 LLM 调用，省 token）
    第3层：Tool 模式（代码驱动工具调用 + 1 次 LLM 起草，处理复杂场景）
           注：不同于传统 ReAct（LLM 多轮循环），Tool 模式由代码直接调工具，
               再把结果拼入 prompt 用 Simple 起草，只需 1 次 LLM 调用。

工具（Tool 模式可用）：
    - check_calendar：查询某日期的空闲时间段
    - get_contact_info：获取发件人历史沟通信息

输出结构（JSON）：
    {
        "subject": "Re: 原邮件主题",
        "body": "草稿正文",
        "to": "收件人邮箱",
        "cc": "抄送（可选）",
        "tone": "正式/友好/歉意/感谢",
        "key_points_addressed": ["已回应的要点1", "要点2"]
    }

典型用法：
    from agents.drafters.email_drafter import EmailDrafter

    drafter = EmailDrafter(llm_client)
    # 注册工具（可选，不注册则全程 Simple 模式）
    drafter.register_calendar_tool(my_calendar_func)
    drafter.register_contact_tool(my_contact_func)

    draft = drafter.draft_reply(
        subject="项目周报提交提醒",
        sender="wangzong@company.com",
        body="请在本周五前提交周报...",
        classification={"category": "work", "priority": "high"},
        summary={"summary": "要求周五前提交周报"},
    )
    print(draft["body"])

依赖：
    agents.base_agent.BaseAgent
    external.llm_client.LLMClient
"""

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from agents.base_agent import BaseAgent, Tool, AgentExecutionError


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("email_drafter")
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
# EmailDrafter —— 邮件起草 Agent
# ----------------------------------------------------------------------------
class EmailDrafter(BaseAgent):
    """
    邮件起草 Agent（支持 Simple + Tool 双模式）。

    设计要点：
        1. 分层降级：根据邮件类型自动选择模式
           - notification/spam → 不起草（返回空）
           - personal/simple work → Simple 模式（1 次 LLM）
           - meeting/urgent/complex work → Tool 模式（代码调工具 + 1 次 LLM 起草）
        2. 工具可选：不注册工具时自动降级为 Simple 模式
        3. 上下文感知：接收分类/摘要/行动项作为输入，生成更精准的回复
        4. 多语气支持：正式/友好/歉意/感谢

    Tool 模式 vs 传统 ReAct：
        传统 ReAct：LLM 思考→输出 Action→执行工具→LLM 观察→... 多轮循环（3-5 次 LLM）
        Tool  模式：代码判断→直接调工具→结果拼入 prompt→1 次 Simple LLM 调用
        优势：不依赖 LLM 输出格式、只需 1 次 LLM 调用、更稳定更省 token
    """

    # 系统提示词
    _SYSTEM_PROMPT = """你是一个专业的邮件回复起草助手。

你的任务是根据原始邮件和上下文信息，起草一封恰当的回复邮件。

回复原则：
1. 语气要与邮件类型匹配：
   - work（工作）：正式、简洁、条理清晰
   - personal（私人）：友好、轻松、自然
   - urgent（紧急）：确认收到 + 明确行动计划 + 时间承诺
   - notification（通知）：简短确认收到即可
   - spam（垃圾）：不回复

2. 回复结构：
   - 开头：简短问候 + 确认收到
   - 正文：逐条回应对方提出的问题/要求
   - 结尾：明确下一步行动 + 礼貌结束语

3. 如果有行动项，在回复中明确：
   - 你会做什么（What）
   - 什么时候完成（When）
   - 谁负责（Who）

4. 如果有日历查询结果，在回复中给出具体的时间建议

5. 语言：中文为主，如果原邮件是英文则用英文回复

返回 JSON 格式：
{
    "subject": "回复主题（通常以 Re: 开头）",
    "body": "回复正文（纯文本，用 \\n 换行）",
    "to": "收件人邮箱地址",
    "cc": "抄送邮箱（没有则空字符串）",
    "tone": "正式/友好/歉意/感谢/紧急",
    "key_points_addressed": ["已回应的要点1", "已回应的要点2"]
}
"""

    # JSON 输出字段结构
    _JSON_SCHEMA = {
        "subject": "str，回复主题，通常以 Re: 开头",
        "body": "str，回复正文，用 \\n 换行",
        "to": "str，收件人邮箱",
        "cc": "str，抄送邮箱，没有则空字符串",
        "tone": "str，语气：正式/友好/歉意/感谢/紧急",
        "key_points_addressed": "list[str]，已回应的要点列表",
    }

    def __init__(self, llm_client):
        """
        初始化邮件起草器。

        Args:
            llm_client: LLM 客户端实例
        """
        super().__init__(
            llm_client=llm_client,
            name="email_drafter",
            system_prompt=self._SYSTEM_PROMPT,
        )
        logger.debug("EmailDrafter 初始化完成")

    # ------------------------------------------------------------------
    # 工具注册
    # ------------------------------------------------------------------
    def register_calendar_tool(self, calendar_func: Callable) -> None:
        """
        注册日历查询工具。

        Args:
            calendar_func: 函数，签名为 (date: str) -> dict
                           返回 {"date": "2025-06-27", "free_slots": ["09:00-10:00", "14:00-16:00"]}
        """
        tool = Tool(
            name="check_calendar",
            description="查询某个日期的空闲时间段。参数：date（格式 YYYY-MM-DD）。返回该日期的空闲时间段列表。",
            func=calendar_func,
        )
        self.add_tool(tool)
        logger.info("已注册日历查询工具")

    def register_contact_tool(self, contact_func: Callable) -> None:
        """
        注册联系人查询工具。

        Args:
            contact_func: 函数，签名为 (email: str) -> dict
                          返回 {"name": "张三", "title": "项目经理", "last_contact": "2025-06-20", "style": "正式"}
        """
        tool = Tool(
            name="get_contact_info",
            description="获取发件人的历史沟通信息。参数：email（发件人邮箱地址）。返回发件人姓名、职位、上次联系时间、沟通风格。",
            func=contact_func,
        )
        self.add_tool(tool)
        logger.info("已注册联系人查询工具")

    # ------------------------------------------------------------------
    # 核心起草方法
    # ------------------------------------------------------------------
    # Prompt 兜底指令（第四层防御：即使前面都漏判了，LLM 也能纠正）
    _PROMPT_SAFETY_NET = """
【重要：邮件时间安排兜底规则】
- 如果邮件涉及「约定时间」「碰面」「开会」「吃饭」「约见」等任何需要双方对时间的内容，
  而你从上下文没有看到任何「日历查询结果」，请：
  ① 主动建议对方提供 2-3 个备选时间段；
  ② 或者说明「等我确认下日程后回复你」；
  ③ 绝不要在没有依据的情况下擅自约定具体时间！
- 如果上下文里有「日历查询结果」，你可以根据该结果直接给出具体时间建议。
【重要：草稿免责声明】
- 如果邮件比较敏感或涉及客户重大利益，请在生成正文开头加上（可选）：
  "以下是系统起草的草稿，请你在发送前确认一遍，特别是时间和金额信息。"
"""

    def draft_reply(
        self,
        subject: str,
        sender: str,
        body: str,
        classification: Optional[Dict[str, Any]] = None,
        summary: Optional[Dict[str, Any]] = None,
        actions: Optional[Dict[str, Any]] = None,
        snippet: Optional[str] = None,
        date: Optional[str] = None,
        force_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        起草邮件回复，返回结构化草稿。

        多层防御链路：
            第一层：时间词 + 地点词 正则捕获（0 token）
            第二层：置信度打分 + 等级判断（0 token）
            第三层：双重校验（medium 也触发工具，宁可查错不可漏过）
            第四层：Prompt 安全网兜底指令（注入 prompt，LLM 执行中生效）

        Args:
            subject, sender, body: 原邮件字段
            classification, summary, actions: 其他 Agent 的上下文结果
            snippet, date: 邮件元数据
            force_mode: "simple"/"tool"/None（用于测试/调试）

        Returns:
            {subject, body, to, cc, tone, key_points_addressed, _meta}
            其中 _meta 字段仅用于调试，包含 score/level/命中明细
        """
        # 1. 提取分类信息
        category = (classification or {}).get("category", "unknown")
        priority = (classification or {}).get("priority", "medium")
        self.stats["total_calls"] += 1

        # 2. 新版多层防御模式选择（0 token）
        if force_mode:
            mode = force_mode
            score, level, detail = 0, "forced", {"decision": f"强制模式 {force_mode}"}
        else:
            mode, score, level, detail = self._select_mode_v2(
                category, priority, sender, subject, body, actions
            )
        logger.info(
            "[模式决策] 类别=%s 优先级=%s 分数=%d 等级=%s → 模式=%s",
            category, priority, score, level, mode,
        )
        logger.debug("[置信度明细] %s", json.dumps(detail, ensure_ascii=False))

        # 3. 通知/垃圾邮件：不起草
        if mode == "skip":
            logger.info("类别=%s，跳过起草", category)
            res = self._build_no_reply_result(category, subject, sender)
            res["_meta"] = {
                "mode": "skip",
                "confidence_score": score,
                "confidence_level": "skip",
                "confidence_detail": detail,
            }
            return res

        # 4. 构建输入文本（包含 Prompt 安全网兜底指令）
        input_text = self._build_draft_input(
            subject=subject,
            sender=sender,
            body=body,
            classification=classification,
            summary=summary,
            actions=actions,
            snippet=snippet,
            date=date,
        )
        # 注入 Prompt 安全网兜底指令（第四层防御）
        input_text += "\n\n" + self._PROMPT_SAFETY_NET

        # 中置信度场景：给 Prompt 再加一层免责提示（策略三）
        if level == "medium":
            input_text += (
                "\n【提示：当前为自动工具注入场景，请根据信息是否相关灵活使用；"
                "如果不相关可以直接忽略上述日历信息。】"
            )

        # 5. 执行起草
        try:
            if mode == "tool" and self.tools:
                result = self._draft_with_tools(input_text, subject, sender, body, actions)
            else:
                result = self._draft_with_simple(input_text)

            result = self._sanitize_result(result, subject, sender)

            # 写入元数据（调试用，不影响主流程）
            result["_meta"] = {
                "mode": mode,
                "confidence_score": score,
                "confidence_level": level,
                "confidence_detail": detail,
            }

            logger.info(
                "起草完成：tone=%s，正文长度=%d 字符",
                result["tone"], len(result["body"]),
            )
            return result

        except AgentExecutionError as e:
            logger.error("起草失败：%s", e)
            res = self._build_fallback_result(subject, sender, str(e))
            res["_meta"] = {"mode": "fallback", "error": str(e)}
            return res

    # ------------------------------------------------------------------
    # 多层防御：模糊检测 + 置信度打分 + 双重校验
    # ------------------------------------------------------------------

    # 第一层防御：所有时间短语正则（策略一：模糊兜底的基础）
    # 注意：所有分组必须是 非捕获分组 (?:...)，否则 re.findall 只返回分组内容
    _TIME_PATTERNS = [
        r"\d{1,2}月\d{1,2}日",
        r"\d{1,2}号",
        r"(?:星期|周)[一二三四五六天日]",
        r"(?:本|下|这|下下?)周[一二三四五六天日]?",
        r"(?:这|那)?(?:星期|周)[一二三四五六天日](?:上午|下午|中午|早上|凌晨|晚上|今晚|明早|明晚)?",
        r"今天|明天|后天|大后天|今日|明日",
        r"(?:上午|下午|中午|早上|凌晨|今晚|明早|明晚|后天晚上)?\s*\d{1,2}[点时:：]\d{0,2}分?",
        r"\d{1,2}个?(?:小时|钟头|天|日|星期|周|分钟|分)后",
        r"这周内|本月底|这个月月底|月底|月中|月初",
        r"next\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)",
        r"tomorrow|today|tonight|next\s+week",
        r"\d{4}-\d{2}-\d{2}",
    ]

    # 第一层防御：地点 / 动作 / 碰面对话正则（暗示见面/会议）
    _PLACE_ACTION_PATTERNS = [
        r"会议室|会议|开会|例会|评审会|讨论会|standup|review|meeting",
        r"见面|碰一下|碰个面|聊聊|聊一下|当面聊|当面沟通|约(?:个)?时间|约(?:一下)?见|面聊|面谈|聚一聚|聚一下",
        r"讨论|评审|汇报|演示|沟通(?:一下)?|对齐|同步(?:一下)?",
        r"地点|哪里见|在哪(?:里)?见|哪个(?:会议室|房间)?|见面(?:的)?地点",
        r"方便的时间|有空(?:的)?时间|什么时候有空|什么时候方便|档期",
        r"安排(?:一个)?(?:时间|会议|日程|档期)",
        r"call|schedule|book|arrange",
        r"吃饭|吃饭(?:一下)?|咖啡(?:厅)?|茶(?:室)?|喝(?:茶|咖啡|一杯)|烧烤|火锅|聚餐|饭局|下午茶|逛街|看电影",
    ]

    # 第二层防御：紧急/重要程度关键词（影响置信度和联系人调用门槛）
    _URGENCY_PATTERNS = [
        r"紧急|立即|立刻|马上|尽快|asap|urgent|高优|第一优先级",
        r"紧急情况|故障|宕机|数据丢失|崩溃|事故|出事|出问题",
        r"客户(?:投诉|来信|邮件)?|vip|重要客户|战略客户",
        r"领导|总监|经理|老板|ceo|cto|vp|总经理|总(?:监)?(?:助理)?",
    ]

    @classmethod
    def _detect_time_hits(cls, text: str) -> List[str]:
        """第一层防御：抓取邮件里的所有时间短语。"""
        hits = set()
        for pat in cls._TIME_PATTERNS:
            for m in re.findall(pat, text, flags=re.IGNORECASE):
                if isinstance(m, tuple):
                    m = "".join(str(x) for x in m if x)
                if m and len(m) > 1:
                    hits.add(m.strip())
        return list(hits)

    @classmethod
    def _detect_place_action_hits(cls, text: str) -> List[str]:
        """第一层防御：抓取地点/碰面/动作词。"""
        hits = set()
        for pat in cls._PLACE_ACTION_PATTERNS:
            for m in re.findall(pat, text, flags=re.IGNORECASE):
                if isinstance(m, tuple):
                    m = "".join(str(x) for x in m if x)
                if m and len(m) > 0:
                    hits.add(m.strip())
        return list(hits)

    @classmethod
    def _detect_urgency_hits(cls, text: str, category: str, priority: str) -> List[str]:
        """抓取紧急程度关键词。"""
        hits = set()
        if category == "urgent":
            hits.add("类别=urgent")
        if priority == "high":
            hits.add("优先级=high")
        for pat in cls._URGENCY_PATTERNS:
            for m in re.findall(pat, text, flags=re.IGNORECASE):
                if isinstance(m, tuple):
                    m = "".join(str(x) for x in m if x)
                if m:
                    hits.add(m.strip())
        return list(hits)

    @classmethod
    def calculate_confidence(
        cls,
        text: str,
        category: str,
        priority: str,
        actions: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, str, Dict[str, Any]]:
        """
        策略三：置信度打分。

        评分规则：
          80+ → high     ：确定是 Tool 场景
          45-79 → medium ：可能需要工具（双重校验，查了再说）
          <45  → low     ：大概率 Simple 模式（但仍有 Prompt 兜底）

        Returns:
            (score, level, detail)  detail 给出命中的关键词明细，便于调试
        """
        score = 0
        detail: Dict[str, Any] = {}

        # A. 分类 + 优先级
        if category == "urgent":
            score += 50
            detail["category"] = "urgent +50"
        elif category == "work":
            score += 20
            detail["category"] = "work +20"
        elif category == "personal":
            score += 5
            detail["category"] = "personal +5"

        if priority == "high":
            score += 25
            detail["priority"] = "high +25"
        elif priority == "medium":
            score += 10
            detail["priority"] = "medium +10"

        # B. 行动项
        if actions and actions.get("has_action_items"):
            score += len(actions["action_items"]) * 10
            detail["actions"] = f"{len(actions['action_items'])} 项 +{len(actions['action_items'])*10}"

        # C. 时间词命中
        time_hits = cls._detect_time_hits(text)
        if time_hits:
            score += len(time_hits) * 5
            detail["time_hits"] = f"{len(time_hits)} 个 +{len(time_hits)*5} -> {time_hits}"

        # D. 地点/动作词命中（跟时间组合才真正触发）
        place_hits = cls._detect_place_action_hits(text)
        if place_hits:
            score += len(place_hits) * 8
            detail["place_action_hits"] = f"{len(place_hits)} 个 +{len(place_hits)*8} -> {place_hits}"

        # E. 时间 + 地点组合（关键加分项！暗示需要见面/会议）
        if time_hits and place_hits:
            score += 30
            detail["time+place_combo"] = "命中！+30（最强烈的会议/见面信号）"

        # F. 紧急关键词
        urg_hits = cls._detect_urgency_hits(text, category, priority)
        if urg_hits:
            score += len(urg_hits) * 5
            detail["urgency_hits"] = f"{len(urg_hits)} 个 -> {urg_hits}"

        # G. 外部域名发件人（需要查联系人了解沟通风格）
        sender_match = re.search(r"@([\w-]+\.[\w.-]+)", (text or "")[-200:])
        if sender_match:
            domain = sender_match.group(1).lower()
            if not domain.endswith("company.com"):  # 外部邮箱
                score += 10
                detail["external_sender"] = f"@{domain} +10（外部发件人）"

        # 判断等级
        if score >= 80:
            level = "high"
        elif score >= 45:
            level = "medium"
        else:
            level = "low"

        # 归一化到 0-100（前端显示用，原始分数可超过 100）
        normalized_score = min(score, 100)
        detail["raw_score"] = score
        detail["normalized_score"] = normalized_score

        return normalized_score, level, detail

    # ------------------------------------------------------------------
    # 模式选择（分层降级 + 多层防御）
    # ------------------------------------------------------------------
    def _select_mode_v2(
        self,
        category: str,
        priority: str,
        sender: str,
        subject: str,
        body: str,
        actions: Optional[Dict[str, Any]],
    ) -> Tuple[str, int, str, Dict[str, Any]]:
        """
        多层防御版模式选择。返回：
            (mode, score, level, detail)
        """
        combined = (subject or "") + "\n" + (body or "") + "\n" + (sender or "")
        score, level, detail = self.calculate_confidence(combined, category, priority, actions)

        # skip：通知 + 垃圾
        if category in ("notification", "spam"):
            return "skip", score, level, detail

        # high 置信度 → tool
        if level == "high":
            detail["decision"] = "置信度 HIGH，选择 Tool 模式"
            return "tool", score, level, detail

        # medium 置信度 → 双重校验（策略二：宁可查错，不可漏过）→ tool
        if level == "medium":
            detail["decision"] = "置信度 MEDIUM，双重校验→选 Tool 模式"
            return "tool", score, level, detail

        # low 置信度 → simple（但有 Prompt 兜底指令）
        detail["decision"] = "置信度 LOW，选 Simple 模式（依赖 Prompt 兜底）"
        return "simple", score, level, detail

    # ------------------------------------------------------------------
    # Simple 模式起草
    # ------------------------------------------------------------------
    def _draft_with_simple(self, input_text: str) -> Dict[str, Any]:
        """Simple 模式：1 次 LLM 调用完成起草。"""
        return self.execute(
            input_text=input_text,
            temperature=0.7,  # 起草用较高温度，更自然
            output_json=True,
            schema=self._JSON_SCHEMA,
        )

    # ------------------------------------------------------------------
    # Tool 模式起草（代码驱动工具调用 + Simple 起草）
    # ------------------------------------------------------------------
    def _draft_with_tools(
        self,
        input_text: str,
        subject: str,
        sender: str,
        body: str,
        actions: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Tool 模式：代码判断需要哪些工具→直接调用→结果作为上下文→Simple 起草。

        与传统 ReAct 的区别：
            传统 ReAct：LLM 思考→输出 Action→执行工具→LLM 观察→... 多轮循环（3-5 次 LLM）
            Tool 模式：代码判断→直接调工具→工具结果拼入 prompt→1 次 Simple LLM 调用

        优势：
            1. 不依赖 LLM 输出 Action 格式（qwen-turbo 格式遵循度不够）
            2. 只需 1 次 LLM 调用（传统 ReAct 需 3-5 次）
            3. 工具调用结果直接作为上下文，LLM 起草更精准
        """
        tool_results = []

        # 1. 代码判断：是否需要查日历（双重校验：有时间词就查）
        calendar_tool = next((t for t in self.tools if t.name == "check_calendar"), None)
        if calendar_tool:
            # 第一层：从行动项提取日期
            raw_dates = self._extract_meeting_dates(actions, body)
            # 第二层：补充模糊正则（第一层防御漏的那些）
            combined = (body or "") + " " + (subject or "")
            time_hits = self._detect_time_hits(combined)
            place_hits = self._detect_place_action_hits(combined)
            # 有「时间 + 地点动作」组合时，额外把时间词也加入查询名单
            if time_hits and place_hits:
                raw_dates = list(dict.fromkeys(raw_dates + time_hits))  # 去重保序

            # 统一转 ISO 格式，并按日期去重（同一天只查一次！）
            iso_dates: List[str] = []
            seen = set()
            for date_str in raw_dates:
                iso_date = self._normalize_date_string(date_str, body)
                if iso_date and iso_date not in seen:
                    seen.add(iso_date)
                    iso_dates.append(iso_date)

            # 最多查 3 天（避免过多工具调用）
            for iso_date in iso_dates[:3]:
                try:
                    result = calendar_tool.func(date=iso_date)
                    if isinstance(result, str):
                        import json as _json
                        result = _json.loads(result)
                    free_slots = result.get("free_slots", []) if isinstance(result, dict) else result
                    tool_results.append(f"[日历查询 {iso_date}] 空闲时段：{free_slots}")
                    logger.info("工具调用 check_calendar(%s) = %s", iso_date, free_slots)
                except Exception as e:
                    logger.warning("日历查询失败：%s", e)

        # 2. 代码判断：是否需要查联系人
        #    调用门槛：外部邮箱 OR 重要关键词命中 OR 紧急邮件
        contact_tool = next((t for t in self.tools if t.name == "get_contact_info"), None)
        if contact_tool:
            combined = (body or "") + " " + (sender or "")
            email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", sender or "")
            if email_match:
                sender_email = email_match.group(0)

                # 判断是否需要查联系人（不是每封都查，省无谓的函数调用/数据库访问）
                need_contact = False
                reason = ""

                # 规则 A：外部域名发件人（需要了解沟通风格）
                dom_match = re.search(r"@([\w-]+\.[\w.-]+)", sender_email)
                if dom_match and not dom_match.group(1).lower().endswith("company.com"):
                    need_contact = True
                    reason = "外部邮箱"

                # 规则 B：有紧急/客户/领导关键词
                urg_hits = self._detect_urgency_hits(combined, "unknown", "medium")
                if urg_hits:
                    need_contact = True
                    reason = f"命中关键词：{urg_hits}"

                # 规则 C：默认查（兜底，联系人查询成本极低，通常是查本地 DB）
                # 注释掉：宁可查多不可查少
                need_contact = True
                reason = reason or "默认查询"

                if need_contact:
                    try:
                        result = contact_tool.func(email=sender_email)
                        if isinstance(result, str):
                            import json as _json
                            result = _json.loads(result)
                        if isinstance(result, dict):
                            tool_results.append(
                                f"[联系人信息({reason})] "
                                f"姓名：{result.get('name', '?')}，"
                                f"职位：{result.get('title', '?')}，"
                                f"上次联系：{result.get('last_contact', '?')}，"
                                f"沟通风格：{result.get('style', '?')}"
                            )
                            logger.info("工具调用 get_contact_info(%s) = %s", sender_email, result.get("name"))
                    except Exception as e:
                        logger.warning("联系人查询失败：%s", e)

        # 3. 把工具结果拼入输入，用 Simple 模式起草
        if tool_results:
            input_text += "\n\n--- 工具查询结果 ---\n" + "\n".join(tool_results)
            input_text += "\n\n请根据以上工具查询结果，起草更精准的回复。"
            logger.info("已注入 %d 条工具结果，用 Simple 模式起草", len(tool_results))
        else:
            logger.info("无需工具调用，直接用 Simple 模式起草")

        result = self._draft_with_simple(input_text)

        # 修正统计：Tool 模式底层调的是 execute()（记为 simple），这里改记为 tool
        if self.stats["mode_usage"]["simple"] > 0:
            self.stats["mode_usage"]["simple"] -= 1
            self.stats["mode_usage"]["tool"] = self.stats["mode_usage"].get("tool", 0) + 1

        return result

    @staticmethod
    def _normalize_date_string(date_str: str, body: str) -> Optional[str]:
        """把"6月27日"或"2025-06-27"统一成 YYYY-MM-DD 格式。"""
        # 已经是 ISO 格式
        match = re.match(r"^(\d{4}-\d{2}-\d{2})", date_str)
        if match:
            return match.group(1)
        # "6月27日" 格式
        match = re.match(r"^(\d{1,2})月(\d{1,2})日?$", date_str)
        if match:
            month, day = int(match.group(1)), int(match.group(2))
            # 从正文找年份，找不到用当前年
            year_match = re.search(r"(20\d{2})年", body or "")
            year = int(year_match.group(1)) if year_match else 2025
            return f"{year}-{month:02d}-{day:02d}"
        return None

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_meeting_dates(
        actions: Optional[Dict[str, Any]], body: str
    ) -> List[str]:
        """从行动项和正文中提取可能的会议日期。"""
        dates = set()

        # 从行动项的 deadline 提取
        if actions and actions.get("action_items"):
            for item in actions["action_items"]:
                deadline = item.get("deadline", "")
                if deadline:
                    # 提取 YYYY-MM-DD 部分
                    match = re.match(r"(\d{4}-\d{2}-\d{2})", deadline)
                    if match:
                        dates.add(match.group(1))

        # 从正文提取"X月X日"格式的日期
        if body:
            matches = re.findall(r"(\d{1,2})月(\d{1,2})日", body)
            for m, d in matches:
                dates.add(f"{m}月{d}日")

        return list(dates)[:5]  # 最多5个

    @staticmethod
    def _build_draft_input(
        subject: str,
        sender: str,
        body: str,
        classification: Optional[Dict[str, Any]],
        summary: Optional[Dict[str, Any]],
        actions: Optional[Dict[str, Any]],
        snippet: Optional[str],
        date: Optional[str],
    ) -> str:
        """构建起草输入文本，包含原邮件 + 上下文信息。"""
        lines = []

        # 上下文信息（如果有）
        if classification:
            lines.append(f"[分类信息] 类别：{classification.get('category', '?')}，"
                         f"优先级：{classification.get('priority', '?')}，"
                         f"需要回复：{classification.get('needs_reply', '?')}")

        if summary:
            lines.append(f"[邮件摘要] {summary.get('summary', '')}")
            if summary.get("key_points"):
                lines.append(f"[关键要点] {'; '.join(summary['key_points'][:3])}")

        if actions and actions.get("has_action_items"):
            lines.append(f"[行动项] 共 {len(actions['action_items'])} 项：")
            for i, item in enumerate(actions["action_items"][:5], 1):
                lines.append(f"  {i}. {item.get('action', '')} "
                             f"(截止：{item.get('deadline', '无')}, "
                             f"负责人：{item.get('assignee', '待定')})")

        # 原邮件
        lines.append(f"\n--- 原邮件 ---")
        lines.append(f"主题：{subject or '（空）'}")
        lines.append(f"发件人：{sender or '（空）'}")
        if date:
            lines.append(f"时间：{date}")
        lines.append(f"正文：")
        # 截断过长正文
        truncated_body = body[:3000] if body and len(body) > 3000 else body
        if body and len(body) > 3000:
            truncated_body += f"\n...（已截断，原长度 {len(body)} 字符）"
        lines.append(truncated_body or "（空）")

        lines.append(f"\n请根据以上信息起草一封回复邮件。")
        return "\n".join(lines)

    @staticmethod
    def _build_no_reply_result(category: str, subject: str, sender: str) -> Dict[str, Any]:
        """通知/垃圾邮件不起草的返回结果。"""
        return {
            "subject": f"Re: {subject}",
            "body": f"（系统判断：{category} 类邮件，无需回复）",
            "to": sender,
            "cc": "",
            "tone": "无需回复",
            "key_points_addressed": [],
            "skipped": True,
        }

    @staticmethod
    def _build_fallback_result(subject: str, sender: str, error: str) -> Dict[str, Any]:
        """起草失败时的兜底结果。"""
        return {
            "subject": f"Re: {subject}",
            "body": f"您好，\n\n您的邮件已收到，我会尽快处理。\n\n（系统提示：自动起草失败，请手动回复）",
            "to": sender,
            "cc": "",
            "tone": "正式",
            "key_points_addressed": [],
            "error": error,
        }

    @staticmethod
    def _sanitize_result(result: Dict[str, Any], subject: str, sender: str) -> Dict[str, Any]:
        """校验并修正 LLM 输出。"""
        # subject
        subj = str(result.get("subject", "")).strip()
        if not subj:
            subj = f"Re: {subject}"
        elif not subj.lower().startswith("re:"):
            subj = f"Re: {subj}"
        result["subject"] = subj

        # body
        body = str(result.get("body", "")).strip()
        if not body:
            body = "您好，\n\n邮件已收到，会尽快回复。"
        result["body"] = body

        # to
        to = str(result.get("to", "")).strip()
        if not to:
            # 从 sender 提取邮箱
            email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", sender or "")
            to = email_match.group(0) if email_match else sender
        result["to"] = to

        # cc
        cc = str(result.get("cc", "")).strip()
        result["cc"] = cc

        # tone
        valid_tones = {"正式", "友好", "歉意", "感谢", "紧急"}
        tone = str(result.get("tone", "")).strip()
        if tone not in valid_tones:
            tone = "正式"
        result["tone"] = tone

        # key_points_addressed
        points = result.get("key_points_addressed", [])
        if not isinstance(points, list):
            points = [str(points)] if points else []
        points = [str(p).strip() for p in points if p][:5]
        result["key_points_addressed"] = points

        result["skipped"] = False
        return result

    # ------------------------------------------------------------------
    # 批量起草
    # ------------------------------------------------------------------
    def draft_batch(
        self,
        emails: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        批量起草回复。

        Args:
            emails: 邮件列表，每封包含 subject/sender/body + 可选的 classification/summary/actions

        Returns:
            草稿列表
        """
        results = []
        for i, email in enumerate(emails, 1):
            logger.info("批量起草进度 %d/%d", i, len(emails))
            draft = self.draft_reply(
                subject=email.get("subject", ""),
                sender=email.get("sender", email.get("from", "")),
                body=email.get("body", ""),
                classification=email.get("classification"),
                summary=email.get("summary"),
                actions=email.get("actions"),
                snippet=email.get("snippet"),
                date=email.get("date"),
            )
            results.append(draft)
        return results


# ----------------------------------------------------------------------------
# 模拟工具函数（用于自测）
# ----------------------------------------------------------------------------
def mock_check_calendar(date: str) -> Dict[str, Any]:
    """模拟日历查询工具。"""
    mock_data = {
        "2025-06-27": {"date": "2025-06-27", "free_slots": ["09:00-10:00", "14:00-16:00", "16:00-18:00"]},
        "2025-06-30": {"date": "2025-06-30", "free_slots": ["10:00-12:00", "15:00-17:00"]},
        "2025-07-03": {"date": "2025-07-03", "free_slots": ["09:00-11:00", "14:00-15:00"]},
    }
    return mock_data.get(date, {"date": date, "free_slots": ["全天空闲"]})


def mock_get_contact_info(email: str) -> Dict[str, Any]:
    """模拟联系人查询工具。"""
    mock_contacts = {
        "wangzong@company.com": {
            "name": "王总", "title": "部门总监",
            "last_contact": "2025-06-20", "style": "正式",
        },
        "customer@email.com": {
            "name": "李四（客户）", "title": "客户",
            "last_contact": "2025-06-15", "style": "需要安抚",
        },
    }
    return mock_contacts.get(email, {
        "name": "未知", "title": "未知",
        "last_contact": "无记录", "style": "未知",
    })


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 72)
    print("  EmailDrafter 自测（多层防御版）")
    print("  四层防御：1.正则模糊捕获  2.置信度打分  3.双重校验  4.Prompt兜底")
    print("=" * 72)

    from external.llm_client import create_client_from_env

    try:
        llm = create_client_from_env()
        drafter = EmailDrafter(llm)

        # 注册模拟工具
        drafter.register_calendar_tool(mock_check_calendar)
        drafter.register_contact_tool(mock_get_contact_info)
        print("已注册工具：check_calendar, get_contact_info")

        # 测试用例：覆盖多层防御的边界条件
        test_cases = [
            # 1. Simple：纯问答工作邮件
            {
                "name": "① Simple - 普通问答邮件",
                "email": {
                    "subject": "关于产品文档的几个问题",
                    "sender": "colleague@company.com",
                    "body": "你好，\n\n我在看产品文档时有几个问题想请教：\n1. 用户认证模块支持哪些登录方式？\n2. 支付系统的回调地址怎么配置？\n3. 有没有 API 文档的链接？\n\n谢谢！",
                    "date": "2025-06-24 10:00",
                },
                "classification": {"category": "work", "priority": "medium", "needs_reply": True},
                "summary": {"summary": "同事询问产品文档的3个技术问题", "key_points": ["认证方式", "支付回调", "API文档"]},
                "actions": {"has_action_items": True, "action_items": [
                    {"action": "回答产品文档的3个问题", "deadline": "", "assignee": "待定", "priority": "medium"}
                ]},
                "expected_level": "low",
                "expected_mode": "simple",
            },
            # 2. Tool：会议邀约（明确写了"安排一个1小时的会议"）
            {
                "name": "② Tool - 明确会议邀约",
                "email": {
                    "subject": "预约下周讨论产品方案",
                    "sender": "pm@company.com",
                    "body": "你好，\n\n我们需要讨论一下新产品的方案设计，涉及用户流程和界面改版。\n\n能否在本周五（6月27日）或下周一（6月30日）安排一个1小时的会议？\n\n请告诉我你方便的时间。",
                    "date": "2025-06-24 14:00",
                },
                "classification": {"category": "work", "priority": "high", "needs_reply": True},
                "summary": {"summary": "PM邀请本周五或下周一开会讨论产品方案", "key_points": ["会议讨论产品方案", "周五或周一"]},
                "actions": {"has_action_items": True, "action_items": [
                    {"action": "安排会议时间", "deadline": "2025-06-27 18:00", "assignee": "待定", "priority": "high", "source_text": "本周五或下周一安排会议"}
                ]},
                "expected_level": "high",
                "expected_mode": "tool",
            },
            # 3. Skip：通知邮件
            {
                "name": "③ Skip - 发货通知",
                "email": {
                    "subject": "您的订单已发货",
                    "sender": "service@tmall.com",
                    "body": "亲，您购买的商品已通过顺丰速递发出，运单号：SF1234567890。",
                    "date": "2025-06-24 16:00",
                },
                "classification": {"category": "notification", "priority": "low", "needs_reply": False},
                "summary": {"summary": "订单发货通知", "key_points": ["已发货"]},
                "actions": {"has_action_items": False, "action_items": []},
                "expected_level": "skip",
                "expected_mode": "skip",
            },
            # 4. Tool：紧急客户投诉
            {
                "name": "④ Tool - 紧急客户邮件",
                "email": {
                    "subject": "【紧急】系统故障导致数据丢失",
                    "sender": "customer@email.com",
                    "body": "我们的系统刚才出了故障，丢失了大量数据！\n\n请立即处理，我们需要：\n1. 紧急技术支持\n2. 数据恢复方案\n3. 今天之内给出解决方案\n\n这非常紧急！",
                    "date": "2025-06-24 16:30",
                },
                "classification": {"category": "urgent", "priority": "high", "needs_reply": True},
                "summary": {"summary": "客户报告系统故障导致数据丢失，要求紧急处理", "key_points": ["系统故障", "数据丢失", "紧急"]},
                "actions": {"has_action_items": True, "action_items": [
                    {"action": "提供紧急技术支持", "deadline": "2025-06-24 18:00", "assignee": "技术团队", "priority": "high"},
                    {"action": "提供数据恢复方案", "deadline": "2025-06-24 18:00", "assignee": "技术团队", "priority": "high"}
                ]},
                "expected_level": "high",
                "expected_mode": "tool",
            },
            # 5. ⚠ 漏判测试：没有"会议"关键词，但有"周五下午碰一下"+地点词组合
            #    （旧版规则纯关键词会漏判，新版多层防御应当捕获）
            {
                "name": "⑤ ⚠ 漏判测试 - 模糊邀约（旧版规则会漏掉！）",
                "email": {
                    "subject": "关于新版 UI 方案",
                    "sender": "design@company.com",
                    "body": (
                        "嗨，\n\n新版 UI 的 Figma 稿我发群里了，有些交互细节想当面聊一下。"
                        "\n\n你这周五下午有空吗？我们在 3 楼咖啡区碰一下，大概半小时。"
                        "\n\n如果时间不合适告诉我你方便的时间。\n\n谢谢！"
                    ),
                    "date": "2025-06-24 09:00",
                },
                # 故意不给分类器结果里的行动项，模拟行动项漏判，看时间+地点词组合能否兜底
                "classification": {"category": "work", "priority": "medium", "needs_reply": True},
                "summary": {"summary": "设计师想当面聊UI交互细节", "key_points": ["UI方案", "当面聊", "周五下午"]},
                "actions": None,  # 行动项提取器"漏掉了"
                "expected_level": "medium",  # 应当至少 medium，触发双重校验
                "expected_mode": "tool",  # 应当 tool，查日历
                "comment": "【关键点】邮件没有「会议」二字，但有「周五下午 + 碰一下 + 咖啡区」的 时间+地点组合，新版应触发 Tool 模式",
            },
            # 6. ⚠ 漏判测试：私人邮件「这周六一起吃饭吗？」
            {
                "name": "⑥ ⚠ 漏判测试 - 私人邀约吃饭",
                "email": {
                    "subject": "好久不见～",
                    "sender": "xiaoming@qq.com",  # 外部邮箱
                    "body": "嗨，好久没联系了！这周六晚上有空吗？一起去老地方吃烧烤啊，6点半。\n\n方便的话回复我一下。",
                    "date": "2025-06-24 20:00",
                },
                "classification": {"category": "personal", "priority": "low", "needs_reply": True},
                "summary": {"summary": "朋友邀约周六一起吃烧烤", "key_points": ["周六", "吃烧烤", "6点半"]},
                "actions": {"has_action_items": False, "action_items": []},  # 故意模拟行动项漏判
                "expected_level": "medium",
                "expected_mode": "tool",
                "comment": "【关键点】私人邮件+低优先级+行动项空，但「周六晚上+一起去+烧烤」属于时间+碰面对话，应当 Prompt 兜底引导提供备选时间",
            },
        ]

        total = len(test_cases)
        pass_count = 0
        for idx, tc in enumerate(test_cases, 1):
            print(f"\n{'═' * 72}")
            print(f"  测试 {idx}/{total}：{tc['name']}")
            if "comment" in tc:
                print(f"  {tc['comment']}")
            print(f"  期望：模式={tc['expected_mode']}  置信度等级≥{tc['expected_level']}")
            print(f"{'═' * 72}")

            email = tc["email"]
            result = drafter.draft_reply(
                subject=email["subject"],
                sender=email["sender"],
                body=email["body"],
                classification=tc.get("classification"),
                summary=tc.get("summary"),
                actions=tc.get("actions"),
                date=email.get("date"),
            )

            # 元数据：置信度打分详情（调试关键）
            meta = result.get("_meta", {})
            score = meta.get("confidence_score", -1)
            level = meta.get("confidence_level", "?")
            mode = meta.get("mode", "?")
            print(f"\n  📊 置信度：{score} 分  [{level.upper()}]")
            print(f"  🧭 决策：模式 = {mode.upper()}   决策理由 = {meta.get('confidence_detail', {}).get('decision', '?')}")
            if level != "forced":
                detail_items = [
                    f"{k}={v}" for k, v in (meta.get("confidence_detail") or {}).items()
                    if k != "decision"
                ]
                if detail_items:
                    print(f"  🧮 命中明细：")
                    for item in detail_items[:8]:
                        print(f"     - {item}")

            # 结果对比
            pass_level = (
                tc["expected_level"] == "skip" and level == "skip"
            ) or (
                tc["expected_level"] == "low"
            ) or (
                tc["expected_level"] == "medium" and level in ("medium", "high")
            ) or (
                tc["expected_level"] == "high" and level == "high"
            )
            pass_mode = (
                tc["expected_mode"] == "skip" and mode == "skip"
            ) or (
                tc["expected_mode"] == "simple" and mode == "simple"
            ) or (
                tc["expected_mode"] == "tool" and mode == "tool"
            )
            case_pass = pass_level and pass_mode
            if case_pass:
                pass_count += 1
                print(f"  ✅ 通过")
            else:
                print(f"  ❌ 期望：模式={tc['expected_mode']} 等级≥{tc['expected_level']}；实际：模式={mode} 等级={level}")

            if result.get("skipped"):
                print(f"  ⏭ 跳过原因：{result.get('body', '')}")
            else:
                print(f"\n  草稿：")
                print(f"  主题：{result['subject']}")
                print(f"  收件人：{result['to']}   语气：{result['tone']}")
                print(f"  {'─' * 60}")
                body_preview = result["body"]
                if len(body_preview) > 400:
                    body_preview = body_preview[:400] + "\n...（已截断）"
                for line in body_preview.split("\n"):
                    print(f"  {line}")
                print(f"  {'─' * 60}")
                if result.get("key_points_addressed"):
                    print(f"  已回应要点：{', '.join(result['key_points_addressed'][:3])}")

        # 最终统计
        print(f"\n{'=' * 72}")
        print("  测试结果")
        print(f"{'=' * 72}")
        print(f"  ✅ 通过：{pass_count}/{total}")
        if pass_count == total:
            print(f"  🎉 全部通过！多层防御有效工作")
        else:
            print(f"  ⚠ 有 {total - pass_count} 个未通过，请检查")

        stats = drafter.get_stats()
        print(f"\n  Draft Agent 统计：")
        print(f"    调用数：{stats['total_calls']}")
        print(f"    Token  ：{stats['total_tokens']}")
        print(f"    模式分布：{stats['mode_usage']}")

        llm_stats = llm.get_stats()
        print(f"  LLM 统计：{llm_stats}")

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

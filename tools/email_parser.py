"""
EmailParser —— 邮件解析工具

设计目标：
    从邮件正文中提取结构化信息（会议时间、地点、链接、待办事项等），
    让 Agent 能基于解析结果做出决策（如自动创建日历事件、提醒待办）。

解析策略：
    - 链接 / 日期 / 待办事项：纯正则，不依赖 LLM（成本低、速度快、稳定）
    - 会议信息：优先用 LLM（理解上下文，准确率高），
                LLM 不可用时回退到正则规则

核心方法：
    extract_meeting_info(text)   提取会议信息（时间、地点、参会人）
    extract_links(text)          提取 URL 链接
    extract_dates(text)          提取日期时间信息
    extract_action_items(text)   提取待办事项（纯正则）
    parse_email(email)           综合解析邮件，返回所有结构化信息

典型用法：
    from tools.email_parser import EmailParser
    from external.llm_client import LLMClient

    parser = EmailParser(llm_client=LLMClient())
    info = parser.parse_email({
        "subject": "项目周会通知",
        "body": "明天下午3点在A会议室开会，请准时参加。会议链接：https://meet.google.com/xxx",
        "from": "boss@company.com",
    })
    print(info)
"""

import re
import sys
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("email_parser")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [email_parser] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 正则模式定义
# ----------------------------------------------------------------------------
# URL 链接：匹配 http/https/mailto 等常见协议
_URL_PATTERN = re.compile(
    r"(?:https?|ftp|mailto)://[^\s<>\u4e00-\u9fa5\"'，。；：）)】]+",
    re.IGNORECASE,
)

# 日期时间：覆盖多种常见中文/英文表达
#   1. 完整日期：2025-08-15 / 2025/08/15 / 2025年8月15日
#   2. 相对日期：今天 / 明天 / 后天 / 下周一 / 本周五
#   3. 时间：14:30 / 下午3点 / 上午9点半 / 3pm
_DATE_PATTERNS = [
    # ISO 日期 + 时间：2025-08-15 14:30 / 2025-08-15T14:30:00
    re.compile(
        r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?)"
    ),
    # ISO 日期：2025-08-15 / 2025/08/15
    re.compile(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})"),
    # 中文日期：2025年8月15日
    re.compile(r"(\d{4}年\d{1,2}月\d{1,2}日)"),
    # 中文相对日期：今天/明天/后天/大后天
    re.compile(r"(今天|明天|后天|大后天|下周[一二三四五六日天]|本周[一二三四五六日天]|这周[一二三四五六日天])"),
    # 时间：14:30 / 09:00
    re.compile(r"(\d{1,2}:\d{2}(?::\d{2})?)"),
    # 中文时间：下午3点 / 上午9点半 / 晚上8点30分
    re.compile(
        r"(凌晨|早上|早晨|上午|中午|下午|晚上|夜间)?\s*\d{1,2}\s*[点时]"
        r"(?:\s*\d{1,2}\s*(?:分|半))?"
    ),
    # 英文时间：3pm / 3:30pm / 9am
    re.compile(r"\d{1,2}(?::\d{2})?\s*[ap]m", re.IGNORECASE),
]

# 待办事项触发词
_ACTION_KEYWORDS = (
    "需要", "请", "务必", "记得", "记得要", "别忘了", "记得完成",
    "请完成", "请处理", "请回复", "请确认", "请发送", "请提交",
    "请安排", "请准备", "请跟进", "请审核", "请检查", "请review",
    "待办", "todo", "to-do", "action item", "follow up",
)
# 待办事项：以触发词开头、以句号/换行结尾的句子
_ACTION_PATTERN = re.compile(
    r"(?:^|[。\n；;])([^。\n；;]*(?:"
    + "|".join(re.escape(k) for k in _ACTION_KEYWORDS)
    + r")[^。\n；;]*)",
    re.IGNORECASE,
)

# 邮箱（用于参会人提取）
_EMAIL_PATTERN = re.compile(
    r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
)

# 地点关键词
_LOCATION_KEYWORDS = ("会议室", "会议厅", "办公室", "大楼", "大厦", "室", "厅", "场地")


# ----------------------------------------------------------------------------
# EmailParser —— 邮件解析工具
# ----------------------------------------------------------------------------
class EmailParser:
    """
    邮件解析工具：从邮件正文提取结构化信息。

    支持提取：
        - 会议信息（时间、地点、参会人）—— LLM 优先，正则回退
        - URL 链接 —— 纯正则
        - 日期时间 —— 纯正则
        - 待办事项 —— 纯正则（不依赖 LLM）

    属性：
        llm_client: 可选的 LLM 客户端；为 None 时会议信息走正则回退
    """

    def __init__(self, llm_client: Optional[Any] = None):
        """
        初始化邮件解析工具。

        Args:
            llm_client: LLM 客户端实例（可选）。
                        传入时用于 extract_meeting_info 提升准确率；
                        为 None 时所有解析均走正则。
        """
        self.llm_client = llm_client
        logger.debug("EmailParser 初始化完成，llm_client=%s", "已配置" if llm_client else "未配置")

    # ------------------------------------------------------------------
    # 提取会议信息（LLM 优先，正则回退）
    # ------------------------------------------------------------------
    def extract_meeting_info(self, text: str) -> Dict[str, Any]:
        """
        从文本中提取会议信息（时间、地点、参会人）。

        优先使用 LLM 理解上下文提取；LLM 不可用时回退到正则规则。

        Args:
            text: 邮件正文

        Returns:
            {
                "is_meeting":   bool,         是否识别为会议邀请
                "subject":      str,          会议主题（可能为空）
                "time":         str,          会议时间（原文表述）
                "location":     str,          会议地点
                "attendees":    List[str],    参会人邮箱列表
                "links":        List[str],    会议相关链接（如视频会议）
                "raw_dates":    List[str],    正则命中的日期时间原文
            }
        """
        if not text:
            return self._empty_meeting_info()

        # 1) 正则预提取（作为回退结果 + LLM 校验）
        dates = self.extract_dates(text)
        links = self.extract_links(text)
        attendees = self._extract_emails(text)
        location = self._extract_location_by_regex(text)

        fallback = {
            "is_meeting": bool(dates or "会议" in text or "开会" in text or "meeting" in text.lower()),
            "subject": "",
            "time": dates[0] if dates else "",
            "location": location,
            "attendees": attendees,
            "links": links,
            "raw_dates": dates,
        }

        # 2) LLM 不可用 → 直接返回正则结果
        if self.llm_client is None:
            logger.debug("LLM 未配置，使用正则提取会议信息。")
            return fallback

        # 3) LLM 可用 → 让 LLM 提取结构化会议信息
        try:
            logger.debug("使用 LLM 提取会议信息。")
            schema = {
                "is_meeting": "bool, 是否是会议邀请",
                "subject": "str, 会议主题",
                "time": "str, 会议时间（原文表述）",
                "location": "str, 会议地点",
                "attendees": "list[str], 参会人邮箱",
            }
            prompt = (
                "请分析以下邮件正文，提取会议相关信息。\n"
                "如果不是会议邀请/通知，is_meeting 设为 false。\n"
                "时间/地点/参会人尽量按原文表述填写，无则留空。\n\n"
                f"邮件正文：\n{text[:2000]}"
            )
            result = self.llm_client.chat_json(
                message=prompt,
                system_prompt="你是一个信息抽取助手，只返回 JSON。",
                schema=schema,
                temperature=0,
            )
            # 合并 LLM 结果与正则结果（LLM 优先，正则补全缺失字段）
            attendees_merged = result.get("attendees") or attendees
            return {
                "is_meeting": bool(result.get("is_meeting", fallback["is_meeting"])),
                "subject": result.get("subject", "") or fallback["subject"],
                "time": result.get("time", "") or fallback["time"],
                "location": result.get("location", "") or fallback["location"],
                "attendees": attendees_merged if isinstance(attendees_merged, list) else [],
                "links": links,
                "raw_dates": dates,
            }
        except Exception as e:
            logger.warning("LLM 提取会议信息失败，回退到正则：%s", e)
            return fallback

    @staticmethod
    def _empty_meeting_info() -> Dict[str, Any]:
        """返回空的会议信息结构。"""
        return {
            "is_meeting": False,
            "subject": "",
            "time": "",
            "location": "",
            "attendees": [],
            "links": [],
            "raw_dates": [],
        }

    # ------------------------------------------------------------------
    # 提取 URL 链接（纯正则）
    # ------------------------------------------------------------------
    def extract_links(self, text: str) -> List[str]:
        """
        从文本中提取所有 URL 链接。

        Args:
            text: 邮件正文

        Returns:
            去重后的 URL 列表（保持出现顺序）
        """
        if not text:
            return []
        matches = _URL_PATTERN.findall(text)
        # 去除尾部常见标点并去重
        seen = set()
        links: List[str] = []
        for url in matches:
            cleaned = url.rstrip(".,;:)]}>\"'，。；：）】")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                links.append(cleaned)
        logger.debug("提取到 %d 个链接。", len(links))
        return links

    # ------------------------------------------------------------------
    # 提取日期时间（纯正则）
    # ------------------------------------------------------------------
    def extract_dates(self, text: str) -> List[Dict[str, str]]:
        """
        从文本中提取日期时间信息。

        注意：任务要求返回 List[Dict]，每个元素包含匹配到的日期时间原文。

        Args:
            text: 邮件正文

        Returns:
            日期时间字典列表，每个元素结构：
                {"text": 命中的日期时间原文, "type": 类型}
            type 取值：datetime / date / chinese_date / relative_date / time /
                       chinese_time / english_time
            按出现顺序排列，去重。
        """
        if not text:
            return []

        type_names = [
            "datetime", "date", "chinese_date",
            "relative_date", "time", "chinese_time", "english_time",
        ]
        seen_spans = set()
        results: List[Dict[str, str]] = []

        for pattern, type_name in zip(_DATE_PATTERNS, type_names):
            for m in pattern.finditer(text):
                span = m.span()
                # 同一位置不重复记录
                if span in seen_spans:
                    continue
                seen_spans.add(span)
                results.append({"text": m.group(0).strip(), "type": type_name})

        logger.debug("提取到 %d 个日期时间。", len(results))
        return results

    # ------------------------------------------------------------------
    # 提取待办事项（纯正则，不依赖 LLM）
    # ------------------------------------------------------------------
    def extract_action_items(self, text: str) -> List[str]:
        """
        从文本中提取待办事项（行动项）。

        纯正则实现：识别含触发词（请/需要/务必/记得/todo 等）的句子。

        Args:
            text: 邮件正文

        Returns:
            待办事项文本列表（已去除首尾空白，去重）
        """
        if not text:
            return []

        items: List[str] = []
        seen = set()
        for m in _ACTION_PATTERN.finditer(text):
            item = m.group(1).strip()
            # 去掉触发词前缀的空白，保留语义
            if not item:
                continue
            # 过滤过短的无意义片段
            if len(item) < 3:
                continue
            if item not in seen:
                seen.add(item)
                items.append(item)

        logger.debug("提取到 %d 个待办事项。", len(items))
        return items

    # ------------------------------------------------------------------
    # 综合解析邮件
    # ------------------------------------------------------------------
    def parse_email(self, email: Dict[str, Any]) -> Dict[str, Any]:
        """
        综合解析邮件，返回所有结构化信息。

        Args:
            email: 邮件字典，应包含 subject / body 等字段
                   （兼容 GmailClient 返回的结构）

        Returns:
            {
                "subject":       邮件主题,
                "from":          发件人,
                "meeting_info":  会议信息（见 extract_meeting_info）,
                "links":         URL 链接列表,
                "dates":         日期时间列表,
                "action_items":  待办事项列表,
            }
        """
        subject = email.get("subject", "") or ""
        body = email.get("body", "") or ""
        sender = email.get("from", "") or ""
        # 主题也参与解析（会议主题常出现在标题）
        full_text = f"{subject}\n{body}" if subject else body

        logger.info("解析邮件：subject=%r, body 长度=%d", subject, len(body))

        meeting_info = self.extract_meeting_info(full_text)
        links = self.extract_links(full_text)
        dates = self.extract_dates(full_text)
        action_items = self.extract_action_items(full_text)

        result = {
            "subject": subject,
            "from": sender,
            "meeting_info": meeting_info,
            "links": links,
            "dates": dates,
            "action_items": action_items,
        }
        logger.info(
            "邮件解析完成：会议=%s, 链接=%d, 日期=%d, 待办=%d",
            meeting_info["is_meeting"], len(links), len(dates), len(action_items),
        )
        return result

    # ------------------------------------------------------------------
    # 内部辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_emails(text: str) -> List[str]:
        """从文本中提取所有邮箱地址（去重，保持顺序）。"""
        if not text:
            return []
        seen = set()
        emails: List[str] = []
        for m in _EMAIL_PATTERN.finditer(text):
            email = m.group(0)
            if email not in seen:
                seen.add(email)
                emails.append(email)
        return emails

    @staticmethod
    def _extract_location_by_regex(text: str) -> str:
        """用正则启发式提取会议地点。"""
        if not text:
            return ""
        # 查找"地点：xxx" / "地点：xxx" / "在xxx会议室" 这类表达
        m = re.search(
            r"(?:地点|地址|位置|在哪|where)\s*[:：]\s*([^\n。，,；;]{2,40})",
            text,
        )
        if m:
            return m.group(1).strip()
        # 回退：查找含地点关键词的短语
        m = re.search(
            r"在\s*([\u4e00-\u9fa5a-zA-Z0-9]{2,15}(?:" +
            "|".join(_LOCATION_KEYWORDS) + r"))",
            text,
        )
        if m:
            return m.group(1).strip()
        return ""


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EmailParser 自测（不依赖 LLM）")
    print("=" * 60)

    parser = EmailParser(llm_client=None)

    sample = (
        "各位好，\n\n"
        "明天下午3点在A会议室开项目周会，请准时参加。\n"
        "会议链接：https://meet.google.com/abc-defg-hij\n"
        "文档：https://docs.google.com/document/d/12345\n\n"
        "请提前准备本周工作总结，记得发送给组长。\n"
        "需要确认下个里程碑的时间节点。\n"
        "别忘了更新 Jira 看板。\n\n"
        "联系人：alice@example.com, bob@example.com\n"
        "时间：2025-08-15 15:00"
    )

    print("\n--- extract_links ---")
    links = parser.extract_links(sample)
    for l in links:
        print(f"  {l}")
    assert len(links) == 2

    print("\n--- extract_dates ---")
    dates = parser.extract_dates(sample)
    for d in dates:
        print(f"  {d}")
    assert len(dates) >= 2

    print("\n--- extract_action_items ---")
    actions = parser.extract_action_items(sample)
    for a in actions:
        print(f"  - {a}")
    assert len(actions) >= 1

    print("\n--- extract_meeting_info (正则回退) ---")
    info = parser.extract_meeting_info(sample)
    print(info)
    assert info["is_meeting"]

    print("\n--- parse_email ---")
    result = parser.parse_email({
        "subject": "项目周会通知",
        "body": sample,
        "from": "boss@company.com",
    })
    import json
    print(json.dumps(result, ensure_ascii=False, indent=2))

    print("\n✅ EmailParser 自测通过")

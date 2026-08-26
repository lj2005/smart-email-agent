"""
GmailTool —— Gmail 工具接口

设计目标：
    作为 Agent 的工具接口，让 Agent 能通过统一的工具协议操作 Gmail
    （读取 / 搜索 / 标记已读）。适配 agents.base_agent.Tool
    的工具描述规范（name / description / execute / get_schema）。

    安全说明：
        工具白名单有意不暴露 send_email / delete / move 等写操作，
        所有发送一律走草稿审批流程（POST /drafts/{id}/send 由用户显式触发），
        避免 LLM 在工具模式下绕过审批直接发信。

职责：
    - 包装 GmailClient，把邮件操作结果格式化为文本
    - 支持 action：read_emails / search_emails / mark_as_read
    - 提供 name / description / get_schema 元信息，供 BaseAgent 工具系统注册

典型用法：
    from external.gmail_client import GmailClient
    from tools.gmail_tool import GmailTool

    client = GmailClient()
    tool = GmailTool(client)

    # Agent 直接调用
    print(tool.execute("read_emails", limit=5))
    print(tool.execute("search_emails", query="is:unread"))

    # 或注册到 BaseAgent 的工具系统
    from agents.base_agent import Tool
    base_tool = Tool(
        name=tool.name,
        description=tool.description,
        func=lambda **kw: tool.execute(kw.pop("action", "read_emails"), **kw),
    )
    agent.add_tool(base_tool)

依赖：
    external.gmail_client.GmailClient
"""

import sys
import json
import logging
from pathlib import Path
from typing import Any, Dict, List

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from external.gmail_client import GmailClient, GmailClientError


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("gmail_tool")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [gmail_tool] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# GmailTool —— Gmail 工具接口
# ----------------------------------------------------------------------------
class GmailTool:
    """
    Gmail 工具：让 Agent 能操作 Gmail 邮件。

    通过包装 GmailClient，把邮件操作结果格式化为文本返回，
    供 Agent（LLM）直接阅读。

    支持的 action：
        - read_emails:    读取邮件列表
        - search_emails:  按查询语法搜索邮件
        - mark_as_read:   标记邮件为已读

    安全约束：
        不暴露 send_email / delete / move 等写操作。所有发送走草稿审批流程，
        由用户在 POST /drafts/{id}/send 显式触发，避免 LLM 自动发信。

    属性：
        gmail_client: 关联的 GmailClient 实例
    """

    def __init__(self, gmail_client: GmailClient):
        """
        初始化 Gmail 工具。

        Args:
            gmail_client: GmailClient 实例
        """
        self.gmail_client = gmail_client
        logger.debug("GmailTool 初始化完成")

    # ------------------------------------------------------------------
    # 工具元信息
    # ------------------------------------------------------------------
    @property
    def name(self) -> str:
        """工具名称。"""
        return "gmail"

    @property
    def description(self) -> str:
        """工具描述。"""
        return "查询和管理Gmail邮件（读取/搜索/标记已读，不含发送）"

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def execute(self, action: str, **kwargs) -> str:
        """
        执行 Gmail 操作，返回格式化的结果文本。

        Args:
            action: 操作类型，支持 read_emails / search_emails /
                    mark_as_read
            **kwargs: 操作参数（见各 action 的说明）

        Returns:
            格式化的结果文本；出错时返回错误信息字符串

        支持的 action：
            read_emails(limit=10, query='', include_body=False,
                        label_ids=None)
            search_emails(query, limit=10, include_body=False)
            mark_as_read(message_id)
        """
        logger.info("执行 Gmail 操作：action=%s, kwargs=%s", action, list(kwargs.keys()))

        try:
            if action == "read_emails":
                return self._do_read_emails(**kwargs)
            elif action == "search_emails":
                return self._do_search_emails(**kwargs)
            elif action == "mark_as_read":
                return self._do_mark_as_read(**kwargs)
            else:
                msg = (
                    f"不支持的操作：{action}"
                    "（支持 read_emails/search_emails/mark_as_read；"
                    "send_email 已禁用，发送请走草稿审批流程）"
                )
                logger.warning(msg)
                return msg
        except GmailClientError as e:
            logger.error("Gmail 操作失败 [%s]：%s", action, e)
            return f"Gmail 操作失败：{e}"
        except Exception as e:
            logger.error("Gmail 操作异常 [%s]：%s", action, e)
            return f"Gmail 操作出错：{e}"

    # ------------------------------------------------------------------
    # 各 action 的具体实现
    # ------------------------------------------------------------------
    def _do_read_emails(self, **kwargs) -> str:
        """读取邮件列表并格式化为文本。"""
        limit = int(kwargs.get("limit", 10))
        query = kwargs.get("query", "")
        include_body = bool(kwargs.get("include_body", False))
        label_ids = kwargs.get("label_ids")

        emails: List[Dict[str, Any]] = self.gmail_client.read_emails(
            limit=limit,
            query=query,
            include_body=include_body,
            label_ids=label_ids,
        )

        if not emails:
            return "未读取到邮件。"

        lines = [f"读取到 {len(emails)} 封邮件："]
        for i, mail in enumerate(emails, 1):
            lines.append(self._format_email_brief(i, mail))
            if include_body:
                body = (mail.get("body") or "").strip()
                if body:
                    # 正文截断，避免过长
                    snippet = body[:200] + ("..." if len(body) > 200 else "")
                    lines.append(f"    正文：{snippet}")

        logger.info("read_emails 完成，返回 %d 封邮件", len(emails))
        return "\n".join(lines)

    def _do_search_emails(self, **kwargs) -> str:
        """按查询语法搜索邮件并格式化为文本。"""
        query = kwargs.get("query")
        if not query:
            return (
                "搜索邮件失败：缺少必要参数 query。"
                "示例：execute('search_emails', query='is:unread from:boss@company.com')"
            )
        limit = int(kwargs.get("limit", 10))
        include_body = bool(kwargs.get("include_body", False))

        emails: List[Dict[str, Any]] = self.gmail_client.read_emails(
            limit=limit,
            query=query,
            include_body=include_body,
        )

        if not emails:
            return f"未搜索到匹配 {query!r} 的邮件。"

        lines = [f"搜索 {query!r} 命中 {len(emails)} 封邮件："]
        for i, mail in enumerate(emails, 1):
            lines.append(self._format_email_brief(i, mail))

        logger.info("search_emails 完成，query=%r, 返回 %d 封", query, len(emails))
        return "\n".join(lines)

    def _do_mark_as_read(self, **kwargs) -> str:
        """标记邮件为已读并格式化为文本。"""
        message_id = kwargs.get("message_id")
        if not message_id:
            return (
                "标记已读失败：缺少必要参数 message_id。"
                "示例：execute('mark_as_read', message_id='xxxxx')"
            )

        self.gmail_client.mark_as_read(message_id)
        logger.info("mark_as_read 完成：%s", message_id)
        return f"邮件 {message_id} 已标记为已读。"

    # ------------------------------------------------------------------
    # 内部辅助：邮件简要格式化
    # ------------------------------------------------------------------
    @staticmethod
    def _format_email_brief(index: int, mail: Dict[str, Any]) -> str:
        """将邮件字典格式化为简要文本行。"""
        subject = mail.get("subject", "(无主题)")
        sender = mail.get("from", "")
        date = mail.get("date", "")
        snippet = (mail.get("snippet") or "").strip()
        if len(snippet) > 80:
            snippet = snippet[:80] + "..."
        unread = " [未读]" if mail.get("is_unread") else ""
        head = f"[{index}] {subject}{unread}  <- {sender}  {date}"
        if snippet:
            head += f"\n    摘要：{snippet}"
        return head

    # ------------------------------------------------------------------
    # 工具描述 schema（供 BaseAgent 工具系统使用）
    # ------------------------------------------------------------------
    def get_schema(self) -> Dict[str, Any]:
        """
        返回工具描述 schema（供 BaseAgent 工具系统使用）。

        Returns:
            {
                "name":        工具名,
                "description": 工具描述,
                "actions":     支持的 action 列表及其参数定义,
            }
        """
        return {
            "name": self.name,
            "description": self.description,
            "actions": {
                "read_emails": {
                    "description": "读取邮件列表",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "limit": {
                                "type": "integer",
                                "description": "最多返回的邮件数量，默认 10",
                            },
                            "query": {
                                "type": "string",
                                "description": "Gmail 搜索语法（可选），如 is:unread",
                            },
                            "include_body": {
                                "type": "boolean",
                                "description": "是否包含完整正文，默认 false",
                            },
                            "label_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "按标签过滤，如 ['INBOX', 'UNREAD']",
                            },
                        },
                    },
                },
                "search_emails": {
                    "description": "按 Gmail 查询语法搜索邮件",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Gmail 搜索语法，如 'is:unread from:boss@company.com'",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "最多返回的邮件数量，默认 10",
                            },
                            "include_body": {
                                "type": "boolean",
                                "description": "是否包含完整正文，默认 false",
                            },
                        },
                        "required": ["query"],
                    },
                },
                "mark_as_read": {
                    "description": "标记邮件为已读",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "message_id": {
                                "type": "string",
                                "description": "邮件 ID",
                            },
                        },
                        "required": ["message_id"],
                    },
                },
            },
        }


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("GmailTool 自测（需要配置好 .env 中的 Gmail）")
    print("=" * 60)

    try:
        client = GmailClient()
        tool = GmailTool(client)

        # 1. 元信息
        print(f"\n工具名：{tool.name}")
        print(f"工具描述：{tool.description}")
        assert tool.name == "gmail"

        # 2. schema
        schema = tool.get_schema()
        print(f"\nschema：{json.dumps(schema, ensure_ascii=False, indent=2)}")
        assert schema["name"] == "gmail"
        assert "read_emails" in schema["actions"]

        # 3. read_emails（需要真实认证）
        print("\n--- execute('read_emails', limit=3) ---")
        result = tool.execute("read_emails", limit=3)
        print(result)

        # 4. 不支持的 action
        print("\n--- execute('unknown_action') ---")
        result = tool.execute("unknown_action")
        print(result)
        assert "不支持" in result

    except Exception as e:
        print(f"\n[错误] {e}")

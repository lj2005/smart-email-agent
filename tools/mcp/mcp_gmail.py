"""
MCPGmailTool —— Gmail 的 MCP（Model Context Protocol）工具适配层。

职责：
    - 将 GmailTool / GmailClient 包装为 MCP 标准格式的工具
    - 提供 MCP 工具定义（name / description / inputSchema）
    - 将 MCP 调用参数解析并转发给底层 GmailTool，返回纯文本结果

MCP 标准：
    工具定义 = {name, description, inputSchema}
    调用执行 = execute(arguments: Dict) -> str（纯文本，供 LLM 理解）

支持的 action：
    - read_emails:    读取邮件列表
    - search_emails:  按查询语法搜索邮件
    - send_email:     发送新邮件
    - mark_as_read:   标记邮件为已读

典型用法：
    from tools.mcp.mcp_gmail import MCPGmailTool

    tool = MCPGmailTool()
    definition = tool.get_tool_definition()   # 获取 MCP 工具定义
    result = tool.execute({                   # 调用 MCP 工具
        "action": "read_emails",
        "max_results": 5,
    })
"""

import sys
import json
import logging
from pathlib import Path
from typing import Any, Dict

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 容错导入：底层依赖缺失时模块仍可被 import，仅在实例化/调用时报清晰错误
try:
    from external.gmail_client import GmailClient, GmailClientError
    from tools.gmail_tool import GmailTool
    _GMAIL_OK = True
except ImportError as _e:
    GmailClient = None  # type: ignore[assignment,misc]
    GmailClientError = Exception  # type: ignore[assignment,misc]
    GmailTool = None  # type: ignore[assignment,misc]
    _GMAIL_OK = False
    _IMPORT_ERROR = _e


# ----------------------------------------------------------------------------
# 日志配置：mcp_gmail 专属 logger
# ----------------------------------------------------------------------------
logger = logging.getLogger("mcp_gmail")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [mcp_gmail] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# MCPGmailTool —— MCP Gmail 工具
# ----------------------------------------------------------------------------
class MCPGmailTool:
    """
    MCP 协议下的 Gmail 邮件工具。

    把 GmailTool（Agent 工具系统）进一步包装为 MCP 标准格式，
    使任何兼容 MCP 的宿主（Agent、IDE、服务端）都能通过统一协议
    调用 Gmail 邮件能力。

    MCP 工具定义字段：
        name:         "gmail"
        description:  Gmail邮件操作，支持读取邮件、搜索邮件、发送邮件、标记已读
        inputSchema:  JSON Schema 风格的参数定义（顶层含 required: ["action"]）

    调用约定：
        execute(arguments: Dict) -> str
          - arguments 必须是一个字典，至少含 action 字段
          - 返回值为纯文本（格式化结果或错误信息），供 LLM 直接理解
    """

    # MCP 工具元信息常量
    NAME = "gmail"
    DESCRIPTION = (
        "Gmail邮件操作，支持读取邮件、搜索邮件、发送邮件、标记已读"
    )

    # 顶层 MCP inputSchema（严格遵循 Model Context Protocol 标准）
    INPUT_SCHEMA: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["read_emails", "search_emails", "send_email", "mark_as_read"],
                "description": "Gmail 操作类型",
            },
            "max_results": {
                "type": "integer",
                "description": "读取/搜索邮件时最多返回的邮件数量（默认 10）",
            },
            "query": {
                "type": "string",
                "description": "Gmail 搜索语法，如 'is:unread from:boss@company.com'",
            },
            "label_name": {
                "type": "string",
                "description": "按标签名过滤邮件（如 INBOX / UNREAD）",
            },
            "to": {
                "type": "string",
                "description": "收件人（多个用逗号分隔），发送邮件时使用",
            },
            "subject": {
                "type": "string",
                "description": "邮件主题，发送邮件时使用",
            },
            "body": {
                "type": "string",
                "description": "邮件正文，发送邮件时使用",
            },
            "cc": {
                "type": "string",
                "description": "抄送（可选），发送邮件时使用",
            },
            "bcc": {
                "type": "string",
                "description": "密送（可选），发送邮件时使用",
            },
            "message_id": {
                "type": "string",
                "description": "邮件 ID，标记已读时使用",
            },
        },
        "required": ["action"],
    }

    def __init__(self, gmail_client=None):
        """
        初始化 MCP Gmail 工具。

        Args:
            gmail_client: 可选，外部传入的 GmailClient 实例。
                          若为 None，则内部自动创建（使用默认 .env 配置）。

        Raises:
            ImportError: 底层 Gmail 依赖缺失且未传入 gmail_client 时抛出
        """
        if gmail_client is not None:
            # 外部传入 client → 直接包装
            self.gmail_client = gmail_client
            if GmailTool is not None:
                self._gmail_tool = GmailTool(gmail_client)
            else:
                self._gmail_tool = None
        else:
            # 内部自动创建
            if not _GMAIL_OK:
                raise ImportError(
                    "Gmail 依赖缺失，无法自动创建 GmailClient："
                    f"{_IMPORT_ERROR}\n请安装依赖或显式传入 gmail_client。"
                )
            logger.debug("自动创建 GmailClient 实例 ...")
            self.gmail_client = GmailClient()
            self._gmail_tool = GmailTool(self.gmail_client)

        logger.info("MCPGmailTool 初始化完成，name=%s", self.NAME)

    # ------------------------------------------------------------------
    # MCP 工具定义
    # ------------------------------------------------------------------
    def get_tool_definition(self) -> Dict[str, Any]:
        """
        返回 MCP 标准工具定义。

        严格遵循 Model Context Protocol 标准的顶层结构：
            {
                "name":        str,
                "description": str,
                "inputSchema": {type: "object", properties: {...}, required: [...]}
            }

        Returns:
            MCP 工具定义字典
        """
        return {
            "name": self.NAME,
            "description": self.DESCRIPTION,
            "inputSchema": self.INPUT_SCHEMA,
        }

    # ------------------------------------------------------------------
    # MCP 执行入口
    # ------------------------------------------------------------------
    def execute(self, arguments: Dict[str, Any]) -> str:
        """
        执行 MCP 调用，返回纯文本结果。

        异常处理策略：
            - 所有异常（参数错误 / 客户端错误 / 运行时异常）均被捕获并
              转换为人类可读的错误文本返回，保证 LLM 始终得到可消费的
              字符串输出，而不是抛出异常中断上层流程。

        Args:
            arguments: MCP 调用参数字典，至少含 "action" 字段

        Returns:
            格式化的纯文本结果（成功）或错误提示文本（失败）
        """
        # 0. 安全获取 keys（arguments 可能不是 dict）
        if isinstance(arguments, dict):
            _safe_keys = list(arguments.keys())
        else:
            _safe_keys = []
        logger.info("MCP 调用 gmail：arguments keys=%s", _safe_keys)

        # 1. 基础参数校验
        try:
            if not isinstance(arguments, dict):
                msg = f"参数类型错误：arguments 必须是 dict，收到 {type(arguments).__name__}"
                logger.warning(msg)
                return msg

            action = arguments.get("action")
            if not action:
                msg = (
                    "缺少必填参数：action"
                    "（必须为 read_emails / search_emails / send_email / mark_as_read 之一）"
                )
                logger.warning(msg)
                return msg

            # 处理 MCP 参数 → GmailTool 参数的字段名映射：
            #   MCP 的 max_results → GmailTool 的 limit（read/search 共用）
            #   MCP 的 label_name → GmailTool 的 label_ids（转为单元素数组）
            raw_kwargs = {k: v for k, v in arguments.items() if k != "action"}
            kwargs: Dict[str, Any] = {}
            for k, v in raw_kwargs.items():
                if k == "max_results":
                    kwargs["limit"] = v
                elif k == "label_name":
                    if v:
                        kwargs["label_ids"] = [v]
                else:
                    kwargs[k] = v

        except Exception as e:
            msg = f"参数解析异常：{e}"
            logger.error(msg)
            return msg

        # 2. 校验底层工具是否可用
        if self._gmail_tool is None:
            msg = (
                "Gmail 工具不可用：GmailTool 依赖未正确加载。"
                "请确认 external.gmail_client / tools.gmail_tool 可导入。"
            )
            logger.error(msg)
            return msg

        # 3. 转发调用
        try:
            result = self._gmail_tool.execute(action, **kwargs)
            logger.debug("gmail 调用完成，结果长度=%d", len(result))
            return result
        except GmailClientError as e:
            msg = f"Gmail API 调用失败：{e}"
            logger.error(msg)
            return msg
        except Exception as e:
            msg = f"Gmail 工具执行异常：{e}"
            logger.exception(msg)
            return msg


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("MCPGmailTool 自测（MCP 协议适配层）")
    print("=" * 60)

    # --- 测试 1：get_tool_definition 格式校验 ---
    print("\n[1/4] 校验 MCP 工具定义格式 ...")
    try:
        definition_static = {
            "name": MCPGmailTool.NAME,
            "description": MCPGmailTool.DESCRIPTION,
            "inputSchema": MCPGmailTool.INPUT_SCHEMA,
        }
        print(f"  name        = {definition_static['name']}")
        print(f"  description = {definition_static['description'][:40]}...")
        print(f"  inputSchema top-level keys = {list(definition_static['inputSchema'].keys())}")

        # MCP 标准三字段校验
        assert "name" in definition_static, "MCP 定义缺少 name 字段"
        assert "description" in definition_static, "MCP 定义缺少 description 字段"
        assert "inputSchema" in definition_static, "MCP 定义缺少 inputSchema 字段"
        assert "required" in definition_static["inputSchema"], "inputSchema 缺少 required"
        assert "action" in definition_static["inputSchema"]["required"], "required 中无 action"

        # 校验 action enum
        action_enum = definition_static["inputSchema"]["properties"]["action"]["enum"]
        assert set(action_enum) == {"read_emails", "search_emails", "send_email", "mark_as_read"}
        print("  ✓ MCP 工具定义格式正确，action enum 完整")
    except AssertionError as e:
        print(f"  ✗ 校验失败：{e}")
        sys.exit(1)

    # --- 测试 2：依赖可用性提示 ---
    print("\n[2/4] 依赖可用性检查 ...")
    if _GMAIL_OK:
        print("  底层 Gmail 依赖可用 ✓")
    else:
        print(f"  底层依赖不可用（{_IMPORT_ERROR}），跳过后续依赖相关测试")
        print("  但模块导入和 MCP 定义结构校验通过 ✓")

    # --- 测试 3：execute 参数校验分支（不依赖真实 client） ---
    print("\n[3/4] execute 参数校验分支测试 ...")
    try:
        # 手工构造未初始化实例，仅用于测试参数校验逻辑
        tool = MCPGmailTool.__new__(MCPGmailTool)
        tool._gmail_tool = None

        # 传入空 dict
        out = tool.execute({})
        print(f"  execute({{}}) => {out!r}")
        assert "缺少必填参数" in out or "action" in out

        # 传入非 dict
        out2 = tool.execute("not_a_dict")  # type: ignore[arg-type]
        print(f"  execute('not_a_dict') => {out2!r}")
        assert "参数类型错误" in out2

        # 传入 action，但底层工具为空 → 应该返回工具不可用提示
        out3 = tool.execute({"action": "read_emails"})
        print(f"  execute({{action:read_emails}}) 无底层工具 => {out3[:60]!r}...")
        assert "不可用" in out3 or "未正确加载" in out3

        print("  ✓ 参数校验分支正确")
    except Exception as e:
        print(f"  （非阻塞）参数校验测试异常：{e}")

    # --- 测试 4：JSON 序列化工具定义 ---
    print("\n[4/4] MCP 定义 JSON 序列化 ...")
    try:
        definition_json = json.dumps(
            {
                "name": MCPGmailTool.NAME,
                "description": MCPGmailTool.DESCRIPTION,
                "inputSchema": MCPGmailTool.INPUT_SCHEMA,
            },
            ensure_ascii=False,
            indent=2,
        )
        print(f"  JSON 长度 = {len(definition_json)} 字符")
        parsed = json.loads(definition_json)
        assert parsed["name"] == MCPGmailTool.NAME
        # 校验字段映射参数都在 schema 里
        props = parsed["inputSchema"]["properties"]
        for key in ("action", "max_results", "query", "label_name",
                    "to", "subject", "body", "cc", "bcc", "message_id"):
            assert key in props, f"inputSchema 缺少字段 {key}"
        print("  ✓ JSON 序列化/反序列化通过，所有 MCP 参数齐全")
    except Exception as e:
        print(f"  ✗ JSON 序列化失败：{e}")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("MCPGmailTool 自测完成 ✓")
    print("=" * 60)

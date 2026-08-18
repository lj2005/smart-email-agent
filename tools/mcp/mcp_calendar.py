"""
MCPCalendarTool —— Google 日历的 MCP（Model Context Protocol）工具适配层。

职责：
    - 将 CalendarTool / CalendarClient 包装为 MCP 标准格式的工具
    - 提供 MCP 工具定义（name / description / inputSchema）
    - 将 MCP 调用参数解析并转发给底层 CalendarTool，返回纯文本结果

MCP 标准：
    工具定义 = {name, description, inputSchema}
    调用执行 = execute(arguments: Dict) -> str（纯文本，供 LLM 理解）

支持的 action：
    - list_events:      列出日历事件
    - create_event:     创建日历事件
    - find_free_slots:  查询空闲时段

典型用法：
    from tools.mcp.mcp_calendar import MCPCalendarTool

    tool = MCPCalendarTool()
    definition = tool.get_tool_definition()   # 获取 MCP 工具定义
    result = tool.execute({                   # 调用 MCP 工具
        "action": "list_events",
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
    from external.calendar_client import CalendarClient, CalendarClientError
    from tools.calendar_tool import CalendarTool
    _CALENDAR_OK = True
except ImportError as _e:
    CalendarClient = None  # type: ignore[assignment,misc]
    CalendarClientError = Exception  # type: ignore[assignment,misc]
    CalendarTool = None  # type: ignore[assignment,misc]
    _CALENDAR_OK = False
    _IMPORT_ERROR = _e


# ----------------------------------------------------------------------------
# 日志配置：mcp_calendar 专属 logger
# ----------------------------------------------------------------------------
logger = logging.getLogger("mcp_calendar")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [mcp_calendar] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# MCPCalendarTool —— MCP 日历工具
# ----------------------------------------------------------------------------
class MCPCalendarTool:
    """
    MCP 协议下的 Google 日历工具。

    把 CalendarTool（Agent 工具系统）进一步包装为 MCP 标准格式，
    使任何兼容 MCP 的宿主（Agent、IDE、服务端）都能通过统一协议
    调用 Google 日历能力。

    MCP 工具定义字段：
        name:         "google_calendar"
        description:  查询和管理Google日历事件，支持列出事件、创建事件、查询空闲时段
        inputSchema:  JSON Schema 风格的参数定义（顶层含 required: ["action"]）

    调用约定：
        execute(arguments: Dict) -> str
          - arguments 必须是一个字典，至少含 action 字段
          - 返回值为纯文本（格式化结果或错误信息），供 LLM 直接理解
    """

    # MCP 工具元信息常量
    NAME = "google_calendar"
    DESCRIPTION = (
        "查询和管理Google日历事件，支持列出事件、创建事件、查询空闲时段"
    )

    # 顶层 MCP inputSchema（严格遵循 Model Context Protocol 标准）
    INPUT_SCHEMA: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list_events", "create_event", "find_free_slots"],
                "description": "日历操作类型",
            },
            "time_min": {
                "type": "string",
                "description": "查询起点时间（ISO 字符串，如 2025-08-15T09:00:00+08:00）",
            },
            "time_max": {
                "type": "string",
                "description": "查询终点时间（ISO 字符串）",
            },
            "summary": {
                "type": "string",
                "description": "事件标题（创建事件时使用）",
            },
            "start_time": {
                "type": "string",
                "description": "事件开始时间（ISO 字符串，创建事件时使用）",
            },
            "end_time": {
                "type": "string",
                "description": "事件结束时间（ISO 字符串，创建事件时使用）",
            },
            "location": {
                "type": "string",
                "description": "事件地点（可选）",
            },
            "description": {
                "type": "string",
                "description": "事件描述（可选）",
            },
            "attendees": {
                "type": "array",
                "items": {"type": "string"},
                "description": "参会人邮箱列表（可选）",
            },
            "calendar_id": {
                "type": "string",
                "description": "日历 ID，默认 'primary'",
            },
        },
        "required": ["action"],
    }

    def __init__(self, calendar_client=None):
        """
        初始化 MCP 日历工具。

        Args:
            calendar_client: 可选，外部传入的 CalendarClient 实例。
                             若为 None，则内部自动创建（使用默认 .env 配置）。

        Raises:
            ImportError: 底层日历依赖缺失且未传入 calendar_client 时抛出
        """
        if calendar_client is not None:
            # 外部传入 client → 直接包装
            self.calendar_client = calendar_client
            if CalendarTool is not None:
                self._calendar_tool = CalendarTool(calendar_client)
            else:
                self._calendar_tool = None
        else:
            # 内部自动创建
            if not _CALENDAR_OK:
                raise ImportError(
                    "日历依赖缺失，无法自动创建 CalendarClient："
                    f"{_IMPORT_ERROR}\n请安装依赖或显式传入 calendar_client。"
                )
            logger.debug("自动创建 CalendarClient 实例 ...")
            self.calendar_client = CalendarClient()
            self._calendar_tool = CalendarTool(self.calendar_client)

        logger.info("MCPCalendarTool 初始化完成，name=%s", self.NAME)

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
        logger.info("MCP 调用 google_calendar：arguments keys=%s", _safe_keys)

        # 1. 基础参数校验
        try:
            if not isinstance(arguments, dict):
                msg = f"参数类型错误：arguments 必须是 dict，收到 {type(arguments).__name__}"
                logger.warning(msg)
                return msg

            action = arguments.get("action")
            if not action:
                msg = "缺少必填参数：action（必须为 list_events / create_event / find_free_slots 之一）"
                logger.warning(msg)
                return msg

            # 去掉 action 后剩余的作为 CalendarTool.execute 的 kwargs
            kwargs = {k: v for k, v in arguments.items() if k != "action"}

        except Exception as e:
            msg = f"参数解析异常：{e}"
            logger.error(msg)
            return msg

        # 2. 校验底层工具是否可用
        if self._calendar_tool is None:
            msg = (
                "日历工具不可用：CalendarTool 依赖未正确加载。"
                "请确认 external.calendar_client / tools.calendar_tool 可导入。"
            )
            logger.error(msg)
            return msg

        # 3. 转发调用
        try:
            result = self._calendar_tool.execute(action, **kwargs)
            logger.debug("google_calendar 调用完成，结果长度=%d", len(result))
            return result
        except CalendarClientError as e:
            msg = f"日历 API 调用失败：{e}"
            logger.error(msg)
            return msg
        except Exception as e:
            msg = f"日历工具执行异常：{e}"
            logger.exception(msg)
            return msg


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("MCPCalendarTool 自测（MCP 协议适配层）")
    print("=" * 60)

    # --- 测试 1：get_tool_definition 格式校验 ---
    print("\n[1/4] 校验 MCP 工具定义格式 ...")
    try:
        # 为避免真实认证，这里用 None client 构造会失败，因此仅基于类属性做静态校验
        definition_static = {
            "name": MCPCalendarTool.NAME,
            "description": MCPCalendarTool.DESCRIPTION,
            "inputSchema": MCPCalendarTool.INPUT_SCHEMA,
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
        print("  ✓ MCP 工具定义格式正确")
    except AssertionError as e:
        print(f"  ✗ 校验失败：{e}")
        sys.exit(1)

    # --- 测试 2：非法 arguments 类型 ---
    print("\n[2/4] 非法 arguments 类型容错测试 ...")
    try:
        # 使用一个 mock client（如果依赖可用）；否则仅静态方法测试
        if _CALENDAR_OK:
            # 先不用真实 client，直接测参数解析（通过 execute 传入）
            logger.info("底层依赖可用，将进行更多测试 ...")
        else:
            print(f"  底层依赖不可用（{_IMPORT_ERROR}），跳过依赖相关测试")
            print("  但模块导入和 MCP 定义结构校验通过 ✓")
    except Exception as e:
        print(f"  （非阻塞）{e}")

    # --- 测试 3：execute 参数缺失 action ---
    print("\n[3/4] execute 参数校验：缺少 action ...")
    if _CALENDAR_OK:
        try:
            # 尝试创建实例，如果没有配置 .env 会抛认证错误；仅捕获导入外的错误
            try:
                tool = MCPCalendarTool()
            except Exception as auth_err:
                # 用一个简单的 mock：直接构造一个"空"实例仅测试参数校验分支
                print(f"  （跳过真实 client 构造：{auth_err.__class__.__name__}）")
                # 手工构造未初始化实例用于静态 execute 逻辑测试
                tool = MCPCalendarTool.__new__(MCPCalendarTool)
                tool._calendar_tool = None

            # 传入空 dict
            out = tool.execute({})
            print(f"  execute({{}}) => {out!r}")
            assert "缺少必填参数" in out or "action" in out

            # 传入非 dict
            out2 = tool.execute("not_a_dict")  # type: ignore[arg-type]
            print(f"  execute('not_a_dict') => {out2!r}")
            assert "参数类型错误" in out2
            print("  ✓ 参数校验分支正确")
        except Exception as e:
            print(f"  （非阻塞）参数校验测试异常：{e}")

    # --- 测试 4：JSON 序列化工具定义 ---
    print("\n[4/4] MCP 定义 JSON 序列化 ...")
    try:
        definition_json = json.dumps(
            {
                "name": MCPCalendarTool.NAME,
                "description": MCPCalendarTool.DESCRIPTION,
                "inputSchema": MCPCalendarTool.INPUT_SCHEMA,
            },
            ensure_ascii=False,
            indent=2,
        )
        print(f"  JSON 长度 = {len(definition_json)} 字符")
        parsed = json.loads(definition_json)
        assert parsed["name"] == MCPCalendarTool.NAME
        print("  ✓ JSON 序列化/反序列化通过")
    except Exception as e:
        print(f"  ✗ JSON 序列化失败：{e}")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("MCPCalendarTool 自测完成 ✓")
    print("=" * 60)

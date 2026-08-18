"""
MCPManager —— MCP（Model Context Protocol）工具统一管理器。

职责：
    - 统一注册、注销、列举、查询、调用所有 MCP 工具
    - 默认自动注册 MCPCalendarTool（google_calendar）与 MCPGmailTool（gmail）
    - 支持闭包形式的自定义工具注册（register_custom）

MCP 工具约定（register_tool 注册的工具必须满足）：
    - tool.get_tool_definition() -> Dict  返回 {name, description, inputSchema}
    - tool.execute(arguments: Dict) -> str  执行并返回纯文本结果

典型用法：
    from tools.mcp.mcp_manager import MCPManager

    mgr = MCPManager()                          # 默认注册 calendar + gmail
    tools = mgr.list_tools()                    # 获取全部 MCP 定义
    result = mgr.call_tool("gmail", {           # 调用指定工具
        "action": "read_emails",
        "max_results": 3,
    })
    mgr.register_custom(                        # 注册自定义闭包工具
        name="echo",
        description="回显输入的文本",
        schema={"type": "object", "properties": {"text": {"type": "string"}}},
        execute_fn=lambda args: f"echo: {args.get('text', '')}",
    )
"""

import sys
import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 容错导入：MCPCalendarTool / MCPGmailTool 导入失败时，
# auto_register_default=True 会在运行期给出清晰错误，不影响模块被 import
try:
    from tools.mcp.mcp_calendar import MCPCalendarTool
    _MCP_CALENDAR_OK = True
except ImportError as _e_cal:
    MCPCalendarTool = None  # type: ignore[assignment,misc]
    _MCP_CALENDAR_OK = False
    _IMPORT_ERROR_CAL = _e_cal

try:
    from tools.mcp.mcp_gmail import MCPGmailTool
    _MCP_GMAIL_OK = True
except ImportError as _e_gm:
    MCPGmailTool = None  # type: ignore[assignment,misc]
    _MCP_GMAIL_OK = False
    _IMPORT_ERROR_GM = _e_gm


# ----------------------------------------------------------------------------
# 日志配置：mcp_manager 专属 logger
# ----------------------------------------------------------------------------
logger = logging.getLogger("mcp_manager")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [mcp_manager] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# _CustomMCPTool —— register_custom 使用的内部闭包包装类
# ----------------------------------------------------------------------------
class _CustomMCPTool:
    """
    register_custom 内部使用：把闭包 execute_fn 包装成符合 MCP 工具协议的对象。

    满足：
        get_tool_definition() -> {name, description, inputSchema}
        execute(arguments: Dict) -> str
    """

    def __init__(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        execute_fn: Callable[[Dict[str, Any]], str],
    ):
        self._name = name
        self._description = description
        self._input_schema = input_schema
        self._execute_fn = execute_fn

    def get_tool_definition(self) -> Dict[str, Any]:
        return {
            "name": self._name,
            "description": self._description,
            "inputSchema": self._input_schema,
        }

    def execute(self, arguments: Dict[str, Any]) -> str:
        try:
            result = self._execute_fn(arguments or {})
            # 兼容返回非 str 的情况：强制转字符串
            if not isinstance(result, str):
                result = str(result)
            return result
        except Exception as e:
            logger.exception("自定义工具 %s 执行异常", self._name)
            return f"自定义工具 {self._name!r} 执行异常：{e}"


# ----------------------------------------------------------------------------
# MCPManager —— MCP 工具统一管理器
# ----------------------------------------------------------------------------
class MCPManager:
    """
    MCP 工具统一管理器。

    维护一个 name -> tool 的字典，提供：
        注册（register_tool / register_custom）
        注销（unregister_tool）
        列举（list_tools）
        查询（get_tool / has_tool）
        调用（call_tool）

    默认行为：
        __init__(auto_register_default=True) 时，将尝试自动注册
        MCPCalendarTool（google_calendar）和 MCPGmailTool（gmail）。
        若底层依赖缺失导致无法创建实例，会记录 warning 日志并跳过，
        不会抛出异常中断初始化。
    """

    def __init__(self, auto_register_default: bool = True):
        """
        初始化 MCP 工具管理器。

        Args:
            auto_register_default: 是否自动注册默认工具
                                   （MCPCalendarTool + MCPGmailTool）。
        """
        # 工具注册表：name -> tool 对象
        self._tools: Dict[str, Any] = {}
        logger.debug("MCPManager 初始化，auto_register_default=%s", auto_register_default)

        if auto_register_default:
            self._register_default_tools()

        logger.info("MCPManager 初始化完成，已注册工具：%s", list(self._tools.keys()))

    # ------------------------------------------------------------------
    # 默认工具自动注册
    # ------------------------------------------------------------------
    def _register_default_tools(self) -> None:
        """
        自动注册默认 MCP 工具（google_calendar + gmail）。

        容错策略：任何一个工具注册失败仅记录 warning 并跳过，
        保证管理器本身始终可用。
        """
        # 1) google_calendar
        if _MCP_CALENDAR_OK and MCPCalendarTool is not None:
            try:
                calendar_tool = MCPCalendarTool()
                self.register_tool(calendar_tool)
                logger.debug("默认工具 google_calendar 注册成功")
            except ImportError as e:
                logger.warning(
                    "跳过默认工具 google_calendar 注册（依赖缺失）：%s", e
                )
            except Exception as e:
                logger.warning(
                    "跳过默认工具 google_calendar 注册（初始化失败）：%s", e
                )
        else:
            logger.warning(
                "跳过默认工具 google_calendar 注册：MCPCalendarTool 导入失败"
                "（%s）", _IMPORT_ERROR_CAL if not _MCP_CALENDAR_OK else "未知"
            )

        # 2) gmail
        if _MCP_GMAIL_OK and MCPGmailTool is not None:
            try:
                gmail_tool = MCPGmailTool()
                self.register_tool(gmail_tool)
                logger.debug("默认工具 gmail 注册成功")
            except ImportError as e:
                logger.warning(
                    "跳过默认工具 gmail 注册（依赖缺失）：%s", e
                )
            except Exception as e:
                logger.warning(
                    "跳过默认工具 gmail 注册（初始化失败）：%s", e
                )
        else:
            logger.warning(
                "跳过默认工具 gmail 注册：MCPGmailTool 导入失败"
                "（%s）", _IMPORT_ERROR_GM if not _MCP_GMAIL_OK else "未知"
            )

    # ------------------------------------------------------------------
    # 注册 / 注销
    # ------------------------------------------------------------------
    def register_tool(self, tool) -> None:
        """
        注册一个 MCP 工具对象。

        要求 tool 必须实现：
            - get_tool_definition() -> Dict  （返回含 name 字段的 MCP 定义）
            - execute(arguments: Dict) -> str  （执行函数）

        Args:
            tool: 符合 MCP 工具协议的对象

        Raises:
            ValueError: tool 不满足协议要求，或同名工具已注册且未先注销
        """
        # 1. 协议校验：get_tool_definition
        get_def = getattr(tool, "get_tool_definition", None)
        if not callable(get_def):
            raise ValueError(
                "register_tool 失败：tool 必须实现 get_tool_definition() 方法"
            )

        definition = get_def()
        if not isinstance(definition, dict):
            raise ValueError(
                "register_tool 失败：get_tool_definition() 必须返回 dict"
            )

        name = definition.get("name")
        if not name or not isinstance(name, str):
            raise ValueError(
                "register_tool 失败：get_tool_definition() 返回值必须含非空字符串 'name' 字段"
            )

        # 2. 协议校验：execute
        execute_fn = getattr(tool, "execute", None)
        if not callable(execute_fn):
            raise ValueError(
                f"register_tool 失败：工具 {name!r} 必须实现 execute(arguments: Dict) 方法"
            )

        # 3. 重复注册检查
        if name in self._tools:
            raise ValueError(
                f"register_tool 失败：工具 {name!r} 已存在，"
                "请先 unregister_tool(name) 再注册"
            )

        # 4. 注册
        self._tools[name] = tool
        logger.info("已注册 MCP 工具：%s", name)

    def register_custom(
        self,
        name: str,
        description: str,
        schema: Dict[str, Any],
        execute_fn: Callable[[Dict[str, Any]], str],
    ) -> None:
        """
        以闭包形式注册自定义 MCP 工具。

        无需编写类，直接传入：
            - name        工具名（唯一）
            - description 工具描述
            - schema      inputSchema（JSON Schema 风格）
            - execute_fn  执行函数：arguments: Dict -> str

        内部会把这些包装为 _CustomMCPTool，再走 register_tool 的统一校验。

        Args:
            name:        工具名（唯一，不可与已注册工具重名）
            description: 工具描述文本
            schema:      MCP inputSchema（至少是 {"type": "object", ...}）
            execute_fn:  执行函数，入参为 dict，返回 str

        Raises:
            ValueError: 参数无效或 name 已注册
        """
        if not name or not isinstance(name, str):
            raise ValueError("register_custom 失败：name 必须是非空字符串")
        if not isinstance(description, str):
            raise ValueError("register_custom 失败：description 必须是字符串")
        if not isinstance(schema, dict):
            raise ValueError("register_custom 失败：schema 必须是 dict（JSON Schema）")
        if not callable(execute_fn):
            raise ValueError("register_custom 失败：execute_fn 必须是可调用对象")

        wrapped = _CustomMCPTool(
            name=name,
            description=description,
            input_schema=schema,
            execute_fn=execute_fn,
        )
        self.register_tool(wrapped)
        logger.debug("自定义 MCP 工具已注册：%s", name)

    def unregister_tool(self, name: str) -> bool:
        """
        注销指定名称的 MCP 工具。

        Args:
            name: 工具名

        Returns:
            True  成功注销
            False 工具不存在（无需注销）
        """
        if name in self._tools:
            del self._tools[name]
            logger.info("已注销 MCP 工具：%s", name)
            return True
        logger.warning("unregister_tool：工具 %r 不存在，忽略", name)
        return False

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def has_tool(self, name: str) -> bool:
        """查询是否已注册指定名称的工具。"""
        return name in self._tools

    def get_tool(self, name: str):
        """
        获取指定名称的工具实例。

        Args:
            name: 工具名

        Returns:
            工具实例；若不存在返回 None
        """
        return self._tools.get(name)

    def list_tools(self) -> List[Dict[str, Any]]:
        """
        返回所有已注册工具的 MCP 定义列表。

        每个元素为严格的 MCP 标准格式：
            {
                "name":        str,
                "description": str,
                "inputSchema": {...}
            }

        Returns:
            MCP 工具定义列表（可直接用于 MCP host 的 tools/list 应答）
        """
        result: List[Dict[str, Any]] = []
        for name, tool in self._tools.items():
            try:
                definition = tool.get_tool_definition()
                # 基本完整性校验，防止自定义工具返回不规范结构
                if (
                    isinstance(definition, dict)
                    and "name" in definition
                    and "description" in definition
                    and "inputSchema" in definition
                ):
                    result.append(definition)
                else:
                    logger.warning(
                        "工具 %s 的 get_tool_definition() 返回值不符合 MCP 标准，跳过",
                        name,
                    )
            except Exception as e:
                logger.exception(
                    "获取工具 %s 的 MCP 定义时异常，跳过：%s", name, e
                )
        logger.debug("list_tools：共 %d 个工具", len(result))
        return result

    # ------------------------------------------------------------------
    # 调用
    # ------------------------------------------------------------------
    def call_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        """
        调用指定的 MCP 工具。

        异常处理策略：
            - 不存在工具 → 返回错误文本（不抛异常）
            - 工具执行任何异常 → 捕获并转换为错误文本返回
            保证 LLM 调用时始终得到可消费的字符串。

        Args:
            name:      已注册的工具名
            arguments: 传递给工具 execute 的参数字典

        Returns:
            工具执行结果（纯文本）或错误提示文本
        """
        # 0. 先安全处理 arguments 类型，避免日志行访问 .keys() 崩溃
        if arguments is None:
            safe_args: Dict[str, Any] = {}
        elif isinstance(arguments, dict):
            safe_args = arguments
        else:
            safe_args = {}
        logger.info("call_tool：name=%s, arguments keys=%s", name, list(safe_args.keys()))

        # 1. 工具存在性检查
        tool = self._tools.get(name)
        if tool is None:
            available = ", ".join(sorted(self._tools.keys())) or "(空)"
            msg = (
                f"调用失败：未找到 MCP 工具 {name!r}。"
                f"当前已注册工具：[{available}]"
            )
            logger.warning(msg)
            return msg

        # 2. 统一 arguments 类型
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            msg = (
                f"调用失败：arguments 必须是 dict，收到 {type(arguments).__name__}"
            )
            logger.warning(msg)
            return msg

        # 3. 调用工具
        try:
            result = tool.execute(arguments)
            if not isinstance(result, str):
                logger.warning(
                    "工具 %s 的 execute 返回值非 str（%s），已强制转换",
                    name, type(result).__name__,
                )
                result = str(result)
            logger.debug(
                "call_tool %s 完成，结果长度=%d", name, len(result)
            )
            return result
        except Exception as e:
            msg = f"工具 {name!r} 执行异常：{e}"
            logger.exception(msg)
            return msg


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("MCPManager 自测（MCP 工具统一管理器）")
    print("=" * 60)

    # --- 测试 1：基础空管理器（关闭默认注册，避免依赖问题） ---
    print("\n[1/7] 空管理器基础操作 ...")
    mgr = MCPManager(auto_register_default=False)
    assert mgr.list_tools() == [], "空管理器 list_tools 应返回 []"
    assert mgr.has_tool("foo") is False
    assert mgr.get_tool("foo") is None
    assert mgr.unregister_tool("foo") is False
    # 调用不存在工具
    out = mgr.call_tool("no_such", {})
    print(f"  call_tool('no_such', {{}}) => {out[:60]}...")
    assert "未找到 MCP 工具" in out
    print("  ✓ 空管理器基础操作通过")

    # --- 测试 2：register_custom 自定义工具 ---
    print("\n[2/7] register_custom 自定义工具 ...")
    mgr.register_custom(
        name="echo",
        description="回显输入的文本",
        schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": [],
        },
        execute_fn=lambda args: f"ECHO: {args.get('text', '(空)')}",
    )
    assert mgr.has_tool("echo") is True
    tools_list = mgr.list_tools()
    assert len(tools_list) == 1
    assert tools_list[0]["name"] == "echo"
    print(f"  list_tools => {[t['name'] for t in tools_list]}")
    # 调用
    out = mgr.call_tool("echo", {"text": "hello mcp"})
    print(f"  call_tool('echo', {{text:'hello mcp'}}) => {out!r}")
    assert out == "ECHO: hello mcp"
    print("  ✓ 自定义工具注册/调用通过")

    # --- 测试 3：register_tool 自定义对象 ---
    print("\n[3/7] register_tool 对象协议校验 ...")

    class _DummyOK:
        def get_tool_definition(self):
            return {
                "name": "dummy_ok",
                "description": "模拟正常工具",
                "inputSchema": {"type": "object", "properties": {}},
            }

        def execute(self, args):
            return f"dummy: args={sorted(args.keys())}"

    mgr.register_tool(_DummyOK())
    assert mgr.has_tool("dummy_ok")
    out = mgr.call_tool("dummy_ok", {"a": 1, "b": 2})
    print(f"  call_tool('dummy_ok') => {out!r}")
    assert "dummy:" in out
    print("  ✓ 对象协议注册通过")

    # --- 测试 4：协议校验失败的 register_tool ---
    print("\n[4/7] register_tool 异常分支 ...")

    # 无 get_tool_definition
    try:
        mgr.register_tool(object())
        assert False, "应该抛出 ValueError"
    except ValueError as e:
        print(f"  无 get_tool_definition => ValueError: {e}")

    # 无 execute
    class _NoExecute:
        def get_tool_definition(self):
            return {"name": "bad", "description": "", "inputSchema": {}}

    try:
        mgr.register_tool(_NoExecute())
        assert False, "应该抛出 ValueError"
    except ValueError as e:
        print(f"  无 execute => ValueError: {e}")

    # 同名重复
    try:
        mgr.register_custom(
            name="echo", description="x", schema={},
            execute_fn=lambda a: "",
        )
        assert False, "应该抛出 ValueError"
    except ValueError as e:
        print(f"  同名重复 => ValueError: {e}")
    print("  ✓ 协议/重名校验分支正确")

    # --- 测试 5：unregister_tool ---
    print("\n[5/7] unregister_tool 注销测试 ...")
    before = len(mgr.list_tools())
    ok = mgr.unregister_tool("dummy_ok")
    after = len(mgr.list_tools())
    assert ok is True and after == before - 1
    ok2 = mgr.unregister_tool("dummy_ok")
    assert ok2 is False
    print(f"  注销 dummy_ok 前={before} 后={after}，二次注销={ok2}")
    print("  ✓ 注销功能正确")

    # --- 测试 6：自定义工具异常捕获 ---
    print("\n[6/7] 自定义工具异常捕获 ...")
    mgr.register_custom(
        name="buggy",
        description="会抛异常的工具",
        schema={"type": "object", "properties": {}},
        execute_fn=lambda args: (_ for _ in ()).throw(RuntimeError("boom")),  # type: ignore[func-returns-value]
    )
    out = mgr.call_tool("buggy", {})
    print(f"  call_tool('buggy') => {out!r}")
    assert "执行异常" in out and "boom" in out
    # 非 dict arguments
    out_bad_args = mgr.call_tool("echo", "not a dict")  # type: ignore[arg-type]
    print(f"  call_tool 非 dict arguments => {out_bad_args!r}")
    assert "arguments 必须是 dict" in out_bad_args
    # None arguments
    out_none = mgr.call_tool("echo", None)  # type: ignore[arg-type]
    print(f"  call_tool arguments=None => {out_none!r}")
    assert out_none == "ECHO: (空)"
    print("  ✓ 异常捕获与容错正确")

    # --- 测试 7：JSON 序列化 list_tools ---
    print("\n[7/7] list_tools JSON 序列化 ...")
    definition_list = mgr.list_tools()
    try:
        j = json.dumps(definition_list, ensure_ascii=False, indent=2)
        parsed = json.loads(j)
        assert isinstance(parsed, list) and len(parsed) >= 2  # echo + buggy
        for item in parsed:
            assert "name" in item and "description" in item and "inputSchema" in item
        print(f"  JSON 长度 = {len(j)}，包含 {len(parsed)} 个工具定义")
        print("  ✓ list_tools 可被 JSON 序列化且符合 MCP 格式")
    except Exception as e:
        print(f"  ✗ JSON 序列化失败：{e}")
        sys.exit(1)

    # --- 额外：尝试初始化带默认注册的管理器（依赖缺失会跳过，但不会崩） ---
    print("\n[额外] 自动注册默认工具的管理器初始化（不会中断） ...")
    mgr2 = MCPManager(auto_register_default=True)
    print(f"  mgr2 已注册工具 = {list(mgr2._tools.keys()) or '(空，依赖缺失时正常)'}")
    # 至少自定义工具能在 mgr2 上工作
    mgr2.register_custom("ping", "ping", {"type": "object"}, lambda a: "pong")
    assert mgr2.call_tool("ping", {}) == "pong"
    print("  ✓ 即使默认工具注册失败，管理器仍正常可用")

    print("\n" + "=" * 60)
    print("MCPManager 自测完成 ✓")
    print("=" * 60)

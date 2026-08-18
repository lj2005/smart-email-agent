"""
MCPAdapter —— Model Context Protocol 适配器

设计目标：
    把内部工具（Tool / 函数）封装为符合 MCP（Model Context Protocol）标准的形态，
    让 LLM 可以通过统一的 tools 接口调用底层能力（读邮件、查日历等）。

    与 tools/mcp 模块的关系：
    tools/mcp 提供具体工具的 MCP 封装（mcp_gmail / mcp_calendar），
    本适配器面向"协议层"，提供统一的注册、列举、执行、序列化接口。

MCP 工具标准格式（to_mcp_format 输出）：
    {
        "tools": [
            {
                "name": str,
                "description": str,
                "inputSchema": {"type": "object", "properties": {...}}
            },
            ...
        ]
    }

典型用法：
    adapter = MCPAdapter()
    adapter.register_tool(my_tool)
    result = adapter.execute_tool("send_email", to="x@y.com", subject="...")
    tools_json = adapter.to_mcp_format()
"""

import json
import logging
from typing import Any, Callable, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("mcp_adapter")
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
# MCPAdapter —— MCP 协议适配器
# ----------------------------------------------------------------------------
class MCPAdapter:
    """
    Model Context Protocol 适配器。

    把内部 Tool / 函数封装为 MCP 标准形态，统一管理工具的注册、列举与执行。

    支持两种工具形态：
        1. Tool 对象（带 name / description / func / run 方法）
        2. 普通可调用对象（用 __name__ 作为工具名）

    属性：
        tools: 已注册工具列表
    """

    def __init__(self, tools: Optional[List[Any]] = None):
        """
        初始化适配器。

        Args:
            tools: 可选的初始工具列表
        """
        self.tools: List[Any] = []
        if tools:
            for tool in tools:
                self.register_tool(tool)
        logger.info("MCPAdapter 初始化：已注册 %d 个工具", len(self.tools))

    # ------------------------------------------------------------------
    # 注册工具
    # ------------------------------------------------------------------
    def register_tool(self, tool: Any) -> None:
        """
        注册一个工具。

        支持两种形态：
            1. 带 name 属性的 Tool 对象（推荐）
            2. 普通 callable（用 __name__ 作为名称，__doc__ 作为描述）

        Args:
            tool: 工具对象
        """
        name = self._get_tool_name(tool)
        if not name:
            raise ValueError("无法识别工具名称：tool 必须有 name 属性或为可调用对象")

        # 同名工具覆盖
        self._remove_by_name(name)
        self.tools.append(tool)
        logger.info("注册工具：%s（共 %d 个）", name, len(self.tools))

    # ------------------------------------------------------------------
    # 执行工具
    # ------------------------------------------------------------------
    def execute_tool(self, name: str, **kwargs) -> str:
        """
        按名称执行工具。

        Args:
            name: 工具名称
            **kwargs: 传给工具的参数

        Returns:
            工具执行的字符串结果（非字符串结果 JSON 序列化）

        Raises:
            KeyError: 工具不存在
        """
        tool = self._find_tool(name)
        if tool is None:
            raise KeyError(f"工具不存在：{name!r}")

        # 优先调用 Tool.run(**kwargs)，否则直接调用 tool 本身
        run_fn = getattr(tool, "run", None)
        if callable(run_fn):
            result = run_fn(**kwargs)
        elif callable(tool):
            result = tool(**kwargs)
        else:
            raise TypeError(
                f"工具 {name!r} 不可调用（既无 run 方法也不是 callable）"
            )

        # 统一转字符串
        if isinstance(result, str):
            return result
        try:
            return json.dumps(result, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(result)

    # ------------------------------------------------------------------
    # 列举工具
    # ------------------------------------------------------------------
    def list_tools(self) -> List[Dict[str, Any]]:
        """
        列举所有工具的元信息。

        Returns:
            [{"name": ..., "description": ...}, ...]
        """
        result = []
        for tool in self.tools:
            result.append({
                "name": self._get_tool_name(tool),
                "description": self._get_tool_description(tool),
            })
        return result

    # ------------------------------------------------------------------
    # 转换为 MCP 标准格式
    # ------------------------------------------------------------------
    def to_mcp_format(self) -> Dict[str, Any]:
        """
        转换为 MCP 标准格式。

        Returns:
            {
                "tools": [
                    {
                        "name": str,
                        "description": str,
                        "inputSchema": {"type": "object", "properties": {}}
                    },
                    ...
                ]
            }
        """
        mcp_tools = []
        for tool in self.tools:
            name = self._get_tool_name(tool)
            description = self._get_tool_description(tool)
            # 优先使用工具自带的 inputSchema；否则用空 schema 占位
            input_schema = (
                getattr(tool, "inputSchema", None)
                or getattr(tool, "input_schema", None)
                or {"type": "object", "properties": {}}
            )
            mcp_tools.append({
                "name": name,
                "description": description,
                "inputSchema": input_schema,
            })
        return {"tools": mcp_tools}

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _find_tool(self, name: str) -> Optional[Any]:
        """按名称查找工具。"""
        for tool in self.tools:
            if self._get_tool_name(tool) == name:
                return tool
        return None

    def _remove_by_name(self, name: str) -> None:
        """按名称移除已存在的同名工具（注册时去重）。"""
        self.tools = [
            t for t in self.tools if self._get_tool_name(t) != name
        ]

    @staticmethod
    def _get_tool_name(tool: Any) -> str:
        """获取工具名称：优先 name 属性，其次 __name__。"""
        name = getattr(tool, "name", None)
        if name:
            return str(name)
        # 普通函数：用 __name__
        fn_name = getattr(tool, "__name__", None)
        if fn_name:
            return str(fn_name)
        return ""

    @staticmethod
    def _get_tool_description(tool: Any) -> str:
        """获取工具描述：优先 description 属性，其次 __doc__。"""
        desc = getattr(tool, "description", None)
        if desc:
            return str(desc)
        doc = getattr(tool, "__doc__", None)
        if doc:
            # 只取 docstring 第一行
            return str(doc).strip().split("\n", 1)[0].strip()
        return ""


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("MCPAdapter 自测")
    print("=" * 60)

    # 1. 注册普通函数
    def send_email(to: str, subject: str = "", body: str = "") -> dict:
        """发送邮件工具"""
        return {"status": "sent", "to": to, "subject": subject}

    adapter = MCPAdapter()
    adapter.register_tool(send_email)
    print(f"\n已注册工具：{adapter.list_tools()}")
    assert len(adapter.tools) == 1
    assert adapter.list_tools()[0]["name"] == "send_email"
    assert adapter.list_tools()[0]["description"] == "发送邮件工具"

    # 2. 执行工具
    result = adapter.execute_tool("send_email", to="x@y.com", subject="测试")
    print(f"执行结果：{result}")
    assert '"status": "sent"' in result or "sent" in result
    assert "x@y.com" in result

    # 3. 不存在的工具
    try:
        adapter.execute_tool("non_exist")
        assert False, "应抛出 KeyError"
    except KeyError as e:
        print(f"未注册工具报错 ✅：{e}")

    # 4. Tool 对象（模拟 agents.base_agent.Tool）
    class MockTool:
        def __init__(self, name, description):
            self.name = name
            self.description = description

        def run(self, **kwargs):
            return {"echo": kwargs}

    tool = MockTool("echo_tool", "回显工具")
    adapter.register_tool(tool)
    assert len(adapter.tools) == 2
    result2 = adapter.execute_tool("echo_tool", msg="hello")
    print(f"Tool 对象执行：{result2}")
    assert "hello" in result2

    # 5. 同名工具覆盖
    adapter.register_tool(MockTool("send_email", "新的发送邮件工具"))
    tools = adapter.list_tools()
    send_email_count = sum(1 for t in tools if t["name"] == "send_email")
    assert send_email_count == 1, "同名工具应覆盖"
    # 现在 send_email 是 MockTool，不是函数，调用方式不同
    send_desc = [t["description"] for t in tools if t["name"] == "send_email"][0]
    assert send_desc == "新的发送邮件工具"
    print("同名工具覆盖 ✅")

    # 6. to_mcp_format
    mcp = adapter.to_mcp_format()
    print(f"\nMCP 格式：{json.dumps(mcp, ensure_ascii=False, indent=2)}")
    assert "tools" in mcp
    assert len(mcp["tools"]) == len(adapter.tools)
    for t in mcp["tools"]:
        assert "name" in t
        assert "description" in t
        assert "inputSchema" in t
        assert t["inputSchema"]["type"] == "object"

    # 7. 初始工具列表
    adapter2 = MCPAdapter(tools=[MockTool("t1", "工具1"), MockTool("t2", "工具2")])
    assert len(adapter2.tools) == 2
    print(f"\n初始化时注册 {len(adapter2.tools)} 个工具 ✅")

    # 8. 不可调用工具报错
    class NotCallable:
        name = "broken"
        description = "不可调用"
    adapter3 = MCPAdapter()
    adapter3.register_tool(NotCallable())
    try:
        adapter3.execute_tool("broken")
        assert False, "应抛出 TypeError"
    except TypeError as e:
        print(f"不可调用工具报错 ✅：{e}")

    print("\n✅ MCPAdapter 自测通过")

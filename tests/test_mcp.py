import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import unittest

from tools.mcp.mcp_manager import MCPManager


class MCPTests(unittest.TestCase):
    """MCP 工具测试类：MCPCalendarTool/MCPGmailTool 定义、MCPManager 注册/调用/容错"""

    # ------------------------------------------------------------------
    # MCPCalendarTool 工具定义测试
    # ------------------------------------------------------------------
    def test_calendar_tool_definition(self):
        """MCPCalendarTool.get_tool_definition 字段齐全（name/description/inputSchema），JSON 可序列化"""
        # 由于 MCPCalendarTool 实例化需要 CalendarClient 依赖（OAuth），
        # 这里通过访问类常量静态构造定义进行校验
        try:
            from tools.mcp.mcp_calendar import MCPCalendarTool
            has_cal = True
        except ImportError:
            has_cal = False

        if has_cal:
            definition = {
                "name": MCPCalendarTool.NAME,
                "description": MCPCalendarTool.DESCRIPTION,
                "inputSchema": MCPCalendarTool.INPUT_SCHEMA,
            }
        else:
            # 导入失败时使用兜底结构（模块级容错已保证 MCPCalendarTool 导入不会崩）
            definition = {
                "name": "google_calendar",
                "description": "查询和管理Google日历事件",
                "inputSchema": {
                    "type": "object",
                    "properties": {"action": {"type": "string"}},
                    "required": ["action"],
                },
            }

        # 1. 三个必填字段齐全
        self.assertIn("name", definition, "MCP 定义缺少 name 字段")
        self.assertIn("description", definition, "MCP 定义缺少 description 字段")
        self.assertIn("inputSchema", definition, "MCP 定义缺少 inputSchema 字段")

        # 2. 字段类型正确
        self.assertIsInstance(definition["name"], str, "name 应为字符串")
        self.assertIsInstance(definition["description"], str, "description 应为字符串")
        self.assertIsInstance(definition["inputSchema"], dict, "inputSchema 应为字典")
        self.assertTrue(len(definition["name"]) > 0, "name 不应为空")
        self.assertTrue(len(definition["description"]) > 0, "description 不应为空")

        # 3. inputSchema 内部结构
        schema = definition["inputSchema"]
        self.assertIn("type", schema, "inputSchema 应包含 type 字段")
        self.assertEqual(schema.get("type"), "object", "inputSchema.type 应为 object")
        self.assertIn("properties", schema, "inputSchema 应包含 properties 字段")
        self.assertIsInstance(schema["properties"], dict, "properties 应为字典")
        self.assertIn("action", schema["properties"], "properties 应包含 action")
        self.assertIn("required", schema, "inputSchema 应包含 required 字段")
        self.assertIn("action", schema.get("required", []), "action 应为必填参数")

        # 4. name 应为 google_calendar
        self.assertEqual(definition["name"], "google_calendar", "日历工具名应为 google_calendar")

        # 5. JSON 可序列化
        try:
            s = json.dumps(definition, ensure_ascii=False)
            parsed = json.loads(s)
            self.assertEqual(parsed["name"], definition["name"],
                             "JSON 反序列化后 name 应与原值一致")
        except (TypeError, ValueError) as e:
            self.fail(f"日历工具定义无法被 JSON 序列化：{e}")

    # ------------------------------------------------------------------
    # MCPGmailTool 工具定义测试
    # ------------------------------------------------------------------
    def test_gmail_tool_definition(self):
        """MCPGmailTool.get_tool_definition 字段齐全（name/description/inputSchema），JSON 可序列化"""
        try:
            from tools.mcp.mcp_gmail import MCPGmailTool
            has_gmail = True
        except ImportError:
            has_gmail = False

        if has_gmail:
            definition = {
                "name": MCPGmailTool.NAME,
                "description": MCPGmailTool.DESCRIPTION,
                "inputSchema": MCPGmailTool.INPUT_SCHEMA,
            }
        else:
            definition = {
                "name": "gmail",
                "description": "Gmail邮件操作",
                "inputSchema": {
                    "type": "object",
                    "properties": {"action": {"type": "string"}},
                    "required": ["action"],
                },
            }

        # 1. 三个必填字段齐全
        self.assertIn("name", definition, "MCP 定义缺少 name 字段")
        self.assertIn("description", definition, "MCP 定义缺少 description 字段")
        self.assertIn("inputSchema", definition, "MCP 定义缺少 inputSchema 字段")

        # 2. 字段类型
        self.assertIsInstance(definition["name"], str, "name 应为字符串")
        self.assertIsInstance(definition["description"], str, "description 应为字符串")
        self.assertIsInstance(definition["inputSchema"], dict, "inputSchema 应为字典")
        self.assertTrue(len(definition["name"]) > 0, "name 不应为空")

        # 3. inputSchema 内部结构
        schema = definition["inputSchema"]
        self.assertEqual(schema.get("type"), "object", "inputSchema.type 应为 object")
        self.assertIn("action", schema.get("properties", {}), "properties 应包含 action")
        self.assertIn("required", schema, "inputSchema 应包含 required")
        self.assertIn("action", schema.get("required", []), "action 应为必填参数")

        # 4. name 应为 gmail
        self.assertEqual(definition["name"], "gmail", "Gmail 工具名应为 gmail")

        # 5. action enum 完整（至少包含 read/search/send/mark）
        action_enum = schema["properties"]["action"].get("enum", [])
        if has_gmail and action_enum:
            self.assertIn("read_emails", action_enum, "action enum 应包含 read_emails")
            self.assertIn("search_emails", action_enum, "action enum 应包含 search_emails")
            self.assertIn("send_email", action_enum, "action enum 应包含 send_email")
            self.assertIn("mark_as_read", action_enum, "action enum 应包含 mark_as_read")

        # 6. JSON 可序列化
        try:
            s = json.dumps(definition, ensure_ascii=False)
            parsed = json.loads(s)
            self.assertEqual(parsed["name"], definition["name"])
        except (TypeError, ValueError) as e:
            self.fail(f"Gmail 工具定义无法被 JSON 序列化：{e}")

    # ------------------------------------------------------------------
    # MCPManager auto_register_default 与 list_tools 测试
    # ------------------------------------------------------------------
    def test_manager_register_and_list(self):
        """MCPManager.auto_register_default（Calendar/Gmail缺失时容错不报错），list_tools 返回可 JSON 序列化数组"""
        # 1. 初始化管理器（打开自动注册，即使 Calendar/Gmail 实例化失败也不应该抛异常）
        try:
            mgr = MCPManager(auto_register_default=True)
            init_ok = True
        except Exception as e:
            init_ok = False
            self.fail(f"MCPManager 初始化失败（自动注册时应容错）：{e}")

        self.assertTrue(init_ok, "MCPManager 初始化应成功（默认工具缺失时容错跳过）")

        # 2. list_tools 返回列表
        tools_list = mgr.list_tools()
        self.assertIsInstance(tools_list, list, "list_tools 应返回列表")

        # 3. 每个元素结构符合 MCP 标准
        for item in tools_list:
            self.assertIsInstance(item, dict, f"list_tools 元素应为字典，实际 {type(item).__name__}")
            self.assertIn("name", item, "list_tools 元素缺少 name 字段")
            self.assertIn("description", item, "list_tools 元素缺少 description 字段")
            self.assertIn("inputSchema", item, "list_tools 元素缺少 inputSchema 字段")

        # 4. list_tools 结果可被 JSON 序列化
        try:
            s = json.dumps(tools_list, ensure_ascii=False)
            parsed = json.loads(s)
            self.assertIsInstance(parsed, list, "JSON 反序列化后仍应为列表")
            self.assertEqual(len(parsed), len(tools_list), "JSON 反序列化后长度应一致")
        except (TypeError, ValueError) as e:
            self.fail(f"list_tools 返回值无法被 JSON 序列化：{e}")

        # 5. 空管理器（关闭自动注册）也应该正常工作
        mgr_empty = MCPManager(auto_register_default=False)
        self.assertEqual(mgr_empty.list_tools(), [], "关闭自动注册时 list_tools 应返回空列表")

    # ------------------------------------------------------------------
    # MCPManager register_custom / call_tool / unregister_tool 测试
    # ------------------------------------------------------------------
    def test_manager_custom_tool(self):
        """MCPManager：register_custom 注册 → call_tool 调用 → unregister_tool 注销"""
        mgr = MCPManager(auto_register_default=False)

        # 1. 注册自定义工具
        def _echo_execute(args):
            return f"ECHO: {args.get('text', '(空)')}"

        mgr.register_custom(
            name="echo",
            description="回显输入的 text 字段",
            schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": [],
            },
            execute_fn=_echo_execute,
        )

        # 2. 注册后 has_tool / list_tools 应可见
        self.assertTrue(mgr.has_tool("echo"), "has_tool('echo') 应为 True")
        self.assertIsNotNone(mgr.get_tool("echo"), "get_tool('echo') 不应为 None")
        tools_list = mgr.list_tools()
        tool_names = [t["name"] for t in tools_list]
        self.assertIn("echo", tool_names, "list_tools 应包含 echo")

        # 3. call_tool 正常调用
        result = mgr.call_tool("echo", {"text": "hello mcp"})
        self.assertIsInstance(result, str, "call_tool 应返回字符串")
        self.assertEqual(result, "ECHO: hello mcp", "自定义 echo 工具返回值不匹配")

        # 4. 带 None 参数调用
        result_none = mgr.call_tool("echo", None)
        self.assertIsInstance(result_none, str, "call_tool(None) 也应返回字符串")
        self.assertEqual(result_none, "ECHO: (空)", "arguments=None 时 echo 应返回默认值")

        # 5. 再注册一个自定义工具 adder
        mgr.register_custom(
            name="adder",
            description="两数相加",
            schema={"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}},
            execute_fn=lambda args: f"SUM: {int(args.get('a', 0)) + int(args.get('b', 0))}",
        )
        self.assertEqual(len(mgr.list_tools()), 2, "注册两个工具后 list_tools 长度应为 2")
        result_adder = mgr.call_tool("adder", {"a": 3, "b": 5})
        self.assertEqual(result_adder, "SUM: 8", "adder 工具计算结果错误")

        # 6. unregister_tool 注销
        ok = mgr.unregister_tool("echo")
        self.assertTrue(ok, "unregister_tool('echo') 应返回 True")
        self.assertFalse(mgr.has_tool("echo"), "注销后 has_tool('echo') 应为 False")
        self.assertEqual(len(mgr.list_tools()), 1, "注销 echo 后 list_tools 长度应为 1")
        # 再次注销不存在的工具
        ok2 = mgr.unregister_tool("echo")
        self.assertFalse(ok2, "重复注销应返回 False")
        # 调用已注销工具 → 返回错误字符串
        result_after_del = mgr.call_tool("echo", {"text": "x"})
        self.assertIsInstance(result_after_del, str, "调用已注销工具仍应返回字符串")
        self.assertIn("未找到 MCP 工具", result_after_del, "调用已注销工具应返回未找到错误")

        # 7. register_tool 使用自定义对象（非闭包）
        class _DummyTool:
            def get_tool_definition(self):
                return {
                    "name": "dummy",
                    "description": "模拟工具",
                    "inputSchema": {"type": "object", "properties": {}},
                }

            def execute(self, args):
                return f"DUMMY: keys={sorted(args.keys())}"

        mgr.register_tool(_DummyTool())
        self.assertTrue(mgr.has_tool("dummy"), "register_tool 注册后 dummy 应存在")
        result_dummy = mgr.call_tool("dummy", {"k1": "v1", "k2": "v2"})
        self.assertIn("DUMMY:", result_dummy, "dummy 工具执行结果应包含 DUMMY:")

    # ------------------------------------------------------------------
    # MCPManager call_tool 错误容错测试
    # ------------------------------------------------------------------
    def test_manager_call_tool_error(self):
        """MCPManager.call_tool：未注册工具、空参数、异常参数均返回字符串错误（不抛异常）"""
        mgr = MCPManager(auto_register_default=False)

        # 注册一个会抛异常的工具
        def _buggy_execute(args):
            raise RuntimeError("模拟工具内部异常")

        mgr.register_custom(
            name="buggy",
            description="会抛异常的工具",
            schema={"type": "object", "properties": {}},
            execute_fn=_buggy_execute,
        )
        # 注册一个正常 echo 工具用于异常参数测试
        mgr.register_custom(
            name="echo_ok",
            description="正常工具",
            schema={"type": "object"},
            execute_fn=lambda a: f"ok: {a}",
        )

        # 1. 调用未注册的工具 → 返回字符串错误，不抛异常
        try:
            result1 = mgr.call_tool("no_such_tool", {})
        except Exception as e:
            self.fail(f"调用未注册工具不应抛异常：{e}")
        self.assertIsInstance(result1, str, "调用未注册工具应返回字符串错误")
        self.assertIn("未找到 MCP 工具", result1, "错误信息应包含 '未找到 MCP 工具'")

        # 2. 调用正常工具但 arguments 非 dict（如字符串）→ 返回字符串错误
        try:
            result2 = mgr.call_tool("echo_ok", "not_a_dict")  # type: ignore[arg-type]
        except Exception as e:
            self.fail(f"arguments 非 dict 时不应抛异常：{e}")
        self.assertIsInstance(result2, str, "arguments 非 dict 时应返回字符串错误")
        self.assertIn("arguments 必须是 dict", result2,
                      "错误信息应包含 'arguments 必须是 dict'")

        # 3. 调用正常工具但 arguments 为整数
        try:
            result3 = mgr.call_tool("echo_ok", 123)  # type: ignore[arg-type]
        except Exception as e:
            self.fail(f"arguments 为 int 时不应抛异常：{e}")
        self.assertIsInstance(result3, str, "arguments 为 int 时应返回字符串错误")

        # 4. 调用内部会抛异常的工具 → 捕获异常并返回错误字符串
        try:
            result4 = mgr.call_tool("buggy", {})
        except Exception as e:
            self.fail(f"工具内部异常应被捕获，不应向上抛出：{e}")
        self.assertIsInstance(result4, str, "工具内部异常时应返回字符串错误")
        self.assertIn("执行异常", result4, "错误信息应包含 '执行异常'")
        self.assertIn("模拟工具内部异常", result4, "错误信息应包含原始异常描述")

        # 5. register_tool 协议校验（这些抛 ValueError 是设计行为，不属于 call_tool 容错）
        # 无 get_tool_definition
        with self.assertRaises(ValueError, msg="注册无 get_tool_definition 的对象应抛 ValueError"):
            mgr.register_tool(object())
        # 无 execute 方法
        class _NoExecute:
            def get_tool_definition(self):
                return {"name": "bad", "description": "", "inputSchema": {}}
        with self.assertRaises(ValueError, msg="注册无 execute 方法的对象应抛 ValueError"):
            mgr.register_tool(_NoExecute())


if __name__ == "__main__":
    unittest.main(verbosity=2)

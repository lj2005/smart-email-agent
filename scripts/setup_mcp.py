"""
MCP 服务初始化配置脚本

功能：
1. 介绍 MCP（Model Context Protocol）是什么
2. 检查可用工具（自动实例化 MCPManager(auto_register_default=True)，列出 list_tools）
3. 提供选项：
   - [1] 测试 Gmail 工具（执行 read_emails max_results=3）
   - [2] 测试 Calendar 工具（执行 list_events max_results=5）
   - [3] 导出 MCP 工具定义为 JSON 到 data/mcp_tools.json
   - [4] 注册自定义测试工具（echo工具）
   - [0] 退出
4. 如果需要HTTP服务，给出启动命令参考（如 FastAPI + MCPManager 提供 /mcp/tools 和 /mcp/call 接口）

运行方式：
    python scripts/setup_mcp.py
"""

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import json
import logging

logging.disable(logging.WARNING)


def print_banner():
    """打印欢迎横幅和 MCP 介绍"""
    print("=" * 70)
    print("  MCP（Model Context Protocol）工具配置向导")
    print("=" * 70)
    print()
    print("【什么是 MCP？】")
    print("  MCP (Model Context Protocol) 是一套用于让大模型（LLM）调用外部")
    print("  工具/服务的标准化协议。它定义了工具注册、查询、调用的统一接口，")
    print("  让 LLM 可以像调用函数一样使用 Gmail、日历、数据库等外部能力。")
    print()
    print("【本项目的 MCP 工具】")
    print("  - gmail:             读取/发送/管理 Gmail 邮件")
    print("  - google_calendar:   查询/创建/修改 Google Calendar 日程")
    print("  - (可扩展) 自定义工具：通过 register_custom() 注册")
    print()
    print("【MCP 工具管理器 MCPManager 的能力】")
    print("  - 自动注册默认工具（Gmail + Calendar）")
    print("  - list_tools()：列出所有已注册工具的定义")
    print("  - call_tool(name, args)：调用指定工具执行操作")
    print("  - register_custom()：注册自定义闭包工具")
    print("=" * 70)
    print()


def init_mcp_manager():
    """初始化 MCPManager 并列出可用工具

    Returns:
        MCPManager: 实例化的管理器
    """
    print("--- 初始化 MCPManager（自动注册默认工具）---")

    from tools.mcp.mcp_manager import MCPManager

    try:
        mgr = MCPManager(auto_register_default=True)
    except Exception as e:
        print(f"⚠  MCPManager 初始化出错：{e}")
        print("  将使用空管理器（不注册默认工具）")
        mgr = MCPManager(auto_register_default=False)

    tools = mgr.list_tools()
    tool_names = [t.get("name", "?") for t in tools]

    if tools:
        print(f"✅ 已注册 {len(tools)} 个 MCP 工具：")
        for t in tools:
            name = t.get("name", "?")
            desc = t.get("description", "")
            schema = t.get("inputSchema", {})
            props = schema.get("properties", {}) if isinstance(schema, dict) else {}
            prop_names = list(props.keys()) if isinstance(props, dict) else []
            print(f"  🛠  {name}")
            print(f"      描述：{desc[:80]}{'...' if len(desc) > 80 else ''}")
            print(f"      参数：{prop_names if prop_names else '无'}")
    else:
        print("⚠  当前没有已注册的 MCP 工具")
        print("  可能原因：Gmail/Calendar 依赖未安装或 OAuth token 未配置")
        print("  你可以选择 [4] 注册自定义 echo 工具进行测试")

    return mgr


def print_menu():
    """打印主菜单"""
    print("\n" + "-" * 70)
    print("  操作菜单")
    print("-" * 70)
    print("  [1] 测试 Gmail 工具（读取最近 3 封邮件）")
    print("  [2] 测试 Calendar 工具（列出未来 5 个日程）")
    print("  [3] 导出 MCP 工具定义为 JSON → data/mcp_tools.json")
    print("  [4] 注册自定义测试工具（echo 回显工具）")
    print("  [5] 调用已注册工具（交互式选择）")
    print("  [h] 查看 FastAPI HTTP 服务启动参考")
    print("  [0] 退出")
    print("-" * 70)


def test_gmail_tool(mgr) -> None:
    """测试 Gmail 工具"""
    print("\n--- 测试 Gmail 工具 ---")
    if not mgr.has_tool("gmail"):
        print("❌ Gmail 工具未注册！可能原因：")
        print("   - Gmail OAuth 未配置（请先运行 python scripts/setup_gmail.py）")
        print("   - 依赖 google-api-python-client 未安装")
        return

    print("调用 gmail 工具，action=read_emails, max_results=3 ...")
    try:
        result = mgr.call_tool("gmail", {
            "action": "read_emails",
            "max_results": 3,
        })
        print("✅ 调用成功！")
        print(f"\n工具返回（前 1500 字符）：")
        display = result[:1500]
        if len(result) > 1500:
            display += f"\n...（共 {len(result)} 字符，已截断）"
        print(display)
    except Exception as e:
        print(f"❌ 调用失败：{e}")
        print("\n【解决建议】")
        print("  1. 先运行 python scripts/setup_gmail.py 完成 Gmail 授权")
        print("  2. 检查网络代理配置")


def test_calendar_tool(mgr) -> None:
    """测试 Calendar 工具"""
    print("\n--- 测试 Calendar 工具 ---")
    if not mgr.has_tool("google_calendar"):
        print("❌ Google Calendar 工具未注册！可能原因：")
        print("   - Calendar OAuth token 未生成（首次调用会自动触发浏览器授权）")
        print("   - 依赖 google-api-python-client 未安装")
        print("   - Google Cloud Console 未启用 Calendar API")
        return

    print("调用 google_calendar 工具，action=list_events, max_results=5 ...")
    print("  （如果是首次使用 Calendar，会打开浏览器进行 OAuth 授权）")
    try:
        result = mgr.call_tool("google_calendar", {
            "action": "list_events",
            "max_results": 5,
        })
        print("✅ 调用成功！")
        print(f"\n工具返回（前 1500 字符）：")
        display = result[:1500]
        if len(result) > 1500:
            display += f"\n...（共 {len(result)} 字符，已截断）"
        print(display)
    except Exception as e:
        print(f"❌ 调用失败：{e}")


def export_tools_json(mgr) -> None:
    """导出 MCP 工具定义为 JSON 文件"""
    print("\n--- 导出 MCP 工具定义 ---")

    data_dir = Path(_ROOT) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    output_path = data_dir / "mcp_tools.json"

    tools = mgr.list_tools()
    export_data = {
        "version": "1.0",
        "exported_at": __import__("datetime").datetime.now().isoformat(),
        "tool_count": len(tools),
        "tools": tools,
    }

    try:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(export_data, f, ensure_ascii=False, indent=2)
        print(f"✅ 成功导出 {len(tools)} 个工具定义到：")
        print(f"   {output_path}")
    except Exception as e:
        print(f"❌ 导出失败：{e}")


def register_echo_tool(mgr) -> None:
    """注册自定义 echo 工具"""
    print("\n--- 注册自定义 echo 工具 ---")

    if mgr.has_tool("echo"):
        print("⚠  echo 工具已存在，先注销旧的")
        mgr.unregister_tool("echo")

    try:
        mgr.register_custom(
            name="echo",
            description="回显输入的文本（测试用）。参数：text（要回显的字符串）",
            schema={
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "要回显的文本内容",
                    },
                },
                "required": ["text"],
            },
            execute_fn=lambda args: f"[echo] 收到：{args.get('text', '(空)')}  时间：{__import__('datetime').datetime.now().strftime('%H:%M:%S')}",
        )
        print("✅ echo 工具注册成功！")

        test_text = "Hello MCP! 你好，工具协议！"
        print(f"\n测试调用 echo，text={test_text!r} ...")
        result = mgr.call_tool("echo", {"text": test_text})
        print(f"返回：{result}")
    except Exception as e:
        print(f"❌ 注册失败：{e}")


def call_tool_interactive(mgr) -> None:
    """交互式调用已注册工具"""
    print("\n--- 交互式调用工具 ---")

    tools = mgr.list_tools()
    if not tools:
        print("❌ 当前没有可用工具！")
        return

    print("可用工具：")
    for i, t in enumerate(tools, 1):
        print(f"  [{i}] {t['name']}")

    choice = input("\n选择工具编号（回车取消）：").strip()
    if not choice:
        return

    try:
        idx = int(choice) - 1
        if idx < 0 or idx >= len(tools):
            print("❌ 无效编号")
            return
    except ValueError:
        print("❌ 请输入数字")
        return

    selected = tools[idx]
    name = selected["name"]
    schema = selected.get("inputSchema", {})
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}

    print(f"\n已选择工具：{name}")
    if props:
        print("参数定义：")
        for pname, pdef in props.items():
            ptype = pdef.get("type", "any") if isinstance(pdef, dict) else "any"
            pdesc = pdef.get("description", "") if isinstance(pdef, dict) else ""
            print(f"  - {pname} ({ptype}): {pdesc}")
    else:
        print("（无参数定义）")

    print("\n以 JSON 格式输入参数（例如 {\"action\": \"read_emails\", \"max_results\": 3}）")
    print("输入空行使用默认参数 {}")
    args_input = input("参数 JSON: ").strip()
    if not args_input:
        args_input = "{}"

    try:
        args = json.loads(args_input)
    except json.JSONDecodeError as e:
        print(f"❌ JSON 解析失败：{e}")
        return

    print(f"\n调用 {name}({json.dumps(args, ensure_ascii=False)}) ...")
    try:
        result = mgr.call_tool(name, args)
        print(f"✅ 调用成功！")
        print(f"\n返回结果（前 2000 字符）：")
        display = result[:2000]
        if len(result) > 2000:
            display += f"\n...（共 {len(result)} 字符，已截断）"
        print(display)
    except Exception as e:
        print(f"❌ 调用失败：{e}")


def print_fastapi_reference() -> None:
    """打印 FastAPI HTTP 服务启动参考"""
    print("\n" + "=" * 70)
    print("  FastAPI + MCPManager HTTP 服务参考")
    print("=" * 70)
    print()
    print("【场景】")
    print("  把 MCPManager 包装成 HTTP API，供外部（如前端、其他 Agent）调用")
    print()
    print("【requirements.txt 依赖补充】")
    print("  fastapi>=0.100.0")
    print("  uvicorn>=0.24.0")
    print("  pydantic>=2.0")
    print()
    print("【示例代码】（可保存为 backend/mcp_server.py）")
    print('-' * 68)
    print("""
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from tools.mcp.mcp_manager import MCPManager

app = FastAPI(title="MCP Tools Server", version="1.0")
mgr = MCPManager(auto_register_default=True)

class CallToolRequest(BaseModel):
    name: str
    arguments: dict = {}

@app.get("/mcp/tools")
def list_mcp_tools():
    \"\"\"列出所有已注册 MCP 工具定义\"\"\"
    return {
        "count": len(mgr.list_tools()),
        "tools": mgr.list_tools(),
    }

@app.post("/mcp/call")
def call_mcp_tool(req: CallToolRequest):
    \"\"\"调用指定 MCP 工具\"\"\"
    if not mgr.has_tool(req.name):
        raise HTTPException(status_code=404, detail=f"Tool not found: {req.name}")
    result = mgr.call_tool(req.name, req.arguments)
    return {"tool": req.name, "result": result}

@app.get("/mcp/health")
def health_check():
    return {"status": "ok", "registered_tools": [t["name"] for t in mgr.list_tools()]}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
""")
    print('-' * 68)
    print()
    print("【启动命令】")
    print("  uvicorn backend.mcp_server:app --reload --port 8000")
    print()
    print("【API 使用示例】")
    print("  # 列出工具")
    print("  curl http://localhost:8000/mcp/tools")
    print()
    print("  # 调用 Gmail 工具读邮件")
    print("  curl -X POST http://localhost:8000/mcp/call \\")
    print("    -H \"Content-Type: application/json\" \\")
    print('    -d \'{"name":"gmail","arguments":{"action":"read_emails","max_results":3}}\'')
    print()
    print("【Swagger 文档】")
    print("  启动后访问：http://localhost:8000/docs")
    print("=" * 70)


def main():
    print_banner()

    mgr = init_mcp_manager()

    while True:
        # 每次循环刷新工具数量显示
        tool_count = len(mgr.list_tools())
        print(f"\n📊 当前已注册工具数：{tool_count}")
        print_menu()

        choice = input("请输入选项编号：").strip().lower()

        if choice == "1":
            test_gmail_tool(mgr)
        elif choice == "2":
            test_calendar_tool(mgr)
        elif choice == "3":
            export_tools_json(mgr)
        elif choice == "4":
            register_echo_tool(mgr)
        elif choice == "5":
            call_tool_interactive(mgr)
        elif choice == "h":
            print_fastapi_reference()
        elif choice == "0":
            print("\n👋 已退出 MCP 配置向导")
            break
        else:
            print("⚠  无效选项，请重新输入")

        input("\n按 Enter 继续返回菜单...")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n👋 用户中断，已退出。")
        sys.exit(0)

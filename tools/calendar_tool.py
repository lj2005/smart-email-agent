"""
CalendarTool —— 日历工具

设计目标：
    作为 Agent 的工具接口，让 Agent 能通过统一的工具协议查询和管理
    Google 日历事件。适配 agents.base_agent.Tool 的工具描述规范
    （name / description / execute / get_schema）。

职责：
    - 包装 CalendarClient，把日历操作结果格式化为文本
    - 支持 action：list_events / create_event / find_free_slots
    - 提供 name / description / get_schema 元信息，供 BaseAgent 工具系统注册

典型用法：
    from external.calendar_client import CalendarClient
    from tools.calendar_tool import CalendarTool

    client = CalendarClient()
    tool = CalendarTool(client)

    # Agent 直接调用
    print(tool.execute("list_events", max_results=5))

    # 或注册到 BaseAgent 的工具系统
    from agents.base_agent import Tool
    base_tool = Tool(
        name=tool.name,
        description=tool.description,
        func=lambda **kw: tool.execute(kw.pop("action", "list_events"), **kw),
    )
    agent.add_tool(base_tool)

依赖：
    external.calendar_client.CalendarClient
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

from external.calendar_client import CalendarClient, CalendarClientError


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("calendar_tool")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [calendar_tool] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# CalendarTool —— 日历工具
# ----------------------------------------------------------------------------
class CalendarTool:
    """
    日历工具：让 Agent 能查询和管理 Google 日历事件。

    通过包装 CalendarClient，把日历操作结果格式化为文本返回，
    供 Agent（LLM）直接阅读。

    支持的 action：
        - list_events:     列出日历事件
        - create_event:    创建新事件
        - find_free_slots: 查询空闲时间段

    属性：
        calendar_client: 关联的 CalendarClient 实例
    """

    def __init__(self, calendar_client: CalendarClient):
        """
        初始化日历工具。

        Args:
            calendar_client: CalendarClient 实例
        """
        self.calendar_client = calendar_client
        logger.debug("CalendarTool 初始化完成")

    # ------------------------------------------------------------------
    # 工具元信息
    # ------------------------------------------------------------------
    @property
    def name(self) -> str:
        """工具名称。"""
        return "calendar"

    @property
    def description(self) -> str:
        """工具描述。"""
        return "查询和管理Google日历事件"

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def execute(self, action: str, **kwargs) -> str:
        """
        执行日历操作，返回格式化的结果文本。

        Args:
            action: 操作类型，支持 list_events / create_event / find_free_slots
            **kwargs: 操作参数（见各 action 的说明）

        Returns:
            格式化的结果文本；出错时返回错误信息字符串

        支持的 action：
            list_events(max_results=10, time_min=None, time_max=None,
                        calendar_id='primary')
            create_event(summary, start_time, end_time, location=None,
                         description=None, attendees=None, calendar_id='primary')
            find_free_slots(time_min, time_max, calendar_id='primary')
        """
        logger.info("执行日历操作：action=%s, kwargs=%s", action, list(kwargs.keys()))

        try:
            if action == "list_events":
                return self._do_list_events(**kwargs)
            elif action == "create_event":
                return self._do_create_event(**kwargs)
            elif action == "find_free_slots":
                return self._do_find_free_slots(**kwargs)
            else:
                msg = f"不支持的操作：{action}（支持 list_events/create_event/find_free_slots）"
                logger.warning(msg)
                return msg
        except CalendarClientError as e:
            logger.error("日历操作失败 [%s]：%s", action, e)
            return f"日历操作失败：{e}"
        except Exception as e:
            logger.error("日历操作异常 [%s]：%s", action, e)
            return f"日历操作出错：{e}"

    # ------------------------------------------------------------------
    # 各 action 的具体实现
    # ------------------------------------------------------------------
    def _do_list_events(self, **kwargs) -> str:
        """列出日历事件并格式化为文本。"""
        max_results = int(kwargs.get("max_results", 10))
        time_min = kwargs.get("time_min")
        time_max = kwargs.get("time_max")
        calendar_id = kwargs.get("calendar_id", "primary")

        events: List[Dict[str, Any]] = self.calendar_client.list_events(
            max_results=max_results,
            time_min=time_min,
            time_max=time_max,
            calendar_id=calendar_id,
        )

        if not events:
            return "未查询到日历事件。"

        lines = [f"查询到 {len(events)} 个日历事件："]
        for i, ev in enumerate(events, 1):
            lines.append(
                f"[{i}] {ev.get('summary', '(无标题)')}"
                f"  时间：{ev.get('start', '')} ~ {ev.get('end', '')}"
            )
            if ev.get("location"):
                lines.append(f"    地点：{ev['location']}")
            attendees = ev.get("attendees") or []
            if attendees:
                lines.append(f"    参会人：{', '.join(attendees)}")
            if ev.get("html_link"):
                lines.append(f"    链接：{ev['html_link']}")

        result = "\n".join(lines)
        logger.info("list_events 完成，返回 %d 个事件", len(events))
        return result

    def _do_create_event(self, **kwargs) -> str:
        """创建日历事件并格式化为文本。"""
        summary = kwargs.get("summary")
        start_time = kwargs.get("start_time")
        end_time = kwargs.get("end_time")
        if not summary or not start_time or not end_time:
            return (
                "创建事件失败：缺少必要参数 summary / start_time / end_time。"
                "示例：execute('create_event', summary='周会',"
                " start_time='2025-08-15T10:00:00+08:00',"
                " end_time='2025-08-15T11:00:00+08:00')"
            )

        location = kwargs.get("location")
        description = kwargs.get("description")
        attendees = kwargs.get("attendees")
        calendar_id = kwargs.get("calendar_id", "primary")
        timezone_str = kwargs.get("timezone_str")

        event = self.calendar_client.create_event(
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            location=location,
            description=description,
            attendees=attendees,
            calendar_id=calendar_id,
            timezone_str=timezone_str,
        )

        lines = [
            "事件创建成功：",
            f"  标题：{event.get('summary', '')}",
            f"  时间：{event.get('start', '')} ~ {event.get('end', '')}",
        ]
        if event.get("id"):
            lines.append(f"  ID：{event['id']}")
        if event.get("html_link"):
            lines.append(f"  链接：{event['html_link']}")

        logger.info("create_event 完成：id=%s", event.get("id"))
        return "\n".join(lines)

    def _do_find_free_slots(self, **kwargs) -> str:
        """查询空闲时间段并格式化为文本。"""
        time_min = kwargs.get("time_min")
        time_max = kwargs.get("time_max")
        if not time_min or not time_max:
            return (
                "查询空闲时间失败：缺少必要参数 time_min / time_max。"
                "示例：execute('find_free_slots',"
                " time_min='2025-08-15T09:00:00+08:00',"
                " time_max='2025-08-15T18:00:00+08:00')"
            )

        calendar_id = kwargs.get("calendar_id", "primary")
        slots: List[Dict[str, Any]] = self.calendar_client.find_free_slots(
            time_min=time_min,
            time_max=time_max,
            calendar_id=calendar_id,
        )

        if not slots:
            return (
                f"在 {time_min} ~ {time_max} 范围内无空闲时间段"
                f"（全部被占用）。"
            )

        lines = [f"在 {time_min} ~ {time_max} 范围内有 {len(slots)} 段空闲时间："]
        for i, s in enumerate(slots, 1):
            lines.append(f"[{i}] {s.get('start', '')} ~ {s.get('end', '')}")

        logger.info("find_free_slots 完成，返回 %d 段空闲", len(slots))
        return "\n".join(lines)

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
                "list_events": {
                    "description": "列出日历事件",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "max_results": {
                                "type": "integer",
                                "description": "最多返回的事件数量，默认 10",
                            },
                            "time_min": {
                                "type": "string",
                                "description": "查询起点时间（ISO 字符串），默认当前时间",
                            },
                            "time_max": {
                                "type": "string",
                                "description": "查询终点时间（ISO 字符串），可选",
                            },
                            "calendar_id": {
                                "type": "string",
                                "description": "日历 ID，默认 'primary'",
                            },
                        },
                    },
                },
                "create_event": {
                    "description": "创建新事件",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "summary": {
                                "type": "string",
                                "description": "事件标题",
                            },
                            "start_time": {
                                "type": "string",
                                "description": "开始时间（ISO 字符串，如 2025-08-15T10:00:00+08:00）",
                            },
                            "end_time": {
                                "type": "string",
                                "description": "结束时间（ISO 字符串）",
                            },
                            "location": {
                                "type": "string",
                                "description": "地点（可选）",
                            },
                            "description": {
                                "type": "string",
                                "description": "描述（可选）",
                            },
                            "attendees": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "参会人邮箱列表（可选）",
                            },
                        },
                        "required": ["summary", "start_time", "end_time"],
                    },
                },
                "find_free_slots": {
                    "description": "查询空闲时间段",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "time_min": {
                                "type": "string",
                                "description": "查询起点时间（ISO 字符串）",
                            },
                            "time_max": {
                                "type": "string",
                                "description": "查询终点时间（ISO 字符串）",
                            },
                            "calendar_id": {
                                "type": "string",
                                "description": "日历 ID，默认 'primary'",
                            },
                        },
                        "required": ["time_min", "time_max"],
                    },
                },
            },
        }


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("CalendarTool 自测（需要配置好 .env 中的 Google Calendar）")
    print("=" * 60)

    try:
        client = CalendarClient()
        tool = CalendarTool(client)

        # 1. 元信息
        print(f"\n工具名：{tool.name}")
        print(f"工具描述：{tool.description}")
        assert tool.name == "calendar"

        # 2. schema
        schema = tool.get_schema()
        print(f"\nschema：{json.dumps(schema, ensure_ascii=False, indent=2)}")
        assert schema["name"] == "calendar"
        assert "list_events" in schema["actions"]

        # 3. list_events（需要真实认证）
        print("\n--- execute('list_events', max_results=3) ---")
        result = tool.execute("list_events", max_results=3)
        print(result)

        # 4. 不支持的 action
        print("\n--- execute('unknown_action') ---")
        result = tool.execute("unknown_action")
        print(result)
        assert "不支持" in result

    except Exception as e:
        print(f"\n[错误] {e}")

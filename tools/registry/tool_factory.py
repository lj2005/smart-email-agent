"""
ToolFactory —— 工具工厂

设计目标：
    用工厂模式统一管理工具的注册与创建，让上层 Agent / 业务代码
    通过名称即可获取工具实例，解耦工具的定义与使用。

职责：
    - register(name, tool_class):  注册工具类
    - create(name, **kwargs):      创建工具实例（传入依赖如 client）
    - get_available_tools():       列出已注册的工具名
    - 默认注册 calendar / gmail / email_parser 三个工具

典型用法：
    from tools.registry.tool_factory import ToolFactory
    from external.gmail_client import GmailClient
    from external.calendar_client import CalendarClient

    factory = ToolFactory()  # 默认注册 calendar/gmail/email_parser

    # 查看可用工具
    print(factory.get_available_tools())  # ['calendar', 'gmail', 'email_parser']

    # 创建工具（传入各自的依赖）
    gmail_tool = factory.create("gmail", gmail_client=GmailClient())
    cal_tool = factory.create("calendar", calendar_client=CalendarClient())
    parser = factory.create("email_parser", llm_client=None)

    # 自定义注册新工具
    factory.register("my_tool", MyTool)
    my_tool = factory.create("my_tool", dep=...)

依赖：
    tools.calendar_tool.CalendarTool
    tools.gmail_tool.GmailTool
    tools.email_parser.EmailParser
"""

import sys
import logging
from pathlib import Path
from typing import Any, Dict, List, Type

# 独立运行（python xxx.py）时把 smart_email_agent 根目录加入 sys.path，
# 保证可导入同级包；作为模块导入时该路径已在 path 中，无副作用。
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tools.calendar_tool import CalendarTool
from tools.gmail_tool import GmailTool
from tools.email_parser import EmailParser


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("tool_factory")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [tool_factory] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 异常定义
# ----------------------------------------------------------------------------
class ToolFactoryError(Exception):
    """工具工厂基础异常"""


class ToolNotFoundError(ToolFactoryError):
    """工具未注册"""


class ToolCreateError(ToolFactoryError):
    """工具创建失败（依赖缺失、参数错误等）"""


# ----------------------------------------------------------------------------
# ToolFactory —— 工具工厂
# ----------------------------------------------------------------------------
class ToolFactory:
    """
    工具工厂：注册与创建工具的统一入口。

    内部维护一个 name → tool_class 的注册表。create() 时按名称查找类，
    并用传入的 kwargs 实例化。

    默认在构造时注册：
        - calendar      → CalendarTool
        - gmail         → GmailTool
        - email_parser  → EmailParser
    """

    def __init__(self, auto_register_defaults: bool = True):
        """
        初始化工具工厂。

        Args:
            auto_register_defaults: 是否自动注册默认工具
                                     （calendar/gmail/email_parser）
        """
        # 注册表：name → tool_class
        self._registry: Dict[str, Type[Any]] = {}
        # 记录每个工具的依赖说明（仅用于日志/调试）
        self._deps_notes: Dict[str, str] = {}

        if auto_register_defaults:
            self._register_defaults()

        logger.info(
            "ToolFactory 初始化完成，已注册工具：%s",
            self.get_available_tools(),
        )

    # ------------------------------------------------------------------
    # 默认注册
    # ------------------------------------------------------------------
    def _register_defaults(self) -> None:
        """注册默认工具。"""
        self.register("calendar", CalendarTool, deps_note="需要 calendar_client")
        self.register("gmail", GmailTool, deps_note="需要 gmail_client")
        self.register("email_parser", EmailParser, deps_note="可选 llm_client")

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def register(
        self,
        name: str,
        tool_class: Type[Any],
        deps_note: str = "",
    ) -> None:
        """
        注册一个工具类。

        Args:
            name:        工具名称（唯一标识，重复注册会覆盖）
            tool_class:  工具类（调用 create 时会实例化）
            deps_note:   依赖说明（仅用于日志，可选）

        Raises:
            ToolFactoryError: name 为空或 tool_class 不可调用
        """
        if not name or not isinstance(name, str):
            raise ToolFactoryError("工具名不能为空")
        if not isinstance(tool_class, type):
            raise ToolFactoryError(f"tool_class 必须是类，收到：{type(tool_class)}")

        is_overwrite = name in self._registry
        self._registry[name] = tool_class
        self._deps_notes[name] = deps_note
        logger.debug(
            "注册工具 %s → %s%s",
            name, tool_class.__name__,
            "（覆盖已有）" if is_overwrite else "",
        )

    # ------------------------------------------------------------------
    # 创建
    # ------------------------------------------------------------------
    def create(self, name: str, **kwargs) -> Any:
        """
        创建工具实例。

        Args:
            name: 已注册的工具名
            **kwargs: 传给工具构造函数的依赖参数
                      （如 gmail_client=..., calendar_client=..., llm_client=...）

        Returns:
            工具实例

        Raises:
            ToolNotFoundError: 工具未注册
            ToolCreateError:   实例化失败（依赖缺失、参数错误等）
        """
        tool_class = self._registry.get(name)
        if tool_class is None:
            available = self.get_available_tools()
            raise ToolNotFoundError(
                f"工具 '{name}' 未注册。已注册工具：{available}"
            )

        try:
            instance = tool_class(**kwargs)
            logger.info(
                "创建工具 %s 实例：%s",
                name, instance.__class__.__name__,
            )
            return instance
        except Exception as e:
            logger.error("创建工具 %s 失败：%s", name, e)
            raise ToolCreateError(f"创建工具 '{name}' 失败：{e}") from e

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_available_tools(self) -> List[str]:
        """
        获取已注册的工具名列表。

        Returns:
            已注册工具名列表（按注册顺序）
        """
        return list(self._registry.keys())

    def is_registered(self, name: str) -> bool:
        """判断工具是否已注册。"""
        return name in self._registry

    def get_deps_note(self, name: str) -> str:
        """获取工具的依赖说明（仅用于调试/提示）。"""
        return self._deps_notes.get(name, "")

    def unregister(self, name: str) -> bool:
        """
        注销工具。

        Args:
            name: 工具名

        Returns:
            True 表示注销成功；False 表示工具未注册
        """
        if name in self._registry:
            del self._registry[name]
            self._deps_notes.pop(name, None)
            logger.debug("注销工具 %s", name)
            return True
        return False

    def __repr__(self) -> str:
        return f"ToolFactory(tools={self.get_available_tools()})"


# ----------------------------------------------------------------------------
# 模块级单例工厂（便于全局共享）
# ----------------------------------------------------------------------------
_default_factory: ToolFactory = ToolFactory()


def get_default_factory() -> ToolFactory:
    """获取模块级默认工具工厂单例。"""
    return _default_factory


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("ToolFactory 自测（不依赖真实 Google 认证）")
    print("=" * 60)

    factory = ToolFactory()

    # 1. 默认注册
    print("\n--- 1. 默认注册工具 ---")
    tools = factory.get_available_tools()
    print(f"已注册工具：{tools}")
    assert "calendar" in tools
    assert "gmail" in tools
    assert "email_parser" in tools

    # 2. 依赖说明
    print("\n--- 2. 依赖说明 ---")
    for t in tools:
        print(f"  {t}: {factory.get_deps_note(t)}")

    # 3. 创建 email_parser（无需外部依赖，llm_client=None）
    print("\n--- 3. 创建 email_parser ---")
    parser = factory.create("email_parser", llm_client=None)
    print(f"创建成功：{parser.__class__.__name__}")
    assert hasattr(parser, "parse_email")

    # 4. 创建未注册工具 → 抛异常
    print("\n--- 4. 创建未注册工具 ---")
    try:
        factory.create("not_exist")
    except ToolNotFoundError as e:
        print(f"正确捕获异常：{e}")

    # 5. 自定义注册
    print("\n--- 5. 自定义注册 ---")

    class DummyTool:
        name = "dummy"

        def __init__(self, value: int = 0):
            self.value = value

    factory.register("dummy", DummyTool, deps_note="测试用")
    assert factory.is_registered("dummy")
    inst = factory.create("dummy", value=42)
    print(f"自定义工具创建成功：{inst.__class__.__name__}, value={inst.value}")
    assert inst.value == 42

    # 6. 注销
    print("\n--- 6. 注销工具 ---")
    ok = factory.unregister("dummy")
    print(f"注销 dummy：{ok}, 是否仍注册：{factory.is_registered('dummy')}")
    assert ok and not factory.is_registered("dummy")

    print("\n✅ ToolFactory 自测通过")

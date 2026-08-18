"""
A2AAdapter —— Agent-to-Agent 通信适配器

设计目标：
    为 Agent 间消息传递提供轻量级适配层，屏蔽底层传输细节。
    目前是内存级实现（基于队列），主要用于同一进程内 Agent 间消息传递；
    后续可扩展为基于 HTTP / WebSocket 的跨进程实现。

    与 agents/a2a 模块的关系：
    agents/a2a 是标准的 A2A 协议（AgentCard + Server + Client）实现，
    本适配器面向"业务侧"提供更简单的 send/receive/handler 注册接口。

典型用法：
    adapter = A2AAdapter(agent_card={"name": "classifier"})
    adapter.register_handler("classify_request", handle_classify)
    adapter.send_message("summarizer", {"type": "summary_request", ...})
    msg = adapter.receive_message()
"""

import logging
import queue
import threading
from typing import Any, Callable, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("a2a_adapter")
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
# A2AAdapter —— Agent-to-Agent 通信适配器
# ----------------------------------------------------------------------------
class A2AAdapter:
    """
    Agent-to-Agent 通信适配器（内存级轻量实现）。

    每个适配器实例持有一个入站消息队列（接收其他 Agent 发来的消息）
    和一个消息处理器注册表（按 message_type 分发）。

    属性：
        agent_card: Agent 元信息（如 {"name": "...", "description": "..."}）
        inbox:     入站消息队列（threadsafe Queue）
        handlers:  消息处理器表 {message_type: [handler, ...]}
    """

    def __init__(self, agent_card: Optional[Dict[str, Any]] = None):
        """
        初始化适配器。

        Args:
            agent_card: Agent 元信息字典（可包含 name / description / version 等）
        """
        self.agent_card: Dict[str, Any] = dict(agent_card) if agent_card else {}
        self.inbox: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.handlers: Dict[str, List[Callable]] = {}
        self._lock = threading.Lock()

        logger.info(
            "A2AAdapter 初始化：agent=%s",
            self.agent_card.get("name", "(unnamed)"),
        )

    # ------------------------------------------------------------------
    # 发送消息
    # ------------------------------------------------------------------
    def send_message(self, target: str, message: Dict[str, Any]) -> Dict[str, Any]:
        """
        发送消息到目标 Agent。

        当前实现：把消息投递到自身 inbox（用于自测和同进程 Agent 间通信），
        并附加 source / target / timestamp 元信息。
        真正跨 Agent 投递需要外部路由层（如 AgentRegistry）支持。

        Args:
            target:  目标 Agent 名称
            message: 消息字典（应包含 "type" 字段用于分发）

        Returns:
            投递结果字典 {"status": ..., "target": ..., "timestamp": ...}
        """
        if not isinstance(message, dict):
            message = {"payload": message}

        envelope = {
            "source": self.agent_card.get("name", "self"),
            "target": target,
            "type": message.get("type", "default"),
            "payload": message,
            "timestamp": self._now_iso(),
        }

        # 当前实现：直接放入自身 inbox（适用于测试与同进程通信）
        # 真正的多 Agent 投递由外部路由层负责
        self.inbox.put(envelope)
        logger.info(
            "发送消息：source=%s, target=%s, type=%s",
            envelope["source"], envelope["target"], envelope["type"],
        )
        return {
            "status": "queued",
            "target": target,
            "timestamp": envelope["timestamp"],
        }

    # ------------------------------------------------------------------
    # 接收消息
    # ------------------------------------------------------------------
    def receive_message(self) -> Optional[Dict[str, Any]]:
        """
        接收一条消息（非阻塞）。

        若有入站消息，取出并触发对应类型的已注册处理器，返回消息本身；
        若无消息返回 None。

        Returns:
            消息字典 或 None
        """
        try:
            message = self.inbox.get_nowait()
        except queue.Empty:
            return None

        msg_type = message.get("type", "default")
        logger.debug(
            "接收消息：source=%s, type=%s",
            message.get("source"), msg_type,
        )

        # 触发对应类型的处理器
        self._dispatch(msg_type, message)
        return message

    # ------------------------------------------------------------------
    # 注册处理器
    # ------------------------------------------------------------------
    def register_handler(
        self,
        message_type: str,
        handler: Callable[[Dict[str, Any]], None],
    ) -> None:
        """
        注册消息处理器。

        一个 message_type 可注册多个处理器，按注册顺序调用。

        Args:
            message_type: 消息类型（对应 message["type"]）
            handler:      处理函数，签名为 handler(message: dict) -> None
        """
        if not callable(handler):
            raise TypeError("handler 必须是可调用对象")
        with self._lock:
            self.handlers.setdefault(message_type, []).append(handler)
        logger.debug(
            "注册处理器：type=%s（共 %d 个）",
            message_type, len(self.handlers.get(message_type, [])),
        )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _dispatch(self, message_type: str, message: Dict[str, Any]) -> None:
        """按消息类型分发到已注册的处理器（单个失败不影响其他）。"""
        with self._lock:
            handlers = list(self.handlers.get(message_type, []))

        if not handlers:
            logger.debug("无处理器：type=%s", message_type)
            return

        for handler in handlers:
            try:
                handler(message)
            except Exception as e:
                logger.error(
                    "处理器执行失败：type=%s, error=%s", message_type, e
                )

    @staticmethod
    def _now_iso() -> str:
        """返回当前时间的 ISO 格式字符串。"""
        from datetime import datetime
        return datetime.now().isoformat(timespec="seconds")


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("A2AAdapter 自测")
    print("=" * 60)

    # 1. 初始化 + 发送 + 接收
    adapter = A2AAdapter(agent_card={"name": "classifier", "version": "1.0"})
    print(f"\nagent_card：{adapter.agent_card}")

    result = adapter.send_message("summarizer", {
        "type": "summary_request",
        "email_id": "e1",
    })
    print(f"发送结果：{result}")
    assert result["status"] == "queued"

    msg = adapter.receive_message()
    print(f"接收消息：{msg}")
    assert msg is not None
    assert msg["source"] == "classifier"
    assert msg["target"] == "summarizer"
    assert msg["payload"]["email_id"] == "e1"

    # 队列已空
    assert adapter.receive_message() is None
    print("队列已空，receive 返回 None ✅")

    # 2. 处理器注册与分发
    print("\n--- 处理器分发 ---")
    received_messages = []
    adapter.register_handler("summary_request", lambda m: received_messages.append(m["payload"]))
    adapter.register_handler("summary_request", lambda m: received_messages.append({"dup": True}))

    adapter.send_message("summarizer", {"type": "summary_request", "email_id": "e2"})
    adapter.receive_message()  # 触发处理器

    assert len(received_messages) == 2
    assert received_messages[0]["email_id"] == "e2"
    assert received_messages[1] == {"dup": True}
    print(f"处理器收到 {len(received_messages)} 条消息 ✅")

    # 3. 处理器异常隔离
    print("\n--- 处理器异常隔离 ---")
    error_count = []
    ok_count = []

    def error_handler(m):
        error_count.append(1)
        raise RuntimeError("故意失败")

    def ok_handler(m):
        ok_count.append(1)

    adapter2 = A2AAdapter({"name": "test"})
    adapter2.register_handler("test", error_handler)
    adapter2.register_handler("test", ok_handler)
    adapter2.send_message("self", {"type": "test"})
    adapter2.receive_message()

    assert len(error_count) == 1
    assert len(ok_count) == 1, "前一个处理器异常不应影响后续处理器"
    print("异常处理器不影响后续处理器 ✅")

    # 4. 无处理器的消息类型
    adapter3 = A2AAdapter({"name": "test3"})
    adapter3.send_message("self", {"type": "unknown_type"})
    msg = adapter3.receive_message()  # 不报错
    assert msg is not None
    print("无处理器时 receive 正常返回 ✅")

    # 5. 非 dict 消息容错
    adapter4 = A2AAdapter({"name": "test4"})
    adapter4.send_message("self", "纯字符串消息")
    msg = adapter4.receive_message()
    assert msg["payload"] == {"payload": "纯字符串消息"}
    print("非 dict 消息自动包装 ✅")

    print("\n✅ A2AAdapter 自测通过")

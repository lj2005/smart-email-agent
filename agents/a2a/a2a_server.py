"""
A2A (Agent-to-Agent) 协议服务端模块。

提供 A2AServer 类，用于：
- 将 AgentCard 注册到进程内共享 REGISTRY
- 接收请求并通过 middleware 链 + action 路由处理
- 支持多中间件前置处理、action 级回调注册
- 与 A2AClient 共享 REGISTRY / SERVER_HANDLERS 单例
"""

try:
    import time
    import logging
except ImportError as e:
    raise ImportError(f"核心模块导入失败: {e}")

try:
    from typing import Any, Callable, Dict, Optional
except ImportError:
    from typing_extensions import Any, Callable, Dict, Optional

try:
    from agents.a2a.agent_card import AgentCard
except ImportError:
    try:
        from .agent_card import AgentCard
    except ImportError:
        AgentCard = None
        logging.getLogger("a2a_server").warning("AgentCard 导入失败，部分功能受限")

try:
    from agents.a2a.a2a_client import REGISTRY, SERVER_HANDLERS
except ImportError:
    try:
        from .a2a_client import REGISTRY, SERVER_HANDLERS
    except ImportError:
        REGISTRY: Dict[str, Any] = {}
        SERVER_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        logging.getLogger("a2a_server").warning("无法从 a2a_client 导入 REGISTRY，使用独立字典")

logger = logging.getLogger("a2a_server")


class A2AServer:
    """
    A2A 协议服务端，实现 Agent 间通信的接收方逻辑。

    请求处理流程：
    1. 依次执行中间件链（任一中间件返回非 None 则短路直接响应）
    2. 根据 message["action"] 查找已注册的 action 回调
    3. 找到则调用 action callback，否则调用全局 handler
    4. 全局 handler 也未识别则返回 {"error": "unknown action"}

    Attributes:
        card: 本 Agent 的 AgentCard 元数据
        running: 服务是否处于运行状态
        started_at: 启动时间戳
    """

    def __init__(
        self,
        card: "AgentCard",
        handler: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    ):
        """
        初始化 A2A 服务端。

        Args:
            card: 本 Agent 的元数据卡片
            handler: 全局请求处理回调，签名 handler(message) -> response
        """
        self.card = card
        self._global_handler: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = handler
        self._action_handlers: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        self._middlewares: list = []
        self.running: bool = False
        self.started_at: Optional[float] = None
        self.request_count: int = 0
        self.error_count: int = 0
        logger.info(f"A2AServer 初始化: agent_id={card.agent_id}, name={card.name}")

    def add_middleware(
        self,
        middleware: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]],
    ) -> "A2AServer":
        """
        添加前置中间件。

        中间件按添加顺序依次执行：
        - 返回 None：继续下一个中间件
        - 返回 dict：短路，直接作为响应返回（不再执行后续中间件和 handler）

        典型用途：鉴权、限流、日志、请求校验等。

        Args:
            middleware: 中间件函数，签名 middleware(message) -> response|None

        Returns:
            self，支持链式调用
        """
        self._middlewares.append(middleware)
        logger.info(f"[{self.card.agent_id}] 中间件已添加: {getattr(middleware, '__name__', repr(middleware))}")
        return self

    def register_action(
        self,
        action: str,
        callback: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> "A2AServer":
        """
        注册 action 级处理器。

        当 message["action"] 匹配时优先调用该 callback，
        找不到才回退到全局 handler。

        Args:
            action: action 名称，如 "classify"
            callback: 处理函数，签名 callback(message) -> response

        Returns:
            self，支持链式调用
        """
        self._action_handlers[action] = callback
        logger.info(f"[{self.card.agent_id}] Action已注册: {action}")
        return self

    def unregister_action(self, action: str) -> bool:
        """
        移除已注册的 action 处理器。

        Args:
            action: action 名称

        Returns:
            成功移除返回 True
        """
        if action in self._action_handlers:
            del self._action_handlers[action]
            logger.info(f"[{self.card.agent_id}] Action已移除: {action}")
            return True
        return False

    def start(self) -> bool:
        """
        启动服务。

        memory 模式：
        - 将 card 注册到共享 REGISTRY
        - 将 handle_request 注册到共享 SERVER_HANDLERS

        Returns:
            启动成功返回 True
        """
        if self.running:
            logger.warning(f"[{self.card.agent_id}] 服务已在运行，忽略 start()")
            return False

        REGISTRY[self.card.agent_id] = self.card
        SERVER_HANDLERS[self.card.agent_id] = self.handle_request
        self.running = True
        self.started_at = time.time()
        logger.info(f"[{self.card.agent_id}] A2AServer 已启动，已注册到共享REGISTRY")
        return True

    def stop(self) -> bool:
        """
        停止服务，从 REGISTRY / SERVER_HANDLERS 中移除。

        Returns:
            成功停止返回 True
        """
        if not self.running:
            logger.warning(f"[{self.card.agent_id}] 服务未运行，忽略 stop()")
            return False

        REGISTRY.pop(self.card.agent_id, None)
        SERVER_HANDLERS.pop(self.card.agent_id, None)
        self.running = False
        uptime = time.time() - (self.started_at or 0)
        logger.info(
            f"[{self.card.agent_id}] A2AServer 已停止, "
            f"运行时长={uptime:.1f}s, 请求数={self.request_count}, 错误数={self.error_count}"
        )
        return True

    def _run_middlewares(self, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        依次执行中间件链。

        Args:
            message: 请求消息

        Returns:
            None 表示继续处理，dict 表示短路响应
        """
        for mw in self._middlewares:
            try:
                result = mw(message)
                if result is not None:
                    logger.debug(f"[{self.card.agent_id}] 中间件短路响应: {type(mw).__name__}")
                    return result if isinstance(result, dict) else {"result": result}
            except Exception as e:
                logger.exception(f"[{self.card.agent_id}] 中间件执行异常")
                return {"error": f"middleware error: {e}"}
        return None

    def handle_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """
        请求主处理入口（被 A2AClient.send 在 memory 模式下直接调用）。

        流程：
        1. 中间件链前置处理
        2. action 路由 -> action callback
        3. 回退到全局 handler
        4. 都无法处理返回 unknown action

        Args:
            message: A2A 请求消息字典

        Returns:
            响应字典
        """
        self.request_count += 1
        request_id = message.get("request_id", "?")
        action = message.get("action", "")
        source = message.get("source", "?")
        logger.debug(f"[{self.card.agent_id}] 收到请求 [{request_id}] from={source}, action={action}")

        try:
            mw_resp = self._run_middlewares(message)
            if mw_resp is not None:
                return mw_resp

            if action == "__ping__":
                logger.debug(f"[{self.card.agent_id}] 响应 ping [{request_id}]")
                return {"type": "pong", "ok": True, "agent_id": self.card.agent_id}

            if action in self._action_handlers:
                try:
                    resp = self._action_handlers[action](message)
                    if not isinstance(resp, dict):
                        resp = {"result": resp}
                    resp.setdefault("request_id", request_id)
                    return resp
                except Exception as e:
                    self.error_count += 1
                    err = f"action handler '{action}' 异常: {e}"
                    logger.exception(f"[{self.card.agent_id}] {err}")
                    return {"error": err, "request_id": request_id}

            if self._global_handler is not None:
                try:
                    resp = self._global_handler(message)
                    if not isinstance(resp, dict):
                        resp = {"result": resp}
                    resp.setdefault("request_id", request_id)
                    return resp
                except Exception as e:
                    self.error_count += 1
                    err = f"global handler 异常: {e}"
                    logger.exception(f"[{self.card.agent_id}] {err}")
                    return {"error": err, "request_id": request_id}

            self.error_count += 1
            err = "unknown action"
            logger.warning(f"[{self.card.agent_id}] {err}: {action}")
            return {"error": err, "request_id": request_id, "action": action}

        except Exception as e:
            self.error_count += 1
            err = f"handle_request 异常: {e}"
            logger.exception(f"[{self.card.agent_id}] {err}")
            return {"error": err, "request_id": request_id}

    def get_status(self) -> Dict[str, Any]:
        """
        获取服务运行状态。

        Returns:
            包含 agent_id、name、status、uptime、统计等的字典
        """
        uptime = 0.0
        if self.running and self.started_at is not None:
            uptime = round(time.time() - self.started_at, 3)
        return {
            "agent_id": self.card.agent_id,
            "name": self.card.name,
            "version": self.card.version,
            "status": "running" if self.running else "stopped",
            "started_at": self.started_at,
            "uptime_seconds": uptime,
            "request_count": self.request_count,
            "error_count": self.error_count,
            "registered_actions": list(self._action_handlers.keys()),
            "middleware_count": len(self._middlewares),
            "capabilities": list(self.card.capabilities),
            "card_status": self.card.status,
        }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s - %(levelname)s - %(message)s")

    print("=== A2AServer 自测 ===")

    if AgentCard is None:
        print("AgentCard 导入失败，跳过自测")
    else:
        REGISTRY.clear()
        SERVER_HANDLERS.clear()

        card = AgentCard(
            agent_id="test-server-01",
            name="测试服务端",
            description="用于自测的邮件处理服务",
            capabilities=["email_classification", "email_summary"],
            endpoints={"queue": "a2a.test"},
            status="active",
        )

        def classify_action(msg: Dict) -> Dict:
            content = msg.get("payload", {}).get("content", "")
            if "项目" in content:
                return {"category": "工作", "confidence": 0.92}
            return {"category": "其他", "confidence": 0.5}

        def global_handler(msg: Dict) -> Dict:
            action = msg.get("action", "")
            return {"message": f"global fallback for {action}", "echo": msg.get("payload")}

        def auth_middleware(msg: Dict) -> Optional[Dict]:
            source = msg.get("source", "")
            if source == "banned-client":
                return {"error": "forbidden", "code": 403}
            return None

        def log_middleware(msg: Dict) -> Optional[Dict]:
            aid = msg.get("request_id", "?")
            print(f"  [LOG] request {aid}: action={msg.get('action')}")
            return None

        server = A2AServer(card, handler=global_handler)
        server.add_middleware(auth_middleware).add_middleware(log_middleware)
        server.register_action("classify", classify_action)
        server.register_action(
            "summarize",
            lambda msg: {"summary": f"摘要: {msg.get('payload',{}).get('content','')[:20]}..."},
        )

        print("\n1. start() 启动服务:")
        ok = server.start()
        print(f"  启动成功: {ok}")
        print(f"  REGISTRY中存在: {card.agent_id in REGISTRY}")

        print("\n2. get_status() 状态:")
        status = server.get_status()
        for k, v in status.items():
            print(f"  {k}: {v}")

        try:
            from agents.a2a.a2a_client import A2AClient
        except ImportError:
            from .a2a_client import A2AClient

        client = A2AClient(source_agent_id="normal-client", transport="memory")
        client.register_agent(card)

        print("\n3. handle_request: classify action (action级处理器)")
        resp = client.send(
            card.agent_id,
            {"action": "classify", "payload": {"content": "项目进度汇报"}},
        )
        print(f"  响应: {resp}")

        print("\n4. handle_request: summarize action (lambda处理器)")
        resp = client.send(
            card.agent_id,
            {"action": "summarize", "payload": {"content": "这是一封很长的邮件内容..."}},
        )
        print(f"  响应: {resp}")

        print("\n5. handle_request: unknown action -> 全局handler回退")
        resp = client.send(
            card.agent_id,
            {"action": "custom_action", "payload": {"x": 1}},
        )
        print(f"  响应: {resp}")

        print("\n6. handle_request: 无handler -> unknown action错误")
        server_no_handler = A2AServer(
            AgentCard(agent_id="srv-no-handler", name="NH", description="x")
        )
        server_no_handler.start()
        client.register_agent(
            AgentCard(agent_id="srv-no-handler", name="NH", description="x")
        )
        resp = client.send("srv-no-handler", {"action": "do_something"})
        print(f"  响应: {resp}")
        server_no_handler.stop()

        print("\n7. middleware: 鉴权拦截 banned-client")
        bad_client = A2AClient(source_agent_id="banned-client", transport="memory")
        bad_client.register_agent(card)
        resp = bad_client.send(card.agent_id, {"action": "classify", "payload": {}})
        print(f"  响应: {resp}")

        print("\n8. ping 健康检查:")
        print(f"  ping ok: {client.ping(card.agent_id)}")

        print("\n9. stop() 停止服务:")
        ok = server.stop()
        print(f"  停止成功: {ok}")
        print(f"  REGISTRY中已移除: {card.agent_id not in REGISTRY}")
        print(f"  再次ping: {client.ping(card.agent_id)}")

        print("\n=== A2AServer 自测完成 ===")

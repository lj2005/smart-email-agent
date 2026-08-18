"""
A2A (Agent-to-Agent) 协议客户端模块。

提供 A2AClient 类，用于：
- 注册远端 Agent 到进程内注册表
- 按能力发现可用 Agent
- 向指定 Agent 发送请求消息
- 广播消息给所有已注册 Agent
- 健康检查 ping

支持 memory（进程内模拟）和 http 两种传输模式。
"""

try:
    import uuid
    import time
    import logging
except ImportError as e:
    raise ImportError(f"核心模块导入失败: {e}")

try:
    from typing import Any, Callable, Dict, List, Optional
except ImportError:
    from typing_extensions import Any, Callable, Dict, List, Optional

try:
    from agents.a2a.agent_card import AgentCard
except ImportError:
    try:
        from .agent_card import AgentCard
    except ImportError:
        AgentCard = None
        logging.getLogger("a2a_client").warning("AgentCard 导入失败，部分功能受限")

logger = logging.getLogger("a2a_client")

REGISTRY: Dict[str, AgentCard] = {}

SERVER_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}


class A2AClient:
    """
    A2A 协议客户端，实现 Agent 间通信的发送方逻辑。

    Attributes:
        source_agent_id: 调用方 Agent 的唯一标识
        transport: 传输模式，目前支持 "memory"（进程内）和 "http"
    """

    def __init__(self, source_agent_id: str, transport: str = "memory"):
        """
        初始化 A2A 客户端。

        Args:
            source_agent_id: 发送方 Agent 的唯一 ID
            transport: 传输模式，"memory" 或 "http"
        """
        self.source_agent_id = source_agent_id
        self.transport = transport
        logger.info(f"A2AClient 初始化: source={source_agent_id}, transport={transport}")

    def register_agent(self, card: AgentCard) -> bool:
        """
        注册远端 Agent 到进程内注册表。

        Args:
            card: AgentCard 实例，包含目标 Agent 的元数据

        Returns:
            注册成功返回 True
        """
        if AgentCard is None:
            logger.error("AgentCard 未导入，无法注册")
            return False
        REGISTRY[card.agent_id] = card
        logger.info(f"Agent 注册成功: {card.agent_id} ({card.name})")
        return True

    def unregister_agent(self, agent_id: str) -> bool:
        """
        从注册表中移除 Agent。

        Args:
            agent_id: 要移除的 Agent ID

        Returns:
            成功移除返回 True，Agent 不存在返回 False
        """
        if agent_id in REGISTRY:
            removed = REGISTRY.pop(agent_id)
            SERVER_HANDLERS.pop(agent_id, None)
            logger.info(f"Agent 注销成功: {agent_id} ({removed.name})")
            return True
        logger.warning(f"Agent 注销失败: {agent_id} 不存在")
        return False

    def discover(self, capability: str) -> List[AgentCard]:
        """
        按能力发现已注册的 Agent。

        Args:
            capability: 需要的能力标签，如 "email_classification"

        Returns:
            支持该能力的 AgentCard 列表
        """
        results: List[AgentCard] = []
        for card in REGISTRY.values():
            if card.status != "active":
                continue
            if AgentCard is not None and card.is_capable(capability):
                results.append(card)
        logger.info(f"发现能力 '{capability}': {len(results)} 个 Agent")
        return results

    def get_agents(self) -> List[AgentCard]:
        """
        获取所有已注册的 Agent 列表。

        Returns:
            所有已注册 AgentCard 的副本列表
        """
        return list(REGISTRY.values())

    def get_agent(self, agent_id: str) -> Optional[AgentCard]:
        """
        根据 ID 获取单个 AgentCard。

        Args:
            agent_id: Agent 唯一 ID

        Returns:
            AgentCard 实例，不存在返回 None
        """
        return REGISTRY.get(agent_id)

    def _build_message(
        self,
        target_agent_id: str,
        message: Optional[Dict[str, Any]],
        action: str = "",
    ) -> Dict[str, Any]:
        """
        构造标准 A2A 请求消息。

        Args:
            target_agent_id: 目标 Agent ID
            message: 用户传入的消息字典，若缺少标准字段则自动补全
            action: 当 message 无 action 时使用的默认 action

        Returns:
            完整的 A2A 消息字典
        """
        msg = dict(message or {})
        msg.setdefault("type", "request")
        msg.setdefault("action", action)
        msg.setdefault("payload", {})
        msg.setdefault("request_id", str(uuid.uuid4()))
        msg.setdefault("source", self.source_agent_id)
        msg.setdefault("target", target_agent_id)
        msg.setdefault("timestamp", time.time())
        return msg

    def send(self, target_agent_id: str, message: Dict[str, Any]) -> Dict[str, Any]:
        """
        向指定 Agent 发送请求消息并等待响应。

        memory 模式：直接从 SERVER_HANDLERS 查找回调并调用
        http 模式：暂未实现，返回错误

        Args:
            target_agent_id: 目标 Agent ID
            message: 请求消息，可只包含 action 和 payload，其他字段自动补全

        Returns:
            响应字典，出错时包含 {"error": "..."}
        """
        request_id = message.get("request_id", str(uuid.uuid4()))
        logger.info(f"发送请求 [{request_id}]: {self.source_agent_id} -> {target_agent_id}")

        if target_agent_id not in REGISTRY:
            err = f"目标 Agent 未注册: {target_agent_id}"
            logger.error(err)
            return {"error": err, "request_id": request_id}

        try:
            full_msg = self._build_message(target_agent_id, message)

            if self.transport == "memory":
                handler = SERVER_HANDLERS.get(target_agent_id)
                if handler is None:
                    err = f"目标 Agent 未启动服务: {target_agent_id}"
                    logger.error(err)
                    return {"error": err, "request_id": request_id}
                try:
                    response = handler(full_msg)
                    if not isinstance(response, dict):
                        response = {"result": response}
                    response.setdefault("request_id", request_id)
                    logger.info(f"请求 [{request_id}] 完成")
                    return response
                except Exception as e:
                    err = f"Handler 执行异常: {e}"
                    logger.exception(err)
                    return {"error": err, "request_id": request_id}

            elif self.transport == "http":
                card = REGISTRY[target_agent_id]
                http_url = card.endpoints.get("http")
                if not http_url:
                    err = f"目标 Agent 未配置 HTTP 端点: {target_agent_id}"
                    logger.error(err)
                    return {"error": err, "request_id": request_id}
                try:
                    import json

                    try:
                        import urllib.request as urlrequest
                    except ImportError:
                        return {"error": "urllib 不可用", "request_id": request_id}

                    data = json.dumps(full_msg).encode("utf-8")
                    req = urlrequest.Request(
                        http_url,
                        data=data,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlrequest.urlopen(req, timeout=30) as resp:
                        body = resp.read().decode("utf-8")
                        return json.loads(body)
                except Exception as e:
                    err = f"HTTP 请求失败: {e}"
                    logger.exception(err)
                    return {"error": err, "request_id": request_id}
            else:
                err = f"不支持的传输模式: {self.transport}"
                logger.error(err)
                return {"error": err, "request_id": request_id}

        except Exception as e:
            err = f"send() 异常: {e}"
            logger.exception(err)
            return {"error": err, "request_id": request_id}

    def broadcast(self, message: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """
        广播消息给所有已注册的活跃 Agent。

        Args:
            message: 请求消息（会为每个目标构造独立消息）

        Returns:
            字典 {agent_id: response_dict}
        """
        results: Dict[str, Dict[str, Any]] = {}
        active_ids = [aid for aid, card in REGISTRY.items() if card.status == "active"]
        logger.info(f"广播消息到 {len(active_ids)} 个活跃 Agent")
        for aid in active_ids:
            try:
                msg_copy = dict(message)
                msg_copy["request_id"] = str(uuid.uuid4())
                results[aid] = self.send(aid, msg_copy)
            except Exception as e:
                logger.exception(f"广播到 {aid} 失败")
                results[aid] = {"error": str(e)}
        return results

    def ping(self, target_agent_id: str) -> bool:
        """
        健康检查，测试目标 Agent 是否可达。

        Args:
            target_agent_id: 目标 Agent ID

        Returns:
            可达返回 True，否则 False
        """
        if target_agent_id not in REGISTRY:
            return False
        try:
            resp = self.send(
                target_agent_id,
                {"type": "ping", "action": "__ping__", "payload": {}},
            )
            return "error" not in resp
        except Exception:
            logger.exception(f"ping {target_agent_id} 异常")
            return False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s - %(levelname)s - %(message)s")

    print("=== A2AClient 自测 ===")

    if AgentCard is None:
        print("AgentCard 导入失败，跳过自测")
    else:
        card1 = AgentCard(
            agent_id="classifier-01",
            name="邮件分类器",
            description="自动分类邮件",
            capabilities=["email_classification"],
            endpoints={"queue": "a2a.classifier"},
        )
        card2 = AgentCard(
            agent_id="summarizer-01",
            name="邮件摘要器",
            description="生成邮件摘要",
            capabilities=["email_summary", "text_analysis"],
            endpoints={"queue": "a2a.summarizer"},
        )

        client = A2AClient(source_agent_id="test-client", transport="memory")
        client.register_agent(card1)
        client.register_agent(card2)

        print("\n1. get_agents() 所有Agent:")
        for c in client.get_agents():
            print(f"  - {c.agent_id}: {c.name}")

        print("\n2. discover() 按能力发现:")
        found = client.discover("email_classification")
        print(f"  email_classification: {[c.agent_id for c in found]}")
        found = client.discover("text_analysis")
        print(f"  text_analysis: {[c.agent_id for c in found]}")

        def fake_handler(msg: Dict) -> Dict:
            action = msg.get("action")
            if action == "__ping__":
                return {"type": "pong", "ok": True}
            if action == "classify":
                return {"category": "工作", "confidence": 0.95}
            if action == "summarize":
                return {"summary": "这是一封关于会议的邮件"}
            return {"error": "unknown action"}

        SERVER_HANDLERS["classifier-01"] = fake_handler
        SERVER_HANDLERS["summarizer-01"] = fake_handler

        print("\n3. send() 发送分类请求:")
        resp = client.send("classifier-01", {"action": "classify", "payload": {"content": "项目进度汇报"}})
        print(f"  响应: {resp}")

        print("\n4. send() 发送摘要请求:")
        resp = client.send("summarizer-01", {"action": "summarize", "payload": {"content": "明天开会"}})
        print(f"  响应: {resp}")

        print("\n5. send() 发送到未注册Agent:")
        resp = client.send("not-exist", {"action": "xxx"})
        print(f"  响应: {resp}")

        print("\n6. ping() 健康检查:")
        print(f"  classifier-01: {client.ping('classifier-01')}")
        print(f"  not-exist: {client.ping('not-exist')}")

        print("\n7. broadcast() 广播:")
        br = client.broadcast({"action": "__ping__"})
        for aid, r in br.items():
            print(f"  {aid}: {r}")

        print("\n=== A2AClient 自测完成 ===")

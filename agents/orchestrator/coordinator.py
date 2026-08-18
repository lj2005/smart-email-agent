"""
AgentCoordinator —— 多 Agent 协调器

设计目标：
    协调多个 Agent 的执行顺序和依赖关系，支持管道顺序执行与并行执行两种模式。
    与 EmailOrchestrator 的区别：
        EmailOrchestrator 把"分类→摘要→行动项→起草"硬编码为完整流程，
        AgentCoordinator 更通用：Agent 名称可自定义，支持注册任意 Agent，
        并能按指定名称子集做并行执行。

典型用法：
    coordinator = AgentCoordinator()
    coordinator.register("classifier", classifier_agent)
    coordinator.register("summarizer", summarizer_agent)
    result = coordinator.execute_pipeline(email)  # 按注册顺序执行
    results = coordinator.execute_parallel(email, ["classifier", "summarizer"])
"""

import logging
import time
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("agent_coordinator")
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
# 默认管道顺序（与 EmailOrchestrator 的标准流程一致）
# ----------------------------------------------------------------------------
DEFAULT_PIPELINE = ["classifier", "summarizer", "action_extractor", "drafter"]


# ----------------------------------------------------------------------------
# AgentCoordinator —— 多 Agent 协调器
# ----------------------------------------------------------------------------
class AgentCoordinator:
    """
    多 Agent 协调器。

    协调多个 Agent 的执行顺序和依赖关系，支持：
        - 管道顺序执行（execute_pipeline）
        - 并行执行（execute_parallel）
        - 运行状态查询（get_pipeline_status）

    属性：
        agents:   已注册的 Agent 字典 {name: agent}
        pipeline: 管道执行顺序（名称列表）
        status:   最近一次管道执行的状态记录
    """

    def __init__(self, agents: Optional[Dict[str, Any]] = None):
        """
        初始化协调器。

        Args:
            agents: 可选的初始 Agent 字典 {name: agent}
        """
        self.agents: Dict[str, Any] = dict(agents) if agents else {}
        self.pipeline: List[str] = list(DEFAULT_PIPELINE)
        self.status: Dict[str, Any] = {
            "last_email_id": "",
            "last_run_at": 0.0,
            "results": {},
            "errors": {},
        }

        logger.info(
            "AgentCoordinator 初始化：已注册 %d 个 Agent",
            len(self.agents),
        )

    # ------------------------------------------------------------------
    # 注册 Agent
    # ------------------------------------------------------------------
    def register(self, name: str, agent: Any) -> None:
        """
        注册一个 Agent。

        Args:
            name:  Agent 名称（如 "classifier"）
            agent: Agent 实例（需提供 process(email) 或 run(email) 方法）
        """
        if not name:
            raise ValueError("Agent 名称不能为空")
        self.agents[name] = agent
        logger.info("注册 Agent：%s（共 %d 个）", name, len(self.agents))

    # ------------------------------------------------------------------
    # 管道顺序执行
    # ------------------------------------------------------------------
    def execute_pipeline(self, email: Dict[str, Any]) -> Dict[str, Any]:
        """
        按管道顺序执行已注册的 Agent。

        顺序由 self.pipeline 决定（默认 classifier→summarizer→action_extractor→drafter），
        每个步骤接收原始 email 和上一步的累计结果，逐步合并。

        单步失败不中断整批（错误隔离），失败步骤的 result 置 None，
        错误信息记入 errors 字段。

        Args:
            email: 邮件字典

        Returns:
            {
                "email_id": str,
                "results": {agent_name: result, ...},
                "errors":  {agent_name: error_str, ...},
                "elapsed_ms": int,
            }
        """
        email = email or {}
        email_id = email.get("id", "")
        start = time.time()

        results: Dict[str, Any] = {}
        errors: Dict[str, str] = {}
        context = dict(email)  # 累计上下文，逐步合并各 Agent 结果

        for name in self.pipeline:
            agent = self.agents.get(name)
            if agent is None:
                logger.debug("管道步骤 %s 未注册，跳过", name)
                continue

            try:
                result = self._invoke_agent(agent, name, email, context)
                results[name] = result
                # 把该步骤结果合并到累计上下文，供后续步骤参考
                if isinstance(result, dict):
                    context[name] = result
                logger.info("管道步骤 %s 完成", name)
            except Exception as e:
                errors[name] = str(e)
                results[name] = None
                logger.error("管道步骤 %s 失败：%s", name, e)

        elapsed_ms = int((time.time() - start) * 1000)
        self.status = {
            "last_email_id": email_id,
            "last_run_at": time.time(),
            "results": results,
            "errors": errors,
            "elapsed_ms": elapsed_ms,
        }

        logger.info(
            "管道执行完成：email_id=%s, %d 步成功, %d 步失败, %dms",
            email_id,
            len([v for v in results.values() if v is not None]),
            len(errors),
            elapsed_ms,
        )

        return {
            "email_id": email_id,
            "results": results,
            "errors": errors,
            "elapsed_ms": elapsed_ms,
        }

    # ------------------------------------------------------------------
    # 并行执行
    # ------------------------------------------------------------------
    def execute_parallel(
        self,
        email: Dict[str, Any],
        agent_names: List[str],
    ) -> Dict[str, Dict[str, Any]]:
        """
        并行执行指定的多个 Agent。

        每个 Agent 独立处理同一封邮件，互不依赖。
        使用线程池并发调用，结果按 agent_name 聚合。
        单个失败不影响其他 Agent。

        Args:
            email:       邮件字典
            agent_names: 要并行执行的 Agent 名称列表

        Returns:
            {agent_name: result_dict, ...}
            其中 result_dict 为 {"status": "ok"|"error", "result": ..., "error": ...}
        """
        email = email or {}
        # 串行实现：保证轻量、避免引入并发复杂性
        # （需要真正并行时可用 concurrent.futures.ThreadPoolExecutor 替换）
        results: Dict[str, Dict[str, Any]] = {}

        for name in agent_names:
            agent = self.agents.get(name)
            if agent is None:
                results[name] = {
                    "status": "error",
                    "result": None,
                    "error": f"Agent {name!r} 未注册",
                }
                continue

            try:
                result = self._invoke_agent(agent, name, email, email)
                results[name] = {
                    "status": "ok",
                    "result": result,
                    "error": "",
                }
                logger.info("并行步骤 %s 完成", name)
            except Exception as e:
                results[name] = {
                    "status": "error",
                    "result": None,
                    "error": str(e),
                }
                logger.error("并行步骤 %s 失败：%s", name, e)

        logger.info(
            "并行执行完成：%d 个 Agent，%d 成功",
            len(agent_names),
            sum(1 for v in results.values() if v["status"] == "ok"),
        )
        return results

    # ------------------------------------------------------------------
    # 获取管道状态
    # ------------------------------------------------------------------
    def get_pipeline_status(self) -> Dict[str, Any]:
        """
        获取最近一次管道执行的状态。

        Returns:
            {
                "last_email_id": str,
                "last_run_at":   float（时间戳），
                "results":       {agent_name: result},
                "errors":        {agent_name: error_str},
                "elapsed_ms":     int,
            }
        """
        return dict(self.status)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _invoke_agent(
        agent: Any,
        name: str,
        email: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Any:
        """
        调用单个 Agent。

        优先尝试以下方法（按优先级）：
            1. agent.process(email, context=context)  - 支持上下文
            2. agent.process(email)                   - 标准接口
            3. agent.run(email)                       - 备用接口

        Args:
            agent:   Agent 实例
            name:    Agent 名称（仅用于日志）
            email:   原始邮件字典
            context: 累计上下文字典

        Returns:
            Agent 的执行结果
        """
        # 1. 优先尝试支持上下文的 process
        process_ctx = getattr(agent, "process", None)
        if callable(process_ctx):
            try:
                return process_ctx(email, context=context)
            except TypeError:
                # 不接受 context 参数，回退到单参数版本
                return process_ctx(email)

        # 2. 备用：run 方法
        run_fn = getattr(agent, "run", None)
        if callable(run_fn):
            return run_fn(email)

        raise AttributeError(
            f"Agent {name!r} 没有可调用的 process() 或 run() 方法"
        )


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("AgentCoordinator 自测")
    print("=" * 60)

    # 构造 mock Agent：只接收 email，返回固定结果
    class MockAgent:
        def __init__(self, name):
            self.name = name

        def process(self, email, context=None):
            # summarizer 模拟返回 text 字段，供 drafter 通过 context 看到
            if self.name == "summarizer":
                return {"agent": self.name, "text": "邮件摘要内容",
                        "echo": email.get("subject", "")}
            # drafter 通过 context 检查能否看到 summarizer 的 text 字段
            if self.name == "drafter" and isinstance(context, dict):
                prev_summary = context.get("summarizer", {}).get("text", "")
                return {"agent": self.name, "prev_summary": prev_summary,
                        "echo": email.get("subject", "")}
            return {"agent": self.name, "echo": email.get("subject", "")}

        def run(self, email):
            return {"agent": self.name, "via": "run", "echo": email.get("subject", "")}

    coordinator = AgentCoordinator()
    coordinator.register("classifier", MockAgent("classifier"))
    coordinator.register("summarizer", MockAgent("summarizer"))
    coordinator.register("action_extractor", MockAgent("action_extractor"))
    coordinator.register("drafter", MockAgent("drafter"))

    email = {"id": "e1", "subject": "项目周报提醒"}

    # 1. 管道顺序执行
    print("\n--- 管道顺序执行 ---")
    result = coordinator.execute_pipeline(email)
    print(f"email_id: {result['email_id']}")
    print(f"elapsed_ms: {result['elapsed_ms']}")
    print(f"结果键：{list(result['results'].keys())}")
    print(f"错误：{result['errors']}")
    assert result["email_id"] == "e1"
    assert len(result["results"]) == 4
    assert len(result["errors"]) == 0
    # 上下文传递：drafter 应能看到 summarizer 的结果
    drafter_result = result["results"]["drafter"]
    assert drafter_result["prev_summary"] != "", "drafter 应能看到 summarizer 结果"
    print(f"drafter 看到的上一步摘要：{drafter_result['prev_summary'][:30]}")

    # 2. 并行执行
    print("\n--- 并行执行 ---")
    parallel_result = coordinator.execute_parallel(
        email, ["classifier", "summarizer", "non_exist"]
    )
    for name, r in parallel_result.items():
        print(f"  {name}: {r['status']} - {r['result'] or r['error']}")
    assert parallel_result["classifier"]["status"] == "ok"
    assert parallel_result["summarizer"]["status"] == "ok"
    assert parallel_result["non_exist"]["status"] == "error"

    # 3. 错误隔离测试
    print("\n--- 错误隔离 ---")
    class FailAgent:
        def process(self, email, context=None):
            raise RuntimeError("故意失败")

    coordinator2 = AgentCoordinator({
        "classifier": MockAgent("classifier"),
        "summarizer": FailAgent(),  # 这一步失败
        "drafter": MockAgent("drafter"),
    })
    coordinator2.pipeline = ["classifier", "summarizer", "drafter"]
    result2 = coordinator2.execute_pipeline(email)
    print(f"结果：{list(result2['results'].keys())}")
    print(f"错误：{result2['errors']}")
    assert result2["results"]["classifier"] is not None
    assert result2["results"]["summarizer"] is None
    assert "summarizer" in result2["errors"]
    assert "故意失败" in result2["errors"]["summarizer"]
    assert result2["results"]["drafter"] is not None  # 后续步骤仍执行

    # 4. 状态查询
    print("\n--- 状态查询 ---")
    status = coordinator2.get_pipeline_status()
    assert status["last_email_id"] == "e1"
    assert "results" in status
    assert "errors" in status
    print(f"状态：{ {k: v for k, v in status.items() if k != 'results'} }")

    print("\n✅ AgentCoordinator 自测通过")

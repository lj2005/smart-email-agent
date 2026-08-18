"""
BaseAgent —— 所有 Agent 的基类，支持两种执行模式 + 工具系统

设计目标：
    提供统一的 Agent 接口，支持 Simple / Plan-and-Solve 两种模式，
    外加 Tool 工具系统供子类按需使用，子类只需定义 prompt 模板和工具。

模式对比：
    ┌──────────────┬──────────┬──────────────────────────────────┐
    │ 模式         │ LLM调用  │ 适用场景                          │
    ├──────────────┼──────────┼──────────────────────────────────┤
    │ Simple       │ 1 次     │ 分类、摘要、抽取等一步到位的任务   │
    │ Plan-Solve   │ N+1 次   │ 步骤较多但流程可预先规划的任务     │
    └──────────────┴──────────┴──────────────────────────────────┘

    注：子类 EmailDrafter 在 Simple 之上扩展了 Tool 模式
        （代码驱动工具调用 + 1 次 LLM 起草），不走传统 ReAct 多轮循环。

分层降级原则（token 消耗从低到高）：
    能用代码(if-else)就不用 LLM    → 成本 0
    能用 Simple 就不用 Plan        → 成本最低
    只有步骤明确且 Simple 搞不定时才用 Plan → 成本可控

典型子类用法：
    class EmailClassifier(BaseAgent):
        def __init__(self, llm_client):
            super().__init__(
                llm_client=llm_client,
                name="email_classifier",
                system_prompt="你是一个邮件分类助手...",
            )

        def classify(self, email_content):
            return self.execute(email_content)

依赖：
    external.llm_client.LLMClient
"""

import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from external.llm_client import LLMClient, LLMRequestError


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("base_agent")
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
# 异常定义
# ----------------------------------------------------------------------------
class AgentError(Exception):
    """Agent 基础异常"""


class AgentConfigError(AgentError):
    """配置错误"""


class AgentExecutionError(AgentError):
    """执行错误"""


# ----------------------------------------------------------------------------
# 工具定义（供 Tool 模式的 Agent 使用）
# ----------------------------------------------------------------------------
class Tool:
    """
    工具定义，供 Agent 在 Tool 模式下调用。

    一个工具包含：
        - name:       工具名称
        - description: 工具描述
        - func:       实际执行的 Python 函数

    示例：
        def read_email(email_id):
            return gmail_client.get_email_detail(email_id)

        tool = Tool(
            name="read_email",
            description="根据邮件ID读取邮件内容",
            func=read_email,
        )
    """

    def __init__(self, name: str, description: str, func: Callable):
        self.name = name
        self.description = description
        self.func = func

    def run(self, **kwargs) -> str:
        """执行工具，返回字符串结果。"""
        try:
            result = self.func(**kwargs)
            # 统一转成字符串，方便 LLM 阅读
            if isinstance(result, str):
                return result
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as e:
            return f"工具执行出错：{e}"

    def to_prompt(self) -> str:
        """生成给 LLM 看的工具描述。"""
        return f"- {self.name}: {self.description}"


# LLM 调用重试配置
MAX_RETRIES = 3
RETRY_BASE_WAIT = 2  # 指数退避基数（秒），第n次等待 2^n 秒


# ----------------------------------------------------------------------------
# BaseAgent —— Agent 基类
# ----------------------------------------------------------------------------
class BaseAgent:
    """
    所有 Agent 的基类，支持 Simple / Plan-and-Solve 两种模式 + 工具系统。

    子类只需：
        1. 在 __init__ 中设置 system_prompt
        2. 调用 execute() / execute_with_plan() 之一
        3. 可选：注册工具（Tool 模式的子类需要，如 EmailDrafter）

    属性：
        llm_client:     LLM 客户端实例
        name:           Agent 名称（用于日志标识）
        system_prompt:  系统提示词（定义 Agent 的"人设"）
        tools:          可用工具列表（Tool 模式使用）
        stats:          运行统计（调用次数、token 消耗）
    """

    def __init__(
        self,
        llm_client: LLMClient,
        name: str,
        system_prompt: str,
        tools: Optional[List[Tool]] = None,
    ):
        """
        初始化 Agent。

        Args:
            llm_client:    LLM 客户端实例（外部传入，复用连接）
            name:          Agent 名称，用于日志
            system_prompt: 系统提示词，定义 Agent 的角色和行为
            tools:         可用工具列表，Tool 模式子类必需
        """
        self.llm = llm_client
        self.name = name
        self.system_prompt = system_prompt
        self.tools: List[Tool] = tools or []

        # 运行统计
        self.stats = {
            "total_calls": 0,        # 总调用次数
            "total_tokens": 0,       # 总 token 消耗
            "mode_usage": {          # 各模式使用次数
                "simple": 0,
                "plan": 0,
                "tool": 0,
            },
        }

        logger.debug(
            "Agent[%s] 初始化完成，工具数=%d", name, len(self.tools)
        )

    # ------------------------------------------------------------------
    # 工具管理
    # ------------------------------------------------------------------
    def add_tool(self, tool: Tool) -> None:
        """添加一个工具。"""
        self.tools.append(tool)
        logger.debug("Agent[%s] 添加工具: %s", self.name, tool.name)

    def get_tool(self, name: str) -> Optional[Tool]:
        """按名称获取工具。"""
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None

    # ------------------------------------------------------------------
    # 模式 1：Simple（单次推理，token 消耗最低）
    # ------------------------------------------------------------------
    def execute(
        self,
        input_text: str,
        temperature: float = 0.5,
        output_json: bool = False,
        schema: Optional[Dict[str, str]] = None,
    ) -> Any:
        """
        Simple 模式：单次 LLM 调用，一步到位。

        适用场景：分类、摘要、信息抽取等简单任务。
        Token 消耗：最低（1 次调用）。

        Args:
            input_text:    用户输入（任务描述 + 数据）
            temperature:   生成温度（分类/抽取建议 0-0.3，生成建议 0.5-0.7）
            output_json:   是否要求 JSON 输出
            schema:        JSON 字段结构描述

        Returns:
            output_json=True  → Dict（解析后的 JSON）
            output_json=False → str（文本回复）

        示例：
            # 文本输出
            reply = agent.execute("总结这封邮件：...")

            # JSON 输出
            result = agent.execute(
                "分类这封邮件：...",
                output_json=True,
                schema={"category": "str", "confidence": "float"},
            )
        """
        self.stats["total_calls"] += 1
        self.stats["mode_usage"]["simple"] += 1
        tokens_before = self.llm.get_stats()["total_tokens"]
        start_time = time.time()

        logger.info("Agent[%s] Simple 模式执行", self.name)
        logger.debug("  输入长度：%d 字符", len(input_text))

        try:
            if output_json:
                result = self._retry(
                    lambda: self.llm.chat_json(
                        message=input_text,
                        system_prompt=self.system_prompt,
                        schema=schema,
                        temperature=temperature,
                    )
                )
            else:
                result = self._retry(
                    lambda: self.llm.chat(
                        message=input_text,
                        system_prompt=self.system_prompt,
                        temperature=temperature,
                    )
                )

            elapsed = time.time() - start_time
            self._update_token_stats(tokens_before)
            logger.info(
                "Agent[%s] Simple 完成，耗时 %.1fs，返回类型=%s",
                self.name, elapsed, type(result).__name__,
            )
            return result

        except LLMRequestError as e:
            logger.error("Agent[%s] Simple 执行失败：%s", self.name, e)
            raise AgentExecutionError(f"Simple 模式执行失败：{e}") from e

    # ------------------------------------------------------------------
    # 模式 2：Plan-and-Solve（先规划再执行，token 消耗中等）
    # ------------------------------------------------------------------
    def execute_with_plan(
        self,
        input_text: str,
        temperature: float = 0.5,
        max_steps: int = 5,
    ) -> Dict[str, Any]:
        """
        Plan-and-Solve 模式：先让 LLM 制定计划，再逐步执行。

        适用场景：步骤较多但流程可预先规划的任务。
        Token 消耗：中等（1 次规划 + N 次执行）。

        流程：
            1. LLM 根据任务生成一个步骤列表（JSON 格式）
            2. 逐步执行每个步骤（每步一次 LLM 调用）
            3. 汇总所有步骤的结果

        Args:
            input_text:   用户输入（任务描述 + 数据）
            temperature:  生成温度
            max_steps:    最大步骤数（防止无限规划，默认 5）

        Returns:
            {
                "plan": ["步骤1", "步骤2", ...],   # 生成的计划
                "results": [结果1, 结果2, ...],    # 各步执行结果
                "final": "汇总结果",               # 最终汇总
            }

        示例：
            result = agent.execute_with_plan(
                "处理这封邮件：1.分类 2.摘要 3.提取行动项"
            )
            print(result["final"])
        """
        self.stats["total_calls"] += 1
        self.stats["mode_usage"]["plan"] += 1
        tokens_before = self.llm.get_stats()["total_tokens"]
        start_time = time.time()

        logger.info("Agent[%s] Plan-and-Solve 模式执行", self.name)
        logger.debug("  输入长度：%d 字符，max_steps=%d", len(input_text), max_steps)

        try:
            # 第 1 步：生成计划
            plan_prompt = (
                f"任务：{input_text}\n\n"
                f"请把这个任务分解成最多 {max_steps} 个步骤。"
                f"每个步骤应该是可以用文字描述的子任务。\n"
                f"返回 JSON 格式：{{\"steps\": [\"步骤1\", \"步骤2\", ...]}}"
            )

            plan_result = self._retry(
                lambda: self.llm.chat_json(
                    message=plan_prompt,
                    system_prompt=self.system_prompt + "\n你是一个任务规划专家。",
                    temperature=0.3,  # 规划用低温度，保证稳定
                )
            )

            steps = plan_result.get("steps", [])
            if not steps:
                raise AgentExecutionError("LLM 未生成有效计划")

            # 限制步骤数
            steps = steps[:max_steps]
            logger.info("Agent[%s] 计划生成：%d 个步骤", self.name, len(steps))
            for i, step in enumerate(steps, 1):
                logger.debug("  步骤%d：%s", i, step)

            # 第 2 步：逐步执行
            results = []
            for i, step in enumerate(steps, 1):
                logger.info("Agent[%s] 执行步骤 %d/%d", self.name, i, len(steps))

                step_prompt = (
                    f"原始任务：{input_text}\n"
                    f"当前步骤：{step}\n"
                    f"已完成步骤：{json.dumps(results, ensure_ascii=False) if results else '无'}\n\n"
                    f"请执行当前步骤，返回该步骤的结果。"
                )

                step_result = self._retry(
                    lambda: self.llm.chat(
                        message=step_prompt,
                        system_prompt=self.system_prompt,
                        temperature=temperature,
                    )
                )
                results.append(step_result)

            # 第 3 步：汇总结果
            logger.info("Agent[%s] 汇总结果", self.name)
            summary_prompt = (
                f"原始任务：{input_text}\n"
                f"各步骤结果：\n"
            )
            for i, (step, result) in enumerate(zip(steps, results), 1):
                summary_prompt += f"  步骤{i}（{step}）：{result}\n"
            summary_prompt += "\n请汇总所有步骤，给出最终结果。"

            final = self._retry(
                lambda: self.llm.chat(
                    message=summary_prompt,
                    system_prompt=self.system_prompt,
                    temperature=temperature,
                )
            )

            elapsed = time.time() - start_time
            self._update_token_stats(tokens_before)
            logger.info(
                "Agent[%s] Plan-Solve 完成，耗时 %.1fs，%d 个步骤",
                self.name, elapsed, len(steps),
            )

            return {
                "plan": steps,
                "results": results,
                "final": final,
            }

        except LLMRequestError as e:
            logger.error("Agent[%s] Plan-Solve 执行失败：%s", self.name, e)
            raise AgentExecutionError(f"Plan-Solve 模式执行失败：{e}") from e

    # ------------------------------------------------------------------
    # 内部工具方法：重试 / token统计
    # ------------------------------------------------------------------
    def _retry(self, func: Callable, max_retries: int = MAX_RETRIES) -> Any:
        """
        带指数退避的重试包装器。

        当 LLM 调用因限流、超时等临时错误失败时，自动重试。
        第 n 次重试等待 RETRY_BASE_WAIT ^ n 秒（1s, 2s, 4s...）。

        Args:
            func:        要执行的函数（无参数，通常用 lambda 包装）
            max_retries:  最大重试次数

        Returns:
            函数的返回值

        Raises:
            最后一次重试仍失败时，抛出原始异常
        """
        last_error = None
        for attempt in range(1, max_retries + 1):
            try:
                return func()
            except LLMRequestError as e:
                last_error = e
                if attempt == max_retries:
                    logger.error(
                        "Agent[%s] 调用失败，已达最大重试 %d 次：%s",
                        self.name, max_retries, e,
                    )
                    raise
                wait = RETRY_BASE_WAIT ** attempt
                logger.warning(
                    "Agent[%s] 调用失败，%ds 后重试（%d/%d）：%s",
                    self.name, wait, attempt, max_retries, e,
                )
                time.sleep(wait)
        raise last_error  # 不会走到这里，防御性代码

    def _update_token_stats(self, tokens_before: int) -> None:
        """
        计算本次执行的 token 增量并累加到 Agent 统计。

        修复 P0 问题：多 Agent 共享 LLM Client 时，
        直接赋值 LLM 累计 token 会导致统计互相覆盖。
        改为计算调用前后的差值，只累加本 Agent 的消耗。

        Args:
            tokens_before: 本次执行前 LLM Client 的累计 token 数
        """
        tokens_after = self.llm.get_stats()["total_tokens"]
        delta = tokens_after - tokens_before
        self.stats["total_tokens"] += delta

    def get_stats(self) -> Dict[str, Any]:
        """返回 Agent 运行统计。"""
        return self.stats

    def reset_stats(self) -> None:
        """重置统计（不影响 LLM 客户端的统计）。"""
        self.stats = {
            "total_calls": 0,
            "total_tokens": 0,
            "mode_usage": {"simple": 0, "plan": 0, "tool": 0},
        }

    def __repr__(self) -> str:
        return (
            f"BaseAgent(name={self.name!r}, "
            f"tools={len(self.tools)}, "
            f"calls={self.stats['total_calls']})"
        )


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("BaseAgent 自测（需要配置好 .env 中的 LLM）")
    print("=" * 60)

    from external.llm_client import create_client_from_env

    try:
        llm = create_client_from_env()

        # 创建一个测试 Agent
        agent = BaseAgent(
            llm_client=llm,
            name="test_agent",
            system_prompt="你是一个有用的助手，回答简洁明了。",
        )

        # 测试 Simple 模式
        print("\n--- 测试 Simple 模式 ---")
        result = agent.execute("用一句话解释什么是 AI Agent")
        print(f"结果：{result}")

        # 测试 Simple + JSON 模式
        print("\n--- 测试 Simple + JSON 模式 ---")
        result = agent.execute(
            "分析这句话：'明天下午3点开会'",
            output_json=True,
            schema={"event": "事件", "time": "时间", "type": "类型"},
        )
        print(f"JSON 结果：{json.dumps(result, ensure_ascii=False, indent=2)}")

        # 测试 Plan-and-Solve 模式
        print("\n--- 测试 Plan-and-Solve 模式 ---")
        result = agent.execute_with_plan(
            "写一封请假邮件，需要：1.说明原因 2.说明时间 3.安排工作交接",
            max_steps=3,
        )
        print(f"计划：{result['plan']}")
        print(f"最终结果：{result['final'][:200]}...")

        # 统计
        print("\n--- 运行统计 ---")
        print(json.dumps(agent.get_stats(), ensure_ascii=False, indent=2))

    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()

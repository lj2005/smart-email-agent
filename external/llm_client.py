"""
LLM 客户端 —— 统一封装云端（阿里百炼）和本地（Ollama）大模型

设计目标：
    一套接口，通过 .env 配置切换云端/本地模型，让上层 Agent 无需关心底层差异。

核心思路：
    阿里百炼和 Ollama 都兼容 OpenAI API 格式，因此统一用 openai SDK 调用，
    只需切换 base_url / api_key / model 三个参数。

支持的后端：
    - cloud : 阿里百炼（DashScope OpenAI 兼容模式）
              国内直连，无需代理，有免费额度
    - local : Ollama（本地部署）
              纯本地运行，无需网络，完全免费

典型用法：
    client = LLMClient()                    # 自动从 .env 读取配置
    reply = client.chat("你好，介绍一下自己")
    print(reply)

    # 带系统提示词的多轮对话
    reply = client.chat(
        "帮我分类这封邮件",
        system_prompt="你是一个邮件分类助手",
        history=[{"role": "user", "content": "上一轮的内容"}],
    )

    # 结构化输出（JSON）
    result = client.chat_json(
        "分析这封邮件，返回 {\"category\": ..., \"priority\": ...}",
        schema={"category": "str", "priority": "int"},
    )

依赖：
    openai >= 1.0.0
    python-dotenv
"""

import os
import json
import logging
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

try:
    from openai import OpenAI
    _OPENAI_OK = True
except ImportError:
    _OPENAI_OK = False


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("llm_client")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [llm_client] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 异常定义
# ----------------------------------------------------------------------------
class LLMClientError(Exception):
    """LLM 客户端基础异常"""


class LLMConfigError(LLMClientError):
    """配置错误（缺少 API Key、模型名等）"""


class LLMRequestError(LLMClientError):
    """API 调用错误（网络、限流、模型错误等）"""


# ----------------------------------------------------------------------------
# LLMClient —— 统一 LLM 接口
# ----------------------------------------------------------------------------
class LLMClient:
    """
    统一 LLM 客户端，支持云端（阿里百炼）和本地（Ollama）。

    通过 .env 的 LLM_PROVIDER 切换后端：
        LLM_PROVIDER=cloud  → 阿里百炼（DASHSCOPE_API_KEY / DASHSCOPE_MODEL）
        LLM_PROVIDER=local  → Ollama（OLLAMA_BASE_URL / OLLAMA_MODEL）

    两者都兼容 OpenAI API 格式，底层用同一个 openai SDK 调用。
    """

    def __init__(
        self,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """
        初始化 LLM 客户端。

        参数优先级：显式参数 > .env 环境变量 > 默认值。

        Args:
            provider: "cloud"（阿里百炼）或 "local"（Ollama）
            api_key:  API 密钥
            base_url: API 端点 URL
            model:    模型名称
        """
        if not _OPENAI_OK:
            raise ImportError(
                "缺少 openai 依赖，请安装：pip install openai python-dotenv"
            )

        load_dotenv()

        # 确定 provider
        self.provider = (provider or os.getenv("LLM_PROVIDER", "cloud")).lower().strip()
        if self.provider not in ("cloud", "local"):
            raise LLMConfigError(
                f"不支持的 LLM_PROVIDER: {self.provider}，请用 'cloud' 或 'local'"
            )

        # 根据 provider 读取配置
        if self.provider == "cloud":
            self.api_key = api_key or os.getenv("DASHSCOPE_API_KEY", "")
            self.base_url = base_url or os.getenv(
                "DASHSCOPE_BASE_URL",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
            self.model = model or os.getenv("DASHSCOPE_MODEL", "qwen-plus")
            if not self.api_key:
                raise LLMConfigError(
                    "阿里百炼 API Key 未配置！\n"
                    "请在 .env 中设置 DASHSCOPE_API_KEY\n"
                    "获取地址：https://bailian.console.aliyun.com/"
                )
        else:  # local
            self.api_key = api_key or os.getenv("OLLAMA_API_KEY", "ollama")
            self.base_url = base_url or os.getenv(
                "OLLAMA_BASE_URL", "http://localhost:11434/v1"
            )
            self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

        # 创建 OpenAI 客户端（百炼和 Ollama 都兼容此接口）
        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
        )

        # 统计信息
        self._total_calls = 0
        self._total_tokens = 0

        logger.info("LLMClient 初始化：")
        logger.info("  provider = %s", self.provider)
        logger.info("  base_url = %s", self.base_url)
        logger.info("  model    = %s", self.model)
        logger.info("  api_key  = %s", self._mask_key(self.api_key))

    @staticmethod
    def _mask_key(key: str) -> str:
        """脱敏显示 API Key（只显示前 4 位和后 4 位）。"""
        if not key or len(key) <= 8:
            return "***"
        return f"{key[:4]}...{key[-4:]}"

    # ------------------------------------------------------------------
    # 核心方法：chat（文本对话）
    # ------------------------------------------------------------------
    def chat(
        self,
        message: str,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
    ) -> str:
        """
        发送对话请求，返回文本回复。

        Args:
            message:        用户消息（本轮输入）
            system_prompt:  系统提示词（定义 AI 角色/行为，可选）
            history:        历史对话记录，格式 [{"role":"user","content":"..."},
                                              {"role":"assistant","content":"..."}]
            temperature:    生成温度（0=确定性，1=创造性，默认 0.7）
            max_tokens:     最大生成 token 数（None=模型默认）
            model:          临时指定模型（None=用初始化时的模型）

        Returns:
            AI 回复的文本内容

        Raises:
            LLMRequestError: API 调用失败
        """
        # 构建 messages 列表
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": message})

        return self._call(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            model=model,
        )

    # ------------------------------------------------------------------
    # 结构化输出：chat_json（返回解析后的字典）
    # ------------------------------------------------------------------
    def chat_json(
        self,
        message: str,
        system_prompt: Optional[str] = None,
        schema: Optional[Dict[str, str]] = None,
        temperature: float = 0.3,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        发送请求并要求返回 JSON 格式结果，自动解析为字典。

        Agent 开发中常用：分类、信息抽取、结构化判断等任务需要 JSON 输出。

        Args:
            message:        用户消息
            system_prompt:  系统提示词
            schema:         期望的 JSON 结构描述，如 {"category": "str", "priority": "int"}
                            会拼接到 prompt 中指导模型输出
            temperature:    生成温度（结构化输出建议用低温度 0.3）
            model:          临时指定模型

        Returns:
            解析后的 JSON 字典

        Raises:
            LLMRequestError: API 调用失败或 JSON 解析失败
        """
        # 构建 JSON 输出指令
        json_instruction = "请严格以 JSON 格式返回结果，不要包含任何其他文字。"
        if schema:
            fields_desc = "\n".join(
                f"  - {k}: {v}" for k, v in schema.items()
            )
            json_instruction += f"\nJSON 字段结构：\n{fields_desc}"

        full_prompt = f"{message}\n\n{json_instruction}"
        full_system = (system_prompt or "你是一个有用的助手。") + "\n你必须只返回 JSON。"

        raw = self.chat(
            message=full_prompt,
            system_prompt=full_system,
            temperature=temperature,
            model=model,
        )

        return self._parse_json(raw)

    @staticmethod
    def _parse_json(text: str) -> Dict[str, Any]:
        """从模型回复中提取并解析 JSON（兼容代码块包裹的情况）。"""
        text = text.strip()

        # 去除可能的 markdown 代码块 ```json ... ```
        if text.startswith("```"):
            lines = text.split("\n")
            # 去掉首尾的 ``` 行
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            # 尝试找到第一个 { 和最后一个 } 之间的内容
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except json.JSONDecodeError:
                    pass
            raise LLMRequestError(
                f"模型返回内容无法解析为 JSON：{e}\n原始内容：{text[:200]}"
            ) from e

    # ------------------------------------------------------------------
    # 底层调用（统一入口）
    # ------------------------------------------------------------------
    def _call(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model: Optional[str] = None,
    ) -> str:
        """底层 OpenAI 兼容 API 调用。"""
        use_model = model or self.model
        self._total_calls += 1

        logger.debug(
            "[%s] 调用 %s，消息数=%d，temperature=%.1f",
            self.provider, use_model, len(messages), temperature,
        )

        try:
            kwargs: Dict[str, Any] = {
                "model": use_model,
                "messages": messages,
                "temperature": temperature,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens

            response = self.client.chat.completions.create(**kwargs)

            content = response.choices[0].message.content or ""

            # 统计 token 用量
            if response.usage:
                self._total_tokens += response.usage.total_tokens
                logger.debug(
                    "  token 用量：prompt=%d, completion=%d, total=%d",
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens,
                    response.usage.total_tokens,
                )

            logger.debug("  回复长度：%d 字符", len(content))
            return content

        except Exception as e:
            logger.error("[%s] 调用失败：%s", self.provider, e)
            raise LLMRequestError(f"LLM 调用失败：{e}") from e

    # ------------------------------------------------------------------
    # 流式输出（逐字返回，适合前端实时显示）
    # ------------------------------------------------------------------
    def chat_stream(
        self,
        message: str,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        temperature: float = 0.7,
        model: Optional[str] = None,
    ):
        """
        流式对话，逐字 yield 返回内容（生成器）。

        适用场景：前端实时显示 AI 回复、长文本生成。

        Args:
            同 chat() 方法

        Yields:
            每次返回一小段文本（str）
        """
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": message})

        use_model = model or self.model
        logger.debug("[%s] 流式调用 %s", self.provider, use_model)

        try:
            stream = self.client.chat.completions.create(
                model=use_model,
                messages=messages,
                temperature=temperature,
                stream=True,
            )
            for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        except Exception as e:
            logger.error("[%s] 流式调用失败：%s", self.provider, e)
            raise LLMRequestError(f"流式调用失败：{e}") from e

    # ------------------------------------------------------------------
    # 统计 & 工具方法
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, int]:
        """返回调用统计：总调用次数、总 token 消耗。"""
        return {
            "total_calls": self._total_calls,
            "total_tokens": self._total_tokens,
        }

    def test_connection(self) -> bool:
        """
        快速测试连接是否正常（发一条简单消息）。

        Returns:
            True=连接正常，False=连接失败
        """
        try:
            reply = self.chat("说'你好'两个字", temperature=0, max_tokens=10)
            logger.info("连接测试成功，模型回复：%s", reply.strip())
            return True
        except Exception as e:
            logger.error("连接测试失败：%s", e)
            return False

    def close(self) -> None:
        """释放资源。"""
        logger.info(
            "LLMClient 关闭。统计：调用 %d 次，消耗 %d tokens",
            self._total_calls, self._total_tokens,
        )

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# ----------------------------------------------------------------------------
# 便捷工厂
# ----------------------------------------------------------------------------
def create_client_from_env() -> LLMClient:
    """从 .env 配置创建 LLM 客户端。"""
    return LLMClient()


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("LLM 客户端自测")
    print("=" * 60)

    try:
        with create_client_from_env() as client:
            # 1. 连接测试
            print("\n--- 1. 连接测试 ---")
            if not client.test_connection():
                print("连接失败，请检查配置。")
                exit(1)

            # 2. 基础对话
            print("\n--- 2. 基础对话 ---")
            reply = client.chat(
                "用一句话解释什么是 AI Agent",
                system_prompt="你是一个技术科普助手，回答简洁明了。",
                temperature=0.5,
            )
            print(f"回复：{reply}")

            # 3. 结构化 JSON 输出
            print("\n--- 3. JSON 结构化输出 ---")
            result = client.chat_json(
                message="分析这句话：'明天下午3点开会讨论产品发布'",
                system_prompt="你是一个信息抽取助手。",
                schema={
                    "event": "事件名称",
                    "time": "时间",
                    "type": "事件类型(meeting/deadline/reminder)",
                },
            )
            print(f"JSON 结果：{json.dumps(result, ensure_ascii=False, indent=2)}")

            # 4. 统计
            print("\n--- 4. 调用统计 ---")
            print(client.get_stats())

    except LLMClientError as e:
        print(f"\n[错误] {e}")

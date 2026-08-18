"""
Embedding 客户端 —— 封装阿里百炼（DashScope）的 text-embedding API

设计目标：
    一套接口，把文本转向量，供向量检索（VectorStore）使用。

核心思路：
    阿里百炼兼容 OpenAI API 格式，因此统一用 openai SDK 调用 embeddings 接口，
    只需切换 base_url / api_key / model 三个参数。

默认模型：
    text-embedding-v3（1024 维）—— 阿里百炼通用文本向量模型

典型用法：
    client = EmbeddingClient()                       # 自动从 .env 读取配置
    vec = client.embed_one("帮我查一下上周的会议纪要")
    print(len(vec))                                  # 1024

    vecs = client.embed(["邮件一正文", "邮件二正文"])  # 批量
    print(len(vecs), len(vecs[0]))                   # 2 1024

依赖：
    openai >= 1.0.0
    python-dotenv
"""

import os
import time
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
logger = logging.getLogger("embedding_client")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [embedding_client] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 异常定义
# ----------------------------------------------------------------------------
class EmbeddingClientError(Exception):
    """Embedding 客户端基础异常"""


class EmbeddingConfigError(EmbeddingClientError):
    """配置错误（缺少 API Key、模型名等）"""


class EmbeddingRequestError(EmbeddingClientError):
    """API 调用错误（网络、限流、模型错误等）"""


# ----------------------------------------------------------------------------
# EmbeddingClient —— 统一 Embedding 接口
# ----------------------------------------------------------------------------
class EmbeddingClient:
    """
    Embedding 客户端，封装阿里百炼 text-embedding API。

    通过 .env 读取配置：
        DASHSCOPE_API_KEY   —— 阿里百炼 API Key
        DASHSCOPE_BASE_URL  —— OpenAI 兼容端点
        DASHSCOPE_EMBEDDING_MODEL —— 向量模型名（默认 text-embedding-v3）

    阿里百炼兼容 OpenAI 接口，底层用同一个 openai SDK 调用。
    """

    # 默认模型与维度
    DEFAULT_MODEL = "text-embedding-v3"
    DEFAULT_DIM = 1024
    # 阿里百炼 text-embedding-v3 单次请求建议不超过 25 条，这里保守取 10
    DEFAULT_BATCH_SIZE = 10
    # 默认重试次数
    DEFAULT_MAX_RETRIES = 3
    # 重试退避基数（秒）
    DEFAULT_RETRY_BACKOFF = 1.0

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        dim: Optional[int] = None,
        max_retries: Optional[int] = None,
        batch_size: Optional[int] = None,
    ):
        """
        初始化 Embedding 客户端。

        参数优先级：显式参数 > .env 环境变量 > 默认值。

        Args:
            api_key:     API 密钥
            base_url:    API 端点 URL
            model:       向量模型名称（默认 text-embedding-v3）
            dim:         向量维度（默认 1024）
            max_retries: 调用失败时的最大重试次数（默认 3）
            batch_size:  单次请求最大文本条数（默认 10）
        """
        if not _OPENAI_OK:
            raise ImportError(
                "缺少 openai 依赖，请安装：pip install openai python-dotenv"
            )

        load_dotenv()

        self.api_key = api_key or os.getenv("DASHSCOPE_API_KEY", "")
        self.base_url = base_url or os.getenv(
            "DASHSCOPE_BASE_URL",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        self.model = model or os.getenv(
            "DASHSCOPE_EMBEDDING_MODEL", self.DEFAULT_MODEL
        )
        self.dim = dim or int(
            os.getenv("DASHSCOPE_EMBEDDING_DIM", str(self.DEFAULT_DIM))
        )
        self.max_retries = (
            max_retries if max_retries is not None else self.DEFAULT_MAX_RETRIES
        )
        self.batch_size = (
            batch_size if batch_size is not None else self.DEFAULT_BATCH_SIZE
        )

        if not self.api_key:
            raise EmbeddingConfigError(
                "阿里百炼 API Key 未配置！\n"
                "请在 .env 中设置 DASHSCOPE_API_KEY\n"
                "获取地址：https://bailian.console.aliyun.com/"
            )

        # 创建 OpenAI 客户端（百炼兼容此接口）
        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
        )

        # 统计信息
        self._total_calls = 0
        self._total_texts = 0
        self._total_retries = 0
        self._total_errors = 0

        logger.info("EmbeddingClient 初始化：")
        logger.info("  base_url = %s", self.base_url)
        logger.info("  model    = %s", self.model)
        logger.info("  dim      = %d", self.dim)
        logger.info("  api_key  = %s", self._mask_key(self.api_key))

    @staticmethod
    def _mask_key(key: str) -> str:
        """脱敏显示 API Key（只显示前 4 位和后 4 位）。"""
        if not key or len(key) <= 8:
            return "***"
        return f"{key[:4]}...{key[-4:]}"

    # ------------------------------------------------------------------
    # 核心方法：embed（批量生成向量）
    # ------------------------------------------------------------------
    def embed(self, texts: List[str]) -> List[List[float]]:
        """
        批量生成向量。

        内部按 batch_size 分批发送给 API，最后汇总返回。

        Args:
            texts: 待向量化的文本列表

        Returns:
            与 texts 等长的向量列表，每条是 dim 维浮点列表

        Raises:
            EmbeddingRequestError: API 调用失败（重试耗尽后仍失败）
        """
        if not texts:
            return []

        # 统一为字符串
        normalized = [t if t is not None else "" for t in texts]

        all_vectors: List[List[float]] = []
        total = len(normalized)

        for start in range(0, total, self.batch_size):
            batch = normalized[start : start + self.batch_size]
            batch_vectors = self._call_with_retry(batch)
            all_vectors.extend(batch_vectors)
            logger.debug(
                "批量进度：%d/%d（本批 %d 条）",
                start + len(batch), total, len(batch),
            )

        return all_vectors

    # ------------------------------------------------------------------
    # 单条生成向量
    # ------------------------------------------------------------------
    def embed_one(self, text: str) -> List[float]:
        """
        生成单条文本的向量。

        Args:
            text: 待向量化的文本

        Returns:
            dim 维浮点列表

        Raises:
            EmbeddingRequestError: API 调用失败
        """
        vectors = self.embed([text])
        return vectors[0] if vectors else []

    # ------------------------------------------------------------------
    # 底层调用（带重试）
    # ------------------------------------------------------------------
    def _call_with_retry(self, batch: List[str]) -> List[List[float]]:
        """对单批文本调用 embedding API，失败时按指数退避重试。"""
        last_exc: Optional[Exception] = None

        for attempt in range(1, self.max_retries + 1):
            try:
                return self._call_once(batch)
            except Exception as e:
                last_exc = e
                self._total_retries += 1
                if attempt < self.max_retries:
                    wait = self.DEFAULT_RETRY_BACKOFF * (2 ** (attempt - 1))
                    logger.warning(
                        "Embedding 调用失败（第 %d/%d 次），%0.1fs 后重试：%s",
                        attempt, self.max_retries, wait, e,
                    )
                    time.sleep(wait)
                else:
                    logger.error(
                        "Embedding 调用失败（已重试 %d 次）：%s",
                        self.max_retries - 1, e,
                    )

        self._total_errors += 1
        raise EmbeddingRequestError(
            f"Embedding 调用失败（重试 {self.max_retries} 次后仍失败）：{last_exc}"
        ) from last_exc

    def _call_once(self, batch: List[str]) -> List[List[float]]:
        """单次调用 OpenAI 兼容 embeddings 接口。"""
        self._total_calls += 1

        logger.debug(
            "调用 %s，文本数=%d", self.model, len(batch),
        )

        try:
            response = self.client.embeddings.create(
                model=self.model,
                input=batch,
            )
            # 按 index 排序，保证顺序与输入一致
            data = sorted(response.data, key=lambda d: d.index)
            vectors = [list(map(float, item.embedding)) for item in data]

            self._total_texts += len(vectors)

            # 统计 token 用量（百炼返回 usage）
            if getattr(response, "usage", None):
                logger.debug(
                    "  token 用量：prompt=%d, total=%d",
                    getattr(response.usage, "prompt_tokens", 0),
                    getattr(response.usage, "total_tokens", 0),
                )

            logger.debug("  返回向量数：%d", len(vectors))
            return vectors

        except Exception as e:
            logger.error("Embedding 调用异常：%s", e)
            raise

    # ------------------------------------------------------------------
    # 统计 & 工具方法
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, int]:
        """返回调用统计：总调用次数、总文本数、重试次数、错误次数。"""
        return {
            "total_calls": self._total_calls,
            "total_texts": self._total_texts,
            "total_retries": self._total_retries,
            "total_errors": self._total_errors,
        }

    def test_connection(self) -> bool:
        """
        快速测试连接是否正常（向量化一条短文本）。

        Returns:
            True=连接正常，False=连接失败
        """
        try:
            vec = self.embed_one("测试")
            ok_flag = bool(vec) and len(vec) == self.dim
            logger.info(
                "连接测试成功，返回维度=%d（期望 %d）",
                len(vec), self.dim,
            )
            return ok_flag
        except Exception as e:
            logger.error("连接测试失败：%s", e)
            return False

    def close(self) -> None:
        """释放资源。"""
        logger.info(
            "EmbeddingClient 关闭。统计：调用 %d 次，文本 %d 条，重试 %d 次，错误 %d 次",
            self._total_calls, self._total_texts,
            self._total_retries, self._total_errors,
        )

    def __enter__(self) -> "EmbeddingClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# ----------------------------------------------------------------------------
# 便捷工厂
# ----------------------------------------------------------------------------
def create_client_from_env() -> EmbeddingClient:
    """从 .env 配置创建 Embedding 客户端。"""
    return EmbeddingClient()


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("Embedding 客户端自测")
    print("=" * 60)

    try:
        with create_client_from_env() as client:
            # 1. 连接测试
            print("\n--- 1. 连接测试 ---")
            if not client.test_connection():
                print("连接失败，请检查配置。")
                exit(1)

            # 2. 单条向量化
            print("\n--- 2. 单条向量化 ---")
            vec = client.embed_one("帮我查一下上周的会议纪要")
            print(f"向量维度：{len(vec)}")
            print(f"前 5 维：{vec[:5]}")

            # 3. 批量向量化
            print("\n--- 3. 批量向量化 ---")
            vecs = client.embed([
                "邮件一：项目周报，本周完成了登录模块",
                "邮件二：明天下午3点开会讨论产品发布",
            ])
            print(f"批量结果：{len(vecs)} 条，每条 {len(vecs[0])} 维")

            # 4. 统计
            print("\n--- 4. 调用统计 ---")
            print(client.get_stats())

    except EmbeddingClientError as e:
        print(f"\n[错误] {e}")

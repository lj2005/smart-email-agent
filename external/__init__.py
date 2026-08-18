"""
外部系统接入（External）模块总入口 —— Gmail / LLM / Calendar / Embedding / VectorStore。

导出：
    GmailClient     —— Gmail API 客户端（OAuth + 读取/发送/标记）
    LLMClient       —— LLM 客户端（统一封装百炼云端 + Ollama 本地，兼容 OpenAI SDK）
    CalendarClient  —— Google Calendar API 客户端（事件查询/创建/空闲时间）
    EmbeddingClient —— 文本向量化客户端（阿里百炼 text-embedding API）
    VectorStore     —— 轻量向量数据库（JSON 持久化 + numpy 余弦相似度检索）
"""

from external.gmail_client import GmailClient
from external.llm_client import LLMClient
from external.calendar_client import CalendarClient
from external.embedding_client import EmbeddingClient
from external.vector_store import VectorStore

__all__ = [
    "GmailClient",
    "LLMClient",
    "CalendarClient",
    "EmbeddingClient",
    "VectorStore",
]

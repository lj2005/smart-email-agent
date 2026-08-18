"""
VectorStore —— 轻量向量数据库（JSON 文件 + numpy 实现）

设计目标：
    不依赖外部向量数据库（如 FAISS / Milvus / Chroma），仅用 JSON 文件 + numpy
    实现邮件向量的持久化存储与余弦相似度检索，满足中小规模邮件检索需求。

存储结构（vector_store.json）：
    {
        "vectors":  [[...], [...], ...],          # 与 metadata 等长的向量列表
        "metadata": [{"id":"", "subject":"", "sender":"",
                       "date":"", "snippet":"", "body":""}, ...],
        "dim": 1024                                # 向量维度
    }

典型用法：
    from external.vector_store import VectorStore
    from external.embedding_client import EmbeddingClient

    store = VectorStore()                          # 自动 load 已有数据
    emb = EmbeddingClient()

    vec = emb.embed_one("会议纪要正文...")
    store.add("email-001", {
        "subject": "项目周报", "sender": "a@b.com",
        "date": "2024-01-01", "snippet": "...", "body": "...",
    }, vec)

    qvec = emb.embed_one("上周的开会内容")
    results = store.search(qvec, top_k=5)
    for r in results:
        print(r["score"], r["metadata"]["subject"])

依赖：
    numpy（已在 requirements.txt 中）
"""

import os
import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import numpy as np
    _NUMPY_OK = True
except ImportError:
    _NUMPY_OK = False


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("vector_store")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [vector_store] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# VectorStore
# ----------------------------------------------------------------------------
class VectorStore:
    """
    轻量向量数据库：JSON 文件持久化 + numpy 余弦相似度检索。

    线程安全：写操作（add/remove/clear/save）加锁；读操作（search/get/count）
    在快照上执行，不阻塞写。
    """

    DEFAULT_DIM = 1024
    # 默认存储路径（相对 smart_email_agent 根目录）
    DEFAULT_STORE_PATH = "data/vector_store.json"

    def __init__(
        self,
        store_path: Optional[str] = None,
        dim: int = DEFAULT_DIM,
        autoload: bool = True,
    ):
        """
        初始化向量存储。

        Args:
            store_path: JSON 持久化路径（默认 smart_email_agent/data/vector_store.json）
            dim:        向量维度（默认 1024，与 text-embedding-v3 一致）
            autoload:   是否在初始化时自动加载已有数据
        """
        if not _NUMPY_OK:
            raise ImportError(
                "缺少 numpy 依赖，请安装：pip install numpy"
            )

        # 解析存储路径：相对路径基于 smart_email_agent 根目录
        if store_path is None:
            store_path = self.DEFAULT_STORE_PATH
        self.store_path = self._resolve_path(store_path)
        self.dim = dim

        # 内存数据
        self._vectors: List[List[float]] = []
        self._metadata: List[Dict[str, Any]] = []

        # 写锁
        self._lock = threading.Lock()

        logger.info("VectorStore 初始化：")
        logger.info("  store_path = %s", self.store_path)
        logger.info("  dim        = %d", self.dim)

        if autoload:
            self.load()

    # ------------------------------------------------------------------
    # 路径解析
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_path(store_path: str) -> str:
        """把相对路径解析为基于 smart_email_agent 根目录的绝对路径。"""
        p = Path(store_path)
        if p.is_absolute():
            return str(p)
        # smart_email_agent 根目录 = 本文件上两级
        root = Path(__file__).resolve().parents[1]
        return str(root / p)

    # ------------------------------------------------------------------
    # 持久化：save / load
    # ------------------------------------------------------------------
    def save(self) -> None:
        """把内存数据持久化到 JSON 文件。"""
        with self._lock:
            data = {
                "vectors": self._vectors,
                "metadata": self._metadata,
                "dim": self.dim,
            }
        try:
            # 确保目录存在
            store_dir = os.path.dirname(self.store_path)
            if store_dir:
                os.makedirs(store_dir, exist_ok=True)

            with open(self.store_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            logger.info(
                "已保存 %d 条向量到 %s", len(self._metadata), self.store_path,
            )
        except Exception as e:
            logger.error("保存向量存储失败：%s", e)
            raise

    def load(self) -> None:
        """从 JSON 文件加载数据到内存（文件不存在时静默跳过）。"""
        with self._lock:
            if not os.path.exists(self.store_path):
                logger.debug("存储文件不存在，跳过加载：%s", self.store_path)
                self._vectors = []
                self._metadata = []
                return

            try:
                with open(self.store_path, "r", encoding="utf-8") as f:
                    data = json.load(f)

                self._vectors = data.get("vectors", []) or []
                self._metadata = data.get("metadata", []) or []
                loaded_dim = data.get("dim", self.DEFAULT_DIM)
                self.dim = loaded_dim

                # 长度对齐保护
                if len(self._vectors) != len(self._metadata):
                    logger.warning(
                        "vectors 与 metadata 长度不一致（%d vs %d），按较短者截断",
                        len(self._vectors), len(self._metadata),
                    )
                    n = min(len(self._vectors), len(self._metadata))
                    self._vectors = self._vectors[:n]
                    self._metadata = self._metadata[:n]

                logger.info(
                    "已加载 %d 条向量（dim=%d）from %s",
                    len(self._metadata), self.dim, self.store_path,
                )
            except Exception as e:
                logger.error("加载向量存储失败：%s", e)
                self._vectors = []
                self._metadata = []

    # ------------------------------------------------------------------
    # 写操作：add / remove / clear
    # ------------------------------------------------------------------
    def add(
        self,
        email_id: str,
        email_data: Dict[str, Any],
        vector: List[float],
    ) -> None:
        """
        添加一条邮件向量。若 email_id 已存在则更新（去重）。

        Args:
            email_id:   邮件唯一 ID
            email_data: 邮件元数据，包含 subject/sender/date/snippet/body 等字段
            vector:     邮件正文对应的向量（List[float]）
        """
        if not email_id:
            logger.warning("add 失败：email_id 为空")
            return
        if vector is None:
            logger.warning("add 失败：vector 为空（email_id=%s）", email_id)
            return

        # 规范化 metadata
        metadata = {
            "id": email_id,
            "subject": email_data.get("subject", "") or "",
            "sender": email_data.get("sender") or email_data.get("from") or "",
            "date": email_data.get("date", "") or "",
            "snippet": email_data.get("snippet", "") or "",
            "body": email_data.get("body", "") or "",
        }
        vec_list = [float(x) for x in vector]

        with self._lock:
            # 去重：已存在则更新
            idx = self._find_index(email_id)
            if idx is not None:
                self._vectors[idx] = vec_list
                self._metadata[idx] = metadata
                logger.debug("更新已有向量：email_id=%s", email_id)
            else:
                self._vectors.append(vec_list)
                self._metadata.append(metadata)
                logger.debug("新增向量：email_id=%s（总计 %d）",
                             email_id, len(self._metadata))

    def remove(self, email_id: str) -> bool:
        """
        删除一条邮件向量。

        Returns:
            True=删除成功，False=未找到
        """
        with self._lock:
            idx = self._find_index(email_id)
            if idx is None:
                logger.debug("remove 未找到：email_id=%s", email_id)
                return False
            self._vectors.pop(idx)
            self._metadata.pop(idx)
            logger.debug("已删除向量：email_id=%s（剩余 %d）",
                         email_id, len(self._metadata))
            return True

    def clear(self) -> None:
        """清空所有数据（内存 + 持久化文件）。"""
        with self._lock:
            self._vectors = []
            self._metadata = []
        # 同步清空文件
        try:
            if os.path.exists(self.store_path):
                os.remove(self.store_path)
                logger.info("已清空存储文件：%s", self.store_path)
            else:
                logger.info("已清空内存数据（无存储文件）")
        except Exception as e:
            logger.warning("清空存储文件失败：%s", e)

    # ------------------------------------------------------------------
    # 读操作：search / get_by_email_id / count
    # ------------------------------------------------------------------
    def search(
        self,
        query_vector: List[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        余弦相似度搜索。

        Args:
            query_vector: 查询向量
            top_k:        返回最相似的 top_k 条

        Returns:
            [{"score": float, "metadata": {...}}, ...] 按相似度降序
        """
        with self._lock:
            # 快照，避免长时间持锁
            vectors_snapshot = list(self._vectors)
            metadata_snapshot = list(self._metadata)

        if not vectors_snapshot or query_vector is None:
            return []

        try:
            mat = np.array(vectors_snapshot, dtype=np.float32)  # [N, dim]
            q = np.array(query_vector, dtype=np.float32).reshape(1, -1)  # [1, dim]

            # 维度对齐保护
            if mat.shape[1] != q.shape[1]:
                logger.error(
                    "维度不匹配：查询=%d，存储=%d",
                    q.shape[1], mat.shape[1],
                )
                return []

            # 余弦相似度 = dot(a,b) / (|a|*|b|)
            q_norm = np.linalg.norm(q)
            mat_norm = np.linalg.norm(mat, axis=1, keepdims=True)
            # 避免除零
            q_norm = q_norm if q_norm > 0 else 1e-10
            mat_norm = np.where(mat_norm == 0, 1e-10, mat_norm)

            sims = (mat @ q.T) / (mat_norm * q_norm)  # [N, 1]
            sims = sims.reshape(-1)  # [N]

            # 取 top_k（不足时返回全部）
            k = min(top_k, len(sims))
            if k <= 0:
                return []

            # argpartition 加速：先取 top_k 的索引，再排序
            top_idx = np.argpartition(-sims, k - 1)[:k]
            top_idx = top_idx[np.argsort(-sims[top_idx])]

            results: List[Dict[str, Any]] = []
            for i in top_idx:
                results.append({
                    "score": float(sims[i]),
                    "metadata": metadata_snapshot[int(i)],
                })
            logger.debug(
                "search 完成：%d 条候选，返回 top %d，最高分=%.4f",
                len(sims), len(results),
                results[0]["score"] if results else 0.0,
            )
            return results

        except Exception as e:
            logger.error("搜索失败：%s", e)
            return []

    def get_by_email_id(self, email_id: str) -> Optional[Dict[str, Any]]:
        """
        按 email_id 检查是否已存在，返回其 metadata。

        Returns:
            metadata dict 或 None（不存在）
        """
        with self._lock:
            idx = self._find_index(email_id)
            if idx is None:
                return None
            return dict(self._metadata[idx])

    def count(self) -> int:
        """返回当前存储的向量数量。"""
        with self._lock:
            return len(self._metadata)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _find_index(self, email_id: str) -> Optional[int]:
        """在 _metadata 中查找 email_id 对应的索引（调用方需持锁）。"""
        for i, m in enumerate(self._metadata):
            if m.get("id") == email_id:
                return i
        return None


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("VectorStore 自测")
    print("=" * 60)

    store = VectorStore(dim=4)  # 测试用低维
    store.clear()

    # 构造 4 维测试向量
    store.add("e1", {"subject": "周报", "sender": "a@x.com",
                     "date": "2024-01-01", "snippet": "s1", "body": "b1"},
              [1.0, 0.0, 0.0, 0.0])
    store.add("e2", {"subject": "会议", "sender": "b@x.com",
                     "date": "2024-01-02", "snippet": "s2", "body": "b2"},
              [0.0, 1.0, 0.0, 0.0])
    store.add("e3", {"subject": "请假", "sender": "c@x.com",
                     "date": "2024-01-03", "snippet": "s3", "body": "b3"},
              [0.9, 0.1, 0.0, 0.0])

    print(f"\n存储数量：{store.count()}")

    # 去重测试：e1 已存在 → 更新
    store.add("e1", {"subject": "周报(更新)", "sender": "a@x.com",
                     "date": "2024-01-01", "snippet": "s1", "body": "b1-new"},
              [1.0, 0.0, 0.0, 0.0])
    print(f"去重后数量：{store.count()}")
    print(f"e1 metadata：{store.get_by_email_id('e1')}")

    # 搜索测试
    print("\n--- 搜索 [1,0,0,0] top_k=2 ---")
    for r in store.search([1.0, 0.0, 0.0, 0.0], top_k=2):
        print(f"  score={r['score']:.4f}  subject={r['metadata']['subject']}")

    # 持久化测试
    store.save()
    store2 = VectorStore(dim=4)
    print(f"\n重新加载后数量：{store2.count()}")

    # 删除测试
    store.remove("e2")
    print(f"删除 e2 后数量：{store.count()}")

    store.clear()
    print(f"清空后数量：{store.count()}")

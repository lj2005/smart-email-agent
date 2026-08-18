"""
EvaluationDataset —— 评估数据集

设计目标：
    加载、管理、切分评估数据集。支持从 JSON 文件加载或程序化添加评估项。
    评估项是 dict，约定结构（可按需扩展）：
        {
            "email": {...},           # 输入邮件
            "expected": {             # 期望输出（ground truth）
                "category": "work",
                "summary": "...",
                "actions": [...]
            }
        }

典型用法：
    from evaluation.dataset import EvaluationDataset

    ds = EvaluationDataset("eval_data.json")
    items = ds.load()
    ds.add_item({"email": {...}, "expected": {...}})
    batches = ds.split(2)  # 分 2 批
"""

import copy
import json
import logging
import os
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("evaluation_dataset")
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
# EvaluationDataset —— 评估数据集
# ----------------------------------------------------------------------------
class EvaluationDataset:
    """
    评估数据集管理器。

    支持：
        - 从 JSON 文件加载（load）
        - 程序化添加评估项（add_item）
        - 获取全部评估项（get_items）
        - 按数量分批（split）

    属性：
        data_path: 数据文件路径（可为 None，纯内存使用）
        items:     评估项列表
    """

    def __init__(self, data_path: Optional[str] = None):
        """
        初始化数据集。

        Args:
            data_path: 可选的 JSON 数据文件路径；传入时 load() 才能从文件加载
        """
        self.data_path: Optional[str] = data_path
        self.items: List[Dict[str, Any]] = []
        logger.info(
            "EvaluationDataset 初始化：data_path=%s",
            data_path or "(无,纯内存)",
        )

    # ------------------------------------------------------------------
    # 加载数据集
    # ------------------------------------------------------------------
    def load(self) -> List[Dict[str, Any]]:
        """
        从 JSON 文件加载数据集。

        文件格式：{"items": [{...}, {...}]} 或 [{...}, {...}]。
        若 data_path 为 None 或文件不存在，返回当前内存中的 items。

        Returns:
            加载后的评估项列表
        """
        if not self.data_path:
            logger.debug("未配置 data_path，跳过加载")
            return self.items

        if not os.path.exists(self.data_path):
            logger.warning("数据文件不存在：%s", self.data_path)
            return self.items

        try:
            with open(self.data_path, "r", encoding="utf-8") as f:
                content = json.load(f)
            # 兼容两种格式：{"items": [...]} 或 [...]
            if isinstance(content, dict):
                loaded = list(content.get("items", []))
            elif isinstance(content, list):
                loaded = list(content)
            else:
                logger.warning("数据文件格式无法识别：%s", type(content).__name__)
                loaded = []

            self.items = loaded
            logger.info("已加载 %d 条评估项 from %s", len(self.items), self.data_path)
        except Exception as e:
            logger.error("加载数据集失败：%s", e)
            self.items = []

        return self.items

    # ------------------------------------------------------------------
    # 添加评估项
    # ------------------------------------------------------------------
    def add_item(self, item: Dict[str, Any]) -> None:
        """
        添加一条评估项。

        Args:
            item: 评估项字典，约定包含 "email" 和 "expected" 字段
        """
        if not isinstance(item, dict):
            raise TypeError("评估项必须是字典")
        self.items.append(item)
        logger.debug("添加评估项（累计 %d 条）", len(self.items))

    # ------------------------------------------------------------------
    # 获取所有评估项
    # ------------------------------------------------------------------
    def get_items(self) -> List[Dict[str, Any]]:
        """
        获取所有评估项。

        Returns:
            评估项列表（深拷贝，避免外部修改影响内部状态）
        """
        return [copy.deepcopy(item) for item in self.items]

    # ------------------------------------------------------------------
    # 分批
    # ------------------------------------------------------------------
    def split(self, n: int) -> List[List[Dict[str, Any]]]:
        """
        将数据集分成 n 批，尽量均匀分配。

        例：10 条数据 split(3) → [[4], [4], [2]]（前 n-1 批多分一条）

        Args:
            n: 批次数（必须 >= 1）

        Returns:
            分批后的列表，每个元素是一批评估项列表
        """
        if n < 1:
            raise ValueError("批次数 n 必须 >= 1")

        total = len(self.items)
        if total == 0:
            return []

        # 计算每批大小：前 (total % n) 批各多分 1 条
        batch_size = total // n
        remainder = total % n

        batches: List[List[Dict[str, Any]]] = []
        start = 0
        for i in range(n):
            # 前 remainder 批各多分 1 条
            size = batch_size + (1 if i < remainder else 0)
            if size == 0:
                break
            batch = [copy.deepcopy(item) for item in self.items[start:start + size]]
            batches.append(batch)
            start += size

        logger.info("数据集分批：total=%d, batches=%d", total, len(batches))
        return batches

    # ------------------------------------------------------------------
    # 其他工具
    # ------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self.items)

    def __repr__(self) -> str:
        return (
            f"EvaluationDataset(items={len(self.items)}, "
            f"data_path={self.data_path!r})"
        )


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EvaluationDataset 自测")
    print("=" * 60)

    import tempfile

    # 1. 空数据集
    ds = EvaluationDataset()
    print(f"\n空数据集：{ds}")
    assert len(ds) == 0
    assert ds.get_items() == []
    assert ds.split(2) == []
    print("空数据集 split 返回 [] ✅")

    # 2. 添加评估项
    for i in range(5):
        ds.add_item({
            "email": {"id": f"e{i}", "subject": f"邮件 {i}"},
            "expected": {"category": "work" if i % 2 == 0 else "personal"},
        })
    print(f"\n添加 5 项后：{ds}")
    assert len(ds) == 5

    # get_items 返回副本
    items = ds.get_items()
    items[0]["email"]["id"] = "tampered"
    assert ds.items[0]["email"]["id"] == "e0", "get_items 应返回副本"
    print("get_items 返回副本 ✅")

    # 3. 分批
    batches = ds.split(2)
    print(f"\n分 2 批：{[len(b) for b in batches]}")
    assert len(batches) == 2
    assert sum(len(b) for b in batches) == 5
    # 5 条分 2 批 → [3, 2]
    assert len(batches[0]) == 3
    assert len(batches[1]) == 2

    # 分 3 批 → [2, 2, 1]
    batches3 = ds.split(3)
    print(f"分 3 批：{[len(b) for b in batches3]}")
    assert len(batches3) == 3
    assert [len(b) for b in batches3] == [2, 2, 1]

    # 分超过总数的批数
    batches10 = ds.split(10)
    print(f"分 10 批：{[len(b) for b in batches10]}")
    assert len(batches10) == 5  # 只能分到 5 批（每批 1 条）
    assert all(len(b) == 1 for b in batches10)

    # n < 1 报错
    try:
        ds.split(0)
        assert False, "应抛出 ValueError"
    except ValueError as e:
        print(f"split(0) 报错 ✅：{e}")

    # 4. 从文件加载（两种格式）
    with tempfile.TemporaryDirectory() as tmpdir:
        # 格式1: {"items": [...]}
        path1 = os.path.join(tmpdir, "data1.json")
        with open(path1, "w", encoding="utf-8") as f:
            json.dump({"items": [
                {"email": {"id": "f1"}, "expected": {"category": "work"}},
                {"email": {"id": "f2"}, "expected": {"category": "spam"}},
            ]}, f, ensure_ascii=False)
        ds1 = EvaluationDataset(path1)
        loaded = ds1.load()
        print(f"\n格式1 加载 {len(loaded)} 条")
        assert len(loaded) == 2
        assert loaded[0]["email"]["id"] == "f1"

        # 格式2: 直接 list
        path2 = os.path.join(tmpdir, "data2.json")
        with open(path2, "w", encoding="utf-8") as f:
            json.dump([
                {"email": {"id": "g1"}, "expected": {"category": "personal"}},
            ], f, ensure_ascii=False)
        ds2 = EvaluationDataset(path2)
        loaded2 = ds2.load()
        print(f"格式2 加载 {len(loaded2)} 条")
        assert len(loaded2) == 1
        assert loaded2[0]["expected"]["category"] == "personal"

        # 文件不存在
        ds3 = EvaluationDataset(os.path.join(tmpdir, "non_exist.json"))
        loaded3 = ds3.load()
        assert loaded3 == []
        print("文件不存在时返回空列表 ✅")

    # 5. 不配置 data_path 时 load 不报错
    ds4 = EvaluationDataset()
    assert ds4.load() == []
    print("无 data_path 时 load 返回当前 items ✅")

    print("\n✅ EvaluationDataset 自测通过")

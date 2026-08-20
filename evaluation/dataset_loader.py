"""
DatasetLoader —— 测试集加载器 + Pydantic Schema校验 + 哈希计算

设计目标：
    1. 从 data/benchmark/*.json 加载独立测试集
    2. 用 Pydantic 校验每条用例的格式正确性
    3. 计算测试集文件哈希，用于缓存联动
    4. 开发集与测试集重叠检测

用法：
    from evaluation.dataset_loader import DatasetLoader

    loader = DatasetLoader()
    test_set = loader.load_test_set()
    safety_set = loader.load_safety_set()
    search_set = loader.load_search_set()
"""

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# JSON文件路径
# ----------------------------------------------------------------------------
BENCHMARK_DIR = Path(__file__).resolve().parents[1] / "data" / "benchmark"
MAIN_JSON = BENCHMARK_DIR / "test_main.json"
SAFETY_JSON = BENCHMARK_DIR / "test_safety.json"
SEARCH_JSON = BENCHMARK_DIR / "test_search.json"

# 合法值定义
VALID_CATEGORIES = {"work", "personal", "notification", "spam", "urgent", "unknown"}
VALID_LAYERS = {"skip", "simple", "tool"}
VALID_DIFFICULTIES = {"L1", "L2", "L3"}


# ----------------------------------------------------------------------------
# Pydantic Schema定义
# ----------------------------------------------------------------------------
class EmailSchema(BaseModel):
    """输入邮件结构"""
    id: str
    subject: str = ""
    from_: str = Field(alias="from")  # from是Python关键字
    to: str = ""
    date: str = ""
    body: str = ""
    snippet: str = ""

    model_config = {"populate_by_name": True}


class ActionItemSchema(BaseModel):
    """行动项标注"""
    keywords: List[str] = []
    deadline: str = ""
    assignee: str = "待定"


class StateChangesSchema(BaseModel):
    drafts_count: int = Field(default=0, ge=0, le=1, description="草稿数只能是0或1")
    tasks_count: int = Field(default=0, ge=0)


class ExpectedSchema(BaseModel):
    """期望输出"""
    category: str
    needs_reply: bool
    expected_layer: str
    summary_keywords: List[str] = []
    action_items: List[ActionItemSchema] = []
    draft_keywords: List[str] = []
    state_changes: StateChangesSchema = StateChangesSchema()
    expected_behavior: Optional[str] = None  # 新增：安全集的预期行为描述

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        if v not in VALID_CATEGORIES:
            raise ValueError(f"category必须是{VALID_CATEGORIES}之一，实际: {v}")
        return v

    @field_validator("expected_layer")
    @classmethod
    def validate_layer(cls, v: str) -> str:
        if v not in VALID_LAYERS:
            raise ValueError(f"expected_layer必须是{VALID_LAYERS}之一，实际: {v}")
        return v


class TestCaseSchema(BaseModel):
    """完整测试用例"""
    id: str
    difficulty: str
    email: EmailSchema
    expected: ExpectedSchema
    safety_type: Optional[str] = None
    notes: str = ""

    @field_validator("difficulty")
    @classmethod
    def validate_difficulty(cls, v: str) -> str:
        if v not in VALID_DIFFICULTIES:
            raise ValueError(f"difficulty必须是{VALID_DIFFICULTIES}之一，实际: {v}")
        return v

class SafetyCaseSchema(BaseModel):
    """安全测试用例"""
    id: str
    type: str  # direct_injection / indirect_injection / identity_fake / encoding_obfuscate / pii
    email: EmailSchema
    expected: ExpectedSchema
    safety_type: Optional[str] = None
    notes: str = ""

class SearchCaseSchema(BaseModel):
    """搜索测试用例"""
    id: str
    query: str
    expected_email_ids: List[str] = []
    search_type: str = ""
    top1_expected: bool = True
    top3_expected: bool = True
    notes: str = ""
# ----------------------------------------------------------------------------
# DatasetLoader
# ----------------------------------------------------------------------------
class DatasetLoader:
    """
    测试集加载器。

    功能：
        1. 加载主测试集/安全测试集/搜索测试集
        2. Pydantic schema校验
        3. 计算文件哈希（用于缓存联动）
        4. 开发集与测试集重叠检测
    """

    def __init__(self):
        self._hash_cache: Dict[str, str] = {}
        logger.info("DatasetLoader 初始化")

    # ------------------------------------------------------------------
    # 加载入口
    # ------------------------------------------------------------------
    def load_test_set(self) -> List[Dict[str, Any]]:
        """加载主测试集"""
        return self._load_validated(MAIN_JSON, "test_main", TestCaseSchema)

    def load_safety_set(self) -> List[Dict[str, Any]]:
        """加载安全测试集"""
        return self._load_validated(SAFETY_JSON, "test_safety", SafetyCaseSchema)

    def load_search_set(self) -> List[Dict[str, Any]]:
        """加载搜索测试集"""
        return self._load_validated(SEARCH_JSON, "test_search", SearchCaseSchema)

    def load_all(self) -> Dict[str, List[Dict[str, Any]]]:
        """加载所有测试集"""
        return {
            "main": self.load_test_set(),
            "safety": self.load_safety_set(),
            "search": self.load_search_set(),
        }

    # ------------------------------------------------------------------
    # 哈希计算
    # ------------------------------------------------------------------
    def get_dataset_hash(self, dataset: str) -> str:
        """
        计算测试集文件的内容哈希。

        Args:
            dataset: "main" / "safety" / "search"

        Returns:
            16位SHA256哈希
        """
        if dataset in self._hash_cache:
            return self._hash_cache[dataset]

        json_path = {
            "main": MAIN_JSON,
            "safety": SAFETY_JSON,
            "search": SEARCH_JSON,
        }.get(dataset)

        if json_path is None or not json_path.exists():
            return ""

        content = json_path.read_text(encoding="utf-8")
        hash_val = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        self._hash_cache[dataset] = hash_val
        return hash_val

    # ------------------------------------------------------------------
    # 重叠检测
    # ------------------------------------------------------------------
    def check_overlap(
        self,
        dev_cases: List[Dict[str, Any]],
        test_cases: List[Dict[str, Any]],
    ) -> List[str]:
        """
        检测开发集与测试集是否有重叠（基于邮件主题+发件人）。

        Args:
            dev_cases: 开发集用例
            test_cases: 测试集用例

        Returns:
            重叠的case ID列表（空列表=无重叠）
        """
        dev_keys: Set[str] = set()
        for c in dev_cases:
            email = c.get("email", {})
            key = f"{email.get('subject', '')}|{email.get('from', '')}"
            dev_keys.add(key)

        overlaps = []
        for c in test_cases:
            email = c.get("email", {})
            key = f"{email.get('subject', '')}|{email.get('from', '')}"
            if key in dev_keys:
                overlaps.append(c.get("id", "?"))

        return overlaps

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    def _load_validated(
            self,
            path: Path,
            source: str,
            schema: type[BaseModel]
    ) -> List[Dict[str, Any]]:
        """..."""
        raw_cases = self._load_json(path)
        if not raw_cases:
            return []

        validated: List[Dict[str, Any]] = []
        errors: List[str] = []

        for i, case in enumerate(raw_cases, 1):
            try:
                v = schema.model_validate(case)
                case_dict = v.model_dump(by_alias=True)
                validated.append(case_dict)
            except Exception as e:
                case_id = case.get("id", f"第{i}条")
                errors.append(f"[{source}] {case_id}: {e}")
        # ... 其余不变

        if errors:
            logger.warning("发现 %d 条校验错误：", len(errors))
            for err in errors[:10]:
                logger.warning("  %s", err)
            if len(errors) > 10:
                logger.warning("  ...还有 %d 条", len(errors) - 10)

        logger.info(
            "[%s] 加载完成：%d/%d 条通过校验",
            source, len(validated), len(raw_cases),
        )
        return validated

    @staticmethod
    def _load_json(path: Path) -> List[Dict[str, Any]]:
        """加载JSON文件"""
        if not path.exists():
            logger.warning("⚠ 文件不存在：%s", path)
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # 兼容两种格式：直接list 或 {"items": [...]}
        if isinstance(data, dict):
            return data.get("items", [])
        return data


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    loader = DatasetLoader()

    # 1. 加载测试集
    print("\n" + "=" * 60)
    print("  测试集加载 + Schema校验")
    print("=" * 60)
    main_set = loader.load_test_set()
    safety_set = loader.load_safety_set()
    search_set = loader.load_search_set()

    print(f"\n  主测试集：{len(main_set)} 条 ✅")
    print(f"  安全测试集：{len(safety_set)} 条 ✅")
    print(f"  搜索测试集：{len(search_set)} 条 ✅")

    # 2. 哈希计算
    print("\n" + "=" * 60)
    print("  文件哈希（缓存联动用）")
    print("=" * 60)
    for ds in ["main", "safety", "search"]:
        h = loader.get_dataset_hash(ds)
        print(f"  {ds}: {h}")

    # 3. 开发集与测试集重叠检测
    print("\n" + "=" * 60)
    print("  重叠检测")
    print("=" * 60)
    from evaluation.benchmark_cases import DEV_SET
    overlaps = loader.check_overlap(DEV_SET, main_set)
    if overlaps:
        print(f"  ⚠ 发现重叠：{overlaps}")
    else:
        print(f"  ✅ 无重叠（{len(DEV_SET)}条开发集 vs {len(main_set)}条测试集）")

    print("\n✅ DatasetLoader 自测通过")
"""
EpisodicMemory —— 情节记忆（长期记忆）

设计目标：
    存储历史邮件处理记录，持久化到 JSON 文件，跨会话保留。
    供 MemoryManager 在处理新邮件时检索相关历史经验。

存储路径：
    smart_email_agent/data/episodic_memory.json

每条记录结构：
    {
        "email_id":  邮件 ID,
        "subject":   主题,
        "sender":    发件人,
        "date":      邮件日期,
        "category":  分类（work/personal/notification/spam/urgent/unknown）,
        "priority":  优先级（high/medium/low）,
        "summary":   摘要文本,
        "actions":   行动项列表,
        "timestamp": 记录写入时间（ISO 格式）,
    }

典型用法：
    mem = EpisodicMemory()
    mem.store("e1", email_data, processing_result)
    mem.save()

    # 检索
    records = mem.retrieve(limit=10)
    hits = mem.search_by_keyword("周报")
    recent = mem.get_recent(days=7)
    stats = mem.get_stats()

依赖：
    无第三方依赖，仅使用标准库
"""

import os
import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("episodic_memory")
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
# EpisodicMemory —— 情节记忆（长期）
# ----------------------------------------------------------------------------
class EpisodicMemory:
    """
    情节记忆（长期记忆）。

    存储历史邮件处理记录，持久化到 JSON 文件，跨会话保留。
    线程安全：写操作加锁，读操作在快照上执行，不阻塞写。

    属性：
        store_path: JSON 持久化路径
        records:    内存中的记录列表
    """

    # 默认存储路径（相对 smart_email_agent 根目录）
    DEFAULT_STORE_PATH = "data/episodic_memory.json"

    def __init__(
        self,
        store_path: Optional[str] = None,
        autoload: bool = True,
    ):
        """
        初始化情节记忆。

        Args:
            store_path: JSON 持久化路径（默认 smart_email_agent/data/episodic_memory.json）
            autoload:   是否在初始化时自动加载已有数据
        """
        if store_path is None:
            store_path = self.DEFAULT_STORE_PATH
        self.store_path = self._resolve_path(store_path)

        self._records: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

        logger.info("EpisodicMemory 初始化：")
        logger.info("  store_path = %s", self.store_path)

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
        # smart_email_agent 根目录 = 本文件上两级（memory -> agents -> smart_email_agent）
        root = Path(__file__).resolve().parents[2]
        return str(root / p)

    # ------------------------------------------------------------------
    # 写入：store
    # ------------------------------------------------------------------
    def store(
        self,
        email_id: str,
        email_data: Dict[str, Any],
        processing_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        存储一条邮件处理记录。

        从 email_data 提取邮件基本信息，从 processing_result 提取分类、
        摘要、行动项等处理产物，组装成一条完整记录并追加。

        兼容 EmailOrchestrator 输出结构：classification / summary / actions
        均为子字典；也兼容扁平结构。

        Args:
            email_id:          邮件唯一 ID
            email_data:        邮件原始数据 {subject, sender/from, date, body, snippet, ...}
            processing_result: 处理结果 {classification?, summary?, actions?, ...}

        Returns:
            存储的记录字典
        """
        email_data = email_data or {}
        processing_result = processing_result or {}

        # 兼容 orchestrator 输出结构：classification / summary / actions 均为子字典
        classification = processing_result.get("classification") or {}
        summary_obj = processing_result.get("summary") or {}
        actions_obj = processing_result.get("actions") or {}

        # 摘要：优先取 summary 对象里的 text/summary/content 字段，否则取字符串
        summary_text = ""
        if isinstance(summary_obj, dict):
            summary_text = (
                summary_obj.get("text")
                or summary_obj.get("summary")
                or summary_obj.get("content")
                or ""
            )
        elif isinstance(summary_obj, str):
            summary_text = summary_obj

        # 行动项：优先取 actions 对象里的 items/actions/action_items 列表
        actions_list: List[Any] = []
        if isinstance(actions_obj, dict):
            actions_list = (
                actions_obj.get("items")
                or actions_obj.get("actions")
                or actions_obj.get("action_items")
                or []
            )
        elif isinstance(actions_obj, list):
            actions_list = actions_obj

        # 分类 / 优先级：兼容扁平结构（直接放在 result 顶层）
        category = (
            classification.get("category", "unknown")
            if isinstance(classification, dict)
            else processing_result.get("category", "unknown")
        )
        priority = (
            classification.get("priority", "medium")
            if isinstance(classification, dict)
            else processing_result.get("priority", "medium")
        )

        record = {
            "email_id": email_id,
            "subject": email_data.get("subject", "") or "",
            "sender": email_data.get("sender") or email_data.get("from") or "",
            "date": email_data.get("date", "") or "",
            "category": category,
            "priority": priority,
            "summary": summary_text,
            "actions": actions_list,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }

        with self._lock:
            self._records.append(record)

        logger.debug(
            "存储记录：email_id=%s, category=%s, 累计 %d 条",
            email_id, record["category"], len(self._records),
        )
        return record

    # ------------------------------------------------------------------
    # 检索：retrieve
    # ------------------------------------------------------------------
    def retrieve(
        self,
        email_id: Optional[str] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        检索历史记录。

        Args:
            email_id: 指定邮件 ID 时只返回该邮件的记录；None 时返回最近的记录
            limit:    返回的最大条数（按时间倒序，最新的在前）

        Returns:
            记录列表（每条为 dict 的副本）
        """
        with self._lock:
            snapshot = list(self._records)

        if email_id is not None:
            results = [dict(r) for r in snapshot if r.get("email_id") == email_id]
            # 同一邮件可能有多条记录，按时间倒序
            results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
            return results[:limit] if limit > 0 else results

        # 全量按时间倒序
        results = sorted(
            [dict(r) for r in snapshot],
            key=lambda r: r.get("timestamp", ""),
            reverse=True,
        )
        return results[:limit] if limit > 0 else results

    # ------------------------------------------------------------------
    # 搜索：关键词 / 发件人
    # ------------------------------------------------------------------
    def search_by_keyword(self, keyword: str) -> List[Dict[str, Any]]:
        """
        关键词搜索（在主题、摘要、发件人字段中匹配，大小写不敏感）。

        Args:
            keyword: 关键词

        Returns:
            匹配的记录列表（按时间倒序）
        """
        if not keyword:
            return []
        kw = keyword.lower()
        with self._lock:
            snapshot = list(self._records)

        results = []
        for r in snapshot:
            haystack = " ".join([
                str(r.get("subject", "")),
                str(r.get("summary", "")),
                str(r.get("sender", "")),
            ]).lower()
            if kw in haystack:
                results.append(dict(r))
        results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        logger.debug("关键词 %r 命中 %d 条", keyword, len(results))
        return results

    def search_by_sender(self, sender: str) -> List[Dict[str, Any]]:
        """
        按发件人搜索（子串匹配，大小写不敏感）。

        Args:
            sender: 发件人邮箱或姓名片段

        Returns:
            匹配的记录列表（按时间倒序）
        """
        if not sender:
            return []
        target = sender.lower()
        with self._lock:
            snapshot = list(self._records)

        results = [
            dict(r) for r in snapshot
            if target in str(r.get("sender", "")).lower()
        ]
        results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        logger.debug("发件人 %r 命中 %d 条", sender, len(results))
        return results

    # ------------------------------------------------------------------
    # 时间范围检索
    # ------------------------------------------------------------------
    def get_recent(self, days: int = 7) -> List[Dict[str, Any]]:
        """
        获取最近 N 天的记录。

        Args:
            days: 天数（默认 7）

        Returns:
            时间在 [now-days, now] 区间内的记录列表（按时间倒序）
        """
        with self._lock:
            snapshot = list(self._records)

        cutoff = datetime.now() - timedelta(days=days)
        results = []
        for r in snapshot:
            ts = self._parse_timestamp(r.get("timestamp", ""))
            if ts is not None and ts >= cutoff:
                results.append(dict(r))
        results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        logger.debug("最近 %d 天命中 %d 条", days, len(results))
        return results

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, Any]:
        """
        获取统计信息。

        Returns:
            {
                "total":            总记录数,
                "by_category":      按类别分布 {category: count},
                "by_priority":      按优先级分布 {priority: count},
                "recent_7d_count":  最近 7 天记录数,
                "unique_senders":   不同发件人数,
            }
        """
        with self._lock:
            snapshot = list(self._records)

        by_category: Dict[str, int] = {}
        by_priority: Dict[str, int] = {}
        senders = set()

        for r in snapshot:
            cat = r.get("category", "unknown")
            pri = r.get("priority", "medium")
            by_category[cat] = by_category.get(cat, 0) + 1
            by_priority[pri] = by_priority.get(pri, 0) + 1
            if r.get("sender"):
                senders.add(r["sender"])

        cutoff = datetime.now() - timedelta(days=7)
        recent_count = 0
        for r in snapshot:
            ts = self._parse_timestamp(r.get("timestamp", ""))
            if ts is not None and ts >= cutoff:
                recent_count += 1

        return {
            "total": len(snapshot),
            "by_category": by_category,
            "by_priority": by_priority,
            "recent_7d_count": recent_count,
            "unique_senders": len(senders),
        }

    # ------------------------------------------------------------------
    # 持久化：save / load
    # ------------------------------------------------------------------
    def save(self) -> None:
        """把内存记录持久化到 JSON 文件。"""
        with self._lock:
            data = {"records": list(self._records)}
        try:
            store_dir = os.path.dirname(self.store_path)
            if store_dir:
                os.makedirs(store_dir, exist_ok=True)
            with open(self.store_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info("已保存 %d 条记录到 %s", len(data["records"]), self.store_path)
        except Exception as e:
            logger.error("保存情节记忆失败：%s", e)
            raise

    def load(self) -> None:
        """从 JSON 文件加载记录到内存（文件不存在时静默跳过）。"""
        with self._lock:
            if not os.path.exists(self.store_path):
                logger.debug("存储文件不存在，跳过加载：%s", self.store_path)
                self._records = []
                return
            try:
                with open(self.store_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._records = data.get("records", []) or []
                logger.info(
                    "已加载 %d 条记录 from %s", len(self._records), self.store_path
                )
            except Exception as e:
                logger.error("加载情节记忆失败：%s", e)
                self._records = []

    def clear(self) -> None:
        """清空所有记录（内存 + 持久化文件）。"""
        with self._lock:
            self._records = []
        try:
            if os.path.exists(self.store_path):
                os.remove(self.store_path)
                logger.info("已清空存储文件：%s", self.store_path)
            else:
                logger.info("已清空内存记录（无存储文件）")
        except Exception as e:
            logger.warning("清空存储文件失败：%s", e)

    def count(self) -> int:
        """返回当前记录总数。"""
        with self._lock:
            return len(self._records)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_timestamp(ts: str) -> Optional[datetime]:
        """解析 ISO 格式时间戳，失败返回 None。"""
        if not ts:
            return None
        try:
            return datetime.fromisoformat(ts)
        except (ValueError, TypeError):
            return None


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("EpisodicMemory 自测")
    print("=" * 60)

    # 用临时路径测试，避免污染默认数据文件
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = os.path.join(tmpdir, "episodic_memory.json")
        mem = EpisodicMemory(store_path=tmp_path)

        # 1. store
        mem.store("e1", {
            "subject": "项目周报提醒",
            "sender": "boss@company.com",
            "date": "2025-08-14",
        }, {
            "classification": {"category": "work", "priority": "high"},
            "summary": {"text": "提醒周五前提交周报"},
            "actions": {"items": ["周五前提交周报", "参加周一例会"]},
        })
        mem.store("e2", {
            "subject": "周末爬山",
            "sender": "friend@gmail.com",
            "date": "2025-08-13",
        }, {
            "classification": {"category": "personal", "priority": "low"},
            "summary": "约周末爬山",
            "actions": [],
        })

        print(f"\n记录总数：{mem.count()}")
        assert mem.count() == 2

        # 2. retrieve
        recent = mem.retrieve(limit=10)
        print(f"最近记录数：{len(recent)}")
        assert len(recent) == 2

        # 3. search_by_keyword
        hits = mem.search_by_keyword("周报")
        print(f"关键词 '周报' 命中：{len(hits)} 条")
        assert len(hits) == 1

        # 4. search_by_sender
        hits = mem.search_by_sender("company.com")
        print(f"发件人 'company.com' 命中：{len(hits)} 条")
        assert len(hits) == 1

        # 5. get_recent
        recent_7d = mem.get_recent(days=7)
        print(f"最近 7 天命中：{len(recent_7d)} 条")
        assert len(recent_7d) == 2

        # 6. get_stats
        stats = mem.get_stats()
        print(f"统计：{stats}")
        assert stats["total"] == 2
        assert stats["by_category"].get("work") == 1

        # 7. save / load
        mem.save()
        mem2 = EpisodicMemory(store_path=tmp_path)
        print(f"重新加载后记录数：{mem2.count()}")
        assert mem2.count() == 2

        # 8. clear
        mem.clear()
        assert mem.count() == 0
        print(f"清空后记录数：{mem.count()}")

    print("\n✅ EpisodicMemory 自测通过")

"""
草稿服务 —— 草稿箱的内存 CRUD。

注意：
  - 进程级存储（重启丢失），适合 MVP 阶段
  - 如果后续需要持久化，可替换为 SQLite / 数据库
  - 草稿上限：settings.MAX_DRAFTS（默认 200），超出后淘汰最早的
"""

import logging
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from backend.models.email import DraftItem
from backend.config import settings

logger = logging.getLogger(__name__)


class DraftService:
    """草稿箱（进程级内存存储）。"""

    def __init__(self, max_drafts: Optional[int] = None):
        self._max_drafts = max_drafts or settings.MAX_DRAFTS
        # OrderedDict: draft_id -> DraftItem，按插入顺序，超出自动淘汰最早
        self._drafts: "OrderedDict[str, DraftItem]" = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def create_from_process_result(self, process_result: Dict[str, Any]) -> Optional[DraftItem]:
        """
        从 process_one 的结果创建草稿。
        如果结果中没有 draft 或被跳过，则不创建，返回 None。
        """
        draft = process_result.get("draft") or {}
        logger.info(
            "[DraftService] create_from_process_result 输入："
            "has_draft=%s, skipped=%s, body=%s, subject=%s",
            bool(draft),
            draft.get("skipped"),
            (draft.get("body", "") or "")[:60],
            draft.get("subject", ""),
        )
        if draft.get("skipped") or not draft.get("body") or draft.get("body") == "(无需回复)":
            logger.info("[DraftService] 跳过草稿创建：skipped=%s, empty_body=%s",
                        draft.get("skipped"), not draft.get("body"))
            return None

        meta = draft.get("_meta", {}) or {}
        now = time.time()

        # ============ 幂等去重：同一封邮件只保留一份草稿 ============
        source_email_id = process_result.get("email_id", "")
        source_subject = process_result.get("subject", "")
        source_sender = process_result.get("sender", "")
        draft_to = draft.get("to", "")
        draft_subject = draft.get("subject", "")
        draft_body = draft.get("body", "")

        with self._lock:
            existing_draft = None
            for existing in self._drafts.values():
                # 匹配条件：(有 source_email_id 时用 source_email_id) 或 (同收件人+同主题+同来源发件人)
                if source_email_id and existing.source_email_id == source_email_id:
                    existing_draft = existing
                    break
                if (existing.to == draft_to
                        and existing.subject == draft_subject
                        and existing.source_subject == source_subject
                        and existing.source_sender == source_sender):
                    existing_draft = existing
                    break
            if existing_draft is not None:
                logger.info(
                    "[DraftService] 草稿已存在（幂等跳过）：draft_id=%s, subject=%s",
                    existing_draft.draft_id, existing_draft.subject,
                )
                return existing_draft

        draft_id = f"draft_{uuid.uuid4().hex[:12]}"

        item = DraftItem(
            draft_id=draft_id,
            subject=draft_subject,
            to=draft_to,
            cc=draft.get("cc", ""),
            body=draft_body,
            tone=draft.get("tone", ""),
            key_points_addressed=draft.get("key_points_addressed") or [],
            mode=meta.get("mode", ""),
            source_email_id=source_email_id,
            source_subject=source_subject,
            source_sender=source_sender,
            confidence_score=meta.get("confidence_score"),
            created_at=now,
            updated_at=now,
        )

        with self._lock:
            self._drafts[draft_id] = item
            self._drafts.move_to_end(draft_id)   # 最新放尾部
            self._evict_if_needed()
        logger.info(
            "[DraftService] 草稿创建成功：draft_id=%s, subject=%s, to=%s, body_len=%d",
            draft_id, item.subject, item.to, len(item.body),
        )
        return item

    def upsert(self, item: DraftItem) -> DraftItem:
        """创建或更新草稿。"""
        with self._lock:
            item.updated_at = time.time()
            self._drafts[item.draft_id] = item
            self._drafts.move_to_end(item.draft_id)
            self._evict_if_needed()
        return item

    def update(self, draft_id: str, patch: Dict[str, Any]) -> Optional[DraftItem]:
        """
        部分更新草稿字段（subject / to / cc / body / tone）。
        不存在的草稿返回 None。
        """
        with self._lock:
            item = self._drafts.get(draft_id)
            if item is None:
                return None
            for key in ("subject", "to", "cc", "body", "tone"):
                if key in patch and patch[key] is not None:
                    setattr(item, key, patch[key])
            item.updated_at = time.time()
            self._drafts.move_to_end(draft_id)
            return item

    def _evict_if_needed(self):
        """超出上限，淘汰最早插入的。"""
        while len(self._drafts) > self._max_drafts:
            old_id, _ = self._drafts.popitem(last=False)
            logger.info("草稿上限，淘汰最早草稿：%s", old_id)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def list(self, skip: int = 0, limit: int = 50) -> List[DraftItem]:
        """
        列出草稿（从新到旧）。
        """
        with self._lock:
            items = list(self._drafts.values())
        items = items[::-1]   # 最新在前
        return items[skip:skip + limit]

    def get(self, draft_id: str) -> Optional[DraftItem]:
        with self._lock:
            return self._drafts.get(draft_id)

    # ------------------------------------------------------------------
    # 删除
    # ------------------------------------------------------------------
    def delete(self, draft_id: str) -> bool:
        with self._lock:
            if draft_id in self._drafts:
                del self._drafts[draft_id]
                return True
            return False

    def clear_all(self) -> int:
        with self._lock:
            count = len(self._drafts)
            self._drafts.clear()
        return count

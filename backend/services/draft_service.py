"""
草稿服务 —— 草稿箱的 SQLite 持久化 CRUD。

存储：data/drafts.db（SQLite）
特性：
  - 启动时自动建表（IF NOT EXISTS）
  - threading.Lock 保证线程安全
  - 幂等去重：基于 source_email_id（或 to+subject+source_sender 兜底）
  - 淘汰逻辑：超过 max_drafts 条，删除最早的（按 created_at 升序）
  - 索引：source_email_id、created_at 加速查询
"""

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.models.email import DraftItem
from backend.config import settings

logger = logging.getLogger(__name__)


class DraftService:
    """草稿箱（SQLite 持久化存储）。"""

    DEFAULT_DB_PATH = "data/drafts.db"

    def __init__(self, max_drafts: Optional[int] = None, db_path: Optional[str] = None):
        self._max_drafts = max_drafts or settings.MAX_DRAFTS
        self._db_path = self._resolve_path(db_path or self.DEFAULT_DB_PATH)
        self._lock = threading.Lock()
        self._init_db()
        logger.info("[DraftService] SQLite 初始化完成：db=%s, max=%d", self._db_path, self._max_drafts)

    # ------------------------------------------------------------------
    # 路径解析
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_path(db_path: str) -> str:
        p = Path(db_path)
        if p.is_absolute():
            return str(p)
        root = Path(__file__).resolve().parents[2]
        return str(root / p)

    # ------------------------------------------------------------------
    # 初始化数据库
    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        store_dir = os.path.dirname(self._db_path)
        if store_dir:
            os.makedirs(store_dir, exist_ok=True)
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS drafts (
                        draft_id           TEXT PRIMARY KEY,
                        subject            TEXT NOT NULL DEFAULT '',
                        to_email           TEXT NOT NULL DEFAULT '',
                        cc                 TEXT NOT NULL DEFAULT '',
                        body               TEXT NOT NULL DEFAULT '',
                        tone               TEXT NOT NULL DEFAULT '',
                        key_points_addressed TEXT NOT NULL DEFAULT '[]',
                        mode               TEXT NOT NULL DEFAULT '',
                        source_email_id    TEXT NOT NULL DEFAULT '',
                        source_subject     TEXT NOT NULL DEFAULT '',
                        source_sender      TEXT NOT NULL DEFAULT '',
                        confidence_score   INTEGER,
                        created_at         REAL NOT NULL DEFAULT 0,
                        updated_at         REAL NOT NULL DEFAULT 0
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_drafts_source_email_id ON drafts(source_email_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_drafts_created_at ON drafts(created_at)")
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 数据库连接
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------
    # 行 → DraftItem
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> DraftItem:
        return DraftItem(
            draft_id=row["draft_id"],
            subject=row["subject"],
            to=row["to_email"],
            cc=row["cc"],
            body=row["body"],
            tone=row["tone"],
            key_points_addressed=json.loads(row["key_points_addressed"] or "[]"),
            mode=row["mode"],
            source_email_id=row["source_email_id"] or None,
            source_subject=row["source_subject"],
            source_sender=row["source_sender"],
            confidence_score=row["confidence_score"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def create_from_process_result(self, process_result: Dict[str, Any]) -> Optional[DraftItem]:
        """
        从 process_one 的结果创建草稿。
        如果结果中没有 draft 或被跳过，则不创建，返回 None。
        幂等：同一封邮件（source_email_id）只保留一份草稿。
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

        source_email_id = process_result.get("email_id", "")
        source_subject = process_result.get("subject", "")
        source_sender = process_result.get("sender", "")
        draft_to = draft.get("to", "")
        draft_subject = draft.get("subject", "")
        draft_body = draft.get("body", "")

        # ============ 幂等去重 ============
        # 有 source_email_id 时仅按它去重；无 source_email_id 时走兜底匹配
        with self._lock:
            conn = self._connect()
            try:
                existing_row = None
                if source_email_id:
                    cur = conn.execute(
                        "SELECT * FROM drafts WHERE source_email_id = ? LIMIT 1",
                        (source_email_id,),
                    )
                    existing_row = cur.fetchone()
                else:
                    cur = conn.execute(
                        "SELECT * FROM drafts WHERE to_email = ? AND subject = ? "
                        "AND source_subject = ? AND source_sender = ? LIMIT 1",
                        (draft_to, draft_subject, source_subject, source_sender),
                    )
                    existing_row = cur.fetchone()
                if existing_row is not None:
                    logger.info(
                        "[DraftService] 草稿已存在（幂等跳过）：draft_id=%s, subject=%s",
                        existing_row["draft_id"], existing_row["subject"],
                    )
                    return self._row_to_item(existing_row)

                # ============ 写入新草稿 ============
                draft_id = f"draft_{uuid.uuid4().hex[:12]}"
                key_points = draft.get("key_points_addressed") or []
                conn.execute(
                    """INSERT INTO drafts
                       (draft_id, subject, to_email, cc, body, tone,
                        key_points_addressed, mode, source_email_id,
                        source_subject, source_sender, confidence_score,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        draft_id, draft_subject, draft_to, draft.get("cc", ""),
                        draft_body, draft.get("tone", ""),
                        json.dumps(key_points, ensure_ascii=False),
                        meta.get("mode", ""),
                        source_email_id, source_subject, source_sender,
                        meta.get("confidence_score"),
                        now, now,
                    ),
                )
                conn.commit()
                self._evict_if_needed(conn)
                cur = conn.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,))
                row = cur.fetchone()
                item = self._row_to_item(row) if row else None
            finally:
                conn.close()

        if item:
            logger.info(
                "[DraftService] 草稿创建成功：draft_id=%s, subject=%s, to=%s, body_len=%d",
                item.draft_id, item.subject, item.to, len(item.body),
            )
        return item

    def upsert(self, item: DraftItem) -> DraftItem:
        """创建或更新草稿。"""
        now = time.time()
        item.updated_at = now
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """INSERT INTO drafts (draft_id, subject, to_email, cc, body, tone,
                       key_points_addressed, mode, source_email_id, source_subject,
                       source_sender, confidence_score, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(draft_id) DO UPDATE SET
                         subject=excluded.subject, to_email=excluded.to_email,
                         cc=excluded.cc, body=excluded.body, tone=excluded.tone,
                         key_points_addressed=excluded.key_points_addressed,
                         mode=excluded.mode, source_email_id=excluded.source_email_id,
                         source_subject=excluded.source_subject,
                         source_sender=excluded.source_sender,
                         confidence_score=excluded.confidence_score,
                         updated_at=excluded.updated_at""",
                    (
                        item.draft_id, item.subject, item.to, item.cc, item.body, item.tone,
                        json.dumps(item.key_points_addressed, ensure_ascii=False),
                        item.mode, item.source_email_id or "",
                        item.source_subject, item.source_sender,
                        item.confidence_score,
                        item.created_at or now, now,
                    ),
                )
                conn.commit()
                self._evict_if_needed(conn)
            finally:
                conn.close()
        return item

    def update(self, draft_id: str, patch: Dict[str, Any]) -> Optional[DraftItem]:
        """
        部分更新草稿字段（subject / to / cc / body / tone）。
        不存在的草稿返回 None。
        """
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,))
                row = cur.fetchone()
                if row is None:
                    return None
                item = self._row_to_item(row)
                for key in ("subject", "to", "cc", "body", "tone"):
                    if key in patch and patch[key] is not None:
                        setattr(item, key, patch[key])
                item.updated_at = now
                conn.execute(
                    """UPDATE drafts SET subject=?, to_email=?, cc=?, body=?, tone=?,
                       updated_at=? WHERE draft_id=?""",
                    (item.subject, item.to, item.cc, item.body, item.tone, now, draft_id),
                )
                conn.commit()
                return item
            finally:
                conn.close()

    def _evict_if_needed(self, conn: sqlite3.Connection) -> None:
        """超出上限，淘汰最早插入的（按 created_at 升序）。"""
        cur = conn.execute("SELECT COUNT(*) AS c FROM drafts")
        count = cur.fetchone()["c"]
        while count > self._max_drafts:
            cur = conn.execute(
                "SELECT draft_id FROM drafts ORDER BY created_at ASC, rowid ASC LIMIT 1"
            )
            old = cur.fetchone()
            if not old:
                break
            conn.execute("DELETE FROM drafts WHERE draft_id = ?", (old["draft_id"],))
            logger.info("草稿上限，淘汰最早草稿：%s", old["draft_id"])
            count -= 1
        conn.commit()

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def list(self, skip: int = 0, limit: int = 50) -> List[DraftItem]:
        """列出草稿（从新到旧，按 created_at 降序）。"""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT * FROM drafts ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                    (limit, skip),
                )
                rows = cur.fetchall()
                return [self._row_to_item(r) for r in rows]
            finally:
                conn.close()

    def get(self, draft_id: str) -> Optional[DraftItem]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,))
                row = cur.fetchone()
                return self._row_to_item(row) if row else None
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 删除
    # ------------------------------------------------------------------
    def delete(self, draft_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM drafts WHERE draft_id = ?", (draft_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def clear_all(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT COUNT(*) AS c FROM drafts")
                count = cur.fetchone()["c"]
                conn.execute("DELETE FROM drafts")
                conn.commit()
                return count
            finally:
                conn.close()

    def count(self) -> int:
        """返回草稿总数。"""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT COUNT(*) AS c FROM drafts")
                return cur.fetchone()["c"]
            finally:
                conn.close()

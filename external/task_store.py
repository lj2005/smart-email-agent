"""
TaskStore —— 任务看板的 SQLite 持久化存储。

存储：data/tasks.db（SQLite）
特性：
    - 启动时自动建表（IF NOT EXISTS）
    - threading.Lock 保证线程安全
    - 幂等去重：基于 source_email_id + action 联合去重
    - 索引：source_email_id、created_at、status 加速查询
    - 排序：未完成在前（deadline 升序 → priority → created_at DESC），已完成置末尾

兼容：保持原有 API 接口不变（add/get/update/delete/list_sorted/count），
      返回 dict 格式与原 JSON 版本一致（含 source_email 嵌套字典、completed bool 等）。
"""

import os
import sqlite3
import time
import uuid
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ----------------------------------------------------------------------------
# 日志配置
# ----------------------------------------------------------------------------
logger = logging.getLogger("task_store")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [task_store] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)


_PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


# ----------------------------------------------------------------------------
# 截止日期解析辅助：把 "YYYY-MM-DD HH:MM" 或 "YYYY-MM-DD" 转为用于比较的 timestamp 或无穷大
# ----------------------------------------------------------------------------
def _deadline_to_sort_key(dl: Optional[str]) -> float:
    """
    deadline 转排序用的数值键。
    - None / 空串 → float('inf')（排在最后）
    - 解析成功 → timestamp
    - 解析失败 → float('inf')（兜底安全）
    """
    if not dl:
        return float("inf")
    s = dl.strip()
    if not s:
        return float("inf")
    try:
        import datetime as _dt
        s = s.replace("/", "-").replace(".", "-")
        if len(s) >= 16 and s[10] in (" ", "T"):
            dt = _dt.datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
        elif len(s) >= 10:
            dt = _dt.datetime.strptime(s[:10], "%Y-%m-%d")
        else:
            return float("inf")
        return dt.timestamp()
    except Exception:
        return float("inf")


# ----------------------------------------------------------------------------
# TaskStore
# ----------------------------------------------------------------------------
class TaskStore:
    """SQLite 持久化的任务看板存储（线程安全）。"""

    DEFAULT_DB_PATH = "data/tasks.db"

    def __init__(self, db_path: Optional[str] = None, autoload: bool = True):
        # autoload 保留兼容（SQLite 无需显式 load，启动即查库）
        self.db_path = self._resolve_path(db_path or self.DEFAULT_DB_PATH)
        self._lock = threading.Lock()
        self._init_db()
        logger.info("TaskStore 初始化：db_path = %s", self.db_path)

    # ------------------------------------------------------------------
    # 路径解析
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_path(db_path: str) -> str:
        p = Path(db_path)
        if p.is_absolute():
            return str(p)
        root = Path(__file__).resolve().parents[1]
        return str(root / p)

    # ------------------------------------------------------------------
    # 初始化数据库
    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        store_dir = os.path.dirname(self.db_path)
        if store_dir:
            os.makedirs(store_dir, exist_ok=True)
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS tasks (
                        task_id           TEXT PRIMARY KEY,
                        source_email_id   TEXT NOT NULL DEFAULT '',
                        source_subject    TEXT NOT NULL DEFAULT '',
                        source_sender     TEXT NOT NULL DEFAULT '',
                        source_date       TEXT NOT NULL DEFAULT '',
                        action            TEXT NOT NULL DEFAULT '',
                        deadline          TEXT,
                        assignee          TEXT NOT NULL DEFAULT '待定',
                        priority          TEXT NOT NULL DEFAULT 'medium',
                        status            TEXT NOT NULL DEFAULT 'pending',
                        remark            TEXT NOT NULL DEFAULT '',
                        source_text       TEXT NOT NULL DEFAULT '',
                        completed_at      REAL,
                        created_at        REAL NOT NULL DEFAULT 0,
                        updated_at        REAL NOT NULL DEFAULT 0
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_source_email_id ON tasks(source_email_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
                # 幂等去重唯一索引（source_email_id + action）
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_email_action ON tasks(source_email_id, action)"
                )
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 数据库连接
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------
    # 行 → dict（保持原 JSON 版本格式）
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["task_id"],
            "action": row["action"],
            "deadline": row["deadline"],
            "priority": row["priority"],
            "assignee": row["assignee"],
            "source_email": {
                "id": row["source_email_id"],
                "subject": row["source_subject"],
                "sender": row["source_sender"],
                "date": row["source_date"],
            } if row["source_email_id"] or row["source_subject"] else None,
            "source_text": row["source_text"],
            "note": row["remark"],
            "completed": row["status"] == "done",
            "completed_at": row["completed_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # 持久化：save / load（保留接口兼容，SQLite 无实际操作）
    # ------------------------------------------------------------------
    def save(self) -> None:
        """SQLite 自动持久化，此方法保留兼容性，无实际操作。"""
        return None

    def load(self) -> None:
        """SQLite 启动时已查库，此方法保留兼容性，无实际操作。"""
        return None

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def add(
        self,
        *,
        action: str,
        deadline: Optional[str] = None,
        priority: str = "medium",
        assignee: str = "待定",
        source_email: Optional[Dict[str, Any]] = None,
        source_text: str = "",
    ) -> Dict[str, Any]:
        """
        创建一条新任务并写入 SQLite。返回创建好的完整 dict。
        幂等：同一邮件(source_email.id) + 同 action，直接返回已存在的任务，不重复创建。
        """
        action_clean = (action or "").strip()
        if not action_clean:
            raise ValueError("action 不能为空")
        source_email_clean = dict(source_email) if source_email else None
        source_email_id = (source_email_clean.get("id") if source_email_clean else "") or ""
        source_subject = (source_email_clean.get("subject") if source_email_clean else "") or ""
        source_sender = (source_email_clean.get("sender") if source_email_clean else "") or ""
        source_date = (source_email_clean.get("date") if source_email_clean else "") or ""
        deadline_clean = (deadline or "").strip() or None
        priority_clean = priority if priority in ("high", "medium", "low") else "medium"
        assignee_clean = (assignee or "待定").strip()
        source_text_clean = (source_text or "").strip()

        now = time.time()
        new_id = uuid.uuid4().hex

        with self._lock:
            conn = self._connect()
            try:
                # ============ 幂等去重：source_email_id + action ============
                if source_email_id:
                    cur = conn.execute(
                        "SELECT * FROM tasks WHERE source_email_id = ? AND action = ? LIMIT 1",
                        (source_email_id, action_clean),
                    )
                    existing = cur.fetchone()
                    if existing:
                        logger.info(
                            "TaskStore.add 幂等跳过：任务已存在 id=%s action=%s",
                            existing["task_id"], action_clean[:30],
                        )
                        return self._row_to_dict(existing)

                # 兜底：无 source_email_id 时，用 (source_subject + sender + action) 匹配
                if not source_email_id:
                    cur = conn.execute(
                        "SELECT * FROM tasks WHERE source_subject = ? AND source_sender = ? AND action = ? LIMIT 1",
                        (source_subject, source_sender, action_clean),
                    )
                    existing = cur.fetchone()
                    if existing:
                        logger.info(
                            "TaskStore.add 兜底幂等跳过：id=%s action=%s",
                            existing["task_id"], action_clean[:30],
                        )
                        return self._row_to_dict(existing)

                # ============ 写入新任务 ============
                conn.execute(
                    """INSERT INTO tasks
                       (task_id, source_email_id, source_subject, source_sender, source_date,
                        action, deadline, assignee, priority, status, remark, source_text,
                        completed_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_id, source_email_id, source_subject, source_sender, source_date,
                        action_clean, deadline_clean, assignee_clean, priority_clean,
                        "pending", "", source_text_clean,
                        None, now, now,
                    ),
                )
                conn.commit()
                cur = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (new_id,))
                row = cur.fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
                row = cur.fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                conn.close()

    def update(self, task_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        """
        部分更新（PATCH 语义）。支持字段：completed / note / action / deadline /
        priority / assignee / source_text。
        """
        valid_keys = {"completed", "note", "action", "deadline", "priority", "assignee", "source_text"}
        patch = {k: v for k, v in fields.items() if k in valid_keys}
        if not patch:
            return self.get(task_id)

        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
                row = cur.fetchone()
                if row is None:
                    return None

                # 构造更新字段
                updates: List[str] = []
                params: List[Any] = []

                if "note" in patch:
                    note_val = (patch.get("note") or "").strip()
                    if len(note_val) > 20:
                        note_val = note_val[:20]
                    updates.append("remark = ?")
                    params.append(note_val)

                if "completed" in patch:
                    if patch["completed"]:
                        updates.append("status = ?")
                        params.append("done")
                        if row["completed_at"] is None:
                            updates.append("completed_at = ?")
                            params.append(now)
                    else:
                        updates.append("status = ?")
                        params.append("pending")
                        updates.append("completed_at = ?")
                        params.append(None)

                for k in ("action", "deadline", "priority", "assignee", "source_text"):
                    if k in patch:
                        col = "action" if k == "action" else k
                        updates.append(f"{col} = ?")
                        params.append(patch[k])

                updates.append("updated_at = ?")
                params.append(now)
                params.append(task_id)

                conn.execute(
                    f"UPDATE tasks SET {', '.join(updates)} WHERE task_id = ?",
                    params,
                )
                conn.commit()

                cur = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
                updated_row = cur.fetchone()
                return self._row_to_dict(updated_row) if updated_row else None
            finally:
                conn.close()

    def delete(self, task_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 列表 + 排序
    # ------------------------------------------------------------------
    def list_sorted(self) -> List[Dict[str, Any]]:
        """
        返回已排好序的任务列表：
          1) 未完成 → 按 deadline 升序（无截止排末尾）→ 同截止按 priority 高→低 → 再按 created_at DESC
          2) 已完成 → 整体放最后，按 completed_at DESC
        """
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM tasks")
                rows = cur.fetchall()
            finally:
                conn.close()

        all_tasks = [self._row_to_dict(r) for r in rows]

        pending: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
        done: List[Tuple[float, Dict[str, Any]]] = []

        for t in all_tasks:
            if t.get("completed"):
                done.append((t.get("completed_at") or 0, t))
            else:
                dl_key = _deadline_to_sort_key(t.get("deadline"))
                pr_key = _PRIORITY_ORDER.get(t.get("priority") or "", 99)
                created_at = t.get("created_at") or 0
                pending.append(((dl_key, pr_key, -created_at), t))

        pending.sort(key=lambda kv: kv[0])
        done.sort(key=lambda kv: -(kv[0] or 0))

        return [t for (_, t) in pending] + [t for (_, t) in done]

    def count(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT COUNT(*) AS c FROM tasks")
                return cur.fetchone()["c"]
            finally:
                conn.close()


# ----------------------------------------------------------------------------
# 单例入口（便于跨路由共享）
# ----------------------------------------------------------------------------
_task_store_singleton: Optional[TaskStore] = None
_singleton_lock = threading.Lock()


def get_task_store() -> TaskStore:
    """返回 TaskStore 全局单例（懒加载）。"""
    global _task_store_singleton
    if _task_store_singleton is None:
        with _singleton_lock:
            if _task_store_singleton is None:
                _task_store_singleton = TaskStore()
    return _task_store_singleton

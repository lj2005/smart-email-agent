"""
TaskStore —— 任务看板的 JSON 文件持久化存储。

设计目标：
    不依赖数据库，仅用 JSON 文件 + 文件锁实现线程安全读写，
    提供任务卡片的 CRUD，并支持按规则排序。

存储结构（data/tasks.json）：
    {
      "tasks": [
        {
          "id": "uuid-xxx",
          "action": "给张三回复确认参会",
          "deadline": "2026-08-18 18:00",
          "priority": "high",
          "assignee": "罗婧",
          "source_email": {"id": "msg-123", "subject": "...", "sender": "...", "date": "..."},
          "source_text": "邮件原文片段",
          "note": "需要提前准备PPT",
          "completed": false,
          "completed_at": null,
          "created_at": 1755273600.0,
          "updated_at": 1755273600.0
        },
        ...
      ]
    }

排序规则（在 list_sorted 中统一执行）：
    - 未完成：按 deadline（None 排最后，视为无限远）同截止日期再按 priority high>medium>low 再按 created_at DESC
    - 已完成：置灰 + 排最末尾，按 completed_at DESC（刚完成的在上）
"""

import os
import re
import json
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
        # 常见格式：YYYY-MM-DD HH:MM 或 YYYY-MM-DD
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
    """JSON 持久化的任务看板存储（线程安全）。"""

    DEFAULT_STORE_PATH = "data/tasks.json"

    def __init__(self, store_path: Optional[str] = None, autoload: bool = True):
        if store_path is None:
            store_path = self.DEFAULT_STORE_PATH
        self.store_path = self._resolve_path(store_path)
        self._tasks: Dict[str, Dict[str, Any]] = {}   # id → task dict
        self._lock = threading.Lock()

        logger.info("TaskStore 初始化：store_path = %s", self.store_path)
        if autoload:
            self.load()

    # ------------------------------------------------------------------
    # 路径解析
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_path(store_path: str) -> str:
        p = Path(store_path)
        if p.is_absolute():
            return str(p)
        root = Path(__file__).resolve().parents[1]
        return str(root / p)

    # ------------------------------------------------------------------
    # 持久化：save / load
    # ------------------------------------------------------------------
    def save(self) -> None:
        with self._lock:
            tasks_list = list(self._tasks.values())
        try:
            store_dir = os.path.dirname(self.store_path)
            if store_dir:
                os.makedirs(store_dir, exist_ok=True)
            with open(self.store_path, "w", encoding="utf-8") as f:
                json.dump({"tasks": tasks_list}, f, ensure_ascii=False, indent=2)
            logger.info("已保存 %d 条任务到 %s", len(tasks_list), self.store_path)
        except Exception as e:
            logger.error("保存任务存储失败：%s", e)
            raise

    def load(self) -> None:
        with self._lock:
            if not os.path.exists(self.store_path):
                logger.debug("存储文件不存在，跳过加载：%s", self.store_path)
                self._tasks = {}
                return
            try:
                with open(self.store_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                raw = data.get("tasks", []) if isinstance(data, dict) else data
                new_map: Dict[str, Dict[str, Any]] = {}
                for t in raw:
                    tid = t.get("id")
                    if not tid:
                        continue
                    new_map[tid] = t
                self._tasks = new_map
                logger.info("已加载 %d 条任务 from %s", len(self._tasks), self.store_path)
            except Exception as e:
                logger.error("加载任务存储失败：%s", e)
                self._tasks = {}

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
        创建一条新任务并写入 JSON。返回创建好的完整 dict。
        幂等：同一邮件(source_email.id) + 同 action 描述，直接返回已存在的任务，不重复创建。
        """
        action_clean = (action or "").strip()
        if not action_clean:
            raise ValueError("action 不能为空")
        source_email_clean = dict(source_email) if source_email else None
        source_email_id = (source_email_clean.get("id") if source_email_clean else "") or ""
        deadline_clean = (deadline or "").strip() or None
        priority_clean = priority if priority in ("high", "medium", "low") else "medium"
        assignee_clean = (assignee or "待定").strip()
        source_text_clean = (source_text or "").strip()

        # ============ 幂等去重：同一邮件的同一 action 只保留一条 ============
        with self._lock:
            for existing in self._tasks.values():
                existing_source = existing.get("source_email") or {}
                existing_source_id = (existing_source.get("id") if existing_source else "") or ""
                existing_action = (existing.get("action") or "").strip()
                # 匹配条件：同 source_email_id + 同 action 文本（完全一致）
                if source_email_id and existing_source_id == source_email_id:
                    if existing_action == action_clean:
                        logger.info(
                            "TaskStore.add 幂等跳过：任务已存在 id=%s action=%s",
                            existing.get("id"), action_clean[:30],
                        )
                        return dict(existing)
                # 兜底：无 source_email_id 时，用 (source_subject+sender+action) 做匹配
                if not source_email_id:
                    same_action = existing_action == action_clean
                    same_subj = source_email_clean and existing_source and (
                        (source_email_clean.get("subject") or "")
                        == (existing_source.get("subject") or "")
                    )
                    same_sender = source_email_clean and existing_source and (
                        (source_email_clean.get("sender") or "")
                        == (existing_source.get("sender") or "")
                    )
                    if same_action and same_subj and same_sender:
                        logger.info(
                            "TaskStore.add 兜底幂等跳过：id=%s action=%s",
                            existing.get("id"), action_clean[:30],
                        )
                        return dict(existing)

        now = time.time()
        new_id = uuid.uuid4().hex
        task: Dict[str, Any] = {
            "id": new_id,
            "action": action_clean,
            "deadline": deadline_clean,
            "priority": priority_clean,
            "assignee": assignee_clean,
            "source_email": source_email_clean,
            "source_text": source_text_clean,
            "note": "",
            "completed": False,
            "completed_at": None,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._tasks[new_id] = task
        try:
            self.save()
        except Exception:
            pass
        return task

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._tasks.get(task_id)

    def update(self, task_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        """
        部分更新（PATCH 语义）。支持字段：completed / note。
        其他字段更新统一走 recreate，避免字段混乱。
        """
        valid_keys = {"completed", "note", "action", "deadline", "priority", "assignee", "source_text"}
        patch = {k: v for k, v in fields.items() if k in valid_keys}
        if not patch:
            return self.get(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            now = time.time()
            # 笔记长度钳制
            if "note" in patch:
                note_val = (patch.get("note") or "").strip()
                # 限制 20 个字符（按 unicode 字符数计）
                if len(note_val) > 20:
                    note_val = note_val[:20]
                patch["note"] = note_val
            # 切换完成状态 → 写 completed_at
            if "completed" in patch:
                if patch["completed"]:
                    if not task.get("completed_at"):
                        task["completed_at"] = now
                else:
                    task["completed_at"] = None
            task.update(patch)
            task["updated_at"] = now
            snapshot = dict(task)
        try:
            self.save()
        except Exception:
            pass
        return snapshot

    def delete(self, task_id: str) -> bool:
        with self._lock:
            if task_id not in self._tasks:
                return False
            del self._tasks[task_id]
        try:
            self.save()
        except Exception:
            pass
        return True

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
            all_tasks = [dict(t) for t in self._tasks.values()]

        pending: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
        done: List[Tuple[float, Dict[str, Any]]] = []

        for t in all_tasks:
            if t.get("completed"):
                done_key = float("inf") - (t.get("completed_at") or 0)
                # 想让 completed_at 大的排在前面，用 inf - timestamp 当升序 key
                done.append((t.get("completed_at") or 0, t))
            else:
                dl_key = _deadline_to_sort_key(t.get("deadline"))
                pr_key = _PRIORITY_ORDER.get(t.get("priority") or "", 99)
                created_at = t.get("created_at") or 0
                # 同截止日期时，priority 高在前；同优先级，新建的在前（-created_at）
                pending.append(
                    ((dl_key, pr_key, -created_at), t)
                )

        # pending 按多键升序；done 按 completed_at DESC
        pending.sort(key=lambda kv: kv[0])
        done.sort(key=lambda kv: -(kv[0] or 0))

        result = [t for (_, t) in pending] + [t for (_, t) in done]
        return result

    def count(self) -> int:
        with self._lock:
            return len(self._tasks)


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

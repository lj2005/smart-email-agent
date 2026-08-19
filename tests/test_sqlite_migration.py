"""
SQLite 迁移测试 —— 验证 DraftService 和 TaskStore 的 CRUD、幂等性、去重、淘汰逻辑。

运行：
    cd smart_email_agent
    python -m pytest tests/test_sqlite_migration.py -v
"""

import os
import sys
import tempfile
import shutil
from pathlib import Path

import pytest

# 确保项目根目录在 sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ============================================================================
# DraftService 测试
# ============================================================================

@pytest.fixture
def draft_service(tmp_path):
    """每个测试用独立的临时 db 文件。"""
    from backend.services.draft_service import DraftService
    db_path = str(tmp_path / "test_drafts.db")
    return DraftService(max_drafts=5, db_path=db_path)


def _make_process_result(email_id="msg-001", subject="会议通知", sender="boss@x.com",
                         body="下周二开会", to="boss@x.com", draft_body="好的我参加"):
    return {
        "email_id": email_id,
        "subject": subject,
        "sender": sender,
        "draft": {
            "subject": f"Re: {subject}",
            "to": to,
            "cc": "",
            "body": draft_body,
            "tone": "professional",
            "key_points_addressed": ["确认参会"],
            "_meta": {"mode": "simple", "confidence_score": 85},
        },
    }


class TestDraftServiceCRUD:
    """草稿 CRUD 基础测试。"""

    def test_create_from_process_result(self, draft_service):
        result = _make_process_result()
        item = draft_service.create_from_process_result(result)
        assert item is not None
        assert item.draft_id.startswith("draft_")
        assert item.subject == "Re: 会议通知"
        assert item.to == "boss@x.com"
        assert item.body == "好的我参加"
        assert item.tone == "professional"
        assert item.mode == "simple"
        assert item.confidence_score == 85
        assert item.source_email_id == "msg-001"

    def test_list(self, draft_service):
        draft_service.create_from_process_result(_make_process_result("m1"))
        draft_service.create_from_process_result(_make_process_result("m2"))
        items = draft_service.list()
        assert len(items) == 2

    def test_list_pagination(self, draft_service):
        for i in range(5):
            draft_service.create_from_process_result(_make_process_result(f"m{i}"))
        page1 = draft_service.list(skip=0, limit=2)
        page2 = draft_service.list(skip=2, limit=2)
        assert len(page1) == 2
        assert len(page2) == 2

    def test_get(self, draft_service):
        item = draft_service.create_from_process_result(_make_process_result())
        fetched = draft_service.get(item.draft_id)
        assert fetched is not None
        assert fetched.draft_id == item.draft_id

    def test_get_nonexistent(self, draft_service):
        assert draft_service.get("nonexistent") is None

    def test_update(self, draft_service):
        item = draft_service.create_from_process_result(_make_process_result())
        updated = draft_service.update(item.draft_id, {"body": "修改后的正文", "subject": "新主题"})
        assert updated is not None
        assert updated.body == "修改后的正文"
        assert updated.subject == "新主题"
        # 验证持久化
        refetched = draft_service.get(item.draft_id)
        assert refetched.body == "修改后的正文"

    def test_update_nonexistent(self, draft_service):
        assert draft_service.update("nonexistent", {"body": "x"}) is None

    def test_delete(self, draft_service):
        item = draft_service.create_from_process_result(_make_process_result())
        assert draft_service.delete(item.draft_id) is True
        assert draft_service.get(item.draft_id) is None
        # 重复删除返回 False
        assert draft_service.delete(item.draft_id) is False

    def test_clear_all(self, draft_service):
        draft_service.create_from_process_result(_make_process_result("m1"))
        draft_service.create_from_process_result(_make_process_result("m2"))
        count = draft_service.clear_all()
        assert count == 2
        assert len(draft_service.list()) == 0


class TestDraftServiceIdempotency:
    """草稿幂等去重测试。"""

    def test_same_source_email_id_skipped(self, draft_service):
        """同一 source_email_id 不重复创建。"""
        result = _make_process_result(email_id="msg-001")
        item1 = draft_service.create_from_process_result(result)
        item2 = draft_service.create_from_process_result(result)
        assert item1.draft_id == item2.draft_id
        assert len(draft_service.list()) == 1

    def test_different_source_email_id_creates_new(self, draft_service):
        """不同 source_email_id 创建新草稿。"""
        draft_service.create_from_process_result(_make_process_result(email_id="m1"))
        draft_service.create_from_process_result(_make_process_result(email_id="m2"))
        assert len(draft_service.list()) == 2

    def test_fallback_match_without_email_id(self, draft_service):
        """无 source_email_id 时，用 to+subject+source_sender 兜底匹配。"""
        result = _make_process_result(email_id="")
        item1 = draft_service.create_from_process_result(result)
        item2 = draft_service.create_from_process_result(result)
        assert item1.draft_id == item2.draft_id
        assert len(draft_service.list()) == 1

    def test_skipped_draft_not_created(self, draft_service):
        """skipped 或空 body 不创建草稿。"""
        result = _make_process_result()
        result["draft"]["skipped"] = True
        assert draft_service.create_from_process_result(result) is None

        result2 = _make_process_result()
        result2["draft"]["body"] = "(无需回复)"
        assert draft_service.create_from_process_result(result2) is None


class TestDraftServiceEviction:
    """草稿淘汰逻辑测试。"""

    def test_eviction_over_limit(self, tmp_path):
        from backend.services.draft_service import DraftService
        db_path = str(tmp_path / "test_evict.db")
        svc = DraftService(max_drafts=3, db_path=db_path)
        for i in range(5):
            svc.create_from_process_result(_make_process_result(email_id=f"m{i}"))
        items = svc.list()
        assert len(items) == 3
        # 最早的 m0, m1 被淘汰，保留 m2, m3, m4
        ids = [item.source_email_id for item in items]
        assert "m0" not in ids
        assert "m1" not in ids
        assert "m4" in ids


class TestDraftServicePersistence:
    """草稿持久化测试（重启不丢失）。"""

    def test_persistence_across_instances(self, tmp_path):
        from backend.services.draft_service import DraftService
        db_path = str(tmp_path / "persist.db")
        svc1 = DraftService(max_drafts=10, db_path=db_path)
        svc1.create_from_process_result(_make_process_result(email_id="m1"))
        # 新实例（模拟重启）
        svc2 = DraftService(max_drafts=10, db_path=db_path)
        items = svc2.list()
        assert len(items) == 1
        assert items[0].source_email_id == "m1"


# ============================================================================
# TaskStore 测试
# ============================================================================

@pytest.fixture
def task_store(tmp_path):
    """每个测试用独立的临时 db 文件。"""
    from external.task_store import TaskStore
    db_path = str(tmp_path / "test_tasks.db")
    return TaskStore(db_path=db_path)


def _make_source(email_id="msg-001", subject="项目讨论", sender="alice@x.com"):
    return {"id": email_id, "subject": subject, "sender": sender, "date": "2026-08-19"}


class TestTaskStoreCRUD:
    """任务 CRUD 基础测试。"""

    def test_add(self, task_store):
        task = task_store.add(
            action="给 Alice 回复确认",
            deadline="2026-08-20 18:00",
            priority="high",
            assignee="我",
            source_email=_make_source(),
            source_text="需要确认参会",
        )
        assert task["id"]
        assert task["action"] == "给 Alice 回复确认"
        assert task["deadline"] == "2026-08-20 18:00"
        assert task["priority"] == "high"
        assert task["assignee"] == "我"
        assert task["source_email"]["id"] == "msg-001"
        assert task["completed"] is False
        assert task["note"] == ""

    def test_add_empty_action_raises(self, task_store):
        with pytest.raises(ValueError):
            task_store.add(action="")

    def test_get(self, task_store):
        task = task_store.add(action="测试任务", source_email=_make_source())
        fetched = task_store.get(task["id"])
        assert fetched is not None
        assert fetched["id"] == task["id"]

    def test_get_nonexistent(self, task_store):
        assert task_store.get("nonexistent") is None

    def test_update_completed(self, task_store):
        task = task_store.add(action="完成任务", source_email=_make_source())
        updated = task_store.update(task["id"], completed=True)
        assert updated["completed"] is True
        assert updated["completed_at"] is not None

    def test_update_note(self, task_store):
        task = task_store.add(action="带备注任务", source_email=_make_source())
        updated = task_store.update(task["id"], note="重要备注")
        assert updated["note"] == "重要备注"

    def test_update_note_truncation(self, task_store):
        """备注超过 20 字符自动截断。"""
        task = task_store.add(action="截断测试", source_email=_make_source())
        long_note = "这是一个超过二十个字符的备注内容用于测试截断功能"
        updated = task_store.update(task["id"], note=long_note)
        assert len(updated["note"]) == 20

    def test_update_nonexistent(self, task_store):
        assert task_store.update("nonexistent", completed=True) is None

    def test_delete(self, task_store):
        task = task_store.add(action="待删除", source_email=_make_source())
        assert task_store.delete(task["id"]) is True
        assert task_store.get(task["id"]) is None
        assert task_store.delete(task["id"]) is False

    def test_count(self, task_store):
        assert task_store.count() == 0
        task_store.add(action="任务1", source_email=_make_source("m1"))
        task_store.add(action="任务2", source_email=_make_source("m2"))
        assert task_store.count() == 2


class TestTaskStoreIdempotency:
    """任务幂等去重测试。"""

    def test_same_email_and_action_skipped(self, task_store):
        """同一邮件 + 同 action 不重复创建。"""
        source = _make_source(email_id="msg-001")
        task1 = task_store.add(action="回复 Alice", source_email=source)
        task2 = task_store.add(action="回复 Alice", source_email=source)
        assert task1["id"] == task2["id"]
        assert task_store.count() == 1

    def test_same_email_different_action_creates_new(self, task_store):
        """同一邮件 + 不同 action 创建新任务。"""
        source = _make_source(email_id="msg-001")
        task_store.add(action="回复 Alice", source_email=source)
        task_store.add(action="准备 PPT", source_email=source)
        assert task_store.count() == 2

    def test_different_email_same_action_creates_new(self, task_store):
        """不同邮件 + 同 action 创建新任务。"""
        task_store.add(action="回复", source_email=_make_source(email_id="m1"))
        task_store.add(action="回复", source_email=_make_source(email_id="m2"))
        assert task_store.count() == 2

    def test_fallback_match_without_email_id(self, task_store):
        """无 source_email_id 时，用 subject+sender+action 兜底匹配。"""
        source = _make_source(email_id="")
        task1 = task_store.add(action="回复", source_email=source)
        task2 = task_store.add(action="回复", source_email=source)
        assert task1["id"] == task2["id"]
        assert task_store.count() == 1


class TestTaskStoreSorting:
    """任务排序测试。"""

    def test_pending_before_completed(self, task_store):
        task_store.add(action="未完成", deadline="2026-08-20", source_email=_make_source("m1"))
        task2 = task_store.add(action="已完成", deadline="2026-08-19", source_email=_make_source("m2"))
        task_store.update(task2["id"], completed=True)
        result = task_store.list_sorted()
        assert result[0]["action"] == "未完成"
        assert result[1]["action"] == "已完成"

    def test_sort_by_deadline(self, task_store):
        task_store.add(action="晚截止", deadline="2026-08-25", source_email=_make_source("m1"))
        task_store.add(action="早截止", deadline="2026-08-20", source_email=_make_source("m2"))
        result = task_store.list_sorted()
        assert result[0]["action"] == "早截止"

    def test_sort_by_priority(self, task_store):
        task_store.add(action="低优先级", deadline="2026-08-20", priority="low", source_email=_make_source("m1"))
        task_store.add(action="高优先级", deadline="2026-08-20", priority="high", source_email=_make_source("m2"))
        result = task_store.list_sorted()
        assert result[0]["action"] == "高优先级"


class TestTaskStorePersistence:
    """任务持久化测试（重启不丢失）。"""

    def test_persistence_across_instances(self, tmp_path):
        from external.task_store import TaskStore
        db_path = str(tmp_path / "persist.db")
        store1 = TaskStore(db_path=db_path)
        store1.add(action="持久化任务", source_email=_make_source())
        # 新实例（模拟重启）
        store2 = TaskStore(db_path=db_path)
        assert store2.count() == 1
        result = store2.list_sorted()
        assert result[0]["action"] == "持久化任务"

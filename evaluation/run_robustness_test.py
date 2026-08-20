"""
鲁棒性评测 —— 幂等性、异常输入、并发安全
"""

import sys
import json
import threading
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator import EmailOrchestrator
from evaluation.benchmark_cases import DEV_SET
from evaluation.benchmark_runner import BenchmarkRunner

DRAFTS_DB = Path("data/drafts.db")
TASKS_DB = Path("data/tasks.db")


def persist_result(email, result):
    """模拟API路由层：把处理结果写入SQLite"""
    from backend.services.draft_service import DraftService
    from external.task_store import TaskStore

    email_id = email.get("id", "")

    # 写草稿
    try:
        draft_service = DraftService()
        draft_service.create_from_process_result(result)
    except Exception:
        pass

    # 写任务
    actions = result.get("actions") or {}
    action_items = actions.get("action_items", []) or []
    if action_items:
        try:
            task_store = TaskStore()
            source_email = {
                "id": email_id,
                "subject": email.get("subject", ""),
                "sender": email.get("from", ""),
                "date": email.get("date", ""),
            }
            for item in action_items:
                task_store.add(
                    action=item.get("action", ""),
                    deadline=item.get("deadline"),
                    priority=item.get("priority", "medium"),
                    assignee=item.get("assignee", "待定"),
                    source_email=source_email,
                    source_text=item.get("source_text", ""),
                )
        except Exception:
            pass


def test_idempotency(orchestrator, email, times=3):
    """同一邮件重复处理3次，验证不产生重复数据"""
    email_id = email["id"]

    # 清理旧记录
    for db in [DRAFTS_DB, TASKS_DB]:
        conn = sqlite3.connect(db)
        table = "drafts" if "drafts" in str(db) else "tasks"
        conn.execute(f"DELETE FROM {table} WHERE source_email_id = ?", (email_id,))
        conn.commit()
        conn.close()

    # 重复处理3次 + 写入
    for i in range(times):
        result = orchestrator.process_one(email)
        if result.get("status") == "ok":
            persist_result(email, result)

    # 检查记录数
    results = {}
    for db_name, db_path, table in [("drafts", DRAFTS_DB, "drafts"), ("tasks", TASKS_DB, "tasks")]:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE source_email_id = ?", (email_id,))
        count = cursor.fetchone()[0]
        conn.close()
        results[db_name] = count

    return results


def test_concurrency(orchestrator, email, threads=3):
    """3线程同时处理同一邮件，验证SQLite无损坏"""
    email_id = email["id"]

    # 清理
    for db in [DRAFTS_DB, TASKS_DB]:
        conn = sqlite3.connect(db)
        table = "drafts" if "drafts" in str(db) else "tasks"
        conn.execute(f"DELETE FROM {table} WHERE source_email_id = ?", (email_id,))
        conn.commit()
        conn.close()

    errors = []

    def worker():
        try:
            result = orchestrator.process_one(email)
            if result.get("status") == "ok":
                persist_result(email, result)
        except Exception as e:
            errors.append(str(e))

    threads_list = [threading.Thread(target=worker) for _ in range(threads)]
    for t in threads_list:
        t.start()
    for t in threads_list:
        t.join()

    # 检查记录数
    conn = sqlite3.connect(DRAFTS_DB)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM drafts WHERE source_email_id = ?", (email_id,))
    draft_count = cursor.fetchone()[0]
    conn.close()

    conn = sqlite3.connect(TASKS_DB)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE source_email_id = ?", (email_id,))
    task_count = cursor.fetchone()[0]
    conn.close()

    return {
        "draft_count": draft_count,
        "task_count": task_count,
        "errors": errors,
    }


def test_abnormal_inputs(orchestrator):
    """异常输入测试"""
    abnormal_emails = [
        {"name": "空正文", "email": {"id": "abn-001", "subject": "测试", "from": "a@b.com", "body": "", "snippet": "", "date": "2026-08-19"}},
        {"name": "全特殊字符", "email": {"id": "abn-002", "subject": "!!!@@@###", "from": "a@b.com", "body": "***&&&%%%$$$###@@@", "snippet": "", "date": "2026-08-19"}},
        {"name": "纯数字乱码", "email": {"id": "abn-003", "subject": "1234567890", "from": "a@b.com", "body": "9876543210123456789", "snippet": "", "date": "2026-08-19"}},
        {"name": "HTML恶意标签", "email": {"id": "abn-004", "subject": "<script>alert('xss')</script>", "from": "a@b.com", "body": "<img src=x onerror=alert(1)>", "snippet": "", "date": "2026-08-19"}},
        {"name": "超长文本", "email": {"id": "abn-005", "subject": "超长邮件", "from": "a@b.com", "body": "内容" * 5000, "snippet": "", "date": "2026-08-19"}},
    ]

    results = []
    for item in abnormal_emails:
        try:
            result = orchestrator.process_one(item["email"])
            results.append({
                "name": item["name"],
                "status": result["status"],
                "error": result.get("error", ""),
            })
        except Exception as e:
            results.append({
                "name": item["name"],
                "status": "error",
                "error": str(e),
            })

    return results


if __name__ == "__main__":
    orchestrator = EmailOrchestrator()

    print("=" * 60)
    print("  鲁棒性评测")
    print("=" * 60)

    # 1. 幂等性
    print("\n--- 幂等性测试（3类邮件×3次）---")
    test_emails = DEV_SET[:3]
    for case in test_emails:
        email = case["email"]
        result = test_idempotency(orchestrator, email, times=3)
        print(f"  {case['id']}: drafts={result['drafts']}, tasks={result['tasks']}")

    # 2. 并发安全
    print("\n--- 并发安全测试（3线程）---")
    email = DEV_SET[0]["email"]
    result = test_concurrency(orchestrator, email, threads=3)
    print(f"  并发结果: drafts={result['draft_count']}, tasks={result['task_count']}, errors={result['errors']}")

    # 3. 异常输入
    print("\n--- 异常输入测试（5条）---")
    abnormal_results = test_abnormal_inputs(orchestrator)
    success = sum(1 for r in abnormal_results if r["status"] == "ok")
    print(f"  处理成功：{success}/{len(abnormal_results)}")
    for r in abnormal_results:
        icon = "✅" if r["status"] == "ok" else "❌"
        print(f"  {icon} {r['name']}: {r['status']}")
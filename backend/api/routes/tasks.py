"""
任务看板路由。

GET    /api/tasks              列表（按截止日期排序，已完成置灰排最后）
POST   /api/tasks              新增任务卡片（智能处理完成后自动调用，或用户手动添加）
PATCH  /api/tasks/{task_id}    更新卡片：切换完成状态 {completed:true/false} / 修改备注 {note:"..."}
DELETE /api/tasks/{task_id}    删除卡片
"""

import logging
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from backend.models.common import ok, fail, ApiResponse
from backend.models.task import (
    TaskCard,
    TaskCreateRequest,
    TaskUpdateRequest,
    TaskListResponse,
)
from external.task_store import TaskStore, get_task_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tasks", tags=["Tasks"])


def _to_card_dict(d: Dict[str, Any]) -> Dict[str, Any]:
    """TaskStore 的 dict 通过 TaskCard 模型做一次校验 + 清洗后返回。"""
    return TaskCard(**d).model_dump()


@router.get("", response_model=ApiResponse)
def list_tasks(
    store: TaskStore = Depends(get_task_store),
):
    """列出所有任务卡片，并按规则排序。"""
    try:
        sorted_items = store.list_sorted()
        tasks: List[Dict[str, Any]] = []
        for d in sorted_items:
            try:
                tasks.append(_to_card_dict(d))
            except Exception as e:
                logger.warning("跳过格式异常的任务卡片 id=%s: %s", d.get("id"), e)
        return ok(data=TaskListResponse(tasks=tasks).model_dump())
    except Exception as e:
        logger.exception("读取任务列表失败：%s", e)
        return fail(code=5010, message=f"读取任务列表失败：{e}")


@router.post("", response_model=ApiResponse)
def create_task(
    req: TaskCreateRequest,
    store: TaskStore = Depends(get_task_store),
):
    """新增一张任务卡片（通常由智能处理完成后自动调用）。"""
    try:
        src = None
        if req.source_email is not None:
            src = req.source_email.model_dump()
        task_dict = store.add(
            action=req.action,
            deadline=req.deadline,
            priority=req.priority,
            assignee=req.assignee,
            source_email=src,
            source_text=req.source_text,
        )
        return ok(data={"task": _to_card_dict(task_dict)})
    except ValueError as e:
        return fail(code=4001, message=str(e))
    except Exception as e:
        logger.exception("创建任务失败：%s", e)
        return fail(code=5011, message=f"创建任务失败：{e}")


@router.patch("/{task_id}", response_model=ApiResponse)
def update_task(
    task_id: str,
    req: TaskUpdateRequest,
    store: TaskStore = Depends(get_task_store),
):
    """
    部分更新任务卡片。
    body 示例：
      - 切换完成：   { "completed": true }
      - 修改备注：   { "note": "要提前约会议室" }（后端自动截断到 20 字）
      - 两者一起：   { "completed": false, "note": "..." }
    """
    # 至少一个字段
    if req.completed is None and req.note is None:
        return fail(code=4002, message="PATCH 请求至少提供 completed 或 note 之一")
    try:
        patch: Dict[str, Any] = {}
        if req.completed is not None:
            patch["completed"] = bool(req.completed)
        if req.note is not None:
            patch["note"] = req.note
        updated = store.update(task_id, **patch)
        if updated is None:
            return fail(code=4041, message=f"任务不存在：{task_id}")
        return ok(data={"task": _to_card_dict(updated)})
    except Exception as e:
        logger.exception("更新任务失败：%s", e)
        return fail(code=5012, message=f"更新任务失败：{e}")


@router.delete("/{task_id}", response_model=ApiResponse)
def delete_task(
    task_id: str,
    store: TaskStore = Depends(get_task_store),
):
    """删除任务卡片。"""
    try:
        ok_flag = store.delete(task_id)
        if not ok_flag:
            return fail(code=4042, message=f"任务不存在或已删除：{task_id}")
        return ok(data={"deleted": True, "task_id": task_id})
    except Exception as e:
        logger.exception("删除任务失败：%s", e)
        return fail(code=5013, message=f"删除任务失败：{e}")

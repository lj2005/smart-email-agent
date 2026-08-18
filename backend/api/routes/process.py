"""
邮件处理路由（编排器核心接口）。

POST /api/emails/process            创建批量异步任务（立即返回 task_id）
GET  /api/emails/process/{task_id}/status   轮询任务状态 + 结果
POST /api/emails/process-one        单封同步处理
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api.dependencies import (
    get_gmail_service,
    get_orch_service,
    get_draft_service,
)
from backend.models.common import ok, fail, ApiResponse
from backend.models.email import (
    ProcessBatchRequest, ProcessOneRequest, ProcessSelectedRequest,
    ProcessResult, ProcessSummary, ProcessBatchResponse,
    TaskResponse, TASK_PENDING,
)
from backend.services.gmail_service import GmailService
from backend.services.orchestrator_service import OrchestratorService
from backend.services.draft_service import DraftService
from backend.config import settings
from external.task_store import get_task_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/emails", tags=["Process"])


# ----------------------------------------------------------------------------
# 工具：把 action_items 自动落到 TaskStore（失败只打日志，不影响主流程）
# ----------------------------------------------------------------------------
def _dump_action_items_to_tasks(result: Dict[str, Any]) -> int:
    """
    从处理结果中提取 action_items 并写入任务看板。
    返回实际写入的任务卡片数量（0 表示没有或都失败了）。
    """
    try:
        actions = result.get("actions")
        if not actions or not actions.get("has_action_items"):
            return 0
        items: List[Dict[str, Any]] = actions.get("action_items") or []
        if not items:
            return 0

        # 来源邮件摘要（用于卡片显示 + 跳转）
        source_email = {
            "id": result.get("email_id", ""),
            "subject": result.get("subject", "(无主题)"),
            "sender": result.get("sender", "") or result.get("from", ""),
            "date": result.get("date", ""),
        }
        if not any(source_email.values()):
            source_email = None  # 没有来源就不给 source_email 字段

        store = get_task_store()
        written = 0
        for it in items:
            if isinstance(it, str):
                action_desc = it.strip()
                deadline = None
                priority = "medium"
                assignee = "待定"
                source_text = ""
            elif isinstance(it, dict):
                action_desc = (str(it.get("action") or it.get("task") or "").strip())
                deadline_raw = it.get("deadline") or ""
                deadline = str(deadline_raw).strip() or None
                priority = (
                    str(it.get("priority") or "medium").strip().lower()
                    or "medium"
                )
                if priority not in ("high", "medium", "low"):
                    priority = "medium"
                assignee = (str(it.get("assignee") or "待定").strip()) or "待定"
                source_text = str(it.get("source_text") or "").strip()
            else:
                continue
            if not action_desc:
                continue
            try:
                store.add(
                    action=action_desc,
                    deadline=deadline,
                    priority=priority,
                    assignee=assignee,
                    source_email=source_email,
                    source_text=source_text,
                )
                written += 1
            except Exception as e:
                logger.warning("写入任务卡片失败：action=%s err=%s", action_desc[:30], e)
        if written:
            logger.info("已为邮件 <%s> 写入 %d 张任务卡片", source_email["subject"][:30] if source_email else "?", written)
        return written
    except Exception as e:
        logger.exception("dump_action_items_to_tasks 失败（不影响主流程）：%s", e)
        return 0


# ----------------------------------------------------------------------------
# 单封处理（同步，简单场景）
# ----------------------------------------------------------------------------
@router.post("/process-one", response_model=ApiResponse)
def process_one(
    req: ProcessOneRequest,
    orch: OrchestratorService = Depends(get_orch_service),
    drafts: DraftService = Depends(get_draft_service),
):
    """
    单封同步处理（适合邮件内容由外部传入的场景）。
    直接返回处理结果（不会特别久，单封约 3-8s）。
    """
    email_dict = {
        "id": "",
        "subject": req.subject,
        "from": req.sender,
        "body": req.body,
        "snippet": req.snippet,
        "date": req.date,
    }
    result = orch.process_one(email_dict)

    # 自动入草稿箱（如果生成了草稿）
    logger.info("[process-one] 准备写入草稿箱，result.draft=%s",
                result.get("draft", {}).get("body", "")[:80] if result.get("draft") else "None")
    draft_item = drafts.create_from_process_result(result)
    if draft_item:
        result["draft_id"] = draft_item.draft_id
        logger.info("[process-one] 草稿已写入：draft_id=%s", draft_item.draft_id)
    else:
        logger.info("[process-one] 草稿未写入（可能被跳过或无有效内容）")

    # 自动落任务看板
    _dump_action_items_to_tasks(result)

    return ok(data=result)


# ----------------------------------------------------------------------------
# 批量处理选中的邮件（异步，传入邮件内容列表）
# ----------------------------------------------------------------------------
@router.post("/process-selected", response_model=ApiResponse)
async def process_selected(
    req: ProcessSelectedRequest,
    orch: OrchestratorService = Depends(get_orch_service),
):
    """
    批量处理选中的邮件（异步）。
    前端传入邮件内容列表，后端创建异步任务处理。
    """
    if not req.emails:
        return fail(code=4001, message="邮件列表不能为空")

    emails: List[Dict[str, Any]] = []
    for e in req.emails:
        emails.append({
            "id": "",
            "subject": e.subject,
            "from": e.sender,
            "body": e.body,
            "snippet": e.snippet,
            "date": e.date,
        })

    loop = asyncio.get_event_loop()
    task_id = orch.create_batch_task(emails, loop)

    return ok(data=TaskResponse(
        task_id=task_id, status=TASK_PENDING, created_at=time.time()
    ).model_dump())


# ----------------------------------------------------------------------------
# 批量处理（异步，从 Gmail 读取）
# ----------------------------------------------------------------------------
@router.post("/process", response_model=ApiResponse)
async def process_batch(
    req: ProcessBatchRequest,
    request: Request,
    gmail: GmailService = Depends(get_gmail_service),
    orch: OrchestratorService = Depends(get_orch_service),
):
    """
    批量处理（异步）。
    - 先从 Gmail 读取邮件，再创建后台任务。
    - 立即返回 task_id，轮询 status 接口拿结果。

    处理数量上限：settings.MAX_BATCH_SIZE（默认 20）。
    """
    # 数量限制
    if req.max_results > settings.MAX_BATCH_SIZE:
        return fail(
            code=4001,
            message=f"单次批量上限 {settings.MAX_BATCH_SIZE} 封，当前 {req.max_results}",
        )

    try:
        # 1. 读 Gmail
        label_ids = (
            req.label_ids if req.label_ids else
            [req.label_name] if req.label_name else None
        )
        emails_raw = gmail.read_emails(
            max_results=req.max_results,
            label_name=None if label_ids else None,
            label_ids=label_ids,
            query=req.query,
        )

        if not emails_raw:
            # 没邮件，创建一个空任务（为了保持接口一致）
            loop = asyncio.get_event_loop()
            task_id = orch.create_batch_task([], loop)
            return ok(data=TaskResponse(
                task_id=task_id, status=TASK_PENDING, created_at=time.time()
            ).model_dump())

        # 2. 转成编排器输入格式
        emails: List[Dict[str, Any]] = []
        for e in emails_raw:
            emails.append({
                "id": e.get("id", ""),
                "subject": e.get("subject", "(无主题)"),
                "from": e.get("from") or e.get("sender", ""),
                "to": e.get("to", ""),
                "date": e.get("date", ""),
                "body": e.get("body", ""),
                "snippet": e.get("snippet", ""),
            })

        # 3. 创建异步任务
        loop = asyncio.get_event_loop()
        task_id = orch.create_batch_task(emails, loop)

        return ok(data=TaskResponse(
            task_id=task_id, status=TASK_PENDING, created_at=time.time(),
        ).model_dump())

    except Exception as e:
        logger.exception("创建批量处理任务失败：%s", e)
        return fail(code=5002, message=f"创建任务失败：{e}")


# ----------------------------------------------------------------------------
# 异步任务状态查询
# ----------------------------------------------------------------------------
@router.get("/process/{task_id}/status", response_model=ApiResponse)
def process_status(
    task_id: str,
    include_result: bool = True,
    orch: OrchestratorService = Depends(get_orch_service),
    drafts: DraftService = Depends(get_draft_service),
):
    """
    轮询任务状态。

    include_result=true 时：完成后返回完整 results 列表 + summary
    include_result=false 时：只返回进度字段，结果另查
    """
    status = orch.get_task_status(task_id)
    if status is None:
        return fail(code=4040, message=f"任务不存在或已过期：{task_id}")

    # 完成的话自动入草稿箱 + 任务看板（只入一次，幂等）
    if (status.status == "completed" and status.result
            and status.progress == 100):
        # 幂等检查：草稿和任务各自落过就不再落
        drafts_saved = False
        tasks_saved = False
        with orch._tasks_lock:  # noqa: 直接复用 orch 的锁作状态位
            s = orch._tasks.get(task_id)
            if s is not None:
                drafts_saved = bool(s.get("_drafts_saved"))
                tasks_saved = bool(s.get("_tasks_saved"))
        for result in status.result.results:
            r_dict = result.model_dump()
            if not drafts_saved:
                drafts.create_from_process_result(r_dict)
            if not tasks_saved:
                _dump_action_items_to_tasks(r_dict)
        # 标记已落库（幂等）
        if not drafts_saved or not tasks_saved:
            with orch._tasks_lock:
                if task_id in orch._tasks:
                    if not drafts_saved:
                        orch._tasks[task_id]["_drafts_saved"] = True
                    if not tasks_saved:
                        orch._tasks[task_id]["_tasks_saved"] = True

    resp = status.model_dump()
    if not include_result:
        resp["result"] = None

    return ok(data=resp)

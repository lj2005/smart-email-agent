"""
草稿箱路由。
GET    /api/drafts              列表（从新到旧）
GET    /api/drafts/{draft_id}   详情
PUT    /api/drafts/{draft_id}   更新草稿（编辑正文/主题/收件人/抄送/语气）
DELETE /api/drafts/{draft_id}   删除
POST   /api/drafts/{draft_id}/send 发送草稿
"""

import logging
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.dependencies import get_draft_service, get_gmail_service
from backend.models.common import ok, fail, ApiResponse
from backend.models.email import DraftItem, DraftListResponse, SendResponse
from backend.services.draft_service import DraftService
from backend.services.gmail_service import GmailService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/drafts", tags=["Drafts"])


class DraftUpdateRequest(BaseModel):
    """草稿更新请求（所有字段可选）。"""
    subject: Optional[str] = None
    to: Optional[str] = None
    cc: Optional[str] = None
    body: Optional[str] = None
    tone: Optional[str] = None


@router.get("", response_model=ApiResponse)
def list_drafts(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    drafts: DraftService = Depends(get_draft_service),
):
    """列出草稿（从新到旧）。"""
    items = drafts.list(skip=skip, limit=limit)
    total = len(drafts._drafts)  # noqa: access underlying to get size

    return ok(data=DraftListResponse(
        drafts=items,
        total=total,
    ).model_dump())


@router.get("/{draft_id}", response_model=ApiResponse)
def get_draft(
    draft_id: str,
    drafts: DraftService = Depends(get_draft_service),
):
    """获取单个草稿详情。"""
    item = drafts.get(draft_id)
    if item is None:
        return fail(code=4041, message=f"草稿不存在：{draft_id}")
    return ok(data=item.model_dump())


@router.put("/{draft_id}", response_model=ApiResponse)
def update_draft(
    draft_id: str,
    payload: DraftUpdateRequest,
    drafts: DraftService = Depends(get_draft_service),
):
    """更新草稿字段（subject / to / cc / body / tone，所有字段可选）。"""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not patch:
        return fail(code=4002, message="没有需要更新的字段")
    item = drafts.update(draft_id, patch)
    if item is None:
        return fail(code=4041, message=f"草稿不存在：{draft_id}")
    return ok(data=item.model_dump())


@router.delete("/{draft_id}", response_model=ApiResponse)
def delete_draft(
    draft_id: str,
    drafts: DraftService = Depends(get_draft_service),
):
    """删除草稿。"""
    ok_flag = drafts.delete(draft_id)
    if not ok_flag:
        return fail(code=4042, message=f"草稿不存在或已删除：{draft_id}")
    return ok(data={"deleted": True, "draft_id": draft_id})


@router.post("/{draft_id}/send", response_model=ApiResponse)
def send_draft(
    draft_id: str,
    dry_run: bool = Query(False, description="True=仅预览不发送"),
    drafts: DraftService = Depends(get_draft_service),
    gmail: GmailService = Depends(get_gmail_service),
):
    """发送草稿。"""
    item = drafts.get(draft_id)
    if item is None:
        return fail(code=4043, message=f"草稿不存在：{draft_id}")

    try:
        if dry_run:
            return ok(data=SendResponse(
                status="preview",
                timestamp=time.time(),
                preview={
                    "draft_id": item.draft_id,
                    "to": item.to,
                    "subject": item.subject,
                    "cc": item.cc,
                    "body_length": len(item.body),
                },
            ).model_dump())

        result = gmail.send_email(
            to=item.to, subject=item.subject,
            body=item.body, cc=item.cc,
        )
        message_id = result.get("id") or result.get("message_id") or ""

        # 发送成功后自动删除草稿
        drafts.delete(draft_id)
        return ok(data=SendResponse(
            status="sent",
            message_id=message_id,
            timestamp=time.time(),
        ).model_dump())

    except Exception as e:
        logger.exception("发送草稿失败：%s", e)
        return fail(code=5011, message=f"发送草稿失败：{e}")

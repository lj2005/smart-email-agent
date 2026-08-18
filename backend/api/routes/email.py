"""
邮件 CRUD + 发送 路由。
GET  /api/emails                 读取 Gmail 邮件列表
POST /api/emails/send            发送邮件（支持 dry_run 预览）
"""

import logging
import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, HTTPException

from backend.api.dependencies import get_gmail_service
from backend.models.common import ok, fail, ApiResponse
from backend.models.email import (
    EmailItem, EmailListResponse, SendRequest, SendResponse,
)
from backend.services.gmail_service import GmailService
from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/emails", tags=["Emails"])


def _sanitize_body(text: str) -> str:
    """清理邮件正文中的 HTML 注释、乱码残片，合并空行。"""
    if not text:
        return ""
    import re
    # 1. 完整注释
    text = re.sub(r"<!--[\s\S]*?-->", " ", text)
    # 2. 不完整注释（行内含 <!-- 但无 -->）
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        if "<!--" in line:
            line = re.sub(r"<!--.*$", "", line)
        cleaned.append(line)
    text = "\n".join(cleaned)
    # 3. 残留标签
    text = re.sub(r"<[^>]+>", " ", text)
    # 4. 逐行清洗 + 过滤孤立乱码/引号残片行
    lines = text.split("\n")
    filtered = []
    for line in lines:
        line = line.strip()
        if not line:
            filtered.append("")
            continue
        meaningful = re.sub(
            r"[^\u4e00-\u9fff\u3400-\u4dbfa-zA-Z0-9@\.\-:;,!?/()\[\]\"'`+\*#=<>_&\$%\^]",
            "", line, flags=re.UNICODE
        )
        if len(meaningful) < 2:
            continue
        filtered.append(line)
    text = "\n".join(filtered)
    # 5. 合并空行 + 多余空白
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    # 6. 段落级去重：消除多种重复模式
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    # 6a. 相邻单段去重
    simple_dedup = []
    for p in paragraphs:
        if not simple_dedup or simple_dedup[-1] != p:
            simple_dedup.append(p)
    # 6b. ABAB 双段压缩
    pair_dedup = []
    i = 0
    L = len(simple_dedup)
    while i < L:
        if (i + 3 < L
                and simple_dedup[i] == simple_dedup[i + 2]
                and simple_dedup[i + 1] == simple_dedup[i + 3]
                and simple_dedup[i] != simple_dedup[i + 1]):
            pair_dedup.append(simple_dedup[i])
            pair_dedup.append(simple_dedup[i + 1])
            i += 4
        else:
            pair_dedup.append(simple_dedup[i])
            i += 1
    # 6c. 任意位置的相邻两段块重复（N 段 == 紧接之前 N 段）
    L = len(pair_dedup)
    result = []
    skip_idx = -1
    for i in range(L):
        if i < skip_idx:
            continue
        matched_n = 0
        max_possible_n = min(i, (L - i))
        for n in range(max_possible_n, 2, -1):
            if pair_dedup[i - n:i] == pair_dedup[i:i + n]:
                matched_n = n
                break
        if matched_n > 0:
            skip_idx = i + matched_n
        else:
            result.append(pair_dedup[i])
    text = "\n\n".join(result)
    return text.strip()


# ----------------------------------------------------------------------------
# 读取邮件列表
# ----------------------------------------------------------------------------
@router.get("", response_model=ApiResponse)
def list_emails(
    max_results: int = Query(settings.DEFAULT_BATCH_SIZE, ge=1, le=50),
    label_name: Optional[str] = Query("INBOX", description="Gmail 标签名，如 INBOX"),
    label_ids: Optional[str] = Query(None, description="逗号分隔的标签ID列表"),
    query: Optional[str] = Query(None, description="Gmail 搜索语法，如 is:unread"),
    gmail: GmailService = Depends(get_gmail_service),
):
    """
    读取 Gmail 邮件列表。

    优先级：label_ids > label_name
    """
    try:
        label_ids_list = None
        if label_ids:
            label_ids_list = [s.strip() for s in label_ids.split(",") if s.strip()]

        emails_raw = gmail.read_emails(
            max_results=max_results,
            label_name=label_name,
            label_ids=label_ids_list,
            query=query,
        )

        # 适配 EmailItem 模型字段
        emails: List[Dict[str, Any]] = []
        for e in emails_raw:
            body = _sanitize_body(e.get("body", "") or "")
            snippet = _sanitize_body(e.get("snippet", "") or "")
            # 兜底：复杂 Gmail 邮件提取不到正文时，用 snippet 作为正文呈现
            if not body.strip() and snippet.strip():
                body = snippet
            emails.append({
                "id": e.get("id", ""),
                "subject": e.get("subject", "(无主题)"),
                "sender": e.get("from") or e.get("sender", ""),
                "to": e.get("to", ""),
                "date": e.get("date", ""),
                "body": body,
                "snippet": snippet,
                "is_unread": e.get("is_unread", False),
                "label_ids": e.get("label_ids", []),
            })

        return ok(data=EmailListResponse(
            emails=[EmailItem(**e) for e in emails],
            count=len(emails),
        ).model_dump())

    except Exception as e:
        logger.exception("读取邮件失败：%s", e)
        return fail(code=5001, message=f"读取邮件失败：{e}")


# ----------------------------------------------------------------------------
# 发送邮件
# ----------------------------------------------------------------------------
@router.post("/send", response_model=ApiResponse)
def send_email(
    req: SendRequest,
    gmail: GmailService = Depends(get_gmail_service),
):
    """
    发送邮件。

    dry_run=true 时只返回预览内容，不真正发送。
    """
    try:
        if req.dry_run:
            return ok(data=SendResponse(
                status="preview",
                timestamp=time.time(),
                preview={
                    "to": req.to,
                    "subject": req.subject,
                    "cc": req.cc,
                    "bcc": req.bcc,
                    "body_length": len(req.body),
                    "reply_to_message_id": req.reply_to_message_id,
                },
            ).model_dump())

        # 真实发送
        result = gmail.send_email(
            to=req.to,
            subject=req.subject,
            body=req.body,
            cc=req.cc,
            bcc=req.bcc,
            reply_to_message_id=req.reply_to_message_id,
        )
        message_id = result.get("id") or result.get("message_id") or ""

        return ok(data=SendResponse(
            status="sent",
            message_id=message_id,
            timestamp=time.time(),
        ).model_dump())

    except Exception as e:
        logger.exception("发送邮件失败：%s", e)
        return fail(code=5010, message=f"发送失败：{e}")


# ----------------------------------------------------------------------------
# 获取单封邮件详情（含完整正文）
# ----------------------------------------------------------------------------
@router.get("/{message_id}", response_model=ApiResponse)
def get_email(
    message_id: str,
    gmail: GmailService = Depends(get_gmail_service),
):
    """获取单封邮件完整详情（重新从 Gmail 拉取，确保正文完整）。"""
    try:
        client = gmail._get_client() if hasattr(gmail, "_get_client") else None
        email_raw: Optional[Dict[str, Any]] = None

        if client and hasattr(client, "get_email_detail"):
            email_raw = client.get_email_detail(message_id, include_body=True)

        if not email_raw:
            # 兜底：走 service 的内部接口
            emails = gmail.read_emails(max_results=1, query=f"rfc822msgid:{message_id}")
            if emails:
                email_raw = emails[0]

        if not email_raw:
            return fail(code=4041, message=f"未找到邮件：{message_id}")

        body = _sanitize_body(email_raw.get("body", "") or "")
        snippet = _sanitize_body(email_raw.get("snippet", "") or "")
        if not body.strip() and snippet.strip():
            body = snippet

        email_dict = {
            "id": email_raw.get("id", message_id),
            "subject": email_raw.get("subject", "(无主题)"),
            "sender": email_raw.get("from") or email_raw.get("sender", ""),
            "to": email_raw.get("to", ""),
            "date": email_raw.get("date", ""),
            "body": body,
            "snippet": snippet,
            "is_unread": email_raw.get("is_unread", False),
            "label_ids": email_raw.get("label_ids", []),
        }

        return ok(data={"email": EmailItem(**email_dict).model_dump()})
    except Exception as e:
        logger.exception("获取邮件详情失败：%s", e)
        return fail(code=5002, message=f"获取邮件详情失败：{e}")


# ----------------------------------------------------------------------------
# 标记已读
# ----------------------------------------------------------------------------
@router.post("/{message_id}/mark-read", response_model=ApiResponse)
def mark_as_read(
    message_id: str,
    gmail: GmailService = Depends(get_gmail_service),
):
    """标记邮件为已读。"""
    try:
        gmail.mark_as_read(message_id)
        return ok(data={"status": "ok", "message_id": message_id})
    except Exception as e:
        logger.exception("标记已读失败：%s", e)
        return fail(code=5003, message=f"标记已读失败：{e}")

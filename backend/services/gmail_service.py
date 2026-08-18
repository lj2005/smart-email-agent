"""
Gmail Service —— 封装 Gmail 客户端的 CRUD 操作。
供路由层调用，屏蔽 GmailClient 的创建细节。
（路由层只关心业务结果，不关心 OAuth、token 存储等实现细节。）
"""

import logging
import threading
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class GmailService:
    """
    Gmail 服务层。
    - 懒加载 GmailClient（首次调用时才初始化，避免导入就触发 OAuth）
    - 提供 thread-safe 的单例调用
    """

    def __init__(self, credentials_path: Optional[str] = None,
                 token_path: Optional[str] = None):
        from external.gmail_client import GmailClient
        self._client_cls = GmailClient
        self._credentials_path = credentials_path
        self._token_path = token_path
        self._client: Optional[GmailClient] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 懒加载
    # ------------------------------------------------------------------
    def _get_client(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    kwargs: Dict[str, Any] = {}
                    if self._credentials_path:
                        kwargs["credentials_path"] = self._credentials_path
                    if self._token_path:
                        kwargs["token_path"] = self._token_path
                    self._client = self._client_cls(**kwargs)
                    logger.info("GmailService: GmailClient 初始化完成")
        return self._client

    # ------------------------------------------------------------------
    # 健康检查
    # ------------------------------------------------------------------
    def check_connectivity(self) -> bool:
        """检查 Gmail API 是否可用。"""
        try:
            client = self._get_client()
            # 发一个最小请求：取 0 条邮件，只验证授权和网络通畅
            client.read_emails(max_results=1)
            return True
        except Exception as e:
            logger.warning("GmailService 连通性检查失败：%s", e)
            return False

    # ------------------------------------------------------------------
    # 读取邮件
    # ------------------------------------------------------------------
    def read_emails(
        self,
        max_results: int = 10,
        label_name: Optional[str] = "INBOX",
        label_ids: Optional[List[str]] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        读取邮件列表。返回的 dict 结构与 GmailClient 一致。

        Args:
            max_results: 读取数量
            label_name:  标签名（如 INBOX / UNREAD / SENT）
            label_ids:   标签 ID 列表（优先于 label_name）
            query:       Gmail 搜索语法
        """
        client = self._get_client()

        kwargs: Dict[str, Any] = {"limit": max_results, "include_body": True}
        if label_ids:
            kwargs["label_ids"] = label_ids
        elif label_name:
            kwargs["label_ids"] = [label_name]   # GmailClient 接受标签名
        if query:
            kwargs["query"] = query

        emails = client.read_emails(**kwargs)

        # 把 Gmail 返回的 "from" 映射成统一格式
        for e in emails:
            if "from" in e and "sender" not in e:
                e["sender"] = e["from"]
        return emails

    # ------------------------------------------------------------------
    # 发送邮件
    # ------------------------------------------------------------------
    def send_email(
        self,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
        bcc: str = "",
        reply_to_message_id: Optional[str] = None,
        is_html: bool = False,
    ) -> Dict[str, Any]:
        """
        发送邮件。返回 Gmail 给出的发送结果。

        Returns:
            {"message_id": "...", "status": "sent", ...}
        """
        client = self._get_client()

        kwargs: Dict[str, Any] = {
            "to": to,
            "subject": subject,
            "body": body,
            "cc": cc or None,
            "bcc": bcc or None,
            "html": is_html,
        }
        if reply_to_message_id:
            kwargs["reply_to_message_id"] = reply_to_message_id

        return client.send_email(**kwargs)

    # ------------------------------------------------------------------
    # 标记已读
    # ------------------------------------------------------------------
    def mark_as_read(self, message_id: str) -> Dict[str, Any]:
        """标记邮件为已读。"""
        client = self._get_client()
        return client.mark_as_read(message_id)

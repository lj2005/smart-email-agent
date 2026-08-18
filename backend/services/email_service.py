"""
EmailService —— 邮件业务服务层。

在 GmailService（底层 CRUD）之上，提供面向业务的高阶能力：
- 邮件同步（Gmail → 向量库）
- 混合搜索（向量检索 + Gmail 原生搜索回退）
- 批量标记（已读/未读/删除）
- 基于 LLM 的搜索回答生成

依赖：
    external.gmail_client.GmailClient（或 GmailService）
    external.vector_store.VectorStore
    external.embedding_client.EmbeddingClient
    external.llm_client.LLMClient（可选，用于 build_search_answer）
"""

import logging
from typing import Any, Dict, List, Optional

from backend.models.response import SearchResult, SyncResult

logger = logging.getLogger(__name__)


# ==========================================================================
# EmailService
# ==========================================================================

class EmailService:
    """
    邮件业务服务层。

    组合 GmailClient、VectorStore、EmbeddingClient、LLMClient，
    提供搜索、同步、批量标记等面向业务的能力。

    参数：
        gmail_client:     GmailClient 实例（必需）
        vector_store:     VectorStore 实例（可选，无则跳过向量写入/检索）
        embedding_client: EmbeddingClient 实例（可选，配合 vector_store 使用）
    """

    def __init__(
        self,
        gmail_client: Any,
        vector_store: Optional[Any] = None,
        embedding_client: Optional[Any] = None,
    ):
        """
        初始化邮件服务。

        Args:
            gmail_client:     Gmail API 客户端实例
            vector_store:     向量数据库实例（可选，无则跳过向量相关功能）
            embedding_client: 文本向量化客户端实例（可选，配合 vector_store 使用）
        """
        self.gmail_client = gmail_client
        self.vector_store = vector_store
        self.embedding_client = embedding_client

        logger.info(
            "EmailService 初始化：gmail=%s, vector_store=%s, embedding=%s",
            type(gmail_client).__name__,
            type(vector_store).__name__ if vector_store else "None",
            type(embedding_client).__name__ if embedding_client else "None",
        )

    # ------------------------------------------------------------------
    # 邮件同步：Gmail → 向量库
    # ------------------------------------------------------------------
    def sync_emails(
        self,
        max_results: int = 10,
        mode: str = "incremental",
        label_name: str = "INBOX",
    ) -> SyncResult:
        """
        从 Gmail 读取邮件并写入向量库。

        Args:
            max_results: 本次最多同步的邮件数量
            mode:        "incremental"=增量（跳过已存在），"full"=全量重建
            label_name:  Gmail 标签名（如 INBOX / UNREAD）

        Returns:
            SyncResult：total / newly_added / updated / failed 统计
        """
        result = SyncResult()
        logger.info(
            "开始同步邮件：mode=%s, label=%s, max_results=%d",
            mode, label_name, max_results,
        )

        # 1) 从 Gmail 拉取
        try:
            emails: List[Dict[str, Any]] = self.gmail_client.read_emails(
                limit=max_results,
                label_ids=[label_name],
                include_body=True,
            )
        except Exception as e:
            logger.error("Gmail 读取失败：%s", e)
            result.failed = max_results
            return result

        result.total = len(emails)
        logger.info("Gmail 返回 %d 封邮件，准备写入向量库", len(emails))

        # 2) 无向量库时直接返回（同步降级为仅扫描 Gmail）
        if self.vector_store is None or self.embedding_client is None:
            logger.warning("向量库/Embedding 未配置，跳过向量写入")
            return result

        # 3) 写入向量库
        try:
            for email in emails:
                email_id = email.get("id") or email.get("message_id")
                if not email_id:
                    result.failed += 1
                    continue

                try:
                    # 增量模式：已存在则跳过
                    if mode == "incremental":
                        existing = self.vector_store.get(email_id) if hasattr(
                            self.vector_store, "get"
                        ) else None
                        if existing:
                            continue

                    # 拼接用于向量化的文本
                    text = self._email_to_text(email)
                    vector = self.embedding_client.embed_one(text)

                    # 元数据（写入向量库）
                    metadata = {
                        "id": email_id,
                        "subject": email.get("subject", ""),
                        "sender": email.get("from") or email.get("sender", ""),
                        "date": email.get("date", ""),
                        "snippet": email.get("snippet", ""),
                        "body": email.get("body", ""),
                    }

                    # 调用 add / upsert
                    if hasattr(self.vector_store, "upsert"):
                        self.vector_store.upsert(email_id, metadata, vector)
                        result.updated += 1
                    else:
                        added = self.vector_store.add(email_id, metadata, vector)
                        if added:
                            result.newly_added += 1
                        else:
                            result.updated += 1

                except Exception as e:
                    logger.warning("写入向量库失败 email_id=%s：%s", email_id, e)
                    result.failed += 1

            # 持久化
            if hasattr(self.vector_store, "save"):
                self.vector_store.save()

        except Exception as e:
            logger.error("向量写入过程异常：%s", e)

        logger.info(
            "同步完成：total=%d, newly_added=%d, updated=%d, failed=%d",
            result.total, result.newly_added, result.updated, result.failed,
        )
        return result

    # ------------------------------------------------------------------
    # 邮件搜索：向量检索 + Gmail 回退
    # ------------------------------------------------------------------
    def search_emails(
        self,
        query: str,
        top_k: int = 5,
    ) -> SearchResult:
        """
        搜索邮件：优先走向量检索，不可用时回退 Gmail 原生搜索。

        Args:
            query:  搜索关键词/自然语言问题
            top_k:  返回结果数量

        Returns:
            SearchResult：answer 为空字符串（后续由 build_search_answer 填充）
        """
        result = SearchResult(count=0, emails=[], source="gmail", answer="")
        logger.info("搜索邮件：query=%r, top_k=%d", query, top_k)

        if not query:
            return result

        vector_hits: List[Dict[str, Any]] = []

        # 1) 优先向量检索
        if self.vector_store is not None and self.embedding_client is not None:
            try:
                qvec = self.embedding_client.embed_one(query)
                hits = self.vector_store.search(qvec, top_k=top_k) or []
                for h in hits:
                    meta = h.get("metadata") or h
                    entry = dict(meta)
                    if "score" not in entry and "score" in h:
                        entry["score"] = h["score"]
                    vector_hits.append(entry)
                result.source = "vector" if vector_hits else "gmail"
                logger.info("向量检索命中 %d 条", len(vector_hits))
            except Exception as e:
                logger.warning("向量检索失败，回退 Gmail 搜索：%s", e)
                vector_hits = []

        # 2) 向量未命中或不可用 → Gmail 原生搜索
        if not vector_hits:
            try:
                emails = self.gmail_client.read_emails(
                    limit=top_k,
                    query=query,
                    include_body=True,
                )
                # 规范化字段
                for e in emails:
                    if "from" in e and "sender" not in e:
                        e["sender"] = e["from"]
                result.emails = emails
                result.count = len(emails)
                logger.info("Gmail 搜索命中 %d 条", len(emails))
                return result
            except Exception as e:
                logger.error("Gmail 搜索失败：%s", e)
                return result

        result.emails = vector_hits
        result.count = len(vector_hits)
        return result

    # ------------------------------------------------------------------
    # 批量标记
    # ------------------------------------------------------------------
    def batch_mark(
        self,
        ids: List[str],
        action: str,
    ) -> Dict[str, Any]:
        """
        批量标记邮件：已读 / 未读 / 删除。

        Args:
            ids:    邮件 ID 列表
            action: "read" | "unread" | "delete"

        Returns:
            {"success": int, "failed": int, "errors": List[str]}
        """
        success = 0
        failed = 0
        errors: List[str] = []

        logger.info("批量标记：action=%s, ids 数量=%d", action, len(ids))

        for mid in ids or []:
            try:
                if action == "read":
                    self._call_safe(self.gmail_client, "mark_as_read", mid)
                elif action == "unread":
                    self._call_safe(self.gmail_client, "mark_as_unread", mid)
                elif action == "delete":
                    self._call_safe(self.gmail_client, "delete_email", mid)
                else:
                    raise ValueError(f"不支持的 action: {action}")
                success += 1
            except Exception as e:
                failed += 1
                errors.append(f"{mid}: {e}")
                logger.warning("标记失败 id=%s, action=%s：%s", mid, action, e)

        logger.info(
            "批量标记完成：success=%d, failed=%d", success, failed
        )
        return {
            "success": success,
            "failed": failed,
            "errors": errors,
        }

    # ------------------------------------------------------------------
    # 获取邮件详情（含完整正文）
    # ------------------------------------------------------------------
    def get_email_detail(self, message_id: str) -> Optional[Dict[str, Any]]:
        """
        获取单封邮件的完整详情（含正文）。

        Args:
            message_id: 邮件 ID

        Returns:
            邮件字典（subject / from / to / date / body 等）；失败返回 None
        """
        logger.info("获取邮件详情：message_id=%s", message_id)
        try:
            # GmailClient 常用接口名：get_email / get_email_detail / read_email
            for method_name in ("get_email_detail", "get_email", "read_email"):
                method = getattr(self.gmail_client, method_name, None)
                if callable(method):
                    email = method(message_id)
                    if email and isinstance(email, dict):
                        if "from" in email and "sender" not in email:
                            email["sender"] = email["from"]
                        return email
            # 兜底：使用 read_emails 带 query 按 id 过滤
            emails = self.gmail_client.read_emails(
                limit=1,
                query=f"rfc822msgid:{message_id}",
                include_body=True,
            )
            if emails:
                email = emails[0]
                if "from" in email and "sender" not in email:
                    email["sender"] = email["from"]
                return email
            logger.warning("未找到邮件：message_id=%s", message_id)
            return None
        except Exception as e:
            logger.error("获取邮件详情失败 message_id=%s：%s", message_id, e)
            return None

    # ------------------------------------------------------------------
    # 基于搜索结果构造 LLM 回答
    # ------------------------------------------------------------------
    def build_search_answer(
        self,
        query: str,
        emails: List[Dict[str, Any]],
        llm_client: Optional[Any] = None,
    ) -> str:
        """
        基于用户查询 + 搜索到的邮件，用 LLM 生成自然语言回答。

        Args:
            query:      用户原始查询
            emails:     搜索命中的邮件列表
            llm_client: LLM 客户端；为 None 时返回基于模板的简洁回答

        Returns:
            回答字符串（中文）
        """
        if not emails:
            return "未找到相关邮件。"

        # 构造邮件摘要上下文
        context_lines = []
        for i, mail in enumerate(emails, 1):
            subject = mail.get("subject") or "(无主题)"
            sender = mail.get("sender") or mail.get("from") or "(未知发件人)"
            date = mail.get("date") or ""
            snippet = (
                mail.get("snippet")
                or mail.get("body", "")
                or ""
            )
            snippet = snippet.strip().replace("\n", " ")
            if len(snippet) > 300:
                snippet = snippet[:300] + "..."
            context_lines.append(
                f"【邮件{i}】主题：{subject}，发件人：{sender}，日期：{date}\n"
                f"  摘要：{snippet}"
            )
        context = "\n\n".join(context_lines)

        # 无 LLM → 基于模板返回
        if llm_client is None:
            summary = (
                f"找到 {len(emails)} 封相关邮件。\n\n"
                + context
                + "\n\n（如需更精准的回答，请配置 LLMClient 以启用自然语言总结。）"
            )
            return summary

        # 走 LLM 生成回答
        try:
            prompt = (
                "你是一个邮件搜索助手。请根据用户的问题和下面搜索到的邮件内容，"
                "用简洁的中文给出自然语言回答。如果邮件中没有答案，就如实说明。\n\n"
                f"用户问题：{query}\n\n"
                f"搜索到的邮件：\n{context}\n\n"
                "请直接给出回答，不要重复邮件原文，无需复述问题。"
            )
            answer = llm_client.chat(
                message=prompt,
                system_prompt="你是一个邮件搜索助手，回答简洁、准确、使用中文。",
                temperature=0.3,
            )
            return answer or "（LLM 返回为空）"
        except Exception as e:
            logger.error("构建搜索回答失败：%s", e)
            # 失败降级：返回模板
            return (
                f"找到 {len(emails)} 封相关邮件（LLM 总结失败，以下为原始结果）：\n\n"
                + context
            )

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _email_to_text(email: Dict[str, Any]) -> str:
        """把邮件字段拼接成适合向量化的纯文本。"""
        parts = []
        subject = email.get("subject") or ""
        if subject:
            parts.append(f"主题：{subject}")
        sender = email.get("from") or email.get("sender") or ""
        if sender:
            parts.append(f"发件人：{sender}")
        to = email.get("to") or ""
        if to:
            parts.append(f"收件人：{to}")
        date = email.get("date") or ""
        if date:
            parts.append(f"日期：{date}")
        body = email.get("body") or email.get("snippet") or ""
        if body:
            parts.append(f"正文：{body[:4000]}")
        return "\n".join(parts)

    @staticmethod
    def _call_safe(client: Any, method_name: str, *args, **kwargs) -> Any:
        """
        安全调用客户端方法：
        1. 优先直接方法名
        2. 尝试 Gmail 常见别名（如 mark_as_read → modify_labels + remove UNREAD）
        """
        method = getattr(client, method_name, None)
        if callable(method):
            return method(*args, **kwargs)

        # Gmail API 常见别名：modify_labels（add_labels / remove_labels）
        if method_name in ("mark_as_read", "mark_as_unread", "delete_email"):
            modify = getattr(client, "modify_labels", None) or getattr(
                client, "modify", None
            )
            if callable(modify) and len(args) >= 1:
                mid = args[0]
                if method_name == "mark_as_read":
                    return modify(mid, remove_labels=["UNREAD"])
                elif method_name == "mark_as_unread":
                    return modify(mid, add_labels=["UNREAD"])
                elif method_name == "delete_email":
                    trash = getattr(client, "trash", None)
                    if callable(trash):
                        return trash(mid)
                    raise RuntimeError(
                        f"客户端无 {method_name} / modify_labels / trash 方法"
                    )
        raise RuntimeError(f"客户端无 {method_name} 方法")

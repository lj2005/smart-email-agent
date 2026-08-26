"""
Gmail API 客户端 —— 门面模式（Facade Pattern）封装

设计目标：
    把复杂的 Gmail API 调用，封装成几个简单直观的函数，
    让上层 tools/gmail_tool.py 和 Agent 可以像调用普通函数一样使用。

封装内容：
    1. OAuth 2.0 认证（首次浏览器授权 + token 持久化 + 自动刷新）
    2. Gmail API 调用（读取 / 发送 / 管理）
    3. 错误处理 + 指数退避重试（限流、权限、网络超时）
    4. 数据格式转换（API 原始响应 → 简单字典）
    5. 分页处理（自动翻页直到取满 limit）

依赖：
    google-api-python-client
    google-auth-oauthlib
    google-auth-httplib2
    python-dotenv

典型用法：
    client = GmailClient()                 # 自动从 .env 读取配置并认证
    emails = client.read_emails(limit=10)  # 读取最近 10 封邮件
    client.send_email(to="a@b.com", subject="标题", body="正文")
    client.mark_as_read(message_id="xxx")
"""

import os
import base64
import time
import json
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

# 延迟导入 google 库：在 __init__ / authenticate 中进行，
# 这样即使依赖未安装，也能让模块被导入时只报清晰错误，而不是导入即崩。
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    import google_auth_httplib2
    _GOOGLE_OK = True
except ImportError:  # pragma: no cover
    _GOOGLE_OK = False


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("gmail_client")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [gmail_client] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 默认配置
# ----------------------------------------------------------------------------
# Gmail API 权限范围
#   gmail.readonly  —— 只读
#   gmail.send      —— 发送
#   gmail.modify    —— 修改（移动/标记/删除标签，不包含永久删除）
#   gmail.compose   —— 草稿
# 默认使用 gmail.modify（涵盖读取/发送/管理标签），不含永久删除权限，
# 避免 agent 误调用 messages().delete() 造成不可恢复的数据丢失。
# 如需更严格，可改为 gmail.readonly + gmail.compose（只读+草稿，不发送）。
DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
]

# 默认请求字段：只取需要的字段，减少返回数据量
DEFAULT_EMAIL_FIELDS = "id,threadId,labelIds,snippet,headers,payload,internalDate"

# 重试配置
MAX_RETRIES = 5          # 最大重试次数
INITIAL_BACKOFF = 1.0    # 初始退避秒数
BACKOFF_MULTIPLIER = 2.0  # 退避倍数
RATE_LIMIT_STATUS = 429  # Gmail 限流 HTTP 状态码


class GmailClientError(Exception):
    """Gmail 客户端基础异常"""


class GmailAuthError(GmailClientError):
    """认证相关异常"""


class GmailAPIError(GmailClientError):
    """Gmail API 调用异常（含原始错误信息）"""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


# ----------------------------------------------------------------------------
# httplib2.Http 兼容适配器 —— 基于 requests（解决 httplib2 代理 bug）
# ----------------------------------------------------------------------------
class _RequestsHttpAdapter:
    """将 requests.Session 包装成 httplib2.Http 兼容接口。

    背景：
        google-api-python-client 的 build(http=...) 期望传入 httplib2.Http 风格
        对象（有 request(uri, method, body, headers) 方法，返回 (Response, content)）。
        但 httplib2 0.32.0 的 HTTPS 代理隧道有 bug，无法走 HTTP 代理。

    方案：
        用 requests.Session（或 google-auth 的 AuthorizedSession）做底层传输，
        requests 能正确读取 HTTP_PROXY/HTTPS_PROXY 环境变量走 CONNECT 隧道。
        本类把 requests 的响应包装成 httplib2.Response 兼容对象返回。

    googleapiclient 主要使用以下属性/方法：
        http.request(uri, method, body, headers, redirections) -> (resp, content)
        resp.status  (int)
        resp.reason  (str)
        resp.get('content-location', ...)  (可选)
    """

    def __init__(self, session):
        self.session = session

    def request(self, uri, method="GET", body=None, headers=None,
                redirections=5, connection_type=None):
        import requests as _requests
        headers = dict(headers) if headers else {}
        # httplib2 默认遵循重定向；requests 用 allow_redirects 控制
        try:
            resp = self.session.request(
                method, uri,
                data=body,
                headers=headers,
                allow_redirects=redirections > 0,
                timeout=60,
            )
        except _requests.RequestException as e:
            # 转成 socket 风格异常，让上层 _execute_with_retry 能识别为可重试
            raise OSError(str(e)) from e

        # 构造 httplib2.Response 兼容对象
        import httplib2
        info = httplib2.Response(dict(resp.headers))
        info.status = resp.status_code
        info.reason = resp.reason or ""
        info.previous = None
        # content-location 等可选字段
        if resp.url and resp.url != uri:
            info["content-location"] = resp.url
        return info, resp.content


# ----------------------------------------------------------------------------
# GmailClient —— 门面
# ----------------------------------------------------------------------------
class GmailClient:
    """
    Gmail API 门面客户端。

    通过 OAuth 2.0 认证后，提供简单直观的方法：
        read_emails()          读取邮件列表
        get_email_detail()     获取单封邮件详情
        send_email()           发送新邮件
        reply_email()          回复邮件
        move_email()           移动邮件（修改标签）
        mark_as_read()         标记已读
        mark_as_unread()       标记未读
        delete_email()         删除邮件（移入垃圾桶）
        list_labels()          列出所有标签
        close()                释放资源
    """

    def __init__(
        self,
        credentials_path: Optional[str] = None,
        token_path: Optional[str] = None,
        scopes: Optional[List[str]] = None,
        proxy: Optional[str] = None,
        auto_auth: bool = True,
    ):
        """
        初始化客户端。

        参数路径优先级：显式参数 > 环境变量 > 默认值。

        Args:
            credentials_path: OAuth credentials.json 路径
                              （从 Google Cloud Console 下载的 OAuth 客户端密钥）
            token_path:       token.json 持久化路径（首次授权后生成）
            scopes:           Gmail API 权限范围列表
            proxy:            HTTP 代理地址（如 http://127.0.0.1:7890），
                              未指定时读取 .env 中 HTTP_PROXY / HTTPS_PROXY
            auto_auth:        是否在初始化时自动完成认证
        """
        if not _GOOGLE_OK:
            raise ImportError(
                "缺少 Google API 依赖，请安装："
                "pip install google-api-python-client google-auth-oauthlib "
                "google-auth-httplib2 python-dotenv"
            )

        # 加载 .env（若存在）
        load_dotenv()

        self.credentials_path = credentials_path or os.getenv(
            "GMAIL_CREDENTIALS_PATH", "credentials.json"
        )
        self.token_path = token_path or os.getenv(
            "GMAIL_TOKEN_PATH", "external/token.json"
        )
        self.scopes = scopes or self._parse_scopes(
            os.getenv("GMAIL_SCOPES")
        ) or DEFAULT_SCOPES

        # 代理：显式参数 > .env 的 HTTPS_PROXY > .env 的 HTTP_PROXY
        self.proxy = (
            proxy
            or os.getenv("HTTPS_PROXY")
            or os.getenv("HTTP_PROXY")
        )
        self._apply_proxy_env()

        self.service = None  # type: ignore[assignment]
        self._creds: Optional[Credentials] = None

        logger.info("GmailClient 初始化：")
        logger.info("  credentials_path = %s", self.credentials_path)
        logger.info("  token_path       = %s", self.token_path)
        logger.info("  scopes           = %s", self.scopes)
        logger.info("  proxy            = %s", self.proxy or "(未配置)")

        if auto_auth:
            self.authenticate()

    def _apply_proxy_env(self) -> None:
        """将代理写入 os.environ，让 requests / google-auth transport 自动走代理。

        注意：httplib2 0.32.0 的 HTTPS 代理隧道有 bug（不读环境变量、ProxyInfo
        对 HTTPS 不生效），因此本客户端在 _build_proxied_http 中改用 requests
        适配器，而非 httplib2.Http。
        """
        if self.proxy:
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                os.environ[key] = self.proxy
            logger.debug("已通过环境变量启用代理：%s", self.proxy)
        else:
            logger.debug("未配置代理，直连 googleapis.com。")

    def _build_proxied_http(self, creds: Optional[Credentials] = None):
        """构造一个带代理的 HTTP 传输对象，兼容 httplib2.Http 接口。

        httplib2 0.32.0 的 HTTPS 代理处理有缺陷（ProxyInfo 对 HTTPS 连接不生效，
        直接 sock.connect 到目标主机），而 requests 库能正确读取
        HTTP_PROXY/HTTPS_PROXY 环境变量走 HTTP CONNECT 隧道。

        因此这里用 google-auth 的 AuthorizedSession（基于 requests）+ 一个
        httplib2 接口适配器，让 google-api-python-client 的 build(http=...) 能用，
        同时走 requests 代理。

        Args:
            creds: 已认证的 Credentials；传入时返回授权后的 http（自动加 token 头）

        Returns:
            _RequestsHttpAdapter 实例（httplib2.Http 兼容）
        """
        if creds is not None:
            from google.auth.transport.requests import AuthorizedSession
            session = AuthorizedSession(creds)
        else:
            import requests
            session = requests.Session()
        return _RequestsHttpAdapter(session)

    # ------------------------------------------------------------------
    # 认证
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_scopes(raw: Optional[str]) -> Optional[List[str]]:
        """将 .env 中逗号分隔的 scopes 字符串解析为列表。"""
        if not raw:
            return None
        return [s.strip() for s in raw.split(",") if s.strip()]

    def authenticate(self) -> Credentials:
        """
        完成 OAuth 2.0 认证。

        流程：
            1. 若 token.json 存在且有效 → 直接加载
            2. 若 token 存在但过期且可刷新 → 刷新并保存
            3. 否则使用 credentials.json 发起浏览器授权 → 保存 token

        Returns:
            已就绪的 Credentials 对象

        Raises:
            GmailAuthError: 认证失败（缺 credentials.json / 授权被拒等）
        """
        logger.info("开始 OAuth 2.0 认证流程 ...")

        # 1) 尝试从本地 token 加载
        self._creds = self._load_token()

        # 2) token 无效，尝试刷新或重新授权
        if not self._creds or not self._creds.valid:
            if self._creds and self._creds.expired and self._creds.refresh_token:
                logger.info("Token 已过期，尝试刷新 ...")
                try:
                    # 刷新请求走 requests transport（自动读环境变量代理）
                    self._creds.refresh(Request())
                    self._save_token(self._creds)
                    logger.info("Token 刷新成功。")
                except Exception as e:
                    logger.error("Token 刷新失败：%s", e)
                    raise GmailAuthError(f"Token 刷新失败：{e}") from e
            else:
                logger.info("无有效 Token，启动浏览器授权 ...")
                if not os.path.exists(self.credentials_path):
                    raise GmailAuthError(
                        f"未找到 credentials.json：{self.credentials_path}"
                        "\n请从 Google Cloud Console 下载 OAuth 客户端密钥。"
                    )
                try:
                    flow = InstalledAppFlow.from_client_secrets_file(
                        self.credentials_path, self.scopes
                    )
                    self._creds = flow.run_local_server(port=0)
                    self._save_token(self._creds)
                    logger.info("浏览器授权成功，Token 已保存。")
                except Exception as e:
                    logger.error("浏览器授权失败：%s", e)
                    raise GmailAuthError(f"浏览器授权失败：{e}") from e

        # 3) 构建 Gmail service：用 requests 适配器（走代理）替代 httplib2
        try:
            authed_http = self._build_proxied_http(creds=self._creds)
            self.service = build(
                "gmail", "v1",
                http=authed_http,
                cache_discovery=False,
            )
            logger.info("Gmail service 构建成功。")
        except Exception as e:
            logger.error("Gmail service 构建失败：%s", e)
            raise GmailAuthError(f"Gmail service 构建失败：{e}") from e

        return self._creds

    def _load_token(self) -> Optional[Credentials]:
        """从 token.json 加载凭据。"""
        if not os.path.exists(self.token_path):
            logger.info("未找到 token.json，将进行首次授权。")
            return None
        try:
            creds = Credentials.from_authorized_user_file(self.token_path, self.scopes)
            logger.info("从 %s 加载 Token 成功。", self.token_path)
            return creds
        except Exception as e:
            logger.warning("加载 token.json 失败（%s），将重新授权。", e)
            return None

    def _save_token(self, creds: Credentials) -> None:
        """将凭据持久化到 token.json（自动创建父目录）。"""
        try:
            token_dir = os.path.dirname(self.token_path)
            if token_dir:
                os.makedirs(token_dir, exist_ok=True)
            with open(self.token_path, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
            logger.info("Token 已保存到 %s", self.token_path)
        except Exception as e:
            logger.error("保存 token.json 失败：%s", e)

    # ------------------------------------------------------------------
    # 通用：带重试的 API 调用
    # ------------------------------------------------------------------
    def _execute_with_retry(self, request: Any, op_name: str = "api_call") -> Any:
        """
        执行一次 API 请求，遇到限流/瞬时错误时指数退避重试。

        Args:
            request: googleapiclient 的 HttpRequest 对象
            op_name: 操作名（仅用于日志）

        Returns:
            API 响应（dict）

        Raises:
            GmailAPIError: 重试耗尽或不可恢复错误
        """
        if self.service is None:
            raise GmailAPIError("Gmail service 未初始化，请先 authenticate()")

        attempt = 0
        backoff = INITIAL_BACKOFF
        while True:
            attempt += 1
            try:
                logger.debug("[%s] 第 %d 次请求 ...", op_name, attempt)
                result = request.execute()
                logger.debug("[%s] 请求成功。", op_name)
                return result
            except HttpError as e:
                status = e.resp.status if getattr(e, "resp", None) else None
                # 限流 / 5xx 服务端错误 → 可重试
                retryable = status == RATE_LIMIT_STATUS or (
                    status is not None and 500 <= status < 600
                )
                if retryable and attempt <= MAX_RETRIES:
                    logger.warning(
                        "[%s] 收到 HTTP %s，%ds 后重试（第 %d/%d 次）",
                        op_name, status, backoff, attempt, MAX_RETRIES,
                    )
                    time.sleep(backoff)
                    backoff *= BACKOFF_MULTIPLIER
                    # 重新构建请求对象（旧对象可能已消费）
                    request = self._rebuild_request(request)
                    continue
                logger.error("[%s] 请求失败，HTTP %s：%s", op_name, status, e)
                raise GmailAPIError(
                    f"[{op_name}] 请求失败：HTTP {status} - {e}", status_code=status
                ) from e
            except Exception as e:
                # 网络超时等瞬时错误 → 可重试
                if attempt <= MAX_RETRIES:
                    logger.warning(
                        "[%s] 异常：%s，%ds 后重试（第 %d/%d 次）",
                        op_name, e, backoff, attempt, MAX_RETRIES,
                    )
                    time.sleep(backoff)
                    backoff *= BACKOFF_MULTIPLIER
                    request = self._rebuild_request(request)
                    continue
                logger.error("[%s] 请求失败：%s", op_name, e)
                raise GmailAPIError(f"[{op_name}] 请求失败：{e}") from e

    def _rebuild_request(self, request: Any) -> Any:
        """
        重试时重建请求对象。

        googleapiclient 的 HttpRequest 在 execute() 后状态可能改变，
        这里尝试通过 _reload() 或返回原对象的方式重用。
        简单实现：返回原对象（绝大多数情况下仍可再次 execute）。
        """
        # 尝试调用 _reload（部分版本支持）
        reload = getattr(request, "_reload", None)
        if callable(reload):
            try:
                return reload()
            except Exception:
                pass
        return request

    # ------------------------------------------------------------------
    # 读取邮件
    # ------------------------------------------------------------------
    def read_emails(
        self,
        limit: int = 10,
        query: str = "",
        label_ids: Optional[List[str]] = None,
        include_body: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        读取邮件列表（自动分页直到取满 limit）。

        Args:
            limit:        最多返回的邮件数量
            query:        Gmail 搜索语法，例如 "is:unread from:boss@company.com"
            label_ids:    按标签过滤，例如 ["INBOX", "UNREAD"]
            include_body: 是否包含完整正文（默认仅 snippet 摘要，节省流量）

        Returns:
            邮件字典列表，每个字典结构：
                {
                    "id":           邮件 ID,
                    "thread_id":    会话 ID,
                    "label_ids":    [标签列表],
                    "snippet":      摘要文本,
                    "subject":      主题,
                    "from":         发件人,
                    "to":           收件人,
                    "date":         日期字符串,
                    "body":         正文（仅 include_body=True 时）,
                    "is_unread":    是否未读,
                }
        """
        logger.info(
            "读取邮件：limit=%d, query=%r, label_ids=%s, include_body=%s",
            limit, query, label_ids, include_body,
        )

        messages: List[Dict[str, Any]] = []
        page_token: Optional[str] = None
        fetched = 0

        while fetched < limit:
            page_size = min(100, limit - fetched)  # 单页最多 100
            logger.debug("请求列表：page_size=%d, page_token=%s", page_size, page_token)

            list_request = self.service.users().messages().list(
                userId="me",
                maxResults=page_size,
                q=query,
                labelIds=label_ids,
                pageToken=page_token,
            )
            try:
                resp = self._execute_with_retry(list_request, "list_messages")
            except GmailAPIError:
                break  # 列表获取失败则停止

            batch_ids = [m["id"] for m in resp.get("messages", [])]
            if not batch_ids:
                logger.info("没有更多邮件。")
                break

            # 逐封获取详情（简单实现；高吞吐场景可改用 batch）
            for mid in batch_ids:
                if fetched >= limit:
                    break
                email = self.get_email_detail(mid, include_body=include_body)
                if email:
                    messages.append(email)
                    fetched += 1

            page_token = resp.get("nextPageToken")
            if not page_token:
                logger.info("已到最后一页。")
                break

        logger.info("读取完成，共返回 %d 封邮件。", len(messages))
        return messages

    def get_email_detail(
        self,
        message_id: str,
        include_body: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        获取单封邮件详情并转换为简洁字典。

        Args:
            message_id:   邮件 ID
            include_body: 是否解析正文

        Returns:
            邮件字典，见 read_emails() 返回结构；失败返回 None
        """
        fmt = "full" if include_body else "metadata"
        req = self.service.users().messages().get(
            userId="me", id=message_id, format=fmt,
        )
        try:
            raw = self._execute_with_retry(req, f"get_message:{message_id}")
        except GmailAPIError as e:
            logger.error("获取邮件 %s 失败：%s", message_id, e)
            return None

        return self._parse_email(raw, include_body=include_body)

    # ------------------------------------------------------------------
    # 数据格式转换
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_email(raw: Dict[str, Any], include_body: bool = False) -> Dict[str, Any]:
        """
        将 Gmail API 原始响应转换为简洁字典。

        提取 headers（Subject/From/To/Date），处理 labelIds，
        可选解析正文（text/plain 优先，回退 text/html）。
        """
        headers = {
            h["name"].lower(): h["value"]
            for h in raw.get("payload", {}).get("headers", [])
        }
        label_ids = raw.get("labelIds", []) or []

        email: Dict[str, Any] = {
            "id": raw.get("id"),
            "thread_id": raw.get("threadId"),
            "label_ids": label_ids,
            "snippet": raw.get("snippet", ""),
            "subject": headers.get("subject", ""),
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "date": headers.get("date", ""),
            "is_unread": "UNREAD" in label_ids,
        }

        if include_body:
            email["body"] = GmailClient._extract_body(raw.get("payload", {}))

        return email

    @staticmethod
    def _extract_body(payload: Dict[str, Any]) -> str:
        """
        从 payload 递归提取正文。

        优先返回 text/plain；若仅有 text/html 则转成纯文本返回。
        兼容各种嵌套 multipart 结构（multipart/alternative、multipart/mixed、
        multipart/related 等）以及附件嵌入的情况。

        所有返回路径统一经过 _clean_text 兜底清理，确保 HTML 注释、
        条件注释（<!--[if ...]>）等垃圾内容不会泄漏到正文。
        """
        body = GmailClient._extract_body_inner(payload)
        return GmailClient._clean_text(body)

    @staticmethod
    def _extract_body_inner(payload: Dict[str, Any]) -> str:
        """_extract_body 的内部递归实现，不做最终清理。"""
        mime_type = (payload.get("mimeType") or "").lower()
        body_data = payload.get("body", {}).get("data")

        # 命中叶子节点（有 body.data 的部分）
        if body_data:
            decoded = GmailClient._decode_base64url(body_data)
            if mime_type == "text/plain":
                return decoded.strip()
            if mime_type == "text/html":
                plain = GmailClient._html_to_text(decoded)
                return plain.strip()

        # multipart → 递归查找
        parts = payload.get("parts", []) or []
        plain_result = ""
        html_result = ""
        fallback_result = ""

        for part in parts:
            part_mime = (part.get("mimeType") or "").lower()
            text = GmailClient._extract_body_inner(part)
            if not text:
                continue
            if part_mime == "text/plain" and not plain_result:
                plain_result = text
            elif part_mime == "text/html" and not html_result:
                html_result = text
            elif not fallback_result:
                # 非 text/* 但有内容（如 message/rfc822 嵌套的 part），保留第一个作为兜底
                fallback_result = text

        # 优先返回 plain
        if plain_result.strip():
            return plain_result.strip()
        if html_result.strip():
            return html_result.strip()
        # 兜底：非标准 mime 但有内容的 part
        return fallback_result.strip()

    @staticmethod
    def _clean_text(text: str) -> str:
        """
        兜底清理：去除 HTML 注释、合并空行、清理乱码碎片。

        处理策略：
          1. 完整注释 <!--...--> 直接删除
          2. 不完整注释（行内含 <!-- 但无 -->）删除 <!-- 到行尾
          3. 去除残留 HTML 标签
          4. 逐行清理：去除前后空白、删除仅含乱码残片的孤立行
          5. 合并连续空行（最多保留 1 个空行作为段落分隔）
          6. 合并多余水平空白
        """
        import re
        if not text:
            return ""
        # 1. 去除完整 HTML 注释
        text = re.sub(r"<!--[\s\S]*?-->", " ", text)
        # 2. 逐行处理不完整注释
        lines = text.split("\n")
        cleaned_lines = []
        for line in lines:
            if "<!--" in line:
                line = re.sub(r"<!--.*$", "", line)
            cleaned_lines.append(line)
        text = "\n".join(cleaned_lines)
        # 3. 去除残留 HTML 标签
        text = re.sub(r"<[^>]+>", " ", text)
        # 4. 逐行清洗 + 过滤孤立乱码/引号残片行
        lines = text.split("\n")
        filtered_lines = []
        for line in lines:
            line = line.strip()
            # 空行保留，等待下一步合并
            if not line:
                filtered_lines.append("")
                continue
            # 删除仅由乱码残片（Â â © ä¸å 等 utf-8 解码残）或仅引号字符组成的行
            # 允许的有意义字符：中文(含扩展)、英文、数字、常见标点、@ / . :
            meaningful = re.sub(
                r"[^"
                r"\u4e00-\u9fff"         # 中文基本
                r"\u3400-\u4dbf"         # 中文扩展
                r"a-zA-Z0-9"
                r"@\.\-:;,!?/()\[\]\"'`+\*#=<>_&\$%\^"
                r"]",
                "", line, flags=re.UNICODE
            )
            if len(meaningful) < 2:
                # 有意义字符少于 2 个，视为乱码垃圾行，丢弃
                continue
            filtered_lines.append(line)
        text = "\n".join(filtered_lines)
        # 5. 合并连续空行（最多保留 1 个空行 = \n\n）
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n[ \t]+", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        # 6. 合并多余水平空白
        text = re.sub(r"[ \t]+", " ", text)
        # 7. 段落级去重：消除多种重复模式
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        # 7a. 相邻单段去重（连续两段相同）
        simple_dedup = []
        for p in paragraphs:
            if not simple_dedup or simple_dedup[-1] != p:
                simple_dedup.append(p)
        # 7b. 相邻两段 ABAB 模式（A≠B 且都出现两次），压缩为 AB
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
        # 7c. 任意位置的相邻两段块重复（N 段 == 紧接之前 N 段）
        L = len(pair_dedup)
        result = []
        skip_idx = -1
        for i in range(L):
            if i < skip_idx:
                continue
            # 从 i 开始，向前找最大块 N >= 3 使 [i-N:i] == [i:i+N]
            matched_n = 0
            max_possible_n = min(i, (L - i))
            for n in range(max_possible_n, 2, -1):
                if pair_dedup[i - n:i] == pair_dedup[i:i + n]:
                    matched_n = n
                    break
            if matched_n > 0:
                # 丢弃从 i 开始的 N 段重复块
                skip_idx = i + matched_n
            else:
                result.append(pair_dedup[i])
        text = "\n\n".join(result)
        return text.strip()

    @staticmethod
    def _html_to_text(html: str) -> str:
        """
        极简 HTML → 纯文本转换（避免额外依赖）。
        做法：
          1. <br>、</p>、</div>、</li>、</tr> → 换行
          2. 去掉所有 <script> / <style> 块
          3. 去掉其余 HTML 标签
          4. 还原常见 HTML 实体
          5. 压缩多余空行
        """
        if not html:
            return ""
        import re

        text = html
        # 0. 去掉 HTML 注释（含条件注释 <!--[if ...]>...<![endif]-->）
        text = re.sub(r"<!--[\s\S]*?-->", " ", text)
        # 1. 去掉 script/style 整段
        text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
        # 2. 块级结束 → 换行
        text = re.sub(r"</?(p|div|br|li|tr|h[1-6]|blockquote|pre)[^>]*>", "\n", text, flags=re.IGNORECASE)
        # 3. <br/> → 换行
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
        # 4. 去掉其余 HTML 标签
        text = re.sub(r"<[^>]+>", " ", text)
        # 5. HTML 实体还原（常用）
        entities = {
            "&nbsp;": " ", "&amp;": "&", "&lt;": "<", "&gt;": ">",
            "&quot;": '"', "&#39;": "'", "&apos;": "'",
            "&times;": "×", "&copy;": "(c)", "&reg;": "(R)",
        }
        for ent, rep in entities.items():
            text = text.replace(ent, rep)
        # 数字实体
        text = re.sub(
            r"&#(\d+);",
            lambda m: chr(int(m.group(1))) if int(m.group(1)) < 0x10FFFF else " ",
            text,
        )
        # 6. 压缩多余空白
        lines = [ln.rstrip() for ln in text.splitlines()]
        # 去掉连续空行
        cleaned: List[str] = []
        prev_blank = False
        for ln in lines:
            if ln.strip() == "":
                if not prev_blank:
                    cleaned.append("")
                prev_blank = True
            else:
                cleaned.append(ln)
                prev_blank = False
        return "\n".join(cleaned).strip()

    @staticmethod
    def _decode_base64url(data: str) -> str:
        """解码 Gmail 使用的 base64url 编码（URL 安全 + 补齐 padding）。"""
        padding = "=" * (-len(data) % 4)
        decoded = base64.urlsafe_b64decode(data + padding)
        return decoded.decode("utf-8", errors="replace")

    # ------------------------------------------------------------------
    # 发送邮件
    # ------------------------------------------------------------------
    def send_email(
        self,
        to: str,
        subject: str,
        body: str,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
        html: bool = False,
    ) -> Dict[str, Any]:
        """
        发送新邮件。

        Args:
            to:      收件人（多个用逗号分隔）
            subject: 主题
            body:    正文
            cc:      抄送
            bcc:     密送
            html:    True 时 body 视为 HTML

        Returns:
            Gmail API 发送响应（含 id / threadId）

        Raises:
            GmailAPIError: 发送失败
        """
        logger.info("发送邮件 → to=%s, subject=%r", to, subject)
        message = self._build_mime_message(
            to=to, subject=subject, body=body, cc=cc, bcc=bcc, html=html
        )
        return self._send_raw(message)

    def reply_email(
        self,
        message_id: str,
        body: str,
        html: bool = False,
    ) -> Dict[str, Any]:
        """
        回复指定邮件（自动带上原主题、收件人、References 头）。

        Args:
            message_id: 要回复的原邮件 ID
            body:       回复正文
            html:       True 时 body 视为 HTML

        Returns:
            Gmail API 发送响应

        Raises:
            GmailAPIError: 原邮件获取失败或发送失败
        """
        logger.info("回复邮件：message_id=%s", message_id)
        original = self.get_email_detail(message_id, include_body=False)
        if not original:
            raise GmailAPIError(f"无法获取原邮件 {message_id}，回复失败。")

        # 构造回复主题
        subject = original.get("subject", "")
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"

        # 收件人 = 原发件人
        to = original.get("from", "")
        thread_id = original.get("thread_id", message_id)

        message = self._build_mime_message(
            to=to, subject=subject, body=body, html=html,
        )
        message["In-Reply-To"] = message_id
        message["References"] = message_id

        return self._send_raw(message, thread_id=thread_id)

    @staticmethod
    def _build_mime_message(
        to: str,
        subject: str,
        body: str,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
        html: bool = False,
    ):
        """构造 MIME 邮件对象。"""
        subtype = "html" if html else "plain"
        msg = MIMEMultipart("alternative") if html else MIMEText(body, subtype)
        if html:
            msg.attach(MIMEText(body, "html"))
        msg["To"] = to
        msg["Subject"] = subject
        if cc:
            msg["Cc"] = cc
        if bcc:
            msg["Bcc"] = bcc
        return msg

    def _send_raw(self, message, thread_id: Optional[str] = None) -> Dict[str, Any]:
        """编码并发送 MIME 邮件。"""
        raw_bytes = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
        body = {"raw": raw_bytes}
        if thread_id:
            body["threadId"] = thread_id

        req = self.service.users().messages().send(userId="me", body=body)
        resp = self._execute_with_retry(req, "send_message")
        logger.info("邮件发送成功：id=%s, threadId=%s", resp.get("id"), resp.get("threadId"))
        return resp

    # ------------------------------------------------------------------
    # 管理邮件
    # ------------------------------------------------------------------
    def move_email(
        self,
        message_id: str,
        add_label_ids: Optional[List[str]] = None,
        remove_label_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        通过增删标签实现"移动"。

        例如把邮件移出 INBOX（相当于归档）：
            client.move_email(id, remove_label_ids=["INBOX"])

        Args:
            message_id:         邮件 ID
            add_label_ids:      要添加的标签 ID 列表
            remove_label_ids:   要移除的标签 ID 列表

        Returns:
            Gmail API modify 响应
        """
        logger.info(
            "移动邮件 %s：add=%s, remove=%s",
            message_id, add_label_ids, remove_label_ids,
        )
        body = {
            "addLabelIds": add_label_ids or [],
            "removeLabelIds": remove_label_ids or [],
        }
        req = self.service.users().messages().modify(
            userId="me", id=message_id, body=body,
        )
        return self._execute_with_retry(req, f"move:{message_id}")

    def mark_as_read(self, message_id: str) -> Dict[str, Any]:
        """标记邮件为已读（移除 UNREAD 标签）。"""
        logger.info("标记已读：%s", message_id)
        return self.move_email(message_id, remove_label_ids=["UNREAD"])

    def mark_as_unread(self, message_id: str) -> Dict[str, Any]:
        """标记邮件为未读（添加 UNREAD 标签）。"""
        logger.info("标记未读：%s", message_id)
        return self.move_email(message_id, add_label_ids=["UNREAD"])

    def delete_email(self, message_id: str, permanent: bool = False) -> Dict[str, Any]:
        """
        删除邮件。

        Args:
            message_id: 邮件 ID
            permanent:  True=永久删除（需 gmail.compose/完整权限且不可恢复）
                        False=移入垃圾桶（30 天后自动清除，默认）

        Returns:
            Gmail API 响应（删除成功通常为空 dict）

        Raises:
            GmailAPIError: 删除失败
        """
        logger.info("删除邮件 %s（permanent=%s）", message_id, permanent)
        if permanent:
            req = self.service.users().messages().delete(userId="me", id=message_id)
        else:
            # 移入垃圾桶 = 添加 TRASH，移除 INBOX
            return self.move_email(
                message_id,
                add_label_ids=["TRASH"],
                remove_label_ids=["INBOX"],
            )
        resp = self._execute_with_retry(req, f"delete:{message_id}")
        logger.info("邮件 %s 已永久删除。", message_id)
        return resp

    # ------------------------------------------------------------------
    # 标签管理
    # ------------------------------------------------------------------
    def list_labels(self) -> List[Dict[str, Any]]:
        """
        列出当前用户的所有标签（含系统标签 INBOX/UNREAD 等 和自定义标签）。

        Returns:
            标签字典列表：[{"id":..., "name":..., "type":...}, ...]
        """
        logger.info("获取标签列表 ...")
        req = self.service.users().labels().list(userId="me")
        resp = self._execute_with_retry(req, "list_labels")
        labels = resp.get("labels", [])
        logger.info("共 %d 个标签。", len(labels))
        return labels

    def get_label_id(self, name: str) -> Optional[str]:
        """按名称查找标签 ID（大小写不敏感）。"""
        for label in self.list_labels():
            if label.get("name", "").lower() == name.lower():
                return label.get("id")
        return None

    # ------------------------------------------------------------------
    # 上下文管理 & 资源释放
    # ------------------------------------------------------------------
    def close(self) -> None:
        """释放资源。"""
        self.service = None
        self._creds = None
        logger.info("GmailClient 已关闭。")

    def __enter__(self) -> "GmailClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# ----------------------------------------------------------------------------
# 便捷工厂：从 .env 一键创建
# ----------------------------------------------------------------------------
def create_client_from_env() -> GmailClient:
    """
    使用 .env 中的配置创建并返回已认证的 GmailClient。

    .env 变量：
        GMAIL_CREDENTIALS_PATH  OAuth 密钥路径（默认 external/credentials.json）
        GMAIL_TOKEN_PATH        Token 持久化路径（默认 external/token.json）
        GMAIL_SCOPES            逗号分隔的权限范围（可选）
    """
    return GmailClient()


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        with create_client_from_env() as client:
            print("\n=== 标签列表 ===")
            for lbl in client.list_labels():
                print(f"  {lbl.get('id'):>20}  {lbl.get('name')}")

            print("\n=== 最近 3 封邮件 ===")
            for mail in client.read_emails(limit=3):
                print(f"  [{mail['id']}] {mail['subject']}  <- {mail['from']}")
    except GmailClientError as e:
        print(f"\n[错误] {e}")

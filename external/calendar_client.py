"""
Google Calendar API 客户端 —— 门面模式（Facade Pattern）封装

设计目标：
    把复杂的 Google Calendar API 调用，封装成几个简单直观的函数，
    让上层 tools/calendar_tool.py 和 Agent 可以像调用普通函数一样使用。

封装内容：
    1. OAuth 2.0 认证（复用 Gmail 的 credentials.json，token 独立持久化）
    2. Calendar API 调用（查询 / 创建 / 更新 / 删除 / 查询空闲时间）
    3. 错误处理 + 指数退避重试（限流、权限、网络超时）
    4. 数据格式转换（API 原始响应 → 简单字典）
    5. 日期时间处理（兼容 ISO 字符串 / datetime 对象）

依赖：
    google-api-python-client
    google-auth-oauthlib
    google-auth-httplib2
    python-dotenv

典型用法：
    client = CalendarClient()                       # 自动从 .env 读取配置并认证
    events = client.list_events(max_results=10)     # 读取未来 10 个事件
    client.create_event(
        summary="项目周会",
        start_time="2025-08-15T10:00:00+08:00",
        end_time="2025-08-15T11:00:00+08:00",
        attendees=["a@example.com", "b@example.com"],
    )
"""

import os
import time
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

from dotenv import load_dotenv

# 延迟导入 google 库：在 __init__ / authenticate 中进行，
# 这样即使依赖未安装，也能让模块被导入时只报清晰错误，而不是导入即崩。
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    _GOOGLE_OK = True
except ImportError:  # pragma: no cover
    _GOOGLE_OK = False


# ----------------------------------------------------------------------------
# 日志配置：详细的控制台日志输出，便于问题追踪
# ----------------------------------------------------------------------------
logger = logging.getLogger("calendar_client")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [calendar_client] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(_handler)
logger.setLevel(logging.DEBUG)


# ----------------------------------------------------------------------------
# 默认配置
# ----------------------------------------------------------------------------
# Calendar API 权限范围
#   calendar  —— 完整读写权限（推荐，可创建/修改/删除事件）
#   calendar.readonly —— 只读
DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
]

# 重试配置（与 GmailClient 一致）
MAX_RETRIES = 5            # 最大重试次数
INITIAL_BACKOFF = 1.0      # 初始退避秒数
BACKOFF_MULTIPLIER = 2.0   # 退避倍数
RATE_LIMIT_STATUS = 429    # 限流 HTTP 状态码


# ----------------------------------------------------------------------------
# 异常定义
# ----------------------------------------------------------------------------
class CalendarClientError(Exception):
    """Calendar 客户端基础异常"""


class CalendarAuthError(CalendarClientError):
    """认证相关异常"""


class CalendarAPIError(CalendarClientError):
    """Calendar API 调用异常（含原始错误信息）"""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


# ----------------------------------------------------------------------------
# httplib2.Http 兼容适配器 —— 基于 requests（解决 httplib2 代理 bug）
# ----------------------------------------------------------------------------
# 与 gmail_client.py 共用同一套代理方案：requests.Session 能正确读取
# HTTP_PROXY / HTTPS_PROXY 环境变量走 CONNECT 隧道，而 httplib2 0.32.0
# 对 HTTPS 代理有缺陷。
class _RequestsHttpAdapter:
    """将 requests.Session 包装成 httplib2.Http 兼容接口。

    背景：
        google-api-python-client 的 build(http=...) 期望传入 httplib2.Http 风格
        对象（有 request(uri, method, body, headers) 方法，返回 (Response, content)）。
        但 httplib2 的 HTTPS 代理隧道有 bug，无法走 HTTP 代理。

    方案：
        用 requests.Session（或 google-auth 的 AuthorizedSession）做底层传输，
        requests 能正确读取 HTTP_PROXY/HTTPS_PROXY 环境变量走 CONNECT 隧道。
        本类把 requests 的响应包装成 httplib2.Response 兼容对象返回。
    """

    def __init__(self, session):
        self.session = session

    def request(self, uri, method="GET", body=None, headers=None,
                redirections=5, connection_type=None):
        import requests as _requests
        headers = dict(headers) if headers else {}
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
        if resp.url and resp.url != uri:
            info["content-location"] = resp.url
        return info, resp.content


# ----------------------------------------------------------------------------
# CalendarClient —— 门面
# ----------------------------------------------------------------------------
class CalendarClient:
    """
    Google Calendar API 门面客户端。

    通过 OAuth 2.0 认证后，提供简单直观的方法：
        list_events()       列出事件
        get_event()         获取单个事件详情
        create_event()      创建事件
        update_event()      更新事件
        delete_event()      删除事件
        find_free_slots()   查询空闲时间段
        close()             释放资源

    认证说明：
        复用 Gmail 的 credentials.json（需在 Google Cloud Console 中为该 OAuth
        客户端添加 Calendar API 的 scope）。Token 独立持久化为
        external/calendar_token.json，互不干扰。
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
                              （复用 Gmail 的 OAuth 客户端密钥）
            token_path:       token.json 持久化路径（首次授权后生成，
                              默认 external/calendar_token.json）
            scopes:           Calendar API 权限范围列表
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

        # 默认复用 Gmail 的 credentials.json
        self.credentials_path = credentials_path or os.getenv(
            "CALENDAR_CREDENTIALS_PATH",
            os.getenv("GMAIL_CREDENTIALS_PATH", "credentials.json"),
        )
        self.token_path = token_path or os.getenv(
            "CALENDAR_TOKEN_PATH", "external/calendar_token.json"
        )
        self.scopes = scopes or self._parse_scopes(
            os.getenv("CALENDAR_SCOPES")
        ) or DEFAULT_SCOPES

        # 代理：显式参数 > .env 的 HTTPS_PROXY > .env 的 HTTP_PROXY
        # 与 GmailClient 共享同一套代理环境变量
        self.proxy = (
            proxy
            or os.getenv("HTTPS_PROXY")
            or os.getenv("HTTP_PROXY")
        )
        self._apply_proxy_env()

        self.service = None  # type: ignore[assignment]
        self._creds: Optional[Credentials] = None

        logger.info("CalendarClient 初始化：")
        logger.info("  credentials_path = %s", self.credentials_path)
        logger.info("  token_path       = %s", self.token_path)
        logger.info("  scopes           = %s", self.scopes)
        logger.info("  proxy            = %s", self.proxy or "(未配置)")

        if auto_auth:
            self.authenticate()

    # ------------------------------------------------------------------
    # 代理处理（与 GmailClient 一致）
    # ------------------------------------------------------------------
    def _apply_proxy_env(self) -> None:
        """将代理写入 os.environ，让 requests / google-auth transport 自动走代理。

        注意：httplib2 的 HTTPS 代理隧道有 bug（不读环境变量、ProxyInfo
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
            CalendarAuthError: 认证失败（缺 credentials.json / 授权被拒等）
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
                    raise CalendarAuthError(f"Token 刷新失败：{e}") from e
            else:
                logger.info("无有效 Token，启动浏览器授权 ...")
                if not os.path.exists(self.credentials_path):
                    raise CalendarAuthError(
                        f"未找到 credentials.json：{self.credentials_path}"
                        "\n请从 Google Cloud Console 下载 OAuth 客户端密钥，"
                        "并确保已为该客户端启用 Calendar API scope。"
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
                    raise CalendarAuthError(f"浏览器授权失败：{e}") from e

        # 3) 构建 Calendar service：用 requests 适配器（走代理）替代 httplib2
        try:
            authed_http = self._build_proxied_http(creds=self._creds)
            self.service = build(
                "calendar", "v3",
                http=authed_http,
                cache_discovery=False,
            )
            logger.info("Calendar service 构建成功。")
        except Exception as e:
            logger.error("Calendar service 构建失败：%s", e)
            raise CalendarAuthError(f"Calendar service 构建失败：{e}") from e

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
    # 通用：带重试的 API 调用（与 GmailClient 一致）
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
            CalendarAPIError: 重试耗尽或不可恢复错误
        """
        if self.service is None:
            raise CalendarAPIError("Calendar service 未初始化，请先 authenticate()")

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
                raise CalendarAPIError(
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
                raise CalendarAPIError(f"[{op_name}] 请求失败：{e}") from e

    def _rebuild_request(self, request: Any) -> Any:
        """重试时重建请求对象（与 GmailClient 一致）。"""
        reload = getattr(request, "_reload", None)
        if callable(reload):
            try:
                return reload()
            except Exception:
                pass
        return request

    # ------------------------------------------------------------------
    # 日期时间处理
    # ------------------------------------------------------------------
    @staticmethod
    def _to_rfc3339(
        value: Union[str, datetime],
        timezone_str: Optional[str] = None,
    ) -> str:
        """
        将 ISO 字符串或 datetime 对象转换为 Calendar API 接受的 RFC3339 字符串。

        Args:
            value:        ISO 格式字符串（如 "2025-08-15T10:00:00+08:00"）
                          或 datetime 对象
            timezone_str: 当 value 为 naive datetime 时使用的时区
                          （如 "Asia/Shanghai"）；None 表示用 UTC

        Returns:
            RFC3339 格式字符串
        """
        if isinstance(value, datetime):
            dt = value
            if dt.tzinfo is None:
                # naive datetime → 附加时区
                if timezone_str:
                    try:
                        from zoneinfo import ZoneInfo
                        dt = dt.replace(tzinfo=ZoneInfo(timezone_str))
                    except Exception:
                        dt = dt.replace(tzinfo=timezone.utc)
                else:
                    dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()

        # 字符串：原样返回（Calendar API 接受 ISO8601/RFC3339）
        if isinstance(value, str):
            return value

        raise ValueError(
            f"不支持的日期时间类型：{type(value)}，期望 str 或 datetime"
        )

    # ------------------------------------------------------------------
    # 数据格式转换
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_event(raw: Dict[str, Any]) -> Dict[str, Any]:
        """
        将 Calendar API 原始事件响应转换为简洁字典。

        返回结构：
            {
                "id":         事件 ID,
                "summary":    事件标题,
                "start":      开始时间（RFC3339 字符串）,
                "end":        结束时间（RFC3339 字符串）,
                "location":   地点,
                "description": 描述,
                "attendees":  [参会人邮箱列表],
                "html_link":  在 Google Calendar 网页查看的链接,
            }
        """
        start = raw.get("start", {}) or {}
        end = raw.get("end", {}) or {}
        attendees = [
            a.get("email") or a.get("displayName") or ""
            for a in (raw.get("attendees") or [])
        ]
        return {
            "id": raw.get("id"),
            "summary": raw.get("summary", ""),
            "start": start.get("dateTime") or start.get("date", ""),
            "end": end.get("dateTime") or end.get("date", ""),
            "location": raw.get("location", ""),
            "description": raw.get("description", ""),
            "attendees": attendees,
            "html_link": raw.get("htmlLink", ""),
        }

    # ------------------------------------------------------------------
    # 查询事件
    # ------------------------------------------------------------------
    def list_events(
        self,
        max_results: int = 10,
        time_min: Union[str, datetime, None] = None,
        time_max: Union[str, datetime, None] = None,
        calendar_id: str = "primary",
    ) -> List[Dict[str, Any]]:
        """
        列出日历事件（按开始时间升序）。

        Args:
            max_results: 最多返回的事件数量
            time_min:    查询起点时间（ISO 字符串或 datetime），
                         默认为当前时间
            time_max:    查询终点时间（可选）
            calendar_id: 日历 ID，默认 'primary'

        Returns:
            事件字典列表，结构见 _parse_event()
        """
        logger.info(
            "列出事件：max_results=%d, calendar_id=%s, time_min=%s, time_max=%s",
            max_results, calendar_id, time_min, time_max,
        )

        # 默认 time_min = 当前时间
        if time_min is None:
            time_min = datetime.now(timezone.utc).isoformat()

        kwargs: Dict[str, Any] = {
            "calendarId": calendar_id,
            "maxResults": max_results,
            "singleEvents": True,   # 展开重复事件
            "orderBy": "startTime",
            "timeMin": self._to_rfc3339(time_min),
        }
        if time_max is not None:
            kwargs["timeMax"] = self._to_rfc3339(time_max)

        req = self.service.events().list(**kwargs)
        resp = self._execute_with_retry(req, "list_events")

        items = resp.get("items", []) or []
        events = [self._parse_event(it) for it in items]
        logger.info("列出事件完成，共 %d 个。", len(events))
        return events

    def get_event(self, event_id: str, calendar_id: str = "primary") -> Dict[str, Any]:
        """
        获取单个事件详情。

        Args:
            event_id:    事件 ID
            calendar_id: 日历 ID，默认 'primary'

        Returns:
            事件字典，结构见 _parse_event()

        Raises:
            CalendarAPIError: 获取失败
        """
        logger.info("获取事件：%s", event_id)
        req = self.service.events().get(
            calendarId=calendar_id, eventId=event_id,
        )
        raw = self._execute_with_retry(req, f"get_event:{event_id}")
        return self._parse_event(raw)

    # ------------------------------------------------------------------
    # 创建事件
    # ------------------------------------------------------------------
    def create_event(
        self,
        summary: str,
        start_time: Union[str, datetime],
        end_time: Union[str, datetime],
        location: Optional[str] = None,
        description: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        calendar_id: str = "primary",
        timezone_str: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        创建日历事件。

        Args:
            summary:      事件标题
            start_time:   开始时间（ISO 字符串或 datetime）
            end_time:     结束时间（ISO 字符串或 datetime）
            location:     地点（可选）
            description:  描述（可选）
            attendees:    参会人邮箱列表（可选）
            calendar_id:  日历 ID，默认 'primary'
            timezone_str: naive datetime 使用的时区（可选）

        Returns:
            创建后的事件字典，结构见 _parse_event()

        Raises:
            CalendarAPIError: 创建失败
        """
        logger.info(
            "创建事件：summary=%r, start=%s, end=%s, attendees=%s",
            summary, start_time, end_time, attendees,
        )

        event_body: Dict[str, Any] = {
            "summary": summary,
            "start": {
                "dateTime": self._to_rfc3339(start_time, timezone_str),
            },
            "end": {
                "dateTime": self._to_rfc3339(end_time, timezone_str),
            },
        }
        if location:
            event_body["location"] = location
        if description:
            event_body["description"] = description
        if attendees:
            event_body["attendees"] = [{"email": e} for e in attendees]

        req = self.service.events().insert(
            calendarId=calendar_id, body=event_body,
        )
        raw = self._execute_with_retry(req, "create_event")
        logger.info("事件创建成功：id=%s", raw.get("id"))
        return self._parse_event(raw)

    # ------------------------------------------------------------------
    # 更新事件
    # ------------------------------------------------------------------
    def update_event(
        self,
        event_id: str,
        calendar_id: str = "primary",
        **kwargs,
    ) -> Dict[str, Any]:
        """
        更新事件字段。

        支持的可更新字段（通过关键字参数传入）：
            summary, start_time, end_time, location, description, attendees

        其中 start_time / end_time 会转换为 start / end 字段；
        attendees 为邮箱列表，会转换为 [{"email": ...}, ...]。

        Args:
            event_id:    事件 ID
            calendar_id: 日历 ID，默认 'primary'
            **kwargs:    要更新的字段

        Returns:
            更新后的事件字典，结构见 _parse_event()

        Raises:
            CalendarAPIError: 更新失败
        """
        logger.info("更新事件 %s：字段=%s", event_id, list(kwargs.keys()))

        # 先获取原事件，合并更新（PATCH 语义）
        get_req = self.service.events().get(
            calendarId=calendar_id, eventId=event_id,
        )
        original = self._execute_with_retry(get_req, f"update_get:{event_id}")

        # 字段映射
        if "summary" in kwargs:
            original["summary"] = kwargs["summary"]
        if "location" in kwargs:
            original["location"] = kwargs["location"]
        if "description" in kwargs:
            original["description"] = kwargs["description"]
        if "start_time" in kwargs:
            original["start"] = {
                "dateTime": self._to_rfc3339(kwargs["start_time"]),
            }
        if "end_time" in kwargs:
            original["end"] = {
                "dateTime": self._to_rfc3339(kwargs["end_time"]),
            }
        if "attendees" in kwargs and kwargs["attendees"] is not None:
            original["attendees"] = [{"email": e} for e in kwargs["attendees"]]

        req = self.service.events().update(
            calendarId=calendar_id, eventId=event_id, body=original,
        )
        raw = self._execute_with_retry(req, f"update_event:{event_id}")
        logger.info("事件 %s 更新成功。", event_id)
        return self._parse_event(raw)

    # ------------------------------------------------------------------
    # 删除事件
    # ------------------------------------------------------------------
    def delete_event(self, event_id: str, calendar_id: str = "primary") -> bool:
        """
        删除事件。

        Args:
            event_id:    事件 ID
            calendar_id: 日历 ID，默认 'primary'

        Returns:
            True 表示删除成功

        Raises:
            CalendarAPIError: 删除失败
        """
        logger.info("删除事件：%s", event_id)
        req = self.service.events().delete(
            calendarId=calendar_id, eventId=event_id,
        )
        self._execute_with_retry(req, f"delete_event:{event_id}")
        logger.info("事件 %s 已删除。", event_id)
        return True

    # ------------------------------------------------------------------
    # 查询空闲时间段
    # ------------------------------------------------------------------
    def find_free_slots(
        self,
        time_min: Union[str, datetime],
        time_max: Union[str, datetime],
        calendar_id: str = "primary",
    ) -> List[Dict[str, Any]]:
        """
        查询指定时间范围内的空闲（Free）时间段。

        使用 Calendar API 的 Freebusy 查询：返回的 busy 列表取反得到空闲段。

        Args:
            time_min:    查询起点（ISO 字符串或 datetime）
            time_max:    查询终点（ISO 字符串或 datetime）
            calendar_id: 日历 ID，默认 'primary'

        Returns:
            空闲时间段列表，每个元素结构：
                {
                    "start": 开始时间（RFC3339 字符串）,
                    "end":   结束时间（RFC3339 字符串）,
                }
            按时间升序排列。

        Raises:
            CalendarAPIError: 查询失败
        """
        logger.info(
            "查询空闲时间：%s ~ %s, calendar_id=%s",
            time_min, time_max, calendar_id,
        )

        start_str = self._to_rfc3339(time_min)
        end_str = self._to_rfc3339(time_max)

        body = {
            "timeMin": start_str,
            "timeMax": end_str,
            "items": [{"id": calendar_id}],
        }
        req = self.service.freebusy().query(body=body)
        resp = self._execute_with_retry(req, "find_free_slots")

        busy_list = (
            resp.get("calendars", {}).get(calendar_id, {}).get("busy", []) or []
        )

        # 把 busy 区间取反，得到 free 区间
        free_slots: List[Dict[str, Any]] = []
        cursor = start_str
        for busy in sorted(busy_list, key=lambda b: b.get("start", "")):
            busy_start = busy.get("start")
            busy_end = busy.get("end")
            if busy_start and busy_start > cursor:
                free_slots.append({"start": cursor, "end": busy_start})
            if busy_end and busy_end > cursor:
                cursor = busy_end
        # 末尾段
        if cursor < end_str:
            free_slots.append({"start": cursor, "end": end_str})

        logger.info("查询完成，busy=%d 段, free=%d 段", len(busy_list), len(free_slots))
        return free_slots

    # ------------------------------------------------------------------
    # 上下文管理 & 资源释放
    # ------------------------------------------------------------------
    def close(self) -> None:
        """释放资源。"""
        self.service = None
        self._creds = None
        logger.info("CalendarClient 已关闭。")

    def __enter__(self) -> "CalendarClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# ----------------------------------------------------------------------------
# 便捷工厂：从 .env 一键创建
# ----------------------------------------------------------------------------
def create_client_from_env() -> CalendarClient:
    """
    使用 .env 中的配置创建并返回已认证的 CalendarClient。

    .env 变量：
        CALENDAR_CREDENTIALS_PATH  OAuth 密钥路径（默认复用 credentials.json）
        CALENDAR_TOKEN_PATH        Token 持久化路径（默认 external/calendar_token.json）
        CALENDAR_SCOPES            逗号分隔的权限范围（可选）
        HTTP_PROXY / HTTPS_PROXY   代理（与 Gmail 共享）
    """
    return CalendarClient()


# ----------------------------------------------------------------------------
# 命令行自测入口
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        with create_client_from_env() as client:
            print("\n=== 未来 5 个日历事件 ===")
            for ev in client.list_events(max_results=5):
                print(f"  [{ev['id']}] {ev['summary']}  {ev['start']} -> {ev['end']}")
                if ev.get("location"):
                    print(f"      地点：{ev['location']}")
    except CalendarClientError as e:
        print(f"\n[错误] {e}")

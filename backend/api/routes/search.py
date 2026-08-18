"""
对话搜索邮件路由。

POST /api/emails/search  用自然语言查询邮件，返回 LLM 生成的回答 + 命中邮件列表

流程：
    1. 用 EmbeddingClient 把用户查询转为向量
    2. 在 VectorStore 中搜索 top_k=5 最相似的邮件
    3. 若 VectorStore 为空，回退到 Gmail API 搜索（用 query 参数调 gmail.read_emails）
    4. 用 LLMClient 对搜索结果生成自然语言摘要回答
    5. 返回 { "answer": "...", "emails": [...] }
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.api.dependencies import get_gmail_service
from backend.models.common import ok, fail, ApiResponse
from backend.services.gmail_service import GmailService
from external.embedding_client import EmbeddingClient
from external.vector_store import VectorStore
from external.llm_client import LLMClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/emails", tags=["Search"])


# ----------------------------------------------------------------------------
# 中文查询 → Gmail 搜索语法转换（纯规则映射，不调用 LLM，省 token）
# 优先级：发件人(from) > 主题(subject) > 日期(after/before) > 剩余关键词回退
# Gmail 的 q 参数只识别英文操作符（from:/subject:/after:），中文关键词虽可
# 全文匹配但命中率低。这里把常见中文意图翻译成 Gmail 语法。
# ----------------------------------------------------------------------------

# 已知发件人映射：中文别名 / 英文名 → Gmail from: 查询
_KNOWN_SENDERS: List[tuple] = [
    ("google", "from:google.com"),
    ("谷歌", "from:google.com"),
    ("github", "from:github.com"),
    ("gitlab", "from:gitlab.com"),
    ("microsoft", "from:microsoft.com"),
    ("微软", "from:microsoft.com"),
    ("apple", "from:apple.com"),
    ("苹果", "from:apple.com"),
    ("amazon", "from:amazon.com"),
    ("aws", "from:aws.amazon.com"),
    ("facebook", "from:facebookmail.com"),
    ("meta", "from:facebookmail.com"),
    ("linkedin", "from:linkedin.com"),
    ("twitter", "from:twitter.com"),
    ("notion", "from:notion.so"),
    ("slack", "from:slack.com"),
    ("zoom", "from:zoom.us"),
    ("dropbox", "from:dropbox.com"),
    ("stripe", "from:stripe.com"),
    ("paypal", "from:paypal.com"),
    ("微信", "from:wechat.com"),
    ("腾讯", "from:tencent.com"),
    ("网易", "from:163.com"),
    ("163", "from:163.com"),
    ("百度", "from:baidu.com"),
    ("阿里巴巴", "from:alibaba-inc.com"),
    ("淘宝", "from:taobao.com"),
    ("支付宝", "from:alipay.com"),
    ("京东", "from:jd.com"),
    ("bilibili", "from:bilibili.com"),
    ("b站", "from:bilibili.com"),
    ("抖音", "from:douyin.com"),
]

# 主题规则：中文关键词 → Gmail 全文搜索词（保留中文，Gmail 全文匹配中文，
# 命中率远高于翻译成英文 subject:alert —— 邮件主题多为中文，英文 subject: 匹配不到）
# 优先级从高到低，取第一个命中的规则
_SUBJECT_RULES: List[tuple] = [
    (r"安全通知|安全提醒|安全警报|安全警告|安全提示|安全", "安全"),
    (r"验证码|验证代码|动态码|校验码", "验证码"),
    (r"验证邮箱|激活账号|激活", "验证"),
    (r"验证", "验证"),
    (r"密码重置|重置密码|忘记密码|找回密码", "密码"),
    (r"登录|登陆|登录提醒", "登录"),
    (r"会议|开会|会议邀请|会议通知", "会议"),
    (r"邀请", "邀请"),
    (r"订单|购买|下单|订单确认", "订单"),
    (r"账单|发票|收据|付款|支付", "账单"),
    (r"订阅|续费|会员|自动续费", "订阅"),
    (r"欢迎", "欢迎"),
    (r"周报|月报|报告|日报", "报告"),
    (r"面试", "面试"),
    (r"offer|录用|入职", "offer"),
    (r"放假|假期|节假日", "放假"),
    (r"通知|提醒", "通知"),
    (r"确认", "确认"),
]


def _build_date_filter(query: str) -> str:
    """从中文日期描述构造 Gmail after:/before: 日期过滤（YYYY/MM/DD）。"""
    today = datetime.now().date()
    if re.search(r"今天|今日|today", query, re.IGNORECASE):
        return (f"after:{today.strftime('%Y/%m/%d')} "
                f"before:{(today + timedelta(days=1)).strftime('%Y/%m/%d')}")
    if re.search(r"昨天|昨日|yesterday", query, re.IGNORECASE):
        y = today - timedelta(days=1)
        return f"after:{y.strftime('%Y/%m/%d')} before:{today.strftime('%Y/%m/%d')}"
    if re.search(r"前天", query):
        b = today - timedelta(days=2)
        y = today - timedelta(days=1)
        return f"after:{b.strftime('%Y/%m/%d')} before:{y.strftime('%Y/%m/%d')}"
    if re.search(r"本周|这周|这一个星期|这一周", query):
        monday = today - timedelta(days=today.weekday())
        return f"after:{monday.strftime('%Y/%m/%d')}"
    if re.search(r"上周|上一个星期|上一周|上个星期", query):
        this_monday = today - timedelta(days=today.weekday())
        last_monday = this_monday - timedelta(days=7)
        last_sunday = last_monday + timedelta(days=6)
        return (f"after:{last_monday.strftime('%Y/%m/%d')} "
                f"before:{(last_sunday + timedelta(days=1)).strftime('%Y/%m/%d')}")
    if re.search(r"上个月|上月|上一个月", query):
        if today.month == 1:
            y, m = today.year - 1, 12
        else:
            y, m = today.year, today.month - 1
        first = datetime(y, m, 1).date()
        next_first = datetime(today.year, today.month, 1).date()
        return f"after:{first.strftime('%Y/%m/%d')} before:{next_first.strftime('%Y/%m/%d')}"
    m = re.search(r"(?:最近|近|过去)\s*(\d+)\s*天", query)
    if m:
        n = int(m.group(1))
        start = today - timedelta(days=n)
        return f"after:{start.strftime('%Y/%m/%d')}"
    if re.search(r"今年", query):
        return f"after:{datetime(today.year, 1, 1).date().strftime('%Y/%m/%d')}"
    return ""


def translate_query_to_gmail(query: str) -> str:
    """把中文自然语言查询转为 Gmail 搜索语法（纯规则映射，不调用 LLM）。

    优先级：发件人(from) > 主题(subject) > 日期(after/before) > 剩余关键词回退。
    无任何规则命中时返回原始查询（Gmail 仍可按内容全文匹配中文）。

    示例：
        "Google发来的安全通知" → "from:google.com subject:alert"
        "上周关于项目进度的邮件" → "after:.../... before:.../... 项目进度"
    """
    if not query or not query.strip():
        return query

    original = query.strip()
    work = original  # 逐步消耗的工作副本
    parts: List[str] = []

    # 1) 发件人（优先级最高）
    sender_matched = False
    for alias, gmail_q in _KNOWN_SENDERS:
        if alias.lower() in work.lower():
            parts.append(gmail_q)
            work = re.sub(re.escape(alias), "", work, flags=re.IGNORECASE)
            sender_matched = True
            break
    if not sender_matched:
        # 邮箱地址："X@Y.com发来的" / "来自X@Y.com"
        # 注意：用 ASCII 字符类避免 \w 匹配中文
        m = re.search(r"([a-zA-Z][a-zA-Z0-9.\-]*@[a-zA-Z0-9.\-]+)", work)
        if m:
            email_addr = m.group(1)
            parts.append(f"from:{email_addr}")
            work = work.replace(email_addr, "")
            sender_matched = True
        else:
            # 通用："X发来的" / "来自X" / "X发的" / "X给我发"（英文/域名）
            m = re.search(r"([a-zA-Z][a-zA-Z0-9.\-]*)(?:发来|发的|给我发|发过来的)", work)
            if m:
                name = m.group(1)
                parts.append(f"from:{name}")
                work = work.replace(name, "", 1)
                sender_matched = True
            else:
                m = re.search(r"来自([a-zA-Z][a-zA-Z0-9.\-]*)", work)
                if m:
                    name = m.group(1)
                    parts.append(f"from:{name}")
                    work = work.replace(name, "", 1)
                    sender_matched = True

    # 2) 主题（取第一个命中的规则）
    for pattern, gmail_q in _SUBJECT_RULES:
        if re.search(pattern, work):
            parts.append(gmail_q)
            work = re.sub(pattern, "", work)
            break

    # 3) 日期
    date_q = _build_date_filter(original)
    if date_q:
        parts.append(date_q)
        work = re.sub(
            r"今天|今日|昨天|昨日|前天|本周|这周|这一个星期|这一周|上周|上一个星期|"
            r"上一周|上个星期|上个月|上月|上一个月|今年|最近|近|过去|\d+\s*天",
            "", work,
        )

    # 4) 剩余文本作为关键词回退（去掉常见中文虚词）
    stopwords = (r"的|了|来|发|给|我|有|包含|关于|发来|来自|找|查找|搜索|邮件|"
                 r"一封|那些|那个|这|那|些|里|中|是|和|与|及|把|被|在|上|下|"
                 r"什么|哪些|有没有|帮我|请|请问|想|要|看|查看|显示|关于|内容|正文")
    remaining = re.sub(stopwords, "", work)
    remaining = re.sub(r"\s+", " ", remaining).strip()
    if remaining and len(remaining) >= 2:
        parts.append(remaining)

    if not parts:
        logger.info("查询未命中任何规则，使用原文：%r", original)
        return original

    gmail_query = " ".join(parts)
    logger.info("查询转换：%r → %r", original, gmail_query)
    return gmail_query


# ----------------------------------------------------------------------------
# 请求 / 响应模型
# ----------------------------------------------------------------------------
class SearchRequest(BaseModel):
    """对话搜索请求体。"""
    query: str = Field(..., description="用户自然语言查询")
    top_k: int = Field(5, ge=1, le=20, description="返回的邮件数量上限")


# ----------------------------------------------------------------------------
# 客户端单例（进程级，避免每次请求重建）
# ----------------------------------------------------------------------------
_embedding_client: Optional[EmbeddingClient] = None
_vector_store: Optional[VectorStore] = None
_llm_client: Optional[LLMClient] = None


def get_embedding_client() -> EmbeddingClient:
    """返回 EmbeddingClient 单例。"""
    global _embedding_client
    if _embedding_client is None:
        _embedding_client = EmbeddingClient()
    return _embedding_client


def get_vector_store() -> Optional[VectorStore]:
    """返回 VectorStore 单例（初始化失败时返回 None，搜索将回退到 Gmail）。

    文件不存在或 numpy 缺失等情况下不抛异常，确保精准搜索不受影响。
    """
    global _vector_store
    if _vector_store is None:
        try:
            _vector_store = VectorStore()
        except Exception as e:
            logger.warning("VectorStore 初始化失败，搜索将回退到 Gmail：%s", e)
            return None
    return _vector_store


def get_llm_client() -> LLMClient:
    """返回 LLMClient 单例。"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client


# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------
def _normalize_email(meta: Dict[str, Any], score: Optional[float] = None) -> Dict[str, Any]:
    """把 VectorStore / Gmail 的邮件元数据归一化为统一格式。"""
    body = meta.get("body", "") or ""
    if body:
        # 1. 完整注释
        body = re.sub(r"<!--[\s\S]*?-->", " ", body)
        # 2. 不完整注释
        _lines = body.split("\n")
        _cleaned = []
        for _ln in _lines:
            if "<!--" in _ln:
                _ln = re.sub(r"<!--.*$", "", _ln)
            _cleaned.append(_ln)
        body = "\n".join(_cleaned)
        # 3. 残留标签
        body = re.sub(r"<[^>]+>", " ", body)
        # 4. 过滤孤立乱码残片行
        _lines = body.split("\n")
        _filtered = []
        for _ln in _lines:
            _ln = _ln.strip()
            if not _ln:
                _filtered.append("")
                continue
            _meaningful = re.sub(
                r"[^\u4e00-\u9fff\u3400-\u4dbfa-zA-Z0-9@\.\-:;,!?/()\[\]\"'`+\*#=<>_&\$%\^]",
                "", _ln, flags=re.UNICODE,
            )
            if len(_meaningful) < 2:
                continue
            _filtered.append(_ln)
        body = "\n".join(_filtered)
        # 5. 合并空行 + 多余空白
        body = re.sub(r"[ \t]+\n", "\n", body)
        body = re.sub(r"\n[ \t]+", "\n", body)
        body = re.sub(r"\n{3,}", "\n\n", body)
        body = re.sub(r"[ \t]+", " ", body)
        # 6. 段落级去重：消除多种重复模式
        paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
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
        body = "\n\n".join(result)
        body = body.strip()
    item = {
        "id": meta.get("id", "") or "",
        "subject": meta.get("subject", "") or "(无主题)",
        "sender": meta.get("sender") or meta.get("from") or "",
        "date": meta.get("date", "") or "",
        "snippet": meta.get("snippet", "") or "",
        "body": body,
    }
    if score is not None:
        item["score"] = round(float(score), 4)
    return item


def _build_context(query: str, emails: List[Dict[str, Any]]) -> str:
    """把命中邮件拼成 LLM 上下文文本。"""
    if not emails:
        return "（未找到相关邮件）"

    parts: List[str] = []
    for i, e in enumerate(emails, 1):
        body = (e.get("body") or e.get("snippet") or "").strip()
        # 限制单封正文长度，避免上下文过长
        if len(body) > 800:
            body = body[:800] + "..."
        parts.append(
            f"[邮件{i}]\n"
            f"主题：{e.get('subject', '')}\n"
            f"发件人：{e.get('sender', '')}\n"
            f"日期：{e.get('date', '')}\n"
            f"正文：{body}"
        )
    return "\n\n".join(parts)


def _generate_answer(query: str, emails: List[Dict[str, Any]]) -> str:
    """用 LLM 根据命中的邮件生成自然语言回答。"""
    context = _build_context(query, emails)

    system_prompt = (
        "你是一个邮件助手。根据用户的问题和检索到的邮件内容，"
        "用简洁的中文回答用户问题。"
        "回答要点：\n"
        "1. 直接回答用户问题，不要泛泛而谈；\n"
        "2. 如有多封相关邮件，按重要性归纳；\n"
        "3. 引用邮件时注明发件人和日期；\n"
        "4. 如果检索结果与问题无关，明确说明未找到相关邮件。"
    )

    user_prompt = (
        f"用户问题：{query}\n\n"
        f"检索到的邮件：\n{context}\n\n"
        f"请根据上述邮件内容回答用户问题。"
    )

    try:
        llm = get_llm_client()
        answer = llm.chat(
            message=user_prompt,
            system_prompt=system_prompt,
            temperature=0.3,
        )
        return answer.strip()
    except Exception as e:
        logger.exception("LLM 生成回答失败：%s", e)
        return f"抱歉，生成回答时出错：{e}"


# ----------------------------------------------------------------------------
# 路由：POST /emails/search
# ----------------------------------------------------------------------------
@router.post("/search", response_model=ApiResponse)
def search_emails(
    req: SearchRequest,
    gmail: GmailService = Depends(get_gmail_service),
):
    """
    对话搜索邮件。

    - 优先用向量检索（VectorStore）；
    - VectorStore 为空时回退到 Gmail API 搜索；
    - 最后用 LLM 对命中邮件生成自然语言回答。
    """
    query = (req.query or "").strip()
    if not query:
        return fail(code=4001, message="查询不能为空")

    top_k = req.top_k
    source = "vector_store"
    emails: List[Dict[str, Any]] = []

    try:
        # ------------------------------------------------------------------
        # 1. 向量检索路径
        # ------------------------------------------------------------------
        store = get_vector_store()
        store_count = store.count() if store is not None else 0

        if store_count > 0:
            try:
                emb = get_embedding_client()
                query_vec = emb.embed_one(query)
                results = store.search(query_vec, top_k=top_k)
                for r in results:
                    emails.append(_normalize_email(r.get("metadata", {}),
                                                   score=r.get("score")))
                logger.info(
                    "向量检索命中 %d 条（库中共 %d 条）",
                    len(emails), store_count,
                )
            except Exception as e:
                logger.warning(
                    "向量检索失败，回退到 Gmail 搜索：%s", e,
                )
                source = "gmail_fallback"
        else:
            # VectorStore 为空，直接走 Gmail
            source = "gmail_fallback"
            logger.info("VectorStore 为空，回退到 Gmail API 搜索")

        # ------------------------------------------------------------------
        # 2. Gmail 回退路径
        # ------------------------------------------------------------------
        if source == "gmail_fallback":
            try:
                gmail_query = translate_query_to_gmail(query)
                emails_raw = gmail.read_emails(
                    max_results=top_k,
                    label_name="INBOX",
                    query=gmail_query,
                )
                for e in emails_raw:
                    body = e.get("body", "") or ""
                    snippet = e.get("snippet", "") or ""
                    if not body.strip() and snippet.strip():
                        body = snippet
                    emails.append(_normalize_email({
                        "id": e.get("id", ""),
                        "subject": e.get("subject", ""),
                        "sender": e.get("from") or e.get("sender", ""),
                        "date": e.get("date", ""),
                        "snippet": snippet,
                        "body": body,
                    }))
                logger.info("Gmail 搜索命中 %d 条", len(emails))
            except Exception as e:
                logger.exception("Gmail 搜索失败：%s", e)
                # Gmail 也失败，仍然尝试用空结果生成回答
                emails = []

        # ------------------------------------------------------------------
        # 3. LLM 生成自然语言回答
        # ------------------------------------------------------------------
        answer = _generate_answer(query, emails)

        return ok(data={
            "answer": answer,
            "emails": emails,
            "source": source,
            "count": len(emails),
        })

    except Exception as e:
        logger.exception("对话搜索失败：%s", e)
        return fail(code=5020, message=f"搜索失败：{e}")

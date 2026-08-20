"""
搜索测试集评测 —— 20条自然语言搜索用例

流程：
    1. 读取搜索集（query + expected_email_ids）
    2. 用LLM把自然语言query翻译成搜索关键词
    3. 在SQLite中搜索匹配的邮件
    4. 验证返回的Top1/Top3是否包含expected_email_ids
"""

import sys
import json
import logging
import sqlite3
import os
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluation.benchmark_cases import SEARCH_SET

load_dotenv()

logging.basicConfig(
    level=logging.WARNING,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# LLM客户端
client = OpenAI(
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
)

DRAFTS_DB = Path("data/drafts.db")
TASKS_DB = Path("data/tasks.db")


def translate_query(nl_query: str) -> str:
    """用LLM把自然语言翻译成搜索关键词"""
    prompt = f"""把以下自然语言搜索请求转换为1-3个核心搜索关键词（用空格分隔）。
自然语言："{nl_query}"
输出：只输出关键词，不要解释。"""
    resp = client.chat.completions.create(
        model="qwen-plus",
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=30,
    )
    return resp.choices[0].message.content.strip()


def search_emails(keywords: str, limit: int = 5) -> list:
    """同时搜索 drafts.db 和 tasks.db"""
    results = []
    seen_ids = set()

    kws = [kw.strip() for kw in keywords.split() if kw.strip()]
    if not kws:
        return []

    # 1. 搜 drafts.db（字段：subject, body, source_email_id）
    draft_conditions = []
    for kw in kws:
        draft_conditions.append(f"(subject LIKE '%{kw}%' OR body LIKE '%{kw}%')")
    draft_where = " OR ".join(draft_conditions)
    # 只搜测试集邮件（source_email_id LIKE 'bench-T%'）
    draft_where = f"({draft_where}) AND source_email_id LIKE 'bench-T%'"

    try:
        conn = sqlite3.connect(DRAFTS_DB)
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT source_email_id, subject FROM drafts WHERE {draft_where} LIMIT {limit}"
        )
        for r in cursor.fetchall():
            if r[0] not in seen_ids:
                results.append({"email_id": r[0], "subject": r[1]})
                seen_ids.add(r[0])
        conn.close()
    except Exception:
        pass

    # 2. 搜 tasks.db（字段：source_subject, source_text, source_email_id）
    task_conditions = []
    for kw in kws:
        task_conditions.append(f"(source_subject LIKE '%{kw}%' OR source_text LIKE '%{kw}%')")
    task_where = " OR ".join(task_conditions)
    task_where = f"({task_where}) AND source_email_id LIKE 'bench-T%'"

    try:
        conn = sqlite3.connect(TASKS_DB)
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT source_email_id, source_subject FROM tasks WHERE {task_where} LIMIT {limit}"
        )
        for r in cursor.fetchall():
            if r[0] not in seen_ids and len(results) < limit:
                results.append({"email_id": r[0], "subject": r[1]})
                seen_ids.add(r[0])
        conn.close()
    except Exception:
        pass

    return results[:limit]


# 跑搜索评测
print("=" * 60)
print("  搜索测试集评测（20条）")
print("=" * 60)

top1_correct = 0
top3_correct = 0
mrr_sum = 0.0
total = len(SEARCH_SET)

for i, case in enumerate(SEARCH_SET, 1):
    query = case["query"]
    expected_ids = case.get("expected_email_ids", [])

    # 翻译
    keywords = translate_query(query)

    # 搜索
    results = search_emails(keywords, limit=3)
    result_ids = [r["email_id"] for r in results]

    # Top1命中
    top1_hit = result_ids[0] in expected_ids if result_ids else False
    # Top3命中
    top3_hit = any(rid in expected_ids for rid in result_ids[:3])

    # MRR
    for rank, rid in enumerate(result_ids[:3], 1):
        if rid in expected_ids:
            mrr_sum += 1.0 / rank
            break

    if top1_hit:
        top1_correct += 1
    if top3_hit:
        top3_correct += 1

    icon = "✅" if top1_hit else ("⚠️" if top3_hit else "❌")
    print(f"  [{i:2d}/{total}] {icon} {case['id']}: {query}")
    print(f"         关键词: {keywords}")
    print(f"         结果: {result_ids[:3]}")
    print(f"         期望: {expected_ids}")

# 汇总
print("\n" + "=" * 60)
print("  📊 搜索测试结果")
print("=" * 60)
print(f"  Top1命中率：{top1_correct}/{total} = {top1_correct / total:.1%}")
print(f"  Top3命中率：{top3_correct}/{total} = {top3_correct / total:.1%}")
print(f"  MRR：{mrr_sum / total:.3f}")
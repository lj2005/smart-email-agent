# 记忆系统设计文档

> **项目**：智能邮件 Agent（smart-email-agent）
> **模块**：[agents/memory](../agents/memory) + [external/embedding_client.py](../external/embedding_client.py) + [external/vector_store.py](../external/vector_store.py)
> **核心思想**：双层记忆架构——WorkingMemory（短期，会话级，内存态）+ EpisodicMemory（长期，跨会话，JSON 持久化）。MemoryManager 统一编排，MemoryTool 暴露给 Agent 工具系统。检索支持 LLM 关键词抽取 + 分词兜底 + 命中次数聚合排序，未来可平滑接入向量检索。
> **设计原则**：记忆是结构化记录而非自由文本；写加锁、读快照保证线程安全；持久化用标准库 JSON 零依赖；检索兜底分层（LLM → 分词 → 关键词），任何一层失败都不阻断主流程。

---

## 1. 总体架构

### 1.1 设计动机

邮件 Agent 在处理一封新邮件时，如果能参考"以前处理过类似邮件"的经验，可以显著提升分类准确率、摘要质量与回复语气一致性。例如：
- 见过 `boss@company.com` 的周报提醒 → 再次收到时直接判定为 work/高优先级
- 见过"项目A周报"主题 → 起草回复时保持上周一致的语气

为此需要一套记忆系统，满足：
- 短期记忆：单次会话内（处理一封邮件的全过程）记录中间结果，供同会话后续步骤参考
- 长期记忆：跨会话持久化历史处理记录，供下次处理相似邮件时检索
- Agent 可主动查询：通过工具协议让 LLM 在推理过程中调记忆
- 检索质量：自然语言查询 → 关键词 → 多字段匹配 → 命中次数排序

### 1.2 双层记忆架构

```
┌─────────────────────────────────────────────────────────────┐
│                    MemoryManager（编排器）                  │
│   start_session / build_context / record_result /          │
│   get_relevant_memories / get_summary                      │
└───────┬───────────────────────────────────┬────────────────┘
        │                                   │
        ▼                                   ▼
┌──────────────────────┐         ┌─────────────────────────┐
│  WorkingMemory       │         │  EpisodicMemory         │
│  （短期 / 会话级）    │         │  （长期 / 跨会话）       │
│  current_email       │         │  records[] → JSON 持久化│
│  processing_history  │         │  data/episodic_memory.json│
│  context_window=10   │         │  threading.Lock         │
│  内存态，不持久化     │         │  写加锁，读快照          │
└──────────────────────┘         └─────────────────────────┘
        ▲                                   ▲
        │           工具协议适配              │
        │                                   │
┌───────┴───────────────────────────────────┴───────────────┐
│                      MemoryTool                            │
│   name="memory_search"                                     │
│   execute(query) → 格式化文本                              │
│   get_schema() → JSON Schema（供 BaseAgent 工具系统注册）   │
└────────────────────────────────────────────────────────────┘
                            ▲
                            │ 注册为 Tool
                            │
                   ┌────────┴────────┐
                   │   BaseAgent      │
                   │   工具系统        │
                   └─────────────────┘
```

### 1.3 模块组成

[agents/memory/__init__.py](../agents/memory/__init__.py) 聚合导出四个核心类：

| 类 | 文件 | 职责 | 生命周期 |
|----|------|------|----------|
| `WorkingMemory` | [working_memory.py](../agents/memory/working_memory.py) | 工作记忆（短期） | 会话级，不持久化 |
| `EpisodicMemory` | [episodic_memory.py](../agents/memory/episodic_memory.py) | 情节记忆（长期） | 跨会话，JSON 持久化 |
| `MemoryManager` | [memory_manager.py](../agents/memory/memory_manager.py) | 记忆管理器（编排） | 进程级单例 |
| `MemoryTool` | [memory_tool.py](../agents/memory/memory_tool.py) | 记忆工具（Agent 接口） | 每次实例化 |

向量检索基础设施（位于 `external/`，作为未来语义检索的扩展点）：

| 类 | 文件 | 职责 |
|----|------|------|
| `EmbeddingClient` | [external/embedding_client.py](../external/embedding_client.py) | 文本转向量（阿里百炼 text-embedding-v3） |
| `VectorStore` | [external/vector_store.py](../external/vector_store.py) | 轻量向量数据库（JSON + numpy 余弦相似度） |

---

## 2. WorkingMemory —— 工作记忆（短期）

源文件：[agents/memory/working_memory.py](../agents/memory/working_memory.py)

### 2.1 设计目标

存储当前会话的上下文信息，生命周期跟随单次邮件处理流程：会话开始时写入，会话结束（`end_session`）时清空，不持久化。

### 2.2 字段定义

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `current_email` | Optional[Dict] | None | 当前正在处理的邮件（dict 或 None） |
| `processing_history` | List[Dict] | [] | 当前会话中已处理的邮件结果列表 |
| `context_window` | int | 10 | 上下文窗口大小（`get_context` 返回最近 N 条历史） |

### 2.3 与 EpisodicMemory 的区别

| 维度 | WorkingMemory | EpisodicMemory |
|------|---------------|-----------------|
| 生命周期 | 会话级（start_session → end_session） | 跨会话持久化 |
| 存储介质 | 内存 | JSON 文件 |
| 线程安全 | 无锁（单会话单线程） | threading.Lock |
| 用途 | 同会话内步骤间参考 | 跨会话历史经验检索 |
| 容量控制 | `context_window` 截断 | 无上限（由磁盘决定） |

### 2.4 核心方法

| 方法 | 作用 |
|------|------|
| `set_current(email)` | 设置当前邮件（dict 副本） |
| `add_to_history(result)` | 追加一条处理结果到 `processing_history` |
| `get_context()` | 返回 `{current_email, recent_history[-N:], history_count}` |
| `clear()` | 清空 current_email 和 processing_history |
| `to_dict()` / `from_dict(data)` | 序列化往返，便于跨进程传递或调试导出 |

`get_context()` 的截断逻辑：

```python
def get_context(self) -> Dict[str, Any]:
    if self.context_window > 0:
        recent = self.processing_history[-self.context_window:]
    else:
        recent = []   # context_window=0 表示不返回历史
    return {
        "current_email": self.current_email,
        "recent_history": recent,
        "history_count": len(self.processing_history),   # 注意是全量计数
    }
```

关键点：`history_count` 是当前会话累计总数，`recent_history` 是窗口内截断后的列表，两者可以不一致（例如累计 5 条但窗口=3，则 `history_count=5`，`recent_history` 只有最近 3 条）。

### 2.5 序列化容错

`from_dict(data)` 对 `data=None` 或字段缺失都做兜底：

```python
@classmethod
def from_dict(cls, data: Dict[str, Any]) -> "WorkingMemory":
    data = data or {}
    obj = cls(context_window=data.get("context_window", 10))
    obj.current_email = data.get("current_email")
    obj.processing_history = list(data.get("processing_history", []) or [])
    return obj
```

`context_window` 缺失时回退到默认值 10；`processing_history` 缺失时为空列表。

---

## 3. EpisodicMemory —— 情节记忆（长期）

源文件：[agents/memory/episodic_memory.py](../agents/memory/episodic_memory.py)

### 3.1 设计目标

存储历史邮件处理记录，持久化到 JSON 文件，跨会话保留。供 MemoryManager 在处理新邮件时检索相关历史经验。零第三方依赖，仅使用标准库（`os` / `json` / `threading` / `datetime`）。

### 3.2 存储结构

默认路径：`smart_email_agent/data/episodic_memory.json`

文件结构：

```json
{
  "records": [
    {
      "email_id": "e1",
      "subject": "项目周报提醒",
      "sender": "boss@company.com",
      "date": "2025-08-14",
      "category": "work",
      "priority": "high",
      "summary": "提醒周五前提交周报",
      "actions": ["周五前提交周报", "参加周一例会"],
      "timestamp": "2025-08-14T10:30:00"
    }
  ]
}
```

### 3.3 store() —— 兼容多形态的写入

[EpisodicMemory.store()](../agents/memory/episodic_memory.py#L123) 接收三个参数：

```python
def store(
    self,
    email_id: str,
    email_data: Dict[str, Any],
    processing_result: Dict[str, Any],
) -> Dict[str, Any]:
```

它从 `email_data` 提取邮件基本信息，从 `processing_result` 提取分类、摘要、行动项等处理产物。兼容 EmailOrchestrator 输出结构与扁平结构：

| 字段 | 嵌套结构（orchestrator） | 扁平结构（兜底） |
|------|--------------------------|------------------|
| 分类 | `classification.get("category")` | `processing_result.get("category", "unknown")` |
| 优先级 | `classification.get("priority")` | `processing_result.get("priority", "medium")` |
| 摘要 | `summary.get("text") or .get("summary") or .get("content")` | `str(summary)` |
| 行动项 | `actions.get("items") or .get("actions") or .get("action_items")` | `actions`（若为 list） |

摘要兼容三种形态：dict / str / None。行动项兼容 dict / list / None。这种宽容设计让 EpisodicMemory 能稳定消费不同版本 Agent 的输出。

写入时加 `self._lock`，保证线程安全：

```python
with self._lock:
    self._records.append(record)
```

### 3.4 检索方法

| 方法 | 匹配字段 | 排序 | 说明 |
|------|----------|------|------|
| `retrieve(email_id, limit)` | 精确 email_id 或全量 | 时间倒序 | 同一邮件可能有多条记录 |
| `search_by_keyword(keyword)` | subject + summary + sender | 时间倒序 | 大小写不敏感，子串匹配 |
| `search_by_sender(sender)` | sender | 时间倒序 | 大小写不敏感，子串匹配 |
| `get_recent(days)` | timestamp | 时间倒序 | `[now-days, now]` 区间 |

`search_by_keyword` 的实现：

```python
def search_by_keyword(self, keyword: str) -> List[Dict[str, Any]]:
    if not keyword:
        return []
    kw = keyword.lower()
    with self._lock:
        snapshot = list(self._records)   # 快照，不阻塞写
    results = []
    for r in snapshot:
        haystack = " ".join([
            str(r.get("subject", "")),
            str(r.get("summary", "")),
            str(r.get("sender", "")),
        ]).lower()
        if kw in haystack:
            results.append(dict(r))   # 返回副本
    results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
    return results
```

关键点：
- 读操作在快照上执行（`list(self._records)`），不阻塞写
- 返回的是 dict 副本（`dict(r)`），避免外部修改污染内部数据
- 大小写不敏感（`kw = keyword.lower()`，haystack 也 lower）

### 3.5 统计方法

`get_stats()` 返回多维度统计：

```python
{
    "total": 42,                          # 总记录数
    "by_category": {"work": 20, "personal": 15, ...},   # 按类别分布
    "by_priority": {"high": 5, "medium": 30, "low": 7}, # 按优先级分布
    "recent_7d_count": 8,                 # 最近 7 天记录数
    "unique_senders": 12,                 # 不同发件人数
}
```

### 3.6 持久化与线程安全

| 操作 | 加锁策略 |
|------|----------|
| `store()` | 写锁（追加记录） |
| `retrieve()` / `search_*` / `get_recent` / `get_stats` / `count()` | 读快照（`list(self._records)` 后释放锁） |
| `save()` | 写锁（序列化到 JSON） |
| `load()` | 写锁（从 JSON 反序列化） |
| `clear()` | 写锁（清空内存 + 删除文件） |

写加锁、读快照的设计：
- 写操作持有锁的时间尽可能短（只覆盖 `_records.append` 或 `list()`）
- 读操作在快照上执行，不阻塞写
- `save()` 用 `json.dump(ensure_ascii=False, indent=2)` 持久化，中文不转义、缩进 2 空格便于人读

路径解析（`_resolve_path`）支持相对路径与绝对路径，相对路径基于 `smart_email_agent` 根目录（本文件上两级）。

---

## 4. MemoryManager —— 记忆管理器

源文件：[agents/memory/memory_manager.py](../agents/memory/memory_manager.py)

### 4.1 设计目标

统一管理 WorkingMemory（短期）和 EpisodicMemory（长期），为 Agent 提供一站式记忆接口：会话管理、结果记录、历史检索、上下文构建。

### 4.2 初始化

```python
def __init__(self, llm_client: Optional[Any] = None):
    self.working_memory = WorkingMemory()
    self.episodic_memory = EpisodicMemory()
    self.llm_client = llm_client   # 可选，用于智能检索（关键词抽取）
```

`llm_client` 是可选的：
- 传入：启用智能检索（用 LLM 从自然语言查询中抽取关键词）
- 不传：回退到简单的分词检索

这让 MemoryManager 在无 LLM 的轻量场景下也能工作（如单元测试）。

### 4.3 会话生命周期

完整的邮件处理流程：

```
start_session(email)     开始处理新邮件 → 写入工作记忆
        ↓
build_context(email)     构建上下文提示词（当前邮件 + 相关历史经验）
        ↓
（Agent 用该上下文处理邮件，期间可通过 MemoryTool 主动查询记忆）
        ↓
record_result(result)    记录处理结果 → 工作记忆 + 情节记忆
        ↓
end_session()            结束会话 → 清空工作记忆（情节记忆保留）
```

#### start_session(email)

```python
def start_session(self, email: Dict[str, Any]) -> None:
    self.working_memory.set_current(email)
```

把当前邮件写入工作记忆。会话开始时工作记忆的 `processing_history` 应为空（除非未正确 end_session 上一个会话）。

#### record_result(result)

```python
def record_result(self, result: Dict[str, Any]) -> None:
    result = result or {}
    # 1. 写入工作记忆（当前会话历史）
    self.working_memory.add_to_history(result)
    # 2. 写入情节记忆（持久化）
    email_id = result.get("email_id") or result.get("id") or ""
    email_data = {
        "subject": result.get("subject", ""),
        "sender": result.get("sender") or result.get("from") or "",
        "date": result.get("date", ""),
    }
    try:
        self.episodic_memory.store(email_id, email_data, result)
        self.episodic_memory.save()
    except Exception as e:
        logger.error("写入情节记忆失败：%s", e)
```

关键点：
- 先写工作记忆（内存，几乎不会失败），再写情节记忆（持久化，可能失败）
- 情节记忆写入失败时 try/except 兜底，不阻断主流程（工作记忆已写入，会话内仍可用）
- `email_id` 缺失时用空字符串，`sender` 兼容 `sender` / `from` 两种字段名

#### end_session()

```python
def end_session(self) -> None:
    self.working_memory.clear()
```

只清空工作记忆，情节记忆保留（已持久化）。

### 4.4 智能检索 get_relevant_memories

[MemoryManager.get_relevant_memories()](../agents/memory/memory_manager.py#L159) 是检索的核心：

```python
def get_relevant_memories(
    self,
    query: str,
    top_k: int = DEFAULT_TOP_K,   # 默认 5
) -> List[Dict[str, Any]]:
    if not query:
        return []
    keywords = self._extract_keywords(query)
    # 多关键词命中聚合：以 email_id 为主键去重，累加命中次数
    scored: Dict[str, Dict[str, Any]] = {}
    for kw in keywords:
        for r in self.episodic_memory.search_by_keyword(kw):
            eid = r.get("email_id") or r.get("subject") or str(id(r))
            if eid in scored:
                scored[eid]["score"] += 1
            else:
                scored[eid] = {"record": r, "score": 1}
    # 按命中次数降序，其次按时间倒序
    ranked = sorted(
        scored.values(),
        key=lambda x: (x["score"], x["record"].get("timestamp", "")),
        reverse=True,
    )
    results = [item["record"] for item in ranked[:top_k]]
    return results
```

检索流程：

```
query（自然语言）
    ↓
_extract_keywords(query)
    ├── 有 LLM → chat_json 抽取 3-5 个关键词
    └── 无 LLM / 抽取失败 → 正则分词（保留长度≥2 的片段）
    ↓
对每个关键词调 episodic_memory.search_by_keyword(kw)
    ↓
多关键词命中聚合：以 email_id 为主键去重，累加命中次数
    ↓
按 (命中次数降序, 时间倒序) 排序
    ↓
取 top_k 条
```

关键设计：
- **多关键词命中聚合**：若 query 抽取出 3 个关键词，某条记录命中 2 个，则 score=2，比只命中 1 个的记录排名靠前。这比"命中任一关键词即返回"更精准。
- **主键去重**：同一邮件可能被多个关键词命中，但只计为一条，score 累加。
- **主键兜底**：`email_id` 缺失时用 `subject`，再缺失用 `id(r)`（对象 id），保证不丢数据。
- **二级排序**：命中次数相同时按时间倒序，优先返回最近的记录。

### 4.5 关键词抽取 _extract_keywords

[源码](../agents/memory/memory_manager.py#L204)

```python
def _extract_keywords(self, query: str) -> List[str]:
    if not query:
        return []
    # 优先用 LLM 抽取关键词
    if self.llm_client is not None:
        try:
            result = self.llm_client.chat_json(
                message=(
                    f"请从下面这段文本中提取 3-5 个用于检索历史邮件记录的关键词，"
                    f"返回 JSON。\n文本：{query}"
                ),
                system_prompt="你是一个关键词抽取助手，只返回 JSON。",
                schema={"keywords": "list[str]，3-5 个关键词"},
                temperature=0.1,
            )
            kws = result.get("keywords", []) if isinstance(result, dict) else []
            if kws:
                keywords = [str(k).strip() for k in kws if str(k).strip()]
                if keywords:
                    return keywords
        except Exception as e:
            logger.warning("LLM 关键词抽取失败，回退分词：%s", e)
    # 回退：简单分词
    tokens = re.split(r"[\s,，。、;；:：!！?？()（）]+", query)
    return [t for t in tokens if len(t) >= 2]
```

三层兜底：
1. **LLM 抽取**（有 llm_client）：用 `chat_json` 抽取 3-5 个关键词，`temperature=0.1` 保证稳定
2. **LLM 失败/返回空**：try/except 兜底，warning 后继续
3. **无 LLM**：正则分词（按空格和中英文标点切分），保留长度 ≥2 的片段

正则分词的标点集合覆盖中英文：`[\s,，。、;；:：!！?？()（）]+`。长度 ≥2 的过滤避免单字噪声（如"的"、"了"）。

### 4.6 build_context —— 上下文构建

[MemoryManager.build_context()](../agents/memory/memory_manager.py#L246) 输出一段纯文本提示词（含历史经验）：

```python
def build_context(self, email: Dict[str, Any]) -> str:
    email = email or {}
    subject = email.get("subject", "") or "(无主题)"
    sender = email.get("sender") or email.get("from") or "(未知)"
    # ...
    # 用 主题 + 发件人 + 摘要 作为检索 query
    query = " ".join([subject, sender, snippet])
    memories = self.get_relevant_memories(query, top_k=self.DEFAULT_TOP_K)
    # 格式化为文本
    lines = []
    lines.append("===== 当前邮件信息 =====")
    # ... 当前邮件字段
    lines.append("===== 相关历史处理经验 =====")
    # ... 历史记忆格式化
    return "\n".join(lines)
```

输出格式：

```
===== 当前邮件信息 =====
主题：项目A周报提交提醒
发件人：boss@company.com
日期：2025-08-14
摘要：请在本周五前提交项目A的周报
正文：请在本周五前提交项目A的周报...（截断到 500 字符）

===== 相关历史处理经验 =====
[1] 主题：项目周报提醒 | 发件人：boss@company.com | 类别：work | 优先级：high | 时间：2025-08-10
    摘要：提醒周五前提交周报
    行动项：周五前提交周报
```

关键点：
- 检索 query 用 subject + sender + snippet 拼接（不含 body，避免超长正文污染检索）
- 正文截断到 500 字符（`body[:500]`），超过则追加 "..."
- 历史记忆格式化时同时输出主题/发件人/类别/优先级/时间 + 摘要 + 行动项
- 无历史记忆时输出"（暂无相关历史记录）"

### 4.7 get_summary —— 系统摘要

```python
def get_summary(self) -> Dict[str, Any]:
    return {
        "working_memory": self.working_memory.get_context(),
        "episodic_stats": self.episodic_memory.get_stats(),
    }
```

供调试与监控使用，一次性返回工作记忆状态与情节记忆统计。

---

## 5. MemoryTool —— 记忆工具

源文件：[agents/memory/memory_tool.py](../agents/memory/memory_tool.py)

### 5.1 设计目标

作为 Agent 工具系统的接口，让 Agent 能通过统一的工具协议查询记忆。适配 [agents.base_agent.Tool](../agents/base_agent.py) 的工具描述规范（name / description / execute / schema）。

### 5.2 工具元信息

| 属性 | 值 |
|------|-----|
| `name` | `"memory_search"` |
| `description` | `"搜索历史邮件处理记忆，获取相关经验和上下文"` |

### 5.3 execute(query) —— 执行检索

[MemoryTool.execute()](../agents/memory/memory_tool.py#L104) 包装 `MemoryManager.get_relevant_memories`，把检索结果格式化为文本返回：

```python
def execute(self, query: str) -> str:
    if not query:
        return "查询为空，未检索到历史记忆。"
    try:
        memories = self.memory_manager.get_relevant_memories(query, top_k=5)
    except Exception as e:
        return f"记忆搜索出错：{e}"
    if not memories:
        return f"未检索到与 '{query}' 相关的历史记忆。"
    lines = [f"检索到 {len(memories)} 条相关历史记忆："]
    for i, m in enumerate(memories, 1):
        lines.append(
            f"[{i}] 主题：{m.get('subject', '')} | "
            f"发件人：{m.get('sender', '')} | ..."
        )
        if m.get("summary"):
            lines.append(f"    摘要：{m['summary']}")
        # ... 行动项
    return "\n".join(lines)
```

三种返回路径：
- 空查询 → "查询为空，未检索到历史记忆。"
- 检索异常 → "记忆搜索出错：{e}"
- 无命中 → "未检索到与 '{query}' 相关的历史记忆。"
- 有命中 → 格式化的历史记忆文本

### 5.4 get_schema() —— 工具描述

```python
def get_schema(self) -> Dict[str, Any]:
    return {
        "name": self.name,
        "description": self.description,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "查询文本，如邮件主题、关键词或发件人",
                },
            },
            "required": ["query"],
        },
    }
```

返回 JSON Schema 风格的工具描述，供 BaseAgent 工具系统注册。注意此 schema 是描述性的，BaseAgent 实际用的是 `Tool(name, description, func)` 三元组（见下一节）。

### 5.5 注册到 BaseAgent

MemoryTool 可以适配为 BaseAgent 工具系统的 `Tool` 三元组：

```python
from agents.memory import MemoryManager, MemoryTool
from agents.base_agent import Tool

manager = MemoryManager(llm_client)
tool = MemoryTool(manager)

# 注册到 BaseAgent 的工具系统
base_tool = Tool(
    name=tool.name,                    # "memory_search"
    description=tool.description,
    func=lambda query: tool.execute(query),
)
agent.add_tool(base_tool)
```

这样 LLM 在推理过程中可以通过"调用 memory_search 工具"主动查询历史记忆，而不是被动等待上下文注入。

---

## 6. 向量检索基础设施

虽然当前记忆检索走关键词匹配，但项目已预留了向量检索基础设施，作为未来语义检索的扩展点。

### 6.1 EmbeddingClient

源文件：[external/embedding_client.py](../external/embedding_client.py)

封装阿里百炼（DashScope）的 text-embedding API。由于阿里百炼兼容 OpenAI API 格式，统一用 openai SDK 调用 embeddings 接口，只需切换 `base_url` / `api_key` / `model` 三个参数。

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| 模型 | `text-embedding-v3` | 阿里百炼通用文本向量模型 |
| 维度 | 1024 | 与 VectorStore.DEFAULT_DIM 一致 |
| 批量大小 | 10 | 每次请求最多 10 个文本 |
| 重试次数 | 3 | 失败自动重试，指数退避 |

核心方法：
- `embed_one(text)` → 单文本转向量（List[float]，长度 1024）
- `embed(texts)` → 批量转向量（List[List[float]]）

### 6.2 VectorStore

源文件：[external/vector_store.py](../external/vector_store.py)

轻量向量数据库，不依赖外部向量数据库（FAISS / Milvus / Chroma），仅用 JSON 文件 + numpy 实现邮件向量的持久化存储与余弦相似度检索，满足中小规模邮件检索需求。

存储结构（`data/vector_store.json`）：

```json
{
  "vectors":  [[...], [...], ...],
  "metadata": [{"id":"", "subject":"", "sender":"", "date":"", "snippet":"", "body":""}, ...],
  "dim": 1024
}
```

核心方法：

| 方法 | 作用 |
|------|------|
| `add(id, metadata, vector)` | 追加一条向量记录 |
| `search(query_vector, top_k)` | 余弦相似度检索，返回 top_k 条 |
| `get(id)` / `count()` / `clear()` | 辅助方法 |

检索优化：
- 余弦相似度用 numpy 矩阵运算加速
- `argpartition` 找 top_k，避免全量排序
- 写加锁、读快照（与 EpisodicMemory 一致）

### 6.3 与记忆系统的集成路径

当前 MemoryManager.get_relevant_memories 走关键词匹配。未来若要接入向量检索：

```
现状：query → 关键词抽取 → EpisodicMemory.search_by_keyword → 聚合排序
未来：query → EmbeddingClient.embed_one → VectorStore.search → 融合排序
```

集成方式：
1. 在 MemoryManager 初始化时注入 `vector_store` 和 `embedding_client`
2. 在 `get_relevant_memories` 里增加向量检索分支
3. 关键词检索与向量检索结果做融合排序（如 RRF - Reciprocal Rank Fusion）

MemoryManager 的松耦合设计（llm_client 可选）已经为这种扩展预留了模式。

---

## 7. 数据流与典型场景

### 7.1 处理一封新邮件的完整流程

```
用户触发邮件处理
    ↓
MemoryManager.start_session(email)        → WorkingMemory.current_email = email
    ↓
ContextBuilder.build(email, history=[])   → 内部调 get_relevant_memories
    ↓                                       → 检索到相关历史记忆
Agent 用上下文处理邮件                      → 期间可通过 MemoryTool 主动查询
    ↓
MemoryManager.record_result(result)       → WorkingMemory.processing_history.append
                                          → EpisodicMemory.store + save（持久化）
    ↓
MemoryManager.end_session()              → WorkingMemory.clear（情节记忆保留）
```

### 7.2 跨会话累积经验

```
会话 1：处理"项目周报提醒"邮件 → 记录到 episodic_memory.json
会话 2：处理"项目A周报提交"邮件
        → build_context 检索 query="项目A周报提交 boss@company.com ..."
        → 关键词抽取：["项目A", "周报", "boss@company.com"]
        → 命中会话 1 的记录（subject 含"周报"，sender 含"boss"）
        → 上下文注入历史经验 → Agent 用历史经验提升处理质量
        → 处理结果再记录到 episodic_memory.json
会话 3：... 继续累积
```

### 7.3 Agent 主动查询记忆

```
Agent 推理过程中需要参考历史
    ↓
LLM 输出：调用 memory_search 工具，query="上周的周报处理"
    ↓
BaseAgent 工具系统执行 Tool.func("上周的周报处理")
    ↓
MemoryTool.execute("上周的周报处理")
    ↓
MemoryManager.get_relevant_memories("上周的周报处理")
    ↓
LLM 抽取关键词：["上周", "周报"]
    ↓
EpisodicMemory.search_by_keyword("上周") + search_by_keyword("周报")
    ↓
聚合排序 → 返回 top 5 条历史记忆
    ↓
格式化为文本返回给 LLM → LLM 继续推理
```

---

## 8. 线程安全与持久化

### 8.1 线程安全策略

| 组件 | 加锁策略 | 理由 |
|------|----------|------|
| WorkingMemory | 无锁 | 单会话单线程，无需加锁 |
| EpisodicMemory | 写加锁、读快照 | 持久化存储，多线程可能并发写 |
| VectorStore | 写加锁、读快照 | 同 EpisodicMemory |
| MemoryManager | 依赖下层 | 自身无状态，线程安全由下层保证 |

EpisodicMemory 的写加锁、读快照设计：
- 写操作（store/save/load/clear）持有 `self._lock`
- 读操作（retrieve/search_*/get_recent/get_stats/count）先 `list(self._records)` 拷贝快照，释放锁后在快照上遍历
- 读不阻塞写，写不阻塞读，但读可能看到稍旧的数据（最终一致）

### 8.2 持久化策略

| 组件 | 存储路径 | 格式 | 触发时机 |
|------|----------|------|----------|
| EpisodicMemory | `data/episodic_memory.json` | JSON（ensure_ascii=False, indent=2） | `record_result` 后自动 `save()` |
| VectorStore | `data/vector_store.json` | JSON + numpy | `add/remove/clear` 后自动 `save()` |

EpisodicMemory 的 `save()`：

```python
def save(self) -> None:
    with self._lock:
        data = {"records": list(self._records)}
    try:
        store_dir = os.path.dirname(self.store_path)
        if store_dir:
            os.makedirs(store_dir, exist_ok=True)   # 自动建目录
        with open(self.store_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("保存情节记忆失败：%s", e)
        raise   # 向上抛，由调用方决定是否容忍
```

`load()` 在文件不存在时静默跳过（`self._records = []`），不抛错，保证首次启动正常。

---

## 9. 测试覆盖

### 9.1 WorkingMemory 测试

源文件：[agents/memory/working_memory.py](../agents/memory/working_memory.py#L177)（命令行自测）

| 场景 | 验证点 |
|------|--------|
| 设置当前邮件 | `current_email` 正确 |
| 添加历史（超过 context_window） | `history_count=5`，`recent_history` 只有 3 条 |
| 序列化往返 | `context_window` / `processing_history` / `current_email` 一致 |
| 清空 | `current_email=None`，`processing_history=[]` |

### 9.2 EpisodicMemory 测试

源文件：[agents/memory/episodic_memory.py](../agents/memory/episodic_memory.py#L445)

| 场景 | 验证点 |
|------|--------|
| store | 兼容嵌套结构（classification/summary/actions 子字典） |
| retrieve | 按时间倒序、limit 截断 |
| search_by_keyword | "周报" 命中 1 条 |
| search_by_sender | "company.com" 子串匹配命中 |
| get_recent(7) | 7 天内记录命中 |
| get_stats | total / by_category / unique_senders 正确 |
| save/load | 持久化往返一致 |
| clear | 内存 + 文件都清空 |

### 9.3 MemoryManager 测试

源文件：[agents/memory/memory_manager.py](../agents/memory/memory_manager.py#L343)（不依赖 LLM）

| 场景 | 验证点 |
|------|--------|
| 预置历史记忆 | store 两条历史 |
| start_session | 工作记忆有当前邮件 |
| build_context | 上下文含"周报"（检索到相关历史） |
| get_relevant_memories | "周报 boss" 命中 ≥1 条 |
| record_result | 工作记忆 history_count=1，情节记忆 total ≥3 |
| get_summary | episodic_stats.total 正确 |
| end_session | 工作记忆清空，current_email=None |

### 9.4 MemoryTool 测试

源文件：[agents/memory/memory_tool.py](../agents/memory/memory_tool.py#L193)（不依赖 LLM）

| 场景 | 验证点 |
|------|--------|
| 元信息 | name="memory_search" |
| schema | 含 query 参数定义 |
| execute("周报") | 命中，结果含"周报" |
| execute("不存在的关键词xyz") | 返回"未检索到" |
| execute("") | 返回"查询为空" |

测试用例全部支持无 LLM 运行（用临时目录隔离存储文件），保证 CI 环境无外部依赖即可跑通。

---

## 10. 关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 记忆架构 | 双层（Working + Episodic） | 短期/长期分工明确，会话级与跨会话需求分离 |
| WorkingMemory 存储 | 内存态，不持久化 | 会话级生命周期，持久化无意义且浪费 IO |
| EpisodicMemory 存储 | JSON 文件 | 零第三方依赖，中小规模足够，便于调试查看 |
| 检索方式 | 关键词匹配 + 命中次数聚合 | 无需向量化开销，LLM 抽取关键词提升质量 |
| 关键词抽取 | LLM 优先 + 分词兜底 | 有 LLM 时质量高，无 LLM 时仍可用 |
| 多关键词聚合 | email_id 去重 + score 累加 | 比布尔或/与更精准，命中越多越相关 |
| 二级排序 | 命中次数降序 + 时间倒序 | 同分时优先近期记录 |
| LLM 注入 | 可选 | 松耦合，允许无 LLM 轻量场景 |
| 线程安全 | 写加锁、读快照 | 读不阻塞写，最终一致 |
| 字段兼容 | dict/str/list 多形态 | 容忍上游 Agent 输出结构演进 |
| 工具适配 | MemoryTool + get_schema | 平滑接入 BaseAgent 工具系统 |
| 向量检索预留 | EmbeddingClient + VectorStore | 作为语义检索扩展点，未来可融合关键词与向量 |

---

## 11. 扩展点

### 11.1 接入向量语义检索

当前关键词匹配对同义词、近义词无能为力（如"周报" vs "工作汇报"）。接入向量检索的步骤：

1. 在 `MemoryManager.__init__` 增加可选参数 `vector_store` 和 `embedding_client`
2. 在 `record_result` 时同步写入 VectorStore：`vector_store.add(email_id, metadata, embedding_client.embed_one(text))`
3. 在 `get_relevant_memories` 增加向量检索分支：`embedding_client.embed_one(query)` → `vector_store.search(top_k)`
4. 关键词检索与向量检索结果做融合排序（如 RRF）

MemoryManager 的松耦合设计（llm_client 可选）已经为这种扩展预留了模式。

### 11.2 记忆淘汰策略

当前 EpisodicMemory 无上限（由磁盘决定）。若记录数膨胀，可增加淘汰策略：
- 按时间淘汰：保留最近 N 天
- 按访问频率淘汰：保留高频被检索命中的记录
- 按容量淘汰：保留最近 N 条

可在 `EpisodicMemory` 增加 `evict(policy, params)` 方法，在 `save()` 后自动调用。

### 11.3 记忆权重衰减

当前命中次数聚合是简单累加。可引入时间衰减权重：

```python
score = sum(1 for kw in keywords if kw in record)
        * math.exp(-days_old / 30)   # 30 天半衰期
```

让近期记录权重更高，符合"最近经验更相关"的直觉。

### 11.4 多用户记忆隔离

当前 EpisodicMemory 是全局共享的。若要支持多用户，可：
- 在 `store_path` 中加入 user_id：`data/episodic_memory_{user_id}.json`
- 或迁移到 SQLite（参考 [DraftService](../backend/services/draft_service.py) 的 SQLite 改造），按 user_id 建索引

### 11.5 记忆可视化

`get_summary()` 已返回工作记忆状态与情节记忆统计。可扩展一个 `/memory/stats` API 端点，前端展示记忆系统的健康状况（总记录数、类别分布、最近活跃度等）。

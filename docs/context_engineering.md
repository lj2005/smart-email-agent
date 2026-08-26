# 上下文工程设计文档

> **项目**：智能邮件 Agent（smart-email-agent）
> **模块**：[agents/context](../agents/context)
> **核心思想**：把"喂给 LLM 的上下文"从散落在各 Agent 中的拼接逻辑中抽离，统一由 ContextBuilder 组装，通过 ContextConfig 控制裁剪粒度，通过 ContextPacket 承载结构化数据，按 token_budget 做硬截断，避免上下文爆炸与 token 浪费。
> **设计原则**：上下文是结构化的，而非一段自由文本；裁剪决策外置到配置，不在构建逻辑里硬编码常量；超长文本必须按预算截断并保留可读性。

---

## 1. 模块总览

### 1.1 设计动机

在没有上下文工程之前，每个 Agent（分类器/摘要器/行动项提取器/起草器）各自做这些事：
- 拼装当前邮件字段（主题/发件人/正文/摘要）
- 决定是否带历史处理记录、带几条
- 决定是否带相关记忆
- 估算 token、担心超出模型上下文窗口

这导致大量重复代码，且裁剪策略分散、难以统一调整。`agents/context` 模块正是为解决此问题而生：

| 痛点 | 解决方式 |
|------|----------|
| 上下文拼接逻辑分散 | 统一到 [ContextBuilder.build()](../agents/context/context_builder.py) |
| 裁剪常量硬编码 | 抽离到 [ContextConfig](../agents/context/context_config.py) dataclass |
| Agent 之间传递结构混乱 | 用 [ContextPacket](../agents/context/context_packet.py) 结构化承载 |
| 超长正文撑爆上下文 | 按 `token_budget` 做硬截断 + 邮件字段裁剪 |
| 与记忆系统耦合 | 通过 `memory_manager` 可选注入，解耦 |

### 1.2 模块组成

[agents/context/__init__.py](../agents/context/__init__.py) 聚合导出三个核心类：

| 类 | 文件 | 职责 |
|----|------|------|
| `ContextConfig` | [context_config.py](../agents/context/context_config.py) | 上下文构建配置（可调参数） |
| `ContextPacket` | [context_packet.py](../agents/context/context_packet.py) | 上下文数据包（结构化承载） |
| `ContextBuilder` | [context_builder.py](../agents/context/context_builder.py) | 上下文构建器（组装逻辑） |

典型调用链：

```
ContextConfig（参数）  ─┐
                       ├─→ ContextBuilder.build(email, history)
MemoryManager（可选） ─┘            │
                                   ▼
                            ContextPacket（结构化包）
                                   │
                                   ├─→ to_prompt()    → 喂给 LLM 的纯文本
                                   ├─→ estimate_tokens() → token 估算
                                   └─→ to_dict()/from_dict() → 序列化
```

---

## 2. ContextConfig —— 上下文构建配置

### 2.1 设计目标

源文件：[agents/context/context_config.py](../agents/context/context_config.py)

`ContextConfig` 是一个 `@dataclass`，集中描述 ContextBuilder 在构建上下文包时的所有可调参数，避免在构建逻辑中硬编码常量，方便从外部（配置文件、API 请求）注入。

### 2.2 字段定义

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `max_history_items` | int | 5 | 历史处理记录最大条数 |
| `max_memory_items` | int | 3 | 相关记忆最大条数 |
| `include_email_body` | bool | False | 是否包含完整邮件正文（默认裁剪以省 token） |
| `include_summary` | bool | True | 是否在历史/记忆中包含摘要字段 |
| `include_actions` | bool | True | 是否在历史/记忆中包含行动项字段 |
| `token_budget` | int | 2000 | 上下文 token 预算（用于截断超长文本） |
| `system_prompt_template` | str | "" | 系统提示词模板（支持 `{subject}` / `{sender}` 占位符） |

字段选择的设计考量：
- `include_email_body=False` 是默认值，因为完整正文动辄数千 token，绝大多数 Agent 只需要主题+发件人+摘要片段（snippet）即可完成任务，只有起草器这种需要参照原文的 Agent 才会显式打开。
- `include_summary` / `include_actions` 独立开关，因为分类器只需类别、摘要器不需要历史摘要（避免自引用），只有起草器/编排器需要完整历史。
- `system_prompt_template` 允许为空，空时回退到 [ContextBuilder 内置默认模板](#53-默认系统提示词模板)。

### 2.3 序列化与反序列化

`to_dict()` 直接用 `dataclasses.asdict` 转字典；`from_dict(data)` 则做了两件容错：

```python
@classmethod
def from_dict(cls, data: Dict[str, Any]) -> "ContextConfig":
    data = data or {}
    # 只取已知字段，避免传入未知字段报错
    known = {
        k: data[k] for k in cls.__dataclass_fields__
        if k in data
    }
    return cls(**known)
```

容错点：
- `data=None` 或 `{}` → 使用全部默认值
- `data` 含未知字段 → 静默忽略，不抛错
- `data` 仅含部分字段 → 缺失字段用 dataclass 默认值补齐

这套容错让 ContextConfig 能安全地从外部配置文件（YAML/JSON）或 API 请求体中加载，即使字段不完整也能工作。

### 2.4 自测入口

文件末尾的 `if __name__ == "__main__"` 提供命令行自测，覆盖默认值、自定义配置、序列化往返、部分字段反序列化、None 反序列化五个场景：

```bash
cd smart_email_agent
python agents/context/context_config.py
```

---

## 3. ContextPacket —— 上下文数据包

### 3.1 设计目标

源文件：[agents/context/context_packet.py](../agents/context/context_packet.py)

`ContextPacket` 是一个 `@dataclass`，封装一次 Agent 调用所需的完整上下文。它与 [MemoryManager.build_context()](../agents/memory/memory_manager.py) 的关系是：

- `MemoryManager.build_context()` 输出一段纯文本提示词（含历史经验）
- `ContextPacket` 进一步结构化，拆分为 `system_prompt` / `user_prompt` 等字段，并支持 `to_prompt()` 一键打包

### 3.2 字段定义

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `email` | Dict | {} | 当前邮件字典（可能已被裁剪） |
| `history` | List[Dict] | [] | 历史处理记录列表 |
| `memories` | List[Dict] | [] | 相关记忆列表 |
| `system_prompt` | str | "" | 系统提示词（定义 Agent 角色） |
| `user_prompt` | str | "" | 用户提示词（任务描述 + 数据） |
| `metadata` | Dict | {} | 额外元数据（如 token 估算、来源标识、config 快照） |

### 3.3 to_prompt() —— 打包成完整提示词

[ContextPacket.to_prompt()](../agents/context/context_packet.py#L78) 把结构化数据打包成 LLM 可直接消费的纯文本，输出三段式结构：

```
[SYSTEM]
{system_prompt}

[USER]
{user_prompt}

[CONTEXT]
- 邮件：{email_json}
- 历史记录：{history_json}
- 相关记忆：{memories_json}
```

关键细节：
- 用 `[SYSTEM]` / `[USER]` / `[CONTEXT]` 三段标记，便于 LLM 区分角色与附件。
- 邮件/历史/记忆用 `json.dumps(ensure_ascii=False, default=str)` 序列化，中文不转义、非字符串类型兜底转 str。
- 空字段不附加段：`email` 为空就不输出 `[CONTEXT]` 里的邮件行；三段都空时返回空字符串。
- 段与段之间用 `\n\n` 分隔，保证可读性。

### 3.4 estimate_tokens() —— Token 估算

[ContextPacket.estimate_tokens()](../agents/context/context_packet.py#L134) 提供粗略的 token 估算：

```python
def estimate_tokens(self) -> int:
    text = self.to_prompt()
    # 中文+英文混合场景下，字符数/3 是一个较保守的下界估算
    est = max(1, len(text) // 3)
    return est
```

策略考量：
- 中文约 1 字符 ≈ 1 token，英文约 3 字符 ≈ 1 token。
- 这里取折中的 `字符数 // 3` 作为保守下界估算。
- `max(1, ...)` 保证空包也返回 ≥1，避免下游除零。
- 注释明确说明这是"下界"，实际消耗可能更高，因此 [ContextBuilder._truncate_to_budget()](#62-按预算截断) 会留出余量。

### 3.5 序列化与容错

`to_dict()` 用 `asdict`；`from_dict(data)` 对每个字段做 `data.get(...) or 默认值`，因此：
- `None` / `{}` → 空包
- 部分字段缺失 → 用字段默认值补齐
- 列表/字典字段用 `list(...) or []` / `dict(...) or {}` 兜底，避免 None 污染

`__repr__` 输出示例：`ContextPacket(email_subject='项目周报提醒', history=2, memories=1, tokens~=156)`。

### 3.6 自测入口

`if __name__ == "__main__"` 覆盖：构造、to_prompt 输出校验、estimate_tokens、空包、序列化往返、from_dict 容错六个场景。

---

## 4. ContextBuilder —— 上下文构建器

### 4.1 设计目标

源文件：[agents/context/context_builder.py](../agents/context/context_builder.py)

`ContextBuilder` 根据配置将"邮件 + 历史 + 相关记忆"组装成 `ContextPacket`，供 Agent 在执行时使用。它与 [MemoryManager.build_context()](../agents/memory/memory_manager.py#L246) 的关系：

- `MemoryManager.build_context` 返回一段纯文本提示词（含历史经验）
- `ContextBuilder` 进一步结构化：拆分为 `system_prompt` / `user_prompt`，并按 `token_budget` 做截断，输出 `ContextPacket`

### 4.2 初始化

```python
def __init__(
    self,
    config: Optional[ContextConfig] = None,
    memory_manager: Optional[Any] = None,
):
    self.config = config or ContextConfig()
    self.memory_manager = memory_manager
```

两个参数都可选：
- `config=None` → 用默认 `ContextConfig()`
- `memory_manager=None` → 跳过记忆检索步骤（仍可构建上下文，只是不带相关记忆）

### 4.3 build() —— 五步构建流程

[ContextBuilder.build()](../agents/context/context_builder.py#L108) 是核心入口，五步流程如下：

```
Step 1: 截取历史记录          → history[-max_history_items:]
Step 2: 检索相关记忆（可选）   → memory_manager.get_relevant_memories(query)
Step 3: 裁剪邮件字段          → _prune_email(email)
Step 4: 生成提示词             → _build_system_prompt() + _build_user_prompt()
Step 5: 按 token_budget 截断   → _truncate_to_budget(user_prompt)
        ↓
        组装成 ContextPacket（含 metadata 快照）
```

每一步的细节：

#### Step 1：截取历史记录

```python
max_hist = self.config.max_history_items
if max_hist > 0 and len(history) > max_hist:
    history = history[-max_hist:]   # 保留最近 N 条
```

保留最近的 N 条（`[-N:]`），因为最近的处理记录对当前邮件处理参考价值最高。`max_hist=0` 表示不限制。

#### Step 2：检索相关记忆（可选）

仅当 `memory_manager is not None` 时执行：

```python
query = self._build_query(email)   # subject + sender + snippet 拼接
all_memories = self.memory_manager.get_relevant_memories(
    query, top_k=self.config.max_memory_items
)
memories = list(all_memories)[: self.config.max_memory_items]
```

- 检索 query 用 `_build_query()` 生成：主题 + 发件人 + 摘要片段拼接。
- `top_k` 和最终截取都用 `max_memory_items`，双重保险。
- 检索失败时 try/except 兜底，`memories=[]`，不阻断上下文构建。

#### Step 3：裁剪邮件字段

`_prune_email(email)` 根据 `include_email_body` 决定是否保留 body：

```python
def _prune_email(self, email: Dict[str, Any]) -> Dict[str, Any]:
    pruned = dict(email)   # 副本，不修改原 dict
    if not self.config.include_email_body:
        pruned.pop("body", None)   # 默认裁掉正文，保留 snippet
    return pruned
```

关键点：
- 返回 dict 副本，不修改传入的原邮件字典（避免副作用）。
- 只裁 `body`，保留 `snippet`（摘要片段），因为 snippet 短小且信息密度高。

#### Step 4：生成提示词

分别调用 `_build_system_prompt()` 和 `_build_user_prompt()`，详见下一节。

#### Step 5：按 token_budget 截断

对 `user_prompt` 调用 `_truncate_to_budget()`，详见 [第 6.2 节](#62-按预算截断)。

### 4.4 metadata 快照

最终组装时，`metadata` 里写入 config 快照与计数：

```python
packet = ContextPacket(
    email=pruned_email,
    history=history,
    memories=memories,
    system_prompt=system_prompt,
    user_prompt=user_prompt,
    metadata={
        "config": self.config.to_dict(),
        "history_count": len(history),
        "memory_count": len(memories),
    },
)
```

下游可以通过 `packet.metadata["config"]` 反查构建时用的配置，便于调试与回溯。

---

## 5. 提示词生成

### 5.1 _build_system_prompt() —— 系统提示词

[源码](../agents/context/context_builder.py#L179)

```python
def _build_system_prompt(self, email: Dict[str, Any]) -> str:
    template = (
        self.config.system_prompt_template
        or DEFAULT_SYSTEM_PROMPT_TEMPLATE
    )
    subject = email.get("subject", "") or "(无主题)"
    sender = email.get("from") or email.get("sender") or "(未知)"
    try:
        return template.format(subject=subject, sender=sender)
    except (KeyError, IndexError):
        return template
```

优先级：
1. `ContextConfig.system_prompt_template`（若非空）
2. `DEFAULT_SYSTEM_PROMPT_TEMPLATE`（内置默认）

模板支持 `{subject}` / `{sender}` 占位符。模板里若出现未知占位符（如 `{foo}`），`str.format` 会抛 `KeyError`，这里 catch 后直接返回原模板字符串，避免崩溃。

发件人字段兼容两种命名：`from`（Gmail 原始字段名）和 `sender`（规范化字段名）。

### 5.3 默认系统提示词模板

[源码](../agents/context/context_builder.py#L56)

```python
DEFAULT_SYSTEM_PROMPT_TEMPLATE = (
    "你是一个智能邮件助手，请根据提供的邮件信息、历史处理记录和相关记忆，"
    "完成用户指定的任务（如分类、摘要、行动项提取、起草回复等）。"
    "当前邮件主题：{subject}，发件人：{sender}。"
)
```

这个模板是通用模板，适用于所有四个 Agent。每个 Agent 也可以通过传入自定义 `ContextConfig(system_prompt_template=...)` 来覆盖，注入角色专属的系统提示词。

### 5.4 _build_user_prompt() —— 用户提示词

[源码](../agents/context/context_builder.py#L207)

用户提示词按以下顺序组织：

```
===== 当前邮件 =====
主题：{subject}
发件人：{from/sender}
日期：{date}                      # 仅当 date 存在
摘要片段：{snippet}               # 仅当 snippet 存在
正文：{body}                      # 仅当 include_email_body=True 且 body 存在

===== 历史处理记录 =====
[1] id=h1 | 主题=上周周报 | 类别=work | 摘要=... | 行动项=...
[2] ...

===== 相关记忆 =====
[1] 主题=... | 发件人=... | 类别=... | 优先级=... | 时间=...
[2] ...

请基于以上信息完成邮件处理任务。
```

关键点：
- 历史记录与记忆的格式化都受 `include_summary` / `include_actions` 控制，分类器/摘要器可关闭这两个开关以省 token。
- `_format_history()` / `_format_memory()` 用 `" | "` 分隔字段，便于 LLM 解析。
- 摘要与行动项字段兼容 dict / str / list 三种形态（见下一节）。

### 5.5 字段提取的兼容性处理

由于上游 Agent 的输出结构存在历史变迁（EmailOrchestrator 输出的是子字典，扁平结构也有），`_extract_summary_text()` 和 `_extract_actions_text()` 做了多形态兼容：

#### _extract_summary_text(summary)

| 输入形态 | 提取路径 |
|----------|----------|
| `None` / 空值 | 返回 "" |
| `dict` | `summary.get("text") or .get("summary") or .get("content")` |
| `str` | 直接返回 |

#### _extract_actions_text(actions)

| 输入形态 | 提取路径 |
|----------|----------|
| `None` / 空值 | 返回 "" |
| `dict` | `actions.get("items") or .get("actions") or .get("action_items")` |
| `list` | 直接作为 items |

items 列表中每项若是 dict，则取 `description / action / text`；若是 str 直接拼接。多条用 `"; "` 分隔。

这种宽容设计让 ContextBuilder 能稳定消费不同版本的 Agent 输出，不会因字段名差异崩溃。

---

## 6. Token 预算与截断

### 6.1 估算策略

[ContextPacket.estimate_tokens()](../agents/context/context_packet.py#L134) 用 `len(text) // 3` 作为保守下界估算。这是中英文混合场景的折中：

| 语言 | 大致比例 | token/字符 |
|------|----------|------------|
| 中文 | 1 字符 ≈ 1 token | 1.0 |
| 英文 | 3 字符 ≈ 1 token | 0.33 |
| 混合（取折中） | — | 0.33（保守下界） |

注释里明确说明这是"较保守的下界估算"，因此截断时会留余量（见下）。

### 6.2 按预算截断

[_truncate_to_budget()](../agents/context/context_builder.py#L263) 只对 `user_prompt` 截断（`system_prompt` 通常很短，不截）：

```python
def _truncate_to_budget(self, text: str) -> str:
    if not text:
        return ""
    budget = self.config.token_budget
    if budget <= 0:
        return text            # budget<=0 表示不限制
    max_chars = budget * 3    # token -> 字符数近似
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    return truncated + "\n...(已截断)"
```

截断策略：
- `budget <= 0` → 不限制（直接返回原文）
- 否则 `max_chars = budget * 3`（与估算策略对齐）
- 超长则截断到 `max_chars` 字符，并追加 `"...(已截断)"` 标记
- 截断时打 `logger.info` 记录原始长度与截断后长度，便于追踪

截断只发生在 `user_prompt` 上，因为 `system_prompt` 由模板生成、长度可控；邮件字段已在 Step 3 裁剪过 body；历史和记忆条数已在 Step 1/2 截断过。`_truncate_to_budget` 是最后一道兜底，防止极端长邮件（如 50KB 正文 + `include_email_body=True`）撑爆上下文。

### 6.3 多层裁剪的协作

整个上下文构建是一个"逐层收紧"的过程，每一层都在减少 token：

| 层次 | 机制 | 触发条件 | 效果 |
|------|------|----------|------|
| L1：历史截取 | `history[-max_history_items:]` | 历史超过 N 条 | 砍掉老历史 |
| L2：记忆截取 | `memories[:max_memory_items]` | 记忆超过 N 条 | 砍掉低相关记忆 |
| L3：邮件裁剪 | `_prune_email` | `include_email_body=False` | 移除 body |
| L4：字段裁剪 | `_format_history/memory` | `include_summary/actions=False` | 移除摘要/行动项 |
| L5：硬截断 | `_truncate_to_budget` | user_prompt 超长 | 截断到 budget*3 字符 |

这种分层设计让 Agent 可以按需选择裁剪强度：
- 分类器：`include_email_body=False, include_summary=False, include_actions=False` → 最省 token
- 摘要器：同上，但需要 `snippet`
- 起草器：`include_email_body=True, include_summary=True, include_actions=True` → 完整上下文

---

## 7. 与记忆系统的集成

### 7.1 松耦合设计

`ContextBuilder` 通过构造函数注入 `memory_manager`，但它是可选的：

```python
builder_without_memory = ContextBuilder()               # 不带记忆
builder_with_memory = ContextBuilder(
    config=ContextConfig(max_memory_items=5),
    memory_manager=MemoryManager(llm_client),
)
```

不传入 `memory_manager` 时，Step 2 直接跳过，`memories=[]`。这让 ContextBuilder 可以独立测试，也允许在无 LLM/无持久化记忆的轻量场景下工作。

### 7.2 检索 query 的构造

[_build_query(email)](../agents/context/context_builder.py#L294) 用三个字段拼接作为记忆检索 query：

```python
@staticmethod
def _build_query(email: Dict[str, Any]) -> str:
    parts = [
        str(email.get("subject", "") or ""),
        str(email.get("from") or email.get("sender") or ""),
        str(email.get("snippet", "") or ""),
    ]
    return " ".join(p for p in parts if p)
```

这三个字段信息密度高、噪声小，适合作为检索 query。注意 query 不含 `body`，避免超长正文污染检索。

### 7.3 与 MemoryManager.build_context 的分工

两者都产出"含历史经验的上下文"，但定位不同：

| 维度 | MemoryManager.build_context | ContextBuilder.build |
|------|------------------------------|----------------------|
| 输出 | 纯文本字符串 | ContextPacket 结构化包 |
| 提示词 | 单段文本 | system_prompt + user_prompt 分离 |
| 截断 | body 截断到 500 字符 | 按 token_budget 硬截断 |
| 邮件字段 | 保留 body（截断到 500） | 可配置是否保留 body |
| 历史/记忆条数 | 固定 DEFAULT_TOP_K=5 | 由 ContextConfig 控制 |
| 配置驱动 | 否 | 是 |

实际架构中，ContextBuilder 是更上层的抽象，MemoryManager 是它可选的记忆数据源。Agent 应优先使用 ContextBuilder，仅在需要纯文本上下文时才直接调 MemoryManager.build_context。

---

## 8. 使用示例

### 8.1 最简用法（默认配置）

```python
from agents.context import ContextBuilder

builder = ContextBuilder()
packet = builder.build(
    email={
        "id": "e1",
        "subject": "项目周报提交提醒",
        "from": "boss@company.com",
        "date": "2025-08-14",
        "body": "请在本周五前提交项目A的周报。" * 50,  # 超长正文
        "snippet": "请在本周五前提交项目A的周报",
    },
    history=[
        {"email_id": "h1", "subject": "上周周报", "category": "work"},
    ],
)
print(packet.to_prompt())
print(f"估算 token：{packet.estimate_tokens()}")
```

默认配置下，body 会被裁剪，只保留 snippet。

### 8.2 起草器配置（完整上下文）

```python
from agents.context import ContextBuilder, ContextConfig

builder = ContextBuilder(ContextConfig(
    include_email_body=True,      # 起草需要参照原文
    include_summary=True,
    include_actions=True,
    max_history_items=10,        # 多带历史，保持回复语气一致
    max_memory_items=5,          # 多带相关记忆
    token_budget=4000,           # 起草器预算更大
))
```

### 8.3 分类器配置（最省 token）

```python
builder = ContextBuilder(ContextConfig(
    include_email_body=False,    # 分类只需主题+发件人+snippet
    include_summary=False,       # 不需要历史摘要
    include_actions=False,       # 不需要历史行动项
    max_history_items=3,
    max_memory_items=2,
    token_budget=800,
))
```

### 8.4 搭配记忆系统

```python
from agents.context import ContextBuilder, ContextConfig
from agents.memory import MemoryManager

mm = MemoryManager(llm_client)
builder = ContextBuilder(
    config=ContextConfig(max_memory_items=3),
    memory_manager=mm,
)
packet = builder.build(email, history=[])
# packet.memories 里会有检索到的相关历史记忆
```

### 8.5 自定义系统提示词

```python
builder = ContextBuilder(ContextConfig(
    system_prompt_template="你是邮件分类器。当前邮件主题：{subject}，发件人：{sender}。",
))
packet = builder.build(email)
print(packet.system_prompt)
# → 你是邮件分类器。当前邮件主题：项目周报，发件人：boss@company.com。
```

---

## 9. 测试覆盖

源文件：[tests/test_context.py](../tests/test_context.py)

### 9.1 ContextConfig 测试

| 测试用例 | 验证点 |
|----------|--------|
| `test_config_defaults` | 默认值（history=5, memory=3, body=False, summary=True, actions=True, budget=2000）；to_dict 返回字典；from_dict 往返一致；from_dict 容错部分字段/None |

### 9.2 ContextPacket 测试

| 测试用例 | 验证点 |
|----------|--------|
| `test_packet_construction` | 构造后字段正确 |
| `test_packet_to_prompt` | to_prompt 含 [SYSTEM]/[USER]/[CONTEXT] 三段标记 |
| `test_packet_estimate_tokens` | 估算值 > 0；空包 ≥ 1 |
| `test_packet_serialization` | to_dict/from_dict 往返一致；from_dict(None) 容错 |

### 9.3 ContextBuilder 测试

| 测试用例 | 验证点 |
|----------|--------|
| `test_builder_default` | 默认配置：body 被裁剪、history 全保留、system_prompt 非空、user_prompt 含主题 |
| `test_builder_include_body` | `include_email_body=True` 时 body 保留 |
| `test_builder_history_truncate` | `max_history_items=1` 时只保留最近一条 |
| `test_builder_token_budget_truncate` | `token_budget=50` 时 user_prompt 长度 ≤ 50*3 + 20 |
| `test_builder_custom_template` | 自定义模板 `{subject}` 占位符被正确填充 |
| `test_builder_with_memory_manager` | 搭配 MemoryManager（不依赖 LLM），检索到相关记忆 |

测试用例覆盖了正常路径、边界条件（空包/None/超长正文）、配置组合（含/不含 body、含/不含摘要）、与记忆系统集成等场景。

---

## 10. 关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 配置载体 | `@dataclass` 而非普通 dict | 类型安全、默认值清晰、支持 `asdict` 序列化 |
| 数据包载体 | `@dataclass` | 同上，且字段语义明确 |
| 提示词格式 | `[SYSTEM]/[USER]/[CONTEXT]` 三段 | 便于 LLM 区分角色与附件，兼容无 system role 的模型 |
| Token 估算 | `字符数 // 3` | 中英文混合的保守下界，实现简单、无额外依赖 |
| 截断策略 | 只截 `user_prompt` | system_prompt 由模板生成、长度可控；其余字段已逐层裁剪 |
| 邮件裁剪 | 默认裁 body 保 snippet | body 动辄数千 token，snippet 信息密度高 |
| 记忆集成 | 可选注入 `memory_manager` | 松耦合，允许无记忆场景独立工作 |
| 字段兼容 | dict/str/list 多形态 | 容忍上游 Agent 输出结构的演进，不因字段名差异崩溃 |
| 序列化容错 | 未知字段静默忽略、缺失用默认值 | 安全从外部配置/API 加载，即使字段不完整也能工作 |

---

## 11. 扩展点

### 11.1 自定义系统提示词

每个 Agent 可通过 `ContextConfig.system_prompt_template` 注入角色专属的提示词，例如：
- 分类器：`"你是邮件分类器，只输出 JSON：{category, confidence}。当前邮件：{subject} - {sender}"`
- 摘要器：`"你是邮件摘要器，输出 100 字以内的中文摘要。当前邮件主题：{subject}"`

### 11.2 自定义记忆检索 query

当前 `_build_query()` 固定用 subject+sender+snippet。若需要更复杂的 query（如加入 body 关键句），可继承 `ContextBuilder` 覆写 `_build_query()`。

### 11.3 更精确的 Token 估算

当前 `字符数 // 3` 是粗估。若接入真实 tokenizer（如 tiktoken），可继承 `ContextPacket` 覆写 `estimate_tokens()`，无需改动其他逻辑。

### 11.4 与向量检索的集成

当前记忆检索走 [MemoryManager.get_relevant_memories](../agents/memory/memory_manager.py#L159)（关键词匹配）。未来若接入 [VectorStore](../external/vector_store.py) + [EmbeddingClient](../external/embedding_client.py)，只需把 `memory_manager` 替换为支持向量检索的实现，ContextBuilder 无需改动。

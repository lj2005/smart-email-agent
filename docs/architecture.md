# 架构设计文档

> **项目**：智能邮件 Agent（smart-email-agent）
> **核心思想**：4 个专职 Agent 协作 + 分层降级 + 代码驱动工具调用，在保证质量的前提下最小化 Token 消耗。
> **设计原则**：能用代码就不用 LLM；能用 1 次调用就不用多轮；LLM 输出永远不可信，必须 sanitize。

---

## 1. 总体架构

### 1.1 分层视图

```
┌─────────────────────────────────────────────────────────────────┐
│                         前端（React + TS）                        │
│   收件箱 / 处理结果 / 草稿编辑 / 任务看板 / 搜索 / 统计           │
└──────────────────────────────┬──────────────────────────────────┘
                               │ HTTP + 轮询
┌──────────────────────────────▼──────────────────────────────────┐
│                     后端 API 层（FastAPI）                       │
│   health / email / process / drafts / tasks / search / stats     │
│   统一 ApiResponse + 依赖注入 + 全局异常兜底                     │
└──────────────────────────────┬──────────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────────┐
│                   服务层（OrchestratorService）                  │
│   单例编排器 + 异步任务管理 + 线程安全锁 + TTL 清理              │
└──────────────────────────────┬──────────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────────┐
│              Agent 编排器（EmailOrchestrator）                   │
│   process_one(): 分类 → 摘要 → 行动项 → 起草（Skip/Simple/Tool） │
└───────┬──────────┬──────────────┬───────────────┬───────────────┘
        │          │              │               │
        ▼          ▼              ▼               ▼
   ┌────────┐ ┌────────┐  ┌────────────┐   ┌──────────┐
   │ 分类器 │ │ 摘要器 │  │ 行动项提取 │   │  起草器  │
   │Classifier│ │Summarizer│  │Extractor  │   │ Drafter  │
   └────┬───┘ └────┬───┘  └─────┬──────┘   └────┬─────┘
        │          │              │               │
        └──────────┴──────────────┴───────────────┘
                               │
                    ┌──────────▼──────────┐
                    │  BaseAgent 基类      │
                    │  Simple/Plan 模式    │
                    │  Tool 工具系统        │
                    │  重试 + Token 统计    │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  LLMClient（统一）   │
                    │  cloud=阿里百炼      │
                    │  local=Ollama        │
                    │  统一走 openai SDK   │
                    └─────────────────────┘

┌─────────────────────────────────────────────────────────────────┐
│                     外部依赖                                     │
│  Gmail API  │  Google Calendar API  │  Embedding/Vector         │
│             │                        │  Memory（情景记忆）       │
└─────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────┐
│                     存储层（SQLite 持久化）                      │
│   data/drafts.db（草稿，source_email_id 去重）                   │
│   data/tasks.db（任务，source_email_id+action 去重）             │
│   data/episodic_memory.json（情景记忆）                          │
└─────────────────────────────────────────────────────────────────┘
```

### 1.2 目录结构（核心）

```
smart_email_agent/
├── agents/                     # Agent 层
│   ├── base_agent.py           # BaseAgent 基类 + Tool
│   ├── classifiers/            # 分类器
│   ├── summarizers/            # 摘要器
│   ├── action_extractors/      # 行动项提取
│   ├── drafters/               # 起草器（Simple+Tool）
│   ├── orchestrator/           # 编排器
│   ├── context/                # 上下文工程
│   └── memory/                 # 记忆系统
├── backend/                    # FastAPI 后端
│   ├── api/routes/             # 路由层
│   ├── services/               # 服务层（orch/draft/gmail）
│   └── models/                 # Pydantic 模型
├── external/                  # 外部客户端（llm/gmail/calendar）
├── tools/                      # 工具层（calendar/gmail/mcp）
└── core/                       # 协议层（a2a/mcp/session）
```

---

## 2. 多 Agent 协作流程

### 2.1 调用链

入口：[EmailOrchestrator.process_one()](../agents/orchestrator/email_orchestrator.py#L92) — [process.py](../backend/api/routes/process.py) 的 `process-one` / `process` / `process-selected` 接口最终都汇聚到这一方法。

```
邮件输入 {id, subject, from, body, snippet, date}
  │
  ▼
1. classifier.classify()          → classification {category, confidence, priority, needs_reply, ...}
  │                                规则层优先（0 token），未命中再调 LLM（Simple+JSON, temp=0.1）
  ▼
2. summarizer.summarize()          → summary {summary, key_points, sentiment, compression_ratio}
  │                                短邮件（<100字）跳过 LLM（0 token），长邮件 Simple+JSON, temp=0.3
  ▼
3. action_extractor.extract()     → actions {has_action_items, action_items[], next_deadline}
  │                                规则层预提取 hints 辅助 LLM，Simple+JSON, temp=0.2
  ▼
4. 分层决策（基于 classification.needs_reply + drafter 置信度打分）
  │
  ├─ needs_reply=False（通知/垃圾）→ Skip，draft = {skipped: True, body: "(无需回复)"}，0 token
  │
  └─ needs_reply=True → drafter.draft_reply()
       │
       ├─ Tool 模式（置信度 high/medium）
       │   代码直接调工具（查日历/查联系人）→ 结果拼入 prompt → 1 次 LLM 起草, temp=0.7
       │
       └─ Simple 模式（置信度 low）
           1 次 LLM 起草 + Prompt 安全网兜底, temp=0.7
  │
  ▼
返回 ProcessResult（classification + summary + actions + draft + elapsed_ms）
```

### 2.2 关键设计：分层降级

| 层级 | 触发条件 | LLM 调用 | Token |
|------|---------|---------|-------|
| **Skip** | `needs_reply=False`（通知/垃圾类） | 0 次 | ~0 |
| **Simple** | 置信度 `<45`（low） | 1 次 LLM | ~800 |
| **Tool** | 置信度 `≥45`（medium/high） | 代码调工具 + 1 次 LLM | ~1000 |

分层决策见 [EmailDrafter._select_mode_v2()](../agents/drafters/email_drafter.py#L501)。

### 2.3 ReAct → 代码驱动工具调用 的演进

早期采用 ReAct 模式（LLM 自主决定何时调工具），踩了三个坑：

| 问题 | ReAct 模式 | 代码驱动 Tool 模式 |
|------|-----------|------------------|
| Token 消耗 | ~5000/封（多轮思考循环） | ~1000/封（1 次 LLM 调用） |
| 稳定性 | LLM 可能死循环 / 格式错误（qwen-turbo 格式遵循度不够） | 代码控制流，100% 确定性 |
| 延迟 | 3-5 次 LLM 往返 | 1 次 LLM 调用 |

**优化方案**：由代码判断邮件类型与置信度，决定调哪些工具（查日历 / 查联系人），工具结果直接拼入 prompt，再用 Simple 模式一次性起草。详见 [EmailDrafter._draft_with_tools()](../agents/drafters/email_drafter.py#L550)。

---

## 3. BaseAgent 基类设计

定义见 [agents/base_agent.py](../agents/base_agent.py)。所有 Agent 继承此类，子类只需定义 `system_prompt` 并调用 `execute()` / `execute_with_plan()`。

### 3.1 双模式

| 模式 | LLM 调用 | 适用场景 | 方法 |
|------|---------|---------|------|
| **Simple** | 1 次 | 分类、摘要、抽取等一步到位任务 | `execute()` |
| **Plan-and-Solve** | N+1 次 | 步骤较多但流程可预先规划 | `execute_with_plan()` |

> EmailDrafter 在 Simple 之上扩展了 Tool 模式（代码驱动工具 + 1 次 LLM），不走 ReAct 多轮循环。

### 3.2 Simple 模式

```python
result = agent.execute(
    input_text="分类这封邮件：...",
    temperature=0.1,          # 分类用极低温度
    output_json=True,         # 要求 JSON 输出
    schema={"category": "str", "confidence": "float"},
)
```

- `output_json=True` 时返回解析后的 `Dict`（经 `_parse_json` 容错：兼容 markdown 代码块包裹、提取首尾 `{}`）；
- `output_json=False` 时返回 `str`。

### 3.3 Plan-and-Solve 模式

1 次 LLM 生成步骤列表（`temp=0.3`）→ 逐步执行（每步 1 次 LLM）→ 1 次 LLM 汇总。`max_steps` 限制无限规划。返回 `{plan, results, final}`。

### 3.4 Tool 工具系统

[Tool 类](../agents/base_agent.py#L82) 封装 `name/description/func`，`run()` 统一执行、序列化结果、捕获异常返回错误字符串。子类通过 `add_tool()` 注册，`get_tool(name)` 按名获取。

### 3.5 重试与统计

- **指数退避重试** `_retry()`：临时错误（限流/超时）自动重试 `MAX_RETRIES=3` 次，第 n 次等待 `2^n` 秒；
- **Token 增量统计** `_update_token_stats()`：计算调用前后 LLM Client 累计 token 差值，避免多 Agent 共享 client 时统计互相覆盖（P0 修复）；
- **mode_usage 统计**：记录 simple / plan / tool 各模式调用次数。

---

## 4. 四个专职 Agent

### 4.1 EmailClassifier — 分类器

[agents/classifiers/email_classifier.py](../agents/classifiers/email_classifier.py)

| 字段 | 说明 |
|------|------|
| 类别 | `work` / `personal` / `notification` / `spam` / `urgent` / `unknown` |
| 输出 | `category` / `confidence`(0-1) / `priority`(high/medium/low) / `tags[]` / `needs_reply` / `deadline_hint` |

**双层处理**：
1. **规则层** `_quick_rule_check()`（0 token）：Google 安全通知 / 验证码 / 退订营销 / 订单物流 / 钓鱼诈骗 / Prompt 注入攻击检测（6 条规则）；
2. **LLM 层**（Simple+JSON, `temp=0.1`）：未命中规则才调 LLM。

**置信度边界钳制** `_sanitize_result()`：confidence 非法（负数/>1/非数字）→ 钳制到 `[0,1]`，`<0→0.0`，`>1→1.0`，非数字→0.5。

### 4.2 EmailSummarizer — 摘要器

[agents/summarizers/email_summarizer.py](../agents/summarizers/email_summarizer.py)

| 字段 | 说明 |
|------|------|
| 输出 | `summary`(3-5句) / `key_points[]`(3-5个) / `sentiment`(positive/neutral/negative) / `compression_ratio` |

**短邮件快速路径**（`<100`字）：直接拼接 0 token 摘要，但仍调用 `_strip_greetings()` 去除问候语。

**问候语剥离** `_strip_greetings()`：彻底去除 `大家好`/`你好`/`各位` 等问候语，处理开头（最多 3 次）和正文中段首（跟在标点后）两种位置。

### 4.3 ActionExtractor — 行动项提取器

[agents/action_extractors/action_extractor.py](../agents/action_extractors/action_extractor.py)

| 字段 | 说明 |
|------|------|
| 输出 | `has_action_items` / `action_items[]`(action/deadline/assignee/priority/source_text) / `next_deadline` |

**多层处理**：
1. 口语化问句快速提取（0 token）；
2. 极短邮件（`<80`字）+ 无行动关键词 → 快速返回（0 token）；
3. 规则层预提取 `_extract_rule_hints()`：日期时间正则 + 会议关键词，作为 hints 注入 prompt 提高准确率；
4. LLM 层（Simple+JSON, `temp=0.2`）。

**日期归一化** `_normalize_deadline()`：相对日期（今天/明天/本周五）严格以邮件发送日期为基准，`-` 默认补 18:00。

### 4.4 EmailDrafter — 起草器

[agents/drafters/email_drafter.py](../agents/drafters/email_drafter.py)

| 字段 | 说明 |
|------|------|
| 输出 | `subject`(Re:) / `body` / `to` / `cc` / `tone`(正式/友好/歉意/感谢/紧急) / `key_points_addressed[]` |

**四层防御链路**（`draft_reply()` 入口）：

| 层 | 机制 | 成本 |
|----|------|------|
| 第一层 | 时间词 + 地点词 + 紧急词正则捕获 | 0 token |
| 第二层 | `calculate_confidence()` 置信度打分 → 等级（high/medium/low） | 0 token |
| 第三层 | 双重校验（medium 也触发工具，宁可查错不可漏过） | 0 token |
| 第四层 | Prompt 安全网兜底指令（注入 prompt，LLM 执行中生效） | prompt 字符 |

**置信度评分规则** `calculate_confidence()`：

| 维度 | 加分 |
|------|------|
| category=urgent | +50 |
| category=work | +20 |
| priority=high | +25 |
| 每个行动项 | +10/项 |
| 每个时间词命中 | +5/个 |
| 每个地点/动作词 | +8/个 |
| 时间+地点组合（最强烈会议信号） | +30 |
| 外部域名发件人 | +10 |

等级：`≥80` high → Tool；`45-79` medium → Tool（双重校验）；`<45` low → Simple。

**置信度归一化**：`normalized_score = min(score, 100)`，原始分数 `raw_score` 保留在 detail 中供调试。

**Tool 模式工具**：
- `check_calendar(date)`：查询某日期空闲时段；
- `get_contact_info(email)`：查询发件人历史沟通信息（姓名/职位/上次联系/沟通风格）。

调用门槛：外部邮箱 / 紧急客户 / 领导关键词 / 默认查询。

---

## 5. 编排器与服务层

### 5.1 EmailOrchestrator — 编排器

[agents/orchestrator/email_orchestrator.py](../agents/orchestrator/email_orchestrator.py)

- **`process_one(email)`**：串联 4 个 Agent 的核心入口，单封处理 3-8s；
- **错误隔离**：单封异常被 `try/except` 捕获，`status="error"`，不中断整批；
- **`process_batch(emails, on_progress)`**：批量处理 + 进度回调；
- **`summarize_results()`**：聚合统计（total/successful/failed/drafted/skipped/mode_distribution/category_distribution/avg_time_ms）。

### 5.2 OrchestratorService — 服务层

[backend/services/orchestrator_service.py](../backend/services/orchestrator_service.py)

进程级单例，封装异步任务管理：

| 能力 | 说明 |
|------|------|
| 单例懒加载 | `get_orchestrator()` 双重检查锁，线程安全 |
| 异步任务 | `create_batch_task()` 用 `loop.create_task` 后台执行，立即返回 `task_id`（`task_{uuid4hex[:12]}`） |
| 状态存储 | `self._tasks: Dict[task_id, state]`，内存字典 |
| 线程安全 | `self._tasks_lock`（threading.Lock）保护所有读写 |
| 状态轮询 | `get_task_status()` 返回 `TaskStatusResponse`（status/progress/processed/result/error） |
| TTL 清理 | `_cleanup_expired()` 清理超 `TASK_TTL_SECONDS`(3600s) 的任务 |
| 错误隔离 | 后台协程每封邮件独立 `try/except`，单封失败不影响整批 |

**状态机**：`pending` → `processing` → `completed` / `failed`。

### 5.3 幂等性设计

草稿与任务的写入做了**三重保险**：

1. **路由层标记位**（[process.py](../backend/api/routes/process.py#L256)）：任务完成时在 `orch._tasks[task_id]` 写入 `_drafts_saved` / `_tasks_saved` 标记，重复轮询不再写入；
2. **草稿存储层去重**：`DraftService.create_from_process_result()` 按 `source_email_id` 去重（无 ID 时用 `to+subject+sender` 兜底）；
3. **任务存储层去重**：`TaskStore.add()` 按 `source_email_id + action` 联合去重（无 ID 时用 `subject+sender+action` 兜底）。

所有写操作在 `orch._tasks_lock` 保护下进行，避免并发轮询导致重复写入。

---

## 6. LLM 客户端

[external/llm_client.py](../external/llm_client.py)

**统一接口，双后端切换**：通过 `.env` 的 `LLM_PROVIDER` 切换 `cloud`（阿里百炼 DashScope）/ `local`（Ollama），两者都兼容 OpenAI API 格式，底层用同一个 `openai` SDK 调用。

| 方法 | 用途 |
|------|------|
| `chat()` | 文本对话，支持 system_prompt + history |
| `chat_json()` | 结构化输出，自动拼接 JSON schema 指令 + `_parse_json` 容错（兼容代码块包裹、提取首尾 `{}`） |
| `chat_stream()` | 流式输出（生成器），适合前端实时显示 |
| `test_connection()` | 发一条简单消息测试连通 |
| `get_stats()` | 返回 `{total_calls, total_tokens}` |

**配置优先级**：显式参数 > `.env` 环境变量 > 默认值。API Key 脱敏显示（前 4 后 4）。

---

## 7. 工具与协议层

### 7.1 工具工厂

[tools/registry/tool_factory.py](../tools/registry/tool_factory.py)

工厂模式解耦工具注册与调度：维护 `name → tool_class` 注册表，默认注册 `calendar` / `gmail` / `email_parser`。上层业务代码通过名称 `create(name)` 获取工具实例，支持依赖注入。

### 7.2 MCP / A2A 协议适配

- [core/protocol/mcp_adapter.py](../core/protocol/mcp_adapter.py)：MCP（Model Context Protocol）适配，让工具可被外部 Agent 调用；
- [core/protocol/a2a_adapter.py](../core/protocol/a2a_adapter.py)：A2A（Agent-to-Agent）通信协议适配，支持多 Agent 跨进程协作；
- [core/session/session_manager.py](../core/session/session_manager.py)：会话管理，维护多轮对话上下文。

### 7.3 工具实例

- [tools/calendar_tool.py](../tools/calendar_tool.py)：日历查询；
- [tools/gmail_tool.py](../tools/gmail_tool.py)：Gmail 读取/发送；
- [tools/email_parser.py](../tools/email_parser.py)：邮件解析（HTML 清洗、正文提取）；
- [tools/mcp/](../tools/mcp/)：MCP 协议封装（mcp_calendar / mcp_gmail / mcp_manager）。

---

## 8. 数据流与存储

### 8.1 完整数据流

```
Gmail API ──read_emails──> 后端 email 路由 ──> 前端收件箱展示
                                              │
                              用户选中 ──> process-selected 路由
                                              │
                                              ▼
                          OrchestratorService.create_batch_task()
                                              │ task_id 立即返回
                                              ▼
                          后台 _run_batch_task() 逐封调用 process_one()
                                              │
              ┌───────────────────────────────┼────────────────────────┐
              ▼                               ▼                        ▼
        classification                summary / actions              draft
              │                               │                        │
              └───────────────┬───────────────┴────────────────────────┘
                              │
                              ▼
              process_status 轮询（完成时幂等写入）
                              │
              ┌───────────────┴───────────────┐
              ▼                               ▼
        DraftService                    TaskStore
        (SQLite drafts.db)              (SQLite tasks.db)
        source_email_id 去重             source_email_id+action 去重
        超 200 条淘汰                    多级排序
```

### 8.2 存储持久化

| 存储 | 文件 | 去重键 | 特性 |
|------|------|--------|------|
| 草稿箱 | `data/drafts.db` | `source_email_id` | 线程锁、自动建表、索引、超 200 淘汰 |
| 任务看板 | `data/tasks.db` | `source_email_id + action` | 线程锁、UNIQUE INDEX、多级排序 |
| 情景记忆 | `data/episodic_memory.json` | email_id | 长期记忆，向量检索 |
| 异步任务 | 内存 `_tasks` | task_id | TTL 1 小时自动清理 |

详见 [SQLite 改造测试报告](sqlite_migration_test_report.md)。

---

## 9. 关键设计决策总结

| 决策 | 原因 | 体现 |
|------|------|------|
| 代码驱动工具调用替代 ReAct | qwen-turbo 格式遵循度不够 + 省 token | EmailDrafter `_draft_with_tools` |
| 分层降级（Skip/Simple/Tool） | 通知类邮件不需要起草 | orchestrator `needs_reply` + drafter 置信度 |
| 规则层优先于 LLM | 0 token 快速判断明显类别 | classifier `_quick_rule_check` |
| 短邮件跳过 LLM | 摘要任务无需压缩 | summarizer `<100`字快速路径 |
| LLM 输出 sanitize | LLM 偶发格式漂移 | 各 Agent `_sanitize_result` |
| 幂等去重三重保险 | 并发轮询导致重复写入 | 路由标记位 + 存储层去重 |
| SQLite 替代内存/JSON | 重启不丢 + 索引查询快 | draft_service / task_store |
| 统一 ApiResponse | 前端统一处理 | `ok()` / `fail()` 构造 |
| 统一 LLM 接口 | 上层不感知底层模型 | LLMClient cloud/local 切换 |
| Token 增量统计 | 多 Agent 共享 client 不互相覆盖 | BaseAgent `_update_token_stats` |

---

## 10. 协作方法论

整个架构在 AI 协作下迭代完成，验证了几条关键经验：

| 原则 | 说明 |
|------|------|
| **LLM 输出不可信** | confidence、分类、字段格式都需要 sanitize |
| **幂等性优先** | 任何可能被重复调用的接口都要有去重机制 |
| **分层降级** | 能用代码就不用 LLM，能用 Simple 就不用 Plan/Tool |
| **多层防御** | 单一判断会漏判，正则 + 置信度 + 双重校验 + Prompt 兜底四层叠加 |
| **错误隔离** | 单封失败不中断整批，保证批量处理可用性 |

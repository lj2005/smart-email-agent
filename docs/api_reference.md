# API 参考文档

> **项目**：智能邮件 Agent（smart-email-agent）
> **基础 URL**：`http://localhost:8000`
> **Swagger 交互式文档**：启动后端后访问 `http://localhost:8000/docs`
> **统一响应结构**：所有接口返回 `ApiResponse<T>`，字段 `code/message/data/timestamp`

---

## 1. 通用约定

### 1.1 统一响应结构 `ApiResponse`

定义见 [backend/models/common.py](../backend/models/common.py)，所有接口均返回此结构。

| 字段 | 类型 | 说明 |
|------|------|------|
| `code` | int | 0=成功，非 0=错误码（见 1.3） |
| `message` | str | 状态描述，成功为 `"ok"`，失败为错误信息 |
| `data` | object \| null | 业务数据，失败时可为 null |
| `timestamp` | float | 服务端时间戳（`time.time()`，自动注入） |

成功响应通过 `ok(data=...)` 构造，失败响应通过 `fail(code=..., message=...)` 构造。

### 1.2 依赖注入

路由层通过 FastAPI `Depends` 注入进程级单例服务（[backend/api/dependencies.py](../backend/api/dependencies.py)）：

| 依赖工厂 | 返回类型 | 说明 |
|---------|----------|------|
| `get_gmail_service()` | `GmailService` | Gmail API 客户端封装 |
| `get_orch_service()` | `OrchestratorService` | 4-Agent 编排服务（含异步任务管理） |
| `get_draft_service()` | `DraftService` | 草稿箱（SQLite 持久化） |

### 1.3 错误码

| 错误码 | 含义 | 触发场景 |
|--------|------|---------|
| `4001` | 参数错误 | 批量上限超限、邮件列表为空、查询为空、action 为空 |
| `4002` | 缺少必要字段 | PATCH 请求未提供 `completed` 或 `note`、草稿更新字段为空 |
| `4040` | 任务不存在 | 异步任务 ID 过期或未创建 |
| `4041` | 资源不存在 | 草稿/任务/邮件未找到 |
| `4042` | 资源不存在或已删除 | 删除草稿/任务时 ID 无效 |
| `4043` | 草稿不存在 | 发送草稿时 ID 无效 |
| `5000` | 服务器内部错误 | 全局异常兜底 |
| `5001` | 读取邮件失败 | Gmail 读取异常 |
| `5002` | 创建任务失败 / 获取邮件详情失败 | Gmail 异常 |
| `5003` | 标记已读失败 | Gmail 修改异常 |
| `5010` | 发送失败 / 读取任务列表失败 | Gmail 发送或存储读取异常 |
| `5011` | 发送草稿失败 / 创建任务失败 | Gmail 或存储写入异常 |
| `5012` | 更新任务失败 | TaskStore 异常 |
| `5013` | 删除任务失败 | TaskStore 异常 |
| `5020` | 搜索失败 | 向量检索 + Gmail 回退均失败 |

---

## 2. 健康检查

### `GET /api/health`

服务可用性探测。对 Gmail 做限时连通检查（线程池内 1.5s 超时），避免 OAuth 弹窗阻塞接口。

**响应 `data` 字段**：

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | str | `"ok"` / `"degraded"` |
| `components` | object | `{"api": true, "orchestrator": bool, "gmail": bool}` |
| `timestamp` | float | 检查时间戳 |

实现：[backend/api/routes/health.py](../backend/api/routes/health.py)

---

## 3. 邮件读取与发送

### 3.1 `GET /api/emails`

读取 Gmail 邮件列表。优先级：`label_ids` > `label_name`。

**Query 参数**：

| 参数 | 类型 | 默认 | 约束 | 说明 |
|------|------|------|------|------|
| `max_results` | int | `DEFAULT_BATCH_SIZE`(5) | 1~50 | 读取数量 |
| `label_name` | str | `INBOX` | — | Gmail 标签名 |
| `label_ids` | str | null | 逗号分隔 | 标签 ID 列表（优先） |
| `query` | str | null | — | Gmail 搜索语法，如 `is:unread` |

**响应 `data`**：`EmailListResponse`

| 字段 | 类型 | 说明 |
|------|------|------|
| `emails` | `EmailItem[]` | 邮件列表 |
| `count` | int | 实际数量 |

`EmailItem` 字段：`id` / `subject` / `sender` / `to` / `date` / `body` / `snippet` / `is_unread` / `label_ids`。

> 正文经 `_sanitize_body()` 清洗：去除 HTML 注释、残留标签、孤立乱码行，并做段落级去重（相邻去重 + ABAB 压缩 + 任意块重复消除）。正文为空时用 `snippet` 兜底。

### 3.2 `GET /api/emails/{message_id}`

获取单封邮件完整详情（重新从 Gmail 拉取，确保正文完整）。

**Path 参数**：`message_id`（str）

**响应 `data`**：`{"email": EmailItem}`

错误：`4041`（未找到）、`5002`（拉取失败）。

### 3.3 `POST /api/emails/{message_id}/mark-read`

标记邮件为已读。

**响应 `data`**：`{"status": "ok", "message_id": "..."}`

错误：`5003`。

### 3.4 `POST /api/emails/send`

发送邮件，支持 `dry_run` 预览。

**请求体**：`SendRequest`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `to` | str | 是 | 收件人 |
| `subject` | str | 是 | 主题 |
| `body` | str | 是 | 正文 |
| `cc` | str | 否 | 抄送 |
| `bcc` | str | 否 | 密送 |
| `reply_to_message_id` | str | 否 | 回复时的原邮件 ID |
| `dry_run` | bool | 否 | `true`=仅预览不发送 |

**响应 `data`**：`SendResponse` — `status`(preview/sent/error) / `message_id` / `timestamp` / `preview` / `error`。

错误：`5010`。

实现：[backend/api/routes/email.py](../backend/api/routes/email.py)

---

## 4. 邮件智能处理（编排器）

### 4.1 `POST /api/emails/process-one`

单封同步处理（邮件内容由外部传入，约 3-8s）。

**请求体**：`ProcessOneRequest`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `subject` | str | 否 | 主题，默认 `(无主题)` |
| `from` | str | 是 | 发件人（字段别名 `sender`） |
| `body` | str | 否 | 正文 |
| `snippet` | str | 否 | 摘要片段 |
| `date` | str | 否 | 日期 |

**响应 `data`**：`ProcessResult`（见 4.5）。

**副作用**：
- 处理后自动调用 `DraftService.create_from_process_result()` 写入草稿箱（按 `source_email_id` 幂等去重）；
- 自动调用 `_dump_action_items_to_tasks()` 把 `action_items` 写入任务看板（按 `source_email_id + action` 幂等去重）；
- 返回结果中追加 `draft_id`。

### 4.2 `POST /api/emails/process-selected`

批量处理选中的邮件（异步）。前端传入邮件内容列表，后端创建异步任务。

**请求体**：`ProcessSelectedRequest`

| 字段 | 类型 | 说明 |
|------|------|------|
| `emails` | `ProcessOneRequest[]` | 邮件列表 |

**响应 `data`**：`TaskResponse`

| 字段 | 类型 | 说明 |
|------|------|------|
| `task_id` | str | 异步任务 ID |
| `status` | str | `pending` |
| `created_at` | float | 创建时间戳 |

错误：`4001`（列表为空）。

### 4.3 `POST /api/emails/process`

批量处理（异步，从 Gmail 读取）。

**请求体**：`ProcessBatchRequest`

| 字段 | 类型 | 默认 | 约束 | 说明 |
|------|------|------|------|------|
| `max_results` | int | 5 | 1~50 | 读取数量（受 `MAX_BATCH_SIZE`=20 限制） |
| `label_name` | str | `INBOX` | — | 标签名 |
| `label_ids` | `str[]` | null | — | 标签 ID 列表（优先） |
| `query` | str | null | — | Gmail 搜索语法 |

**响应 `data`**：`TaskResponse`（同 4.2）。

**流程**：
1. 校验 `max_results ≤ MAX_BATCH_SIZE`（超限返回 `4001`）；
2. 从 Gmail 读取邮件；
3. 转为编排器输入格式；
4. `orch.create_batch_task(emails, loop)` 创建异步任务，立即返回 `task_id`。

错误：`4001`（超限）、`5002`（读取失败）。

### 4.4 `GET /api/emails/process/{task_id}/status`

轮询异步任务状态。**完成后幂等写入草稿箱与任务看板**（只入一次）。

**Path 参数**：`task_id`

**Query 参数**：`include_result`（bool，默认 `true`；`false` 时只返回进度，结果另查）。

**响应 `data`**：`TaskStatusResponse`

| 字段 | 类型 | 说明 |
|------|------|------|
| `task_id` | str | 任务 ID |
| `status` | str | `pending` / `processing` / `completed` / `failed` |
| `progress` | int | 0~100 |
| `total` | int | 邮件总数 |
| `processed` | int | 已处理数量 |
| `message` | str | 状态描述 |
| `result` | `ProcessBatchResponse` \| null | 完成后才有值 |
| `error` | str \| null | 失败原因 |

错误：`4040`（任务不存在或已过期）。

**幂等写入机制**（关键设计）：

```
status == "completed" && progress == 100 时：
  读 _drafts_saved / _tasks_saved 标记位（orch._tasks[task_id] 内）
  for result in status.result.results:
      if not _drafts_saved: drafts.create_from_process_result(result)
      if not _tasks_saved:  _dump_action_items_to_tasks(result)
  标记 _drafts_saved=True / _tasks_saved=True
```

所有写操作在 `orch._tasks_lock` 保护下进行，避免并发轮询导致重复写入。草稿箱与任务看板在存储层也有独立幂等去重（双重保险）。

### 4.5 `ProcessResult` 结构

| 字段 | 类型 | 说明 |
|------|------|------|
| `email_id` | str | 来源邮件 ID |
| `subject` | str | 主题 |
| `sender` | str | 发件人 |
| `date` | str | 日期 |
| `status` | str | `ok` / `error` |
| `error` | str | 错误信息 |
| `classification` | object \| null | 分类结果（类别 + confidence + needs_reply） |
| `summary` | object \| null | 摘要 + 情感分析 |
| `actions` | object \| null | `has_action_items` + `action_items[]` |
| `draft` | object \| null | 回复草稿（subject/to/body/tone/key_points_addressed/confidence_score 等） |
| `elapsed_ms` | int | 单封处理耗时 |

`ProcessSummary` 汇总：`total` / `successful` / `failed` / `drafted` / `skipped` / `mode_distribution` / `category_distribution` / `avg_time_ms`。

实现：[backend/api/routes/process.py](../backend/api/routes/process.py)

---

## 5. 草稿箱 CRUD

### 5.1 `GET /api/drafts`

列出草稿（从新到旧）。

**Query 参数**：`skip`（int，默认 0，≥0）/ `limit`（int，默认 50，1~200）。

**响应 `data`**：`DraftListResponse` — `drafts: DraftItem[]` / `total: int`（用 `DraftService.count()` 取总数）。

### 5.2 `GET /api/drafts/{draft_id}`

获取单条草稿详情。

**响应 `data`**：`DraftItem`。

错误：`4041`。

### 5.3 `PUT /api/drafts/{draft_id}`

更新草稿字段（部分更新，所有字段可选）。

**请求体**：`DraftUpdateRequest`

| 字段 | 类型 | 说明 |
|------|------|------|
| `subject` | str \| null | 主题 |
| `to` | str \| null | 收件人 |
| `cc` | str \| null | 抄送 |
| `body` | str \| null | 正文 |
| `tone` | str \| null | 语气 |

**响应 `data`**：更新后的 `DraftItem`。

错误：`4002`（字段为空）、`4041`。

### 5.4 `DELETE /api/drafts/{draft_id}`

删除草稿。

**响应 `data`**：`{"deleted": true, "draft_id": "..."}`。

错误：`4042`。

### 5.5 `POST /api/drafts/{draft_id}/send`

发送草稿邮件。`dry_run=true` 时仅预览。

**Query 参数**：`dry_run`（bool，默认 `false`）。

**响应 `data`**：`SendResponse`。

> 真实发送成功后自动删除草稿（`drafts.delete(draft_id)`）。

错误：`4043`（草稿不存在）、`5011`（发送失败）。

实现：[backend/api/routes/drafts.py](../backend/api/routes/drafts.py)

### 5.6 `DraftItem` 结构

| 字段 | 类型 | 说明 |
|------|------|------|
| `draft_id` | str | 草稿 ID |
| `subject` | str | 主题 |
| `to` | str | 收件人 |
| `cc` | str | 抄送 |
| `body` | str | 正文 |
| `tone` | str | 语气 |
| `key_points_addressed` | `str[]` | 关键点 |
| `mode` | str | `simple` / `tool` / `auto-skip` |
| `source_email_id` | str \| null | 来源邮件 ID（幂等去重键） |
| `source_subject` | str | 来源邮件主题 |
| `source_sender` | str | 来源邮件发件人 |
| `confidence_score` | int \| null | 置信度（0-100 归一化） |
| `created_at` | float | 创建时间戳 |
| `updated_at` | float | 更新时间戳 |

---

## 6. 任务看板 CRUD

### 6.1 `GET /api/tasks`

列出所有任务卡片，按规则排序：**未完成在前 → 按 deadline 升序 → 同 deadline 按 priority 降序 → 已完成置末尾**。

**响应 `data`**：`TaskListResponse` — `tasks: TaskCard[]`。

错误：`5010`。

### 6.2 `POST /api/tasks`

新增任务卡片（通常由智能处理完成后自动调用，也可手动添加）。

**请求体**：`TaskCreateRequest`

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `action` | str | — | 行动描述（必填） |
| `deadline` | str \| null | null | `YYYY-MM-DD HH:MM` |
| `priority` | str | `medium` | `high` / `medium` / `low` |
| `assignee` | str | `待定` | 负责人 |
| `source_email` | `TaskSourceEmail` \| null | null | 来源邮件（id/subject/sender/date） |
| `source_text` | str | `""` | 邮件原文片段 |

**响应 `data`**：`{"task": TaskCard}`。

错误：`4001`（action 为空，由 `TaskStore.add()` 抛 `ValueError`）、`5011`。

### 6.3 `PATCH /api/tasks/{task_id}`

部分更新任务卡片。

**请求体**：`TaskUpdateRequest`

| 字段 | 类型 | 说明 |
|------|------|------|
| `completed` | bool \| null | 切换完成状态（`true` 时自动填充 `completed_at`） |
| `note` | str \| null | 备注（后端自动截断到 20 字） |

> 至少提供 `completed` 或 `note` 之一，两者可同时更新，互不影响。

**响应 `data`**：`{"task": TaskCard}`。

错误：`4002`（未提供任一字段）、`4041`、`5012`。

### 6.4 `DELETE /api/tasks/{task_id}`

删除任务卡片。

**响应 `data`**：`{"deleted": true, "task_id": "..."}`。

错误：`4042`、`5013`。

实现：[backend/api/routes/tasks.py](../backend/api/routes/tasks.py)

### 6.5 `TaskCard` 结构

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | str | UUID |
| `action` | str | 行动描述 |
| `deadline` | str \| null | 截止日期 |
| `priority` | str | 优先级 |
| `assignee` | str | 负责人 |
| `source_email` | `TaskSourceEmail` \| null | 来源邮件 |
| `source_text` | str | 邮件原文片段 |
| `note` | str | 备注（≤20 字） |
| `completed` | bool | 是否已完成 |
| `completed_at` | float \| null | 完成时间戳 |
| `created_at` | float | 创建时间戳 |
| `updated_at` | float | 更新时间戳 |

---

## 7. 自然语言搜索

### `POST /api/emails/search`

对话式邮件搜索。优先向量检索，回退 Gmail API 搜索，最后用 LLM 生成自然语言回答。

**请求体**：`SearchRequest`

| 字段 | 类型 | 默认 | 约束 | 说明 |
|------|------|------|------|------|
| `query` | str | — | 必填 | 用户自然语言查询 |
| `top_k` | int | 5 | 1~20 | 返回邮件数量上限 |

**响应 `data`**：

| 字段 | 类型 | 说明 |
|------|------|------|
| `answer` | str | LLM 基于命中邮件生成的自然语言回答 |
| `emails` | `object[]` | 命中邮件列表（含 `id`/`subject`/`sender`/`date`/`snippet`/`body`/`score`） |
| `source` | str | `vector_store` / `gmail_fallback` |
| `count` | int | 命中数量 |

错误：`4001`（查询为空）、`5020`（搜索失败）。

**处理流程**：

1. **向量检索路径**：若 `VectorStore` 非空，用 `EmbeddingClient.embed_one(query)` 生成查询向量，调 `VectorStore.search(query_vec, top_k)` 余弦相似度检索；
2. **Gmail 回退路径**：`VectorStore` 为空或检索失败时，用 `translate_query_to_gmail()` 把中文查询翻译成 Gmail 搜索语法（纯规则映射，不调 LLM）：
   - 发件人映射（`google` → `from:google.com` 等 30+ 别名）；
   - 主题规则（`安全通知` → `安全` 等 18 条正则）；
   - 日期过滤（`今天`/`昨天`/`上周`/`最近N天`/`今年` → `after:/before:`）；
   - 剩余关键词回退（去停用词后保留中文关键词）；
3. **LLM 生成回答**：把命中邮件拼成上下文（每封正文限制 800 字），用 `LLMClient.chat()` 生成回答（`temperature=0.3`）。

实现：[backend/api/routes/search.py](../backend/api/routes/search.py)

---

## 8. 统计数据

### 8.1 `GET /api/stats`

获取 4 个 Agent 的运行统计。

**响应 `data`**：`StatsResponse`

| 字段 | 类型 | 说明 |
|------|------|------|
| `classifier` | `AgentStats` | 分类器统计 |
| `summarizer` | `AgentStats` | 摘要器统计 |
| `action_extractor` | `AgentStats` | 行动项提取器统计 |
| `drafter` | `AgentStats` | 起草器统计 |
| `total_tokens` | int | 总 Token 消耗 |

`AgentStats`：`total_calls` / `total_tokens` / `total_errors` / `mode_usage`（各模式调用次数）。

### 8.2 `POST /api/stats/reset`

重置所有 Agent 统计。

**响应 `data`**：`{"reset": true}`。

### 8.3 `POST /api/stats/clear`

清理统计（目前等价于 `reset`，保留语义便于后续扩展缓存清理）。

**响应 `data`**：`{"cleared": true}`。

实现：[backend/api/routes/stats.py](../backend/api/routes/stats.py)

---

## 9. 配置项

定义见 [backend/config.py](../backend/config.py)，优先从环境变量读取。

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `APP_NAME` | `Smart Email Agent` | 应用名 |
| `APP_VERSION` | `0.1.0` | 版本号 |
| `DEBUG` | `true` | 调试模式（`reload` + DEBUG 日志） |
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `8000` | 监听端口 |
| `CORS_ORIGINS` | `localhost:3000/5173` | 跨域白名单（逗号分隔） |
| `MAX_BATCH_SIZE` | `20` | 单次批量处理上限 |
| `DEFAULT_BATCH_SIZE` | `5` | 默认读取数量 |
| `TASK_TTL_SECONDS` | `3600` | 异步任务结果保留时长（1 小时） |
| `TASK_POLL_INTERVAL_SECONDS` | `1.0` | 轮询间隔（前端参考） |
| `MAX_DRAFTS` | `200` | 草稿箱上限（超出淘汰最早） |

---

## 10. 接口总览

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/health` | 健康检查 |
| `GET` | `/api/emails` | 邮件列表（Gmail） |
| `GET` | `/api/emails/{id}` | 单封邮件详情 |
| `POST` | `/api/emails/{id}/mark-read` | 标记已读 |
| `POST` | `/api/emails/send` | 发送邮件（支持预览） |
| `POST` | `/api/emails/process-one` | 单封同步处理 |
| `POST` | `/api/emails/process-selected` | 批量处理选中邮件（异步） |
| `POST` | `/api/emails/process` | 批量处理（异步，读 Gmail） |
| `GET` | `/api/emails/process/{task_id}/status` | 异步任务状态轮询 |
| `POST` | `/api/emails/search` | 自然语言搜索 |
| `GET` | `/api/drafts` | 草稿列表 |
| `GET` | `/api/drafts/{id}` | 草稿详情 |
| `PUT` | `/api/drafts/{id}` | 更新草稿 |
| `DELETE` | `/api/drafts/{id}` | 删除草稿 |
| `POST` | `/api/drafts/{id}/send` | 发送草稿 |
| `GET` | `/api/tasks` | 任务列表（已排序） |
| `POST` | `/api/tasks` | 创建任务 |
| `PATCH` | `/api/tasks/{id}` | 更新任务 |
| `DELETE` | `/api/tasks/{id}` | 删除任务 |
| `GET` | `/api/stats` | Agent 统计 |
| `POST` | `/api/stats/reset` | 重置统计 |
| `POST` | `/api/stats/clear` | 清理统计 |

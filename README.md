# 📬 智能邮件 Agent

> 多 Agent 协作的邮件处理系统 —— 让 AI 帮你读邮件、分类、提取待办、写回复草稿

![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?logo=fastapi)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react)
![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?logo=typescript)
![License](https://img.shields.io/badge/License-MIT-green)
![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)

---

## 📖 项目简介

这是一个基于大语言模型（LLM）的智能邮件助手，通过 4 个专职 Agent（分类器、摘要器、行动项提取器、起草器）协同工作，自动完成邮件分类、摘要生成、待办事项提取和回复草稿撰写。系统集成了真实 Gmail API，形成「读取 → 处理 → 起草 → 存储」的完整闭环，并提供 React 可视化前端。

---

## ✨ 核心功能

| 功能 | 说明 |
|------|------|
| 🏷️ 邮件自动分类 | 将邮件分为工作 / 私人 / 通知 / 垃圾 / 紧急 / 未知，并判断是否需要回复 |
| 📝 邮件智能摘要 | 提取邮件核心内容，压缩为 3-5 句话摘要，附带情感分析 |
| ✅ 行动项提取 | 自动识别邮件中的待办事项、截止日期、负责人 |
| ✉️ 回复草稿生成 | 支持 Simple / Tool 双模式，根据置信度自动选择；会议邀约时自动查日历，紧急邮件时查联系人 |
| 🔄 分层降级策略 | 从 ReAct 模式踩坑后优化为 Skip → Simple → Tool 分层架构，Token 消耗从 ~5000 降至 ~1000/封 |
| 🔍 自然语言搜索 | 支持用中文搜索邮件内容 |

![核心功能展示](screenshots/overview.png)

---

## 🛠️ 技术栈

| 层级 | 技术 | 说明 |
|------|------|------|
| 后端框架 | Python 3.10+ / FastAPI / Uvicorn | 高性能异步 API 框架 |
| LLM | 阿里百炼（qwen-turbo）/ OpenAI 兼容接口 | 通过 `openai` SDK 统一调用，支持切换 Ollama 本地模型 |
| 前端框架 | React 19 / TypeScript 5.7 / Vite 6 | 现代 SPA，keep-alive 页面缓存 |
| UI 样式 | Tailwind CSS 3 / lucide-react | 原子化 CSS + 图标库 |
| 外部 API | Gmail API / Google Calendar API | OAuth 2.0 认证 |
| 架构模式 | 多 Agent 协作 / 分层降级 / 代码驱动工具调用 | — |

---

## 🏗️ 架构设计

### 多 Agent 协作流程

```
邮件输入
  │
  ▼
┌──────────┐     ┌──────────┐     ┌──────────────┐     ┌──────────┐
│  分类器   │ ──→ │  摘要器   │ ──→ │ 行动项提取器  │ ──→ │  起草器   │
│Classifier │     │Summarizer│     │ActionExtractor│     │ Drafter  │
└──────────┘     └──────────┘     └──────────────┘     └──────────┘
  │                                                        │
  │ needs_reply = False                                    │
  └───────────────→ Skip（跳过起草，省 Token）              │
                                                           ▼
                                                    回复草稿（JSON）
```

### 关键设计决策

#### 1. 为什么从 ReAct 优化为「代码驱动工具调用」？

早期采用 ReAct 模式（LLM 自主决定何时调用工具），踩了三个坑：

| 问题 | ReAct 模式 | 代码驱动模式 |
|------|-----------|-------------|
| Token 消耗 | ~5000/封（多轮思考循环） | ~1000/封（1 次 LLM 调用） |
| 稳定性 | LLM 可能死循环 / 格式错误 | 代码控制流，100% 确定性 |
| 延迟 | 3-5 次 LLM 往返 | 1 次 LLM 调用 |

**优化方案**：由代码判断邮件类型，决定是否需要调用工具（查日历 / 查联系人），工具结果直接拼入 prompt，再用 Simple 模式一次性起草。

#### 2. 分层降级架构

```
第 1 层：Skip     ── 代码判断无需回复（通知类邮件）  ── 0 Token
第 2 层：Simple   ── 单次 LLM 调用直接起草          ── ~800 Token
第 3 层：Tool     ── 代码调工具 + 单次 LLM 起草     ── ~1000 Token
```

#### 3. 幂等性设计

- 草稿箱：基于 `source_email_id` 去重，同一封邮件不会生成重复草稿
- 任务看板：基于 `source_email_id + action` 去重，避免重复任务卡片

---

## 📂 项目结构

```
smart_email_agent/
├── agents/                          # 🤖 Agent 层（4 个专职 Agent + 编排器）
│   ├── base_agent.py                #    BaseAgent 基类（Tool / 错误处理）
│   ├── classifiers/
│   │   └── email_classifier.py      #    分类器 Agent
│   ├── summarizers/
│   │   └── email_summarizer.py      #    摘要器 Agent
│   ├── action_extractors/
│   │   └── action_extractor.py      #    行动项提取 Agent
│   ├── drafters/
│   │   └── email_drafter.py         #    起草器 Agent（Simple + Tool 双模式）
│   ├── orchestrator/
│   │   ├── email_orchestrator.py    #    邮件编排器（串联 4 个 Agent）
│   │   └── coordinator.py           #    协调器
│   ├── context/                     #    上下文工程
│   ├── memory/                      #    记忆系统（工作记忆 / 情景记忆）
│   └── a2a/                         #    Agent-to-Agent 通信协议
│
├── backend/                         # ⚙️ 后端（FastAPI）
│   ├── main.py                      #    FastAPI 主入口
│   ├── config.py                    #    配置（端口 / CORS / 环境变量）
│   ├── api/
│   │   ├── routes/                  #    路由层
│   │   │   ├── email.py             #      邮件读取 / 标记已读
│   │   │   ├── process.py           #      智能处理（批量 / 单封）
│   │   │   ├── drafts.py            #      草稿箱 CRUD + 发送
│   │   │   ├── tasks.py             #      任务看板 CRUD
│   │   │   ├── search.py            #      自然语言搜索
│   │   │   ├── stats.py             #      统计数据
│   │   │   └── health.py            #      健康检查
│   │   └── dependencies.py          #    依赖注入
│   ├── services/                    #    服务层
│   │   ├── draft_service.py         #    草稿服务（内存 CRUD）
│   │   ├── gmail_service.py         #    Gmail 服务
│   │   ├── orchestrator_service.py  #    编排服务（异步任务管理）
│   │   └── email_service.py         #    邮件服务
│   ├── models/                      #    数据模型（Pydantic）
│   │   ├── email.py                 #    邮件 / 草稿 / 处理结果模型
│   │   ├── common.py                #    通用响应模型
│   │   ├── task.py                  #    异步任务模型
│   │   ├── request.py               #    请求模型
│   │   └── response.py              #    响应模型
│   └── utils/
│       └── logger.py                #    日志工具
│
├── external/                        # 🔌 外部客户端
│   ├── llm_client.py                #    LLM 客户端（阿里百炼 / Ollama 统一封装）
│   ├── gmail_client.py              #    Gmail API 客户端
│   ├── calendar_client.py           #    Google Calendar API 客户端
│   ├── embedding_client.py          #    嵌入向量客户端
│   ├── vector_store.py              #    向量存储（余弦相似度）
│   └── task_store.py                #    任务存储（JSON 持久化）
│
├── tools/                           # 🔧 工具层
│   ├── calendar_tool.py             #    日历工具
│   ├── gmail_tool.py                #    Gmail 工具
│   ├── email_parser.py              #    邮件解析器
│   └── mcp/                         #    MCP 协议适配
│
├── core/                            # 🧠 核心层
│   ├── protocol/                    #    协议适配（A2A / MCP）
│   └── session/                     #    会话管理
│
├── frontend/                        # 🖥️ 前端（React + TypeScript）
│   ├── src/
│   │   ├── App.tsx                  #    主应用（页面路由 + 状态管理）
│   │   ├── main.tsx                 #    入口
│   │   ├── components/              #    组件
│   │   ├── views/                   #    页面视图
│   │   ├── services/                #    前端服务
│   │   └── types/                   #    类型定义
│   ├── package.json
│   ├── vite.config.js
│   ├── tailwind.config.js
│   └── tsconfig.json
│
├── tests/                           # 🧪 测试用例
│   ├── test_agents.py               #    Agent 单元测试
│   ├── test_api.py                  #    API 接口测试
│   ├── test_gmail_full_pipeline.py  #    Gmail 全链路集成测试
│   ├── test_gmail_5agents_pipeline.py #  5 Agent 流水线测试
│   ├── test_integration.py          #    集成测试
│   ├── test_context.py              #    上下文测试
│   ├── test_memory.py               #    记忆系统测试
│   └── test_mcp.py                  #    MCP 协议测试
│
├── evaluation/                      # 📊 评估框架
│   ├── dataset.py                   #    评估数据集
│   ├── evaluator.py                 #    评估器
│   ├── metrics.py                   #    评估指标
│   └── report_generator.py          #    报告生成器
│
├── docs/                            # 📚 文档
│   ├── architecture.md              #    架构设计文档
│   ├── api_reference.md             #    API 参考文档
│   ├── context_engineering.md       #    上下文工程文档
│   └── memory_design.md             #    记忆系统设计文档
│
├── scripts/                         # 🔨 脚本
│   ├── setup_gmail.py               #    Gmail OAuth 配置脚本
│   ├── run_evaluation.py            #    评估运行脚本
│   └── setup_mcp.py                 #    MCP 配置脚本
│
├── data/
│   └── tasks.json                   #    任务数据持久化
│
├── credentials.json                 #    Gmail OAuth 凭据（需自备）
├── requirements.txt                 #    Python 依赖
├── run.py                           #    启动脚本
└── .env.example                     #    环境变量示例
```

---

## 🚀 快速开始

### 前置条件

- Python 3.10+
- Node.js 18+
- Gmail API 凭据（OAuth 2.0）
- LLM API Key（阿里百炼 / OpenAI / Ollama）

### 1. 克隆项目

```bash
git clone https://github.com/[你的GitHub用户名]/[你的仓库名].git
cd [你的仓库名]
```

### 2. 配置环境变量

```bash
# 复制环境变量示例文件
cp .env.example .env
```

编辑 `.env`，填入你的配置：

```bash
# Gmail API
GMAIL_CREDENTIALS_PATH=./credentials.json
GMAIL_TOKEN_PATH=./external/token.json
# 使用 gmail.modify（读取/发送/管理标签，不含永久删除），避免 agent 越权删除邮件
GMAIL_SCOPES=https://www.googleapis.com/auth/gmail.modify

# ===== LLM 配置 =====
# cloud = 阿里百炼 | local = Ollama
LLM_PROVIDER=cloud

# 阿里百炼（DashScope OpenAI 兼容模式）
DASHSCOPE_API_KEY=sk-your-api-key-here
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DASHSCOPE_MODEL=qwen-turbo

# Ollama（可选，本地部署）
# OLLAMA_BASE_URL=http://localhost:11434/v1
# OLLAMA_MODEL=qwen2.5:7b
```

> **Gmail OAuth 配置**：将 Google Cloud Console 下载的 `credentials.json` 放到项目根目录，首次运行时会弹出浏览器授权，生成 `token.json`。也可运行 `python scripts/setup_gmail.py` 完成配置。

### 3. 安装依赖

```bash
# 后端依赖
pip install -r requirements.txt

# 前端依赖
cd frontend
npm install
cd ..
```

### 4. 启动服务

```bash
# 终端 1：启动后端（默认端口 8000）
$env:PYTHONPATH="."  # Windows PowerShell
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

# 或直接运行
python backend/main.py
```

```bash
# 终端 2：启动前端（默认端口 5173）
cd frontend
npm run dev
```

打开浏览器访问 http://localhost:5173 即可使用。

### 5. Docker 一键启动（推荐）

如果不想手动安装 Python / Node 环境，可使用 Docker 一键启动整个项目。

#### 前置条件

- [Docker](https://docs.docker.com/get-docker/) 20+
- [Docker Compose](https://docs.docker.com/compose/install/) v2+（新版 Docker Desktop 已内置）

#### 操作步骤

1. **准备配置文件**（首次使用）

   ```bash
   # 环境变量
   cp .env.example .env
   # 编辑 .env 填入 DASHSCOPE_API_KEY 等

   # Gmail OAuth 凭据（从 Google Cloud Console 下载）
   # 将 credentials.json 放到项目根目录
   ```

2. **首次 Gmail 授权**（容器内无法弹出浏览器，需在宿主机先完成一次）

   ```bash
   # 在宿主机执行（需本机已装 Python + 依赖）
   pip install -r requirements.txt
   python scripts/setup_gmail.py      # 弹出浏览器完成 OAuth，生成 external/token.json
   # 也可用 python scripts/reauth_gmail.py 重新授权
   ```

3. **一键启动**

   ```bash
   # 构建并后台启动前后端
   docker compose up -d --build

   # 查看日志
   docker compose logs -f

   # 查看服务状态
   docker compose ps
   ```

4. **访问应用**

   | 服务 | 地址 |
   |------|------|
   | 前端 | http://localhost:8080 |
   | 后端 API | http://localhost:8000 |
   | API 文档（Swagger） | http://localhost:8000/docs |

5. **停止与清理**

   ```bash
   # 停止容器
   docker compose down

   # 停止并删除数据卷（清空草稿 / 任务数据库）
   docker compose down -v
   ```

#### Docker 架构说明

```
┌──────────────────────────────────────────────────────┐
│                    宿主机 (Host)                       │
│                                                       │
│   浏览器  ──> :8080  ─────────────────────┐            │
│                                            ▼            │
│   ┌─────────────────────────────────────────┐          │
│   │ smart-email-frontend  (nginx:alpine)    │          │
│   │  - 托管 React 静态文件                   │          │
│   │  - 反向代理 /api/ 到 backend:8000       │          │
│   └────────────────┬────────────────────────┘          │
│                    │                                    │
│                    ▼                                    │
│   ┌─────────────────────────────────────────┐          │
│   │ smart-email-backend  (python:3.11-slim) │          │
│   │  - FastAPI + Uvicorn                    │          │
│   │  - 4 个 Agent + Gmail 客户端             │          │
│   └────────────────┬────────────────────────┘          │
│                    │                                    │
│                    ▼                                    │
│   data/ (挂载卷) → drafts.db / tasks.db                │
└──────────────────────────────────────────────────────┘
```

#### 涉及的 Docker 文件

| 文件 | 作用 |
|------|------|
| [backend/Dockerfile](backend/Dockerfile) | 后端镜像：Python 3.11-slim + 依赖 + 健康检查 |
| [frontend/Dockerfile](frontend/Dockerfile) | 前端镜像：多阶段构建（Node 构建 + Nginx 托管） |
| [frontend/nginx.conf](frontend/nginx.conf) | Nginx 配置：静态文件 + API 反向代理 |
| [docker-compose.yml](docker-compose.yml) | 编排前后端服务、网络、卷挂载 |
| [.dockerignore](.dockerignore) | 构建上下文排除清单（防止敏感文件进镜像） |

#### 常见问题

- **后端启动报 `token.json not found`**：未在宿主机完成 Gmail 授权，请按步骤 2 操作。
- **前端访问 8080 端口被占用**：修改 `docker-compose.yml` 中 `ports: - "8080:80"` 的左侧端口。
- **LLM 调用失败**：检查 `.env` 中 `DASHSCOPE_API_KEY` 是否正确，容器是否能访问外网。
- **国内拉取镜像慢**：可在 Docker Desktop 配置国内镜像加速器。

---

## 📡 API 接口概览

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/health` | 健康检查 |
| `GET` | `/api/emails` | 获取邮件列表 |
| `GET` | `/api/emails/{id}` | 获取单封邮件详情 |
| `POST` | `/api/emails/{id}/mark-read` | 标记邮件为已读 |
| `POST` | `/api/emails/process-one` | 单封邮件智能处理 |
| `POST` | `/api/emails/process` | 批量处理（从 Gmail 读取） |
| `POST` | `/api/emails/process-selected` | 批量处理选中邮件 |
| `GET` | `/api/emails/process/{task_id}/status` | 查询异步处理任务状态 |
| `GET` | `/api/drafts` | 获取草稿列表 |
| `GET` | `/api/drafts/{id}` | 获取草稿详情 |
| `PUT` | `/api/drafts/{id}` | 更新草稿（编辑正文 / 主题 / 收件人） |
| `DELETE` | `/api/drafts/{id}` | 删除草稿 |
| `POST` | `/api/drafts/{id}/send` | 发送草稿邮件 |
| `GET` | `/api/tasks` | 获取任务看板列表 |
| `POST` | `/api/tasks` | 创建任务 |
| `PATCH` | `/api/tasks/{id}` | 更新任务（完成状态 / 备注） |
| `DELETE` | `/api/tasks/{id}` | 删除任务 |
| `POST` | `/api/emails/search` | 自然语言搜索邮件 |
| `GET` | `/api/stats` | 获取 Agent 运行统计 |
| `POST` | `/api/stats/reset` | 重置统计数据 |

> 完整 API 文档见 [docs/api_reference.md](docs/api_reference.md)，启动后端后访问 http://localhost:8000/docs 可查看 Swagger 交互式文档。

---

## 🖼️ 效果展示

### 收件箱 + AI 处理

![收件箱界面](screenshots/inbox.png)

### 智能处理结果

![处理结果](screenshots/process-result.png)

### 草稿编辑

![草稿编辑](screenshots/draft-editor.png)

### 任务看板

![任务看板](screenshots/task-board.png)

---

## 🗺️ 未来规划

### TODO

- [ ] **草稿持久化**：当前草稿存储在内存中，重启丢失。计划接入 SQLite 持久化
- [ ] **多账号支持**：支持配置多个 Gmail 账号
- [ ] **草稿模板**：预设常用回复模板，一键套用
- [ ] **定时处理**：支持定时自动处理新邮件（Cron 定时任务）
- [ ] **邮件规则引擎**：基于分类结果自动执行操作（如自动归档通知类邮件）
- [ ] **评估框架完善**：补充更多评估指标（准确率 / 召回率 / F1）
- [ ] **用户反馈闭环**：用户可对草稿评分，用于微调提示词
- [ ] **多语言支持**：支持英文邮件处理
- [ ] **WebSocket 实时推送**：处理进度实时推送，替代轮询
- [ ] **部署方案**：Docker Compose 一键部署

---

## ⚠️ 尚未完善的部分

以下是当前项目已知的不完善之处，欢迎贡献：

| 模块 | 现状 | 待改进 |
|------|------|--------|
| 草稿存储 | 内存存储（OrderedDict），重启丢失 | 接入 SQLite / 数据库持久化 |
| 任务存储 | JSON 文件持久化，无并发保护 | 加文件锁或迁移数据库 |
| `requirements.txt` | 缺少 `fastapi`、`uvicorn`、`pydantic` 等核心依赖 | 补全依赖声明 |
| 截图 | 已补充 5 张运行截图 | 可补充更多场景截图（如搜索、统计中心） |
| 测试覆盖 | 部分模块缺少单元测试 | 补充 Agent / Service 层测试 |
| 前端组件 | `frontend/src/components/` 下存在 `.vue` 文件（历史遗留），实际使用 React | 清理无用文件 |
| 错误处理 | 部分边界场景未覆盖 | 完善异常处理与用户提示 |
| 评估报告 | 评估框架已搭建但数据集有限 | 扩充评估数据集 |

---

## 🛠️ 我和 AI 协作搭建这个 Agent 的过程

> 本节记录项目从「初版搭建完成」到「功能完善 + 开源」的完整协作过程。所有功能迭代、Bug 修复、架构优化均在 AI 辅助下完成，按时间线复盘，便于回溯设计决策与踩坑经验。

### 📌 协作背景

| 项 | 说明 |
|----|------|
| 角色 | 我（需求方 + 验收方） + AI（实现 + 测试 + 排查） |
| 协作方式 | 自然语言描述问题 → AI 读代码定位根因 → 给出修改方案 → 我验收 → 浏览器实操验证 |
| 工具链 | Trae IDE + AI 编码助手（含浏览器自动化、Shell、MCP 工具） |
| 代码现状 | 128 个文件，约 30000 行，4 Agent + React 前端 + FastAPI 后端 |

---

### 📅 阶段一：核心 Bug 修复（Agent 输出质量）

初版 Agent 跑通后，发现多个影响输出质量的问题，逐一修复。

#### Bug 1：分类器置信度超出 0-1 范围

- **现象**：分类器返回 `confidence = 1.7`，不符合 [0, 1] 约定
- **根因**：LLM 偶发返回大于 1 的浮点数，代码未做边界钳制
- **修复**：在 [email_classifier.py](agents/classifiers/email_classifier.py) 的 `_sanitize_result()` 中加边界判断，`<0` → `0`，`>1` → `1`；同时在 system_prompt 明确「confidence 必须是 0.0-1.0」
- **教训**：**LLM 输出永远不能假设符合约束**，所有数值字段必须 sanitize

#### Bug 2：摘要器多「大家好」

- **现象**：生成的摘要开头出现重复问候语，如「大家好大家好，本周例会...」
- **根因**：邮件原文已有「大家好」问候，摘要器拼接时未去除
- **修复**：在 [email_summarizer.py](agents/summarizers/email_summarizer.py) 新增 `_strip_greetings()` 方法，处理开头和中间位置的问候语，短邮件路径也调用
- **教训**：摘要生成要主动去噪，而非原样拼接

#### Bug 3：草稿没存（action_items 有，但草稿为空）

- **现象**：处理结果 JSON 中有 `action_items`，但草稿箱里看不到草稿
- **根因**：`DraftService.create_from_process_result()` 未被正确调用
- **修复**：在 [email_orchestrator.py](agents/orchestrator/email_orchestrator.py) 的 `process_one()` 加日志确认调用链路，并在批量处理状态接口加 `_drafts_saved` 幂等标记，避免重复处理时跳过草稿写入

---

### 📅 阶段二：显示与交互问题修复

#### Bug 4：草稿置信度显示 170

- **现象**：草稿卡片置信度显示 170（应为 0-100 或 0-1）
- **根因**：drafter 的 `calculate_confidence()` 返回原始分未归一化
- **修复**：在 [email_drafter.py](agents/drafters/email_drafter.py) 将 score 归一化到 0-100

#### Bug 5：摘要显示异常

- **现象**：摘要前端显示格式错乱
- **修复**：调整摘要数据结构 + 前端渲染逻辑

---

### 📅 阶段三：前端性能与状态管理优化

这一阶段重点解决用户体验问题，是协作中改动最大的部分。

#### 优化 6：收件箱返回重复请求

- **现象**：从其他页面切回收件箱，每次都重新发请求，等待时间长
- **根因**：React 路由切换时组件卸载重建，丢失已加载的数据
- **方案**：改用 **React keep-alive 模式**
  - 在 [App.tsx](frontend/src/App.tsx) 用 `mounted` 状态集合管理已访问页面
  - 通过 CSS `hidden` 控制显隐，而非卸载组件
  - 切回收件箱直接显示缓存数据，不发新请求
- **效果**：页面切换秒级响应，无白屏等待

#### 优化 7：任务看板 / 草稿箱自动刷新

- **现象**：AI 处理后，任务看板和草稿箱需手动刷新才看到新内容
- **修复**：为 TaskBoardPage、DraftsPage 加 `visible` prop
  - `useEffect` 监听 `visible` 变化（false → true），自动触发 `load()`
  - 切回页面时自动加载最新数据，无需手动点刷新

#### Bug 8：草稿删除逻辑错误

- **现象**：点第一封草稿的删除按钮，删的是列表最末尾的草稿
- **根因**：删除回调闭包捕获了循环变量，索引错位
- **修复**：在 [App.tsx](frontend/src/App.tsx) 修正删除回调，确保传 `draft.id` 而非循环索引

#### Bug 9：任务看板 / 草稿箱重复数据

- **现象**：AI 分析一次邮件，任务看板和草稿箱出现多张重复卡片
- **根因**：批量处理时幂等性失效，同一封邮件被多次写入
- **修复**：
  - [task_store.py](external/task_store.py) 的 `add()` 加基于 `source_email_id + action` 的去重
  - [process.py](backend/api/routes/process.py) 加 `_drafts_saved` 标记，避免重复处理时跳过草稿写入

---

### 📅 阶段四：跨页面状态一致性

#### Bug 10：收件箱处理状态显示问题

- **现象**：AI 处理后点「查看详情」，收件箱里这封邮件没有显示「已处理」徽章
- **根因**：后端 `process_selected` 把邮件 id 清空，处理结果缺少原始 email_id，前端无法回溯标记
- **修复**：
  - 在 [App.tsx](frontend/src/App.tsx) 的 `batchProcess` 中直接记录选中邮件 ID 集合
  - 处理完成后直接标记为「已处理」，不依赖后端返回结构
  - `processedIds` 跨页面持久保留，切换不丢失

#### Bug 11：任务卡片数量正确但需手动刷新

- **现象**：处理完邮件后，任务看板数量对，但要手动刷新才看到
- **修复**：引入 `processVersion` 计数器跨页面通信
  - ProcessPage 处理完成时调用 `onProcessingComplete()`，计数器 +1
  - InboxPage、TaskBoardPage 监听 `processVersion` 变化，自动触发刷新
  - 实现「处理完成 → 多页面同步更新」的联动效果

---

### 📅 阶段五：功能扩展

#### 功能 12：草稿邮件文字编辑

- **需求**：用户希望对 AI 生成的草稿进行二次编辑
- **实现**：
  - **后端**：[draft_service.py](backend/services/draft_service.py) 新增 `update()` 方法，支持部分更新（subject / to / cc / body / tone），线程安全
  - **后端**：[drafts.py](backend/api/routes/drafts.py) 新增 `PUT /api/drafts/{draft_id}` 路由
  - **前端**：[App.tsx DraftsPage](frontend/src/App.tsx) 草稿卡片加编辑按钮，进入编辑模式后显示表单（主题 / 收件人 / 抄送 / 正文 + 字符计数），保存调用 PUT 接口，乐观更新
- **验证**：编辑内容保存后刷新页面，数据持久化正常

---

### 📅 阶段六：文档与开源

#### 任务 13：生成 README.md

- 按 12 个章节结构生成完整 README（项目简介 / 核心功能 / 技术栈 / 架构设计 / 项目结构 / 快速开始 / API 概览 / 效果展示 / 未来规划 / 贡献指南 / 许可证）
- 同步生成 `.env.example`（之前缺失）
- 风格：中文 + 适当 emoji + Badge 徽章 + 表格 + 代码块标语言

#### 任务 14：浏览器自动截图替换占位符

- 用浏览器自动化工具，启动前后端服务后逐页截图：
  1. 导航到收件箱 → 截 `overview.png` / `inbox.png`
  2. 选邮件 → 点 AI 处理 → 点查看详情 → 截 `process-result.png`
  3. 切草稿箱 → 点编辑 → 截 `draft-editor.png`
  4. 切任务看板 → 截 `task-board.png`
- 5 张截图全部保存到 `screenshots/`，替换 README 中的占位符
- **难点**：`browser_take_screenshot` 工具偶发 IDE Command timeout，通过拆分操作步骤（导航 → 等待 → 单独截图）绕过

#### 任务 15：推送到 GitHub

- **推送前安全检查**：
  - 扫描硬编码 `sk-*` API Key：0 处命中
  - 扫描 `client_secret` / `refresh_token` 真实值：0 处命中
  - `git check-ignore` 验证 5 个敏感文件全部被忽略
  - 暂存区 128 个文件，无敏感文件
- **.gitignore 补充**：原文件漏了 `data/*.json`，补充避免用户任务数据泄露
- **代理配置**：用户 `.env` 配了代理 `127.0.0.1:10808`，但 git 默认不读 `.env`，为仓库设置 `http.proxy` / `https.proxy`
- **推送结果**：`0045f6a feat: 初始化智能邮件Agent项目` → `origin/main`，128 个文件，29858 行

---

### 📅 阶段七：存储层改造 — 内存/JSON → SQLite

#### 背景

随着邮件数量增长，原内存存储（OrderedDict）和 JSON 文件存储出现以下问题：
- 服务重启数据丢失（草稿箱）
- JSON 文件并发写入风险
- 全量遍历查询性能下降
- 无索引，无法高效按 source_email_id / status 查询

#### 改造范围

| 模块 | 改造前 | 改造后 | 文件 |
|------|--------|--------|------|
| 草稿箱 | OrderedDict 内存存储 | SQLite 持久化 | [draft_service.py](backend/services/draft_service.py) |
| 任务看板 | JSON 文件存储 | SQLite 持久化 | [task_store.py](external/task_store.py) |

#### 关键设计

1. **数据库文件**：统一放 `data/` 目录（`data/drafts.db`、`data/tasks.db`）
2. **自动建表**：`CREATE TABLE IF NOT EXISTS`，服务启动即用
3. **索引加速**：在 `source_email_id`、`created_at`、`status` 上建索引；任务表额外建 `UNIQUE INDEX (source_email_id, action)` 保证幂等去重
4. **线程安全**：所有操作加 `threading.Lock`
5. **幂等去重**：
   - 草稿箱：基于 `source_email_id` 去重（无 ID 时用 to+subject+sender 兜底）
   - 任务看板：基于 `source_email_id + action` 联合去重（无 ID 时用 subject+sender+action 兜底）
6. **淘汰逻辑**：草稿箱超过 200 条自动淘汰最早的（按 created_at 升序）
7. **API 完全兼容**：所有方法签名和返回类型保持不变，前端无需改动

#### 测试验证

| 测试类型 | 文件 | 用例数 | 通过率 |
|---------|------|--------|--------|
| 单元测试 | [test_sqlite_migration.py](tests/test_sqlite_migration.py) | 33 | 100% |
| API 实测 | [test_api_live.py](scripts/test_api_live.py) | 12 接口 | 100% |

测试覆盖维度：CRUD / 幂等去重 / 淘汰逻辑 / 持久化（跨实例重启）/ 排序 / 边界场景 / 线程安全

详细测试报告：[SQLite 改造单元测试报告](docs/sqlite_migration_test_report.md)

#### 发现并修复的问题

| 问题 | 根因 | 修复 |
|------|------|------|
| 幂等去重误判 | 无论是否有 source_email_id 都执行兜底匹配，导致不同邮件同主题被误判 | 改为 `if source_email_id: 按ID去重 else: 兜底匹配`，互斥执行 |
| 路由访问内部属性 | `drafts.py` 直接访问 `drafts._drafts`（原 OrderedDict）获取总数 | 为 DraftService 新增 `count()` 方法，路由改用 `drafts.count()` |

#### 回滚方案

改造前已生成 `.bak` 备份文件，可一键回滚：

```bash
# 恢复原文件
Copy-Item backend\services\draft_service.py.bak backend\services\draft_service.py -Force
Copy-Item external\task_store.py.bak external\task_store.py -Force
# 删除 SQLite 数据文件（可选）
Remove-Item data\drafts.db, data\tasks.db -ErrorAction SilentlyContinue
```

---

### 🎯 协作方法论总结

整个协作过程验证了几条关键经验：

| 原则 | 说明 |
|------|------|
| **LLM 输出不可信** | confidence、分类、字段格式都需要 sanitize，不能假设 LLM 严格遵守 prompt |
| **幂等性优先** | 任何可能被重复调用的接口（批量处理、任务写入）都要有去重机制，基于业务唯一键（如 `source_email_id + action`） |
| **前端状态保活** | 频繁切换的页面用 keep-alive 模式（CSS 显隐）比组件卸载重建体验好得多 |
| **跨页面通信用计数器** | 比轮询 / WebSocket 简单，适合「一次性通知多页面刷新」场景 |
| **推送前必须安全扫描** | 硬编码密钥扫描 + `git check-ignore` 验证 + 暂存区敏感文件检查，三重保险 |
| **AI 协作分工** | AI 负责「读代码定位根因 + 给方案 + 写代码 + 浏览器验证」，人负责「描述问题 + 验收结果 + 决策方向」 |

---

### 📊 最终成果

| 指标 | 数值 |
|------|------|
| 协作修复 Bug 数 | 11 个 |
| 新增功能 | 1 个（草稿编辑） |
| 存储层改造 | 1 次（内存/JSON → SQLite） |
| 生成文档 | README.md + .env.example + 测试报告 |
| 自动截图 | 5 张 |
| 单元测试用例 | 33 个（100% 通过） |
| API 实测接口 | 12 个（100% 通过） |
| 提交文件数 | 128 个 |
| 代码总行数 | ~30000 行 |
| 推送 commit | `0045f6a feat: 初始化智能邮件Agent项目` |

---

## 🤝 贡献指南

欢迎提交 Issue 和 Pull Request！

### 贡献流程

1. **Fork** 本仓库
2. 创建特性分支：`git checkout -b feature/amazing-feature`
3. 提交更改：`git commit -m 'feat: add amazing feature'`
4. 推送分支：`git push origin feature/amazing-feature`
5. 提交 **Pull Request**

### 开发规范

- **提交信息**：遵循 [Conventional Commits](https://www.conventionalcommits.org/) 规范
  - `feat:` 新功能
  - `fix:` Bug 修复
  - `docs:` 文档更新
  - `refactor:` 代码重构
  - `test:` 测试相关
- **代码风格**：Python 遵循 PEP 8，TypeScript 遵循项目 ESLint 配置
- **测试**：新增功能请附带测试用例

### 本地开发

```bash
# 运行测试
python -m pytest tests/ -v

# 运行评估
python scripts/run_evaluation.py

# 前端类型检查
cd frontend && npx tsc --noEmit
```

---

## 📄 许可证

本项目采用 [MIT License](LICENSE) 开源协议。

---

## 🙏 致谢

- [阿里百炼 DashScope](https://dashscope.aliyun.coms/) — 提供 qwen-turbo 大模型 API
- [Gmail API](https://developers.google.com/gmail/api) — 邮件读取与发送
- [FastAPI](https://fastapi.tiangolo.com/) — 高性能 Python Web 框架
- [React](https://react.dev/) — 前端 UI 框架
- [Tailwind CSS](https://tailwindcss.com/) — 原子化 CSS 框架

---

<div align="center">

**如果这个项目对你有帮助，请给个 ⭐ Star！**

</div>

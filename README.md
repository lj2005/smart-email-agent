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
# ===== Gmail API =====
GMAIL_CREDENTIALS_PATH=./credentials.json
GMAIL_TOKEN_PATH=./external/token.json
GMAIL_SCOPES=https://www.googleapis.com/auth/gmail.readonly,https://www.googleapis.com/auth/gmail.send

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

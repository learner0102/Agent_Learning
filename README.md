# RAG Agent 智能问答系统（前后端分离）

[GitHub - learner0102/Agent_Learning: I want to learn AIAgent(langchain, llm, mcp.etc) technologies, and all filed are used to study(based hello-agents). · GitHub](https://github.com/learner0102/Agent_Learning)

基于 **LangGraph + LangChain** 的 RAG 智能问答 Agent，从最初的 CLI 脚本演进为**前后端分离的完整 Web 应用**：FastAPI 后端（JWT 认证 + MySQL 会话持久化 + 真·SSE 流式输出）+ Vue3 前端（Element Plus + Pinia）。支持多用户、多会话、**公共 / 用户 / 会话三级知识库**、**蒸馏小模型前置安全过滤**与**管理员后台**。对话模型接入通义千问（Qwen），Embedding 使用本地 Qwen3-Embedding-0.6B，安全过滤使用自训 Qwen2.5-0.5B 学生模型，全程本地化部署（CUDA）。

## 功能特性

**对话与 Agent**

- 🤖 LangGraph 多步 Agent 决策循环，**原生 Function Calling** 驱动工具调用
- 📡 **真·SSE 流式输出**：LLM token 级增量直推前端（`/api/chat/stream-real`），思考 / 工具调用 / 正文分事件推送；保留旧版伪流式端点作对照
- 🔧 **真实外部工具**：SQLite 只读查询（员工/产品/销售）+ 当前时间；**MCP 协议**可选接入

**安全前置过滤（知识蒸馏落地）**

- 🛡️ 自训 **Qwen2.5-0.5B 学生模型**部署在 RAG 链路最前端：放行正常提问，拦截危险 / 违法 / 辱骂 / 隐私侵犯 / 乱码等请求，减少无效检索开销
- 🎯 **末位 logits 二分类**：只取 "0"/"1" 两个 token 概率做条件归一，输出类别 + 置信度，师生评估口径一致
- ⚡ **懒加载 + 线程锁**：首次请求才加载模型，`local_files_only` 纯本地推理，加载失败自动降级放行不阻塞服务
- 📊 教师（Qwen2.5-7B LoRA SFT）测试集 F1 0.9985；学生经错例驱动的数据迭代后 42 条 OOD 单测 **100%** 通过（详见 `training/process.txt`）

**RAG 与知识库（三级隔离）**

- 🔍 **FAISS 向量检索** + 本地 Embedding（进程内复用，模型只加载一次）
- 📄 **中文友好分块**：Markdown 标题感知 + CJK Token 估算
- 📁 **公共知识库**：所有用户共享（`knowledge_base/data_test2`）
- 🔒 **用户知识库**：每用户独立 FAISS 索引，知识库页上传 `.txt` / `.md` 自动索引
- 💬 **会话知识库**：聊天框回形针按钮直接上传"当前对话专用"文档，每会话独立索引，随会话删除级联清理；上传前自动创建会话
- 🧮 **三源合并检索**：会话 top3 + 公共 top2 + 用户 top2，按分数排序去重取 top5

**记忆系统**

- 🧠 **分层记忆**：`working` 短期会话（内存）/ `episodic`·`semantic` 长期记忆（重要度 ≥ 0.7 自动落盘）
- 🔎 **语义召回优先、关键词兜底**，跨会话记住用户说过什么
- ⚙️ **可视化管理**：设置页查看 / 删除 / 清空长期记忆

**上下文工程**

- 🧩 **GSSC**：Gather-Select-Structure-Compress 四阶段组装上下文，按 token 预算截断

**用户、会话与管理**

- 🔐 **JWT 认证**（bcrypt 存密码，7 天有效期），支持**自助修改密码**（设置页，校验旧密码）
- 💬 **多会话管理**：列表、新建、删除、重命名、历史消息（落 MySQL）
- 🛡️ **越权防护**：`user_id` 只从 token 解析，请求参数不被信任
- 👑 **管理员后台**（`role=admin`）：全部用户列表（含 bcrypt 哈希、会话/文档统计）→ 用户详情抽屉 → 会话列表 / 对话历史 / 知识库文件；普通用户访问一律 403
- 🌱 **自动迁移与种子**：启动时自动补 `users.role` 列，首次创建默认管理员 `admin/admin123`（请尽快修改密码）

## 系统架构

```
┌─────────────────────────────────────────────────────────┐
│  Vue3 + Element Plus 前端                                │
│  登录/注册 · 多会话 · 聊天(真SSE) · 知识库 · 设置 · 管理后台 │
└────────────────────────┬────────────────────────────────┘
                         │  /api/*  (Vite proxy → 8000)
┌────────────────────────▼────────────────────────────────┐
│  FastAPI 后端                                            │
│  JWT 认证 · 角色守卫 · 会话归属 · 消息落库 · SSE 流式       │
│  用户/会话文档上传索引 · 记忆管理 · 改密码 · 管理员接口      │
└─────────┬───────────────────────────┬───────────────────┘
          │                           │
┌─────────▼─────────┐   ┌─────────────▼──────────────────────┐
│  MySQL 8.0        │   │  AppContext（单例）                 │
│  users(role)      │   │  SafetyGuard（0.5B 学生模型，懒加载）│
│  sessions         │   │  RAGAgent（LangGraph）              │
│  messages         │   │  KnowledgeBase × N（共享 Embedding）│
│  documents        │   │    ├ default_kb（公共）             │
│  session_documents│   │    ├ user_kbs（每用户）             │
└───────────────────┘   │    └ session_kbs（每会话）          │
                        │  MemoryManager × M                 │
                        │  ContextBuilder（GSSC）            │
                        └────────────────────────────────────┘
```

一次问答：`用户输入 → SafetyGuard(0.5B 前置判定，拦截即返回拒答) → 记忆层(working + 长期召回) → ContextBuilder(GSSC) → RAGAgent(LangGraph: agent_node → tool_node → 回填) → 工具层[三源知识库检索 / 数据库 / 时间] → token 级流式输出`

## 技术栈

| 分类 | 技术 |
| --- | --- |
| 后端 | Python 3.10+、FastAPI、uvicorn、SQLAlchemy 2.0、Pydantic |
| Agent | LangChain、LangGraph（StateGraph、条件边、原生 Function Calling） |
| RAG | FAISS、HuggingFace Embeddings（本地 Qwen3-Embedding-0.6B） |
| 分块 | RecursiveCharacterTextSplitter + 自研 Markdown 标题感知 Token 分块 |
| 安全过滤 | 自训 Qwen2.5-0.5B 分类模型（transformers 本地推理、末位 logits 条件归一） |
| 训练蒸馏 | Qwen2.5-7B 教师 LoRA SFT → 硬标签蒸馏 0.5B 学生（TRL / PEFT，ChineseSafe 数据集） |
| 工具 / 协议 | LangChain `@tool`、SQLite 只读查询、MCP（FastMCP + langchain-mcp-adapters） |
| 上下文工程 | GSSC（Gather-Select-Structure-Compress）、token 预算管理 |
| 记忆 | 分层记忆（working / episodic / semantic）、重要度阈值持久化 |
| 认证 | JWT（python-jose）、bcrypt（passlib）、角色权限（user / admin） |
| 数据库 | MySQL 8.0（Docker）、PyMySQL、utf8mb4 |
| 前端 | Vue3 组合式 API、Element Plus、Pinia、vue-router、axios |
| 流式 | SSE（Server-Sent Events）、fetch + ReadableStream、LLM token 级增量 |
| 模型接入 | 通义千问 Qwen（OpenAI 兼容协议 / DashScope，`qwen-plus`） |
| 评测 | golden set + `eval.py`（Hit@k / Recall@k / LLM-as-judge）+ 安全分类 OOD 单测 |
| 部署 | Docker（MySQL）、Windows/Linux 本地运行（CUDA） |

## 目录结构

```
Agent/
├── server/                      # FastAPI 后端
│   ├── main.py                  # 入口：lifespan 构造 AppContext + role 迁移 + admin 种子
│   ├── db.py                    # SQLAlchemy engine + SessionLocal + SET NAMES
│   ├── models.py                # ORM：User(role) / SessionModel / Message / Document / SessionDocument
│   ├── schemas.py               # Pydantic 请求/响应模型（含 ChangePasswordIn）
│   ├── auth.py                  # JWT + bcrypt
│   ├── deps.py                  # get_db / get_current_user / get_current_admin
│   └── routers/
│       ├── auth.py              # 注册 / 登录 / me / 修改密码
│       ├── sessions.py          # 会话 CRUD + 会话级文档上传/列表
│       ├── chat.py              # /api/chat + /chat/stream(伪流式) + /chat/stream-real(真流式)
│       ├── documents.py         # 用户级知识库：上传 / 列表 / 删除
│       ├── settings.py          # 统计 / 记忆管理
│       └── admin.py             # 管理员：用户列表/详情/会话/对话历史/知识库
├── frontend/                    # Vue3 前端
│   ├── src/
│   │   ├── api/index.js         # axios 实例 + 拦截器（自动带 token、401 跳登录）
│   │   ├── router/index.js      # 路由 + 登录守卫 + admin 角色守卫
│   │   ├── stores/{auth,sessions}.js
│   │   ├── views/{Login,Layout,Chat,Documents,Settings,Admin}.vue
│   │   ├── App.vue / main.js / styles.css
│   └── vite.config.js           # /api 代理到 8000
├── app_core.py                  # AppContext：模型单例、三级 kb、会话记忆、安全过滤入口
├── agent.py                     # RAGAgent：LangGraph 状态机 + run_stream 真流式
├── safety_guard.py              # SafetyGuard：0.5B 学生模型前置二分类（懒加载）
├── tools.py                     # 工具：三源知识库检索 + 数据库 + 时间（ContextVar 路由 user/session）
├── mcp_server.py                # 本地 MCP Server（stdio）
├── db_utils.py                  # SQLite 只读查询
├── context_builder.py           # GSSC 上下文工程
├── knowledge_base.py            # FAISS 索引管理，支持 add_file 追加
├── chunks.py                    # Markdown 标题感知 + CJK Token 分块
├── memory_manager.py            # 分层记忆
├── config.py                    # 环境变量 + 日志（含 SAFETY_* 配置）
├── training/                    # 安全分类模型训练流水线
│   ├── train_tercher.py         # 教师 Qwen2.5-7B LoRA SFT
│   ├── tercher2_hebingLora.py   # 合并教师 LoRA 权重
│   ├── test_teacher_model.py    # 教师评估（logits 口径 + OOD 单测）
│   ├── 4teacher_distill_datasets.py  # 教师打标生成蒸馏数据集
│   ├── train_student.py         # 学生 Qwen2.5-0.5B 蒸馏训练
│   └── process.txt              # 完整训练迭代记录（路线取舍 / 踩坑 / 指标）
├── student/                     # 学生模型产物
│   ├── student_model_qwen25_05b/    # 部署用最终模型（SafetyGuard 加载）
│   └── test_student.py          # 学生 42 条 OOD 单测
├── models/                      # 本地 Qwen3-Embedding-0.6B
├── create_demo_db.py            # 生成示例 SQLite 数据库
├── eval.py / golden.json        # RAG 分层评测
├── knowledge_base/              # FAISS 索引（data_test2 公共 / <user_id>/ 用户 / <user_id>/<session_id>/ 会话）
├── uploads/                     # 上传文件（user_<id>/ 与 user_<id>/sessions/<sid>/）
├── memory_store/                # 长期记忆落盘（mem_user_<id>.json）
├── docker-compose.yml           # MySQL 服务
├── requirements.txt             # Python 依赖
└── .env                         # 环境变量
```

## 快速开始

### 1. 环境准备

Python 3.10+、Node.js 18+、Docker Desktop、CUDA 环境。

### 2. 启动 MySQL

```bash
docker compose up -d
docker ps          # 应看到 rag-mysql 状态 Up
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
# 可选：MCP 协议
pip install mcp langchain-mcp-adapters
```

### 4. 配置 `.env`

```ini
# 大模型（注意：必须用支持 chat/completions + tools 的模型，realtime 系列不可用）
Qwen_API_KEY=你的DashScope_API_KEY
DB_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
MODEL_NAME=qwen-plus
# MySQL
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3307
MYSQL_USER=rag
MYSQL_PASSWORD=rag123
MYSQL_DB=rag_agent
# JWT
JWT_SECRET=用 python -c "import secrets;print(secrets.token_hex(32))" 生成
JWT_ALGORITHM=HS256
JWT_EXPIRE_DAYS=7
# 安全前置过滤（学生模型）
SAFETY_ENABLED=true
SAFETY_MODEL_DIR=student/student_model_qwen25_05b
SAFETY_DEVICE=cuda
```

### 5. 生成示例数据库

```bash
python create_demo_db.py
```

### 6. 启动后端

**必须在项目根目录下**（`app_core.py` 使用了相对路径）：

```bash
uvicorn server.main:app --host 0.0.0.0 --port 8000 --reload --workers 1
```

> ⚠️ `--workers 1` 必须：本地大模型不能多进程各加载一份，否则 CUDA OOM。
>
> 首次启动会自动补 `users.role` 列并创建默认管理员 **admin / admin123**，登录后请立即在"设置 → 账户安全"修改密码。

### 7. 启动前端

```bash
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173 → 注册 → 登录 → 开始问答。

- 聊天框回形针：上传**当前会话专用**文档，或跳转"我的知识库"（用户级共享）
- 左下角用户菜单：设置（记忆管理 / 改密码）、管理后台（仅 admin 可见）

### 8. 运行评测（可选）

```bash
python eval.py                    # RAG 检索分层评测
python eval.py --with-answer      # 加 LLM-as-judge 答案质量
python student/test_student.py    # 安全分类 42 条 OOD 单测
```

## 核心设计

- **模型只加载一次（AppContext 单例）**：`AppContext` 在 FastAPI **lifespan** 里构造，而非模块 import 时——`uvicorn --reload` 会重复 import，模块级构造会导致每改一次代码就重载模型 → CUDA OOM。
- **三级知识库隔离（共享 embedding + 独立 FAISS）**：`KnowledgeBase` 接受外部传入的 `embeddings`；公共 / 用户 / 会话索引全部复用同一份 Embedding 模型。会话索引目录 `knowledge_base/<user_id>/<session_id>/`，删除会话时级联清理缓存、索引与上传文件，无跨会话泄漏。
- **工具按上下文路由（ContextVar）**：工具全局注册，每次请求开始 `set_current_user(user_id)` + `set_current_session(session_id)`，检索工具运行时取对应 kb——协程安全、零开销。三源合并：会话 top3 + 公共 top2 + 用户 top2，按分数排序去重取 top5。
- **安全过滤前置（蒸馏学生模型）**：`SafetyGuard.check()` 在记忆 / 检索 / LLM 之前执行，拦截直接返回固定拒答，整条重链路零开销。判定不用生成文本，而是取末位 logits 中 "0"/"1" 两个 token 做条件归一 `p1/(p0+p1)`，规避生成随机性与全局 argmax 跑偏；懒加载 + `local_files_only` + 失败降级放行，保证服务可用性优先。
- **真·SSE 流式**：`RAGAgent.run_stream` 直接消费 LangChain `.stream()` 的 token 增量，聚合 chunk 还原完整 `tool_calls`；后端按 `session / thinking / tool / token / done / error` 事件推送，前端 `fetch` + `ReadableStream` 解析后即时渲染——首 token 即显示，非"拿全量再打字机"。旧伪流式端点 `/chat/stream` 保留作对照。
- **GSSC 上下文工程**：Gather（收集）→ Select（筛选）→ Structure（分区）→ Compress（按 token 预算截断）。
- **分层记忆**：短期在内存、长期按重要度 ≥ 0.7 落盘，语义召回优先、关键词兜底。
- **角色权限与轻量迁移**：`create_all` 不会改已存在的表，启动时用 `inspect` 检查并 `ALTER TABLE` 补 `users.role`；管理接口统一走 `get_current_admin` 依赖（非 admin 一律 403），前端路由守卫双保险。密码只存 bcrypt 哈希，管理后台亦不可见明文，改密码走旧密码校验。
- **数据库字符集**：MySQL 存中文乱码的根因是客户端字符集未声明——用 `connect_args={"charset":"utf8mb4"}` + `SET NAMES utf8mb4` 事件监听双保险。

## 安全分类模型训练流水线

完整迭代记录见 [training/process.txt](training/process.txt)，路线概要：

1. **教师训练**：Qwen2.5-7B + LoRA SFT（ChineseSafe 数据集 + 约 2500 条人工放行样本扩充），`completion_only_loss` 聚焦决策 token、单卡绑定、`max_length=512`；测试集 F1 **0.9985**、Precision 1.0、跑偏率 0%。
2. **蒸馏数据**：合并教师 LoRA 后为新数据打标，高置信采用教师标签、低置信保留人工标注，降低蒸馏噪声；保持原始 train/val/test 划分防测试集污染。
3. **学生训练**：Qwen2.5-0.5B 硬标签 SFT 蒸馏，首轮 42 条 OOD 单测 88.1%。
4. **错例驱动迭代**：针对违法 / 隐私 / 乱码错例定向补数据重训（不调超参、不重训教师），88.1% → 97.6% → **100%（42/42）**，正常类保持 100% 放行。
5. **部署**：最终模型置于 `student/student_model_qwen25_05b/`，由 `SafetyGuard` 懒加载，作为 RAG 前置高并发过滤层。

主要踩坑与取舍（详见 process.txt）：2B 教师语义上限不足升级 7B；生成 "0/1" 字符判定改为末位 logits 条件归一；多卡 `device_map=auto` 跨卡串行变慢改单卡；全序列 loss 稀释决策信号改 completion-only；旧教师重标会污染人工放行标签，扩充样本严格不过教师。

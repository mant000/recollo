# 技术选型

## 1. Backend

| 项目 | MVP 选型 | 原因 |
|---|---|---|
| 编程语言 | Python 3.12 | 文档解析、LLM 调用、后台任务生态成熟，适合快速构建上下文引擎 |
| Web 框架 | FastAPI | OpenAPI 友好，适合 Web Console、HTTP API 和外部调用 |
| ORM | SQLAlchemy 2.x | 类型清晰、迁移友好、适合模块化单体 |
| Migration | Alembic | 管理数据库版本 |
| 数据库 | PostgreSQL 16 | 同时承担业务数据、全文/模糊检索、JSONB 元数据和审计数据 |
| 队列 | DB-backed Task Queue（tasks 表 + Worker 轮询/抢占） | MVP 避免 Redis/Kafka；任务量上升后可替换为 Redis Queue/Celery |
| 缓存 | 进程内 LRU + DB 持久化状态 | MVP 避免外部缓存依赖；缓存模型状态、Prompt、配置和短期检索结果 |
| 后台 Worker | Python Worker 进程 | 与 Backend 共用领域服务，执行解析、索引、删除、AI 长任务 |
| 鉴权 | Session Cookie + API/MCP Token | Web 使用登录态，开放接口使用 Token |
| 密码哈希 | Argon2id 或 bcrypt | 满足密码安全存储 |

说明：MVP 不引入微服务、Kubernetes、Kafka。PostgreSQL 是唯一必须的基础服务，配合本地文件系统即可单机运行。

## 2. Frontend

| 项目 | MVP 选型 | 原因 |
|---|---|---|
| 框架 | React + TypeScript + Vite | 开发快、生态稳定、适合管理台 |
| UI 方案 | Tailwind CSS + shadcn/ui 风格组件 | 快速构建一致的表单、表格、弹窗、Tabs、Toast |
| 数据请求 | TanStack Query | 任务状态、列表分页、重试和缓存管理清晰 |
| 路由 | React Router | Web Console 页面足够 |
| 文件上传 | 原生 multipart + 进度事件 | 支持单文件、多文件、拖拽和进度 |
| 状态展示 | 轮询任务状态，后续可加 SSE | MVP 简单可靠 |
| AI 工作台布局 | 中央模型输出/回答窗口、底部对话窗口、侧边文件资源管理器、顶部紧凑文件入口、按需打开的文件页/来源页 | 让用户的主路径始终是提问和查看模型回答，同时保留文件夹级 Scope、文件、正文块和回答来源的统一定位模型 |

Web Console 需要基础响应式布局，移动端至少支持登录、上传/打开来源、问答、查看来源和 token。桌面端默认进入 IDE-like AI Workspace：中央区域是模型主窗口，用于展示回答、生成结果和推理状态；底部是对话输入/会话窗口；侧边是文件资源管理器，展示数据源、文件夹树和文件状态；顶部工具栏提供小窗口入口，例如“打开文件夹”“上传文件”“连接数据源”“模型配置”。本地模式优先通过“打开文件夹”直接接入目录；云端模式保留上传文件和服务器目录接入。文件正文不是默认主屏，而是像 IDE 页面/标签一样按需打开：点击侧边文件或回答来源后，打开文件页，正文按 Locator Chunk 渲染为色块；后续问答来源可以在侧边文件树节点、文件页标签和正文色块上以小红点/徽标等 Source Marker 标出。

## 3. Storage

### 3.1 文件存储结构

MVP 使用本地/服务器文件系统作为托管存储：

```text
data/
  originals/
    yyyy/mm/{file_id}/{version_no}/original.ext
  extracted/
    {file_id}/{version_no}/document.json
  exports/
    generated/{task_id}.md
  temp/
  logs/
```

数据库保存 storage_key、原始文件名、content_hash、大小、来源和版本信息。真实磁盘路径只由 File Service 解析，API 不直接暴露任意路径。

### 3.2 本地模式

- 管理员可配置 data 目录。
- 管理员可添加本地目录为 data_source。
- 本地目录文件不强制复制到 originals，但需要记录 source_path、content_hash、mtime。
- 为保证可追溯与版本一致性，解析时可保存提取结果快照。

### 3.3 云端模式

- 页面上传文件保存到服务器托管目录。
- 普通用户不需要 SSH 或服务器路径知识。
- 文件下载必须经过鉴权。
- MVP 不内置 S3/OSS；未来可通过 Storage Adapter 扩展。

## 4. Knowledge Navigation

### 4.1 非向量 Knowledge Navigation 方案

MVP 使用 PostgreSQL 作为核心索引存储，不部署向量数据库。核心路径不是“embedding chunk 后从向量库 Top-K”，也不是“检索器决定模型只能看什么”，而是模型辅助的 Knowledge Navigation。模型能力从 Sprint 4 开始进入后台链路，而不是等到最终问答阶段才接入：

```text
Folder Scope Construction
  -> Folder Tree / Folder Scope Blocks
Document Intelligence
  -> Folder Scope / Document Index / Evidence Annotation
Query Understanding
  -> Knowledge Navigation
  -> Retrieval Hint / Attention Hint
  -> Context Assembly
  -> LLM Global Reasoning
  -> Evidence Verification
```

核心能力组合：

- B-tree 索引：状态、时间、来源、权威标记、文件类型、上传人、当前版本。
- GIN/pg_trgm 索引：文件名、路径、标题、正文片段的模糊匹配与中文短语匹配。
- PostgreSQL full-text search：适合英文、代码标识符、空格分词文本。
- JSONB 元数据索引：Sheet、Slide、页码、标题路径等结构字段。
- Folder Scope：基于 data_source、目录层级、同目录文件、文件类型分布、修改时间线和版本关系形成目录级上下文块。
- Document Index：融合文件名、路径、标题、来源、时间、权威标记和版本关系。
- Evidence Annotation：为段落、页、Sheet、Slide、行号片段打上来源、结构、重要性和命中原因。
- Document Intelligence Card：文件解析完成后由同一 LLM Adapter 后台生成摘要、主题、实体、时间范围、文档类型、关系线索和高价值片段提示。
- Retrieval Hint：输出 important_score、confidence、reason 和 attention_targets。
- Context Assembly：根据策略决定保留多大知识范围。

### 4.2 索引结构

索引不单独抽象为不可解释向量，而是落在 folder_nodes、folder_scope_blocks、files、file_documents、chunks 多层。Folder Scope Block 是目录级导航单位，File 是主要知识单位，chunk 是文档内最小引用单位、全文索引单位、命中片段单位和 token 预算单位，但不是默认过滤边界。

| 层级 | 索引内容 | 用途 |
|---|---|---|
| folder_nodes | 数据源、父子目录、display_path、文件数量、处理状态、更新时间 | AI 工作台侧边文件资源管理器、目录级范围选择、来源小红点挂载 |
| folder_scope_blocks | 目录摘要、子目录、文件清单、类型分布、时间线、权威/旧版提示、scope_text | Folder Scope、项目空间导航、Context Assembly 范围入口 |
| files | 文件名、路径/上传来源、类型、大小、mtime、上传时间、权威标记、版本 | Document Index、全局导航、文件级解释 |
| file_documents | 标题结构、解析状态、提取摘要、可提取文本标记 | 文档详情、解析结果、标题/摘要级搜索 |
| chunks | chunk 正文、标题路径、页码、行号、Sheet、Slide、token_count、search_text、ui_anchor | Evidence Annotation、来源定位、命中片段、正文色块、引用依据 |
| document_intelligence_cards | 模型生成的摘要、主题、实体、时间范围、关系线索、高价值片段提示 | 模型辅助导航、跨文件关系理解、后台 attention_hints |

### 4.3 Navigation 策略

Knowledge Navigation 输出的是 Hint，不是最终裁剪后的输入。策略如下：

1. 查询归一化：大小写、全半角、空白、路径分隔符、常见标点。
2. Folder Scope Construction：文件上传、目录监听或解析完成后，同步维护 folder_nodes 和 folder_scope_blocks，形成目录级上下文块。
3. Document Intelligence：文件解析完成后，Worker 使用同一大模型 API 后台理解文件，生成文档摘要、主题、实体、时间范围、可能问题、关系线索和高价值片段提示。该结果默认不直接展示给终端用户，只作为导航和 trace 输入。
4. Query Understanding：同一模型识别实体、时间范围、任务类型、可能需要的文件夹/文件类别和输出目标。
5. Folder Scope Scoring：基于目录名、路径、同目录文件、文件类型分布、修改时间线、权威/旧版提示和 scope_text 生成文件夹关注提示。
6. Document Index Scoring：基于文件名、路径、文档标题、来源、上传人、修改时间、上传时间、权威标记、版本关系和 Document Intelligence Card 生成文件关注提示。
7. Evidence Annotation Scoring：基于正文命中、标题路径、页码、Sheet、Slide、行号、结构字段和模型标注的高价值片段生成片段关注提示。
8. Relationship Hint：基于版本关系、时间线、同目录、同标题、引用线索、共同实体和模型生成的关系线索生成关联提示。
9. LLM Navigation/Rerank：让同一模型对关注提示排序和解释，输出字段是 `important_score`、`confidence`、`reason`，避免 `selected=true` 诱导硬过滤。
10. Context Assembly：根据模式决定上下文规模。

说明：纯关键词/规则打分只作为可解释的基础信号和降级路径，不能作为 MVP 智能问答的唯一导航能力。用户上传文档后输入问题时，后台必须允许模型参与理解“哪些文件夹、文件和段落值得重点关注”。

### 4.4 权重策略

初始建议权重：

| 信号 | 权重方向 |
|---|---|
| 文件名精确命中 | 极高 |
| 文件夹名/路径层级命中 | 极高 |
| 同目录多文件共同指向同一主题 | 高 |
| 标题路径命中 | 极高 |
| 路径命中 | 高 |
| 正文精确关键词命中 | 高 |
| 编号/日期/金额/版本号命中 | 高 |
| 权威文件 | 加权 |
| 当前版本 | 加权 |
| 最近修改 | 加权 |
| 旧版本 | 降权但不屏蔽 |
| 大文件概览片段 | 降权 |
| 解析失败或不可提取 | 不进入正文召回，只保留文件元数据 |

权重必须记录到 navigation_traces/retrieval_traces，便于搜索调试。注意：低分不等于一定排除；在 Global Reasoning Mode 中，低分内容仍可能随文件或段落范围进入模型。

### 4.5 Context Assembly 模式

| 模式 | 目标 | 裁剪策略 |
|---|---|---|
| Global Reasoning Mode | 高质量回答，尽量让模型理解全局关系 | 尽可能保留相关文件的大范围内容；Retrieval Hint 只作为注意力提示；只因硬预算、权限、格式降级或重复内容裁剪 |
| Balanced Mode | 默认折中 | 保留较大文件/段落范围，同时将高分 Hint 前置和加注 |
| Efficient Retrieval Mode | 低成本快速回答 | 更积极使用 Retrieval Hint 缩小范围，但必须返回过滤原因和资料不足风险 |

MVP Web 问答默认推荐质量优先策略：在 token 预算允许时自动使用 Global Reasoning Mode；Balanced Mode 作为 API/MCP 或管理员可配置的折中策略；Efficient Retrieval Mode 只用于明确成本优先的场景。对复杂总结、战略复盘、跨文件分析类问题，应优先使用 Global Reasoning Mode。

### 4.6 Context Assembly 输出

Context Assembly 输出的是 LLM Reasoning Space，而不是传统 RAG 的 Top-K chunks。必须包含：

| 字段 | 说明 |
|---|---|
| user_query | 用户问题或生成要求 |
| knowledge_scope | 本次纳入推理空间的文件/目录/时间范围 |
| attention_hints | Retrieval Hint 列表：重要文件夹、重要文件、重要段落、原因、置信度 |
| included_folders | 进入上下文的目录级 Scope Blocks |
| included_documents | 进入上下文的文档或文档大段 |
| evidence_annotations | 被标注为重点证据的 chunks |
| sources | 文件名、路径/上传来源、页码、行号、Sheet、Slide、修改时间、权威标记 |
| source_markers | 可映射到侧边文件树节点、文件页、正文色块或 chunk 的 UI 锚点 |
| token_budget | 总预算、单文件预算、输出预算 |
| included_content | 进入 LLM Reasoning Space 的内容 |
| filtered_content | 被过滤的文件或片段 |
| filter_reasons | token 超限、重复、旧版本、低相关、低质量等 |
| conflicting_sources | 版本冲突、权威/非权威冲突、时间冲突 |
| insufficient_evidence | 是否资料不足 |

## 5. LLM

### 5.1 统一 LLM Adapter

LLM Service 提供统一接口：

| 方法 | 用途 |
|---|---|
| chat(messages, options) | 问答和文档生成 |
| document_intelligence(document, chunks, folder_scope, options) | 文件解析后的后台预处理，结合目录上下文生成摘要、主题、实体、关系和高价值片段提示 |
| query_understanding(query, options) | 理解用户问题、实体、时间范围、任务类型和输出目标 |
| navigation_rerank(query, hints, options) | 对 Retrieval Hint 排序和解释 |
| evidence_verification(answer, sources, options) | 校验答案是否被来源支持，识别资料不足和冲突来源 |
| classify_intent(input, options) | 判断问答或生成 |
| test_connection(config) | 模型连通性测试 |
| estimate_tokens(text, model) | 估算 token |

MVP 推荐同一模型配置服务 Document Intelligence、Query Understanding、Knowledge Navigation、Ask 和 Generate，避免早期维护多套模型策略。后续若成本压力明显，再拆出轻量模型或专用模型。

### 5.2 支持提供商

| Provider | 配置 | 说明 |
|---|---|---|
| OpenAI Compatible API | base_url、api_key、model、timeout、price | 支持 OpenAI、DeepSeek、豆包等兼容或可适配服务 |
| Doubao/火山方舟 Adapter | base_url、api_key、model、timeout、price | 若接口不完全兼容 OpenAI，则通过 Provider Adapter 映射到统一 LLM Adapter |
| Ollama | base_url、model、timeout | 本地模式优先，通常无精确 usage，需估算 token |

云端 MVP 推荐优先使用大模型 API（如豆包、OpenAI-compatible 服务）获得稳定的长上下文能力；本地模式支持 Ollama，但需要在模型上下文长度、速度和 token 估算上明确降级策略。

### 5.3 Token 记录

所有 LLM 调用必须记录：

- provider、model、cloud/local。
- prompt_tokens、context_tokens、completion_tokens、total_tokens。
- latency_ms。
- estimated_cost。
- task_id、user_id、api_token_id 或 mcp_token_id。
- 进入 LLM Reasoning Space 的文件夹 Scope、文件、段落和 evidence annotations、被过滤内容、过滤原因、冲突来源。

如果 provider 不返回 usage，使用本地 tokenizer 或估算器标记为 estimated。

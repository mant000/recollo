# 系统架构设计

## 1. 总体架构

Recollo MVP 采用 Modular Monolith（模块化单体）+ Async Worker。Web Console、HTTP API 和 MCP Server 共享同一套领域服务、数据库、文件存储和检索索引。文件上传、解析、索引、删除、重建索引、AI 长任务由 Worker 异步执行。

检索架构遵循 Long-context Native Knowledge Engine 思路：系统先建立完整 Knowledge Universe，再通过模型辅助的 Knowledge Navigation Layer 给模型导航和标注重点，最后由 Context Assembly 在预算内尽可能保留更大的推理空间。Knowledge Universe 的核心层级是 Data Source / Folder Scope / File / Document Structure / Locator Chunk。Chunk 是文档内最小引用、全文索引、命中片段和预算单位，但不是过滤边界；文件夹级 Folder Scope Block 才是更接近项目空间的导航单位。MVP 从智能闭环开始就接入同一大模型 API，用于后台文档智能预处理、查询理解、导航重排、全局回答和证据校验。

Web Console 的主形态是 AI 工作台，而不是文档阅读器。中央主窗口用于模型输出、回答和生成结果；底部是对话输入/会话窗口；侧边是文件资源管理器；顶部工具栏用紧凑小窗口承载“打开文件夹”“上传文件”“连接数据源”等入口。文件正文、Locator Chunk 色块和来源详情应像 IDE 页面/标签一样按需打开，用于检查依据和定位 source_markers。

这种架构满足三点：

- 第一版可以单机运行，降低部署和调试成本。
- 模块边界清晰，方便工程团队和 AI 编码 Agent 分工。
- 未来可把 Parser、Index、Retrieval、LLM 等模块拆出为独立服务，但 MVP 不提前引入微服务复杂度。

```mermaid
flowchart LR
    User["User / Admin"] --> FE["Web Console"]
    App["External App"] --> API["HTTP API Service"]
    Agent["AI Agent / MCP Client"] --> MCP["MCP Service"]

    FE --> API
    API --> Core["Backend Modular Monolith"]
    MCP --> Core

    Core --> Auth["Auth & Permission"]
    Core --> FileSvc["File Service"]
    Core --> FolderSvc["Folder Structure / Scope Service"]
    Core --> DocIntel["Document Intelligence Service"]
    Core --> Navigation["Knowledge Navigation Service"]
    Core --> Context["Context Assembly Service"]
    Core --> LLM["LLM Service"]
    Core --> Prompt["Prompt Service"]
    Core --> Audit["Audit Service"]

    FileSvc --> Storage["File Storage"]
    FileSvc --> TaskQueue["DB-backed Task Queue"]
    FileSvc --> FolderSvc
    TaskQueue --> Worker["Async Worker"]

    Worker --> Parser["Document Parser"]
    Worker --> FolderSvc
    Worker --> Index["Index Service"]
    Worker --> DocIntel
    Worker --> LLM

    Parser --> Parsed["Parsed Documents"]
    FolderSvc --> FolderIndex["Folder Tree / Scope Blocks"]
    Index --> SearchIndex["PostgreSQL Search Index"]
    DocIntel --> LLM
    Navigation --> SearchIndex
    Context --> Navigation
    LLM --> Providers["OpenAI-compatible API / Doubao / Ollama"]

    Core --> DB[("PostgreSQL")]
    Parsed --> DB
    FolderIndex --> DB
    SearchIndex --> DB
    Storage --> Disk["Local / Server Disk"]
```

## 2. 模块职责

| 模块 | 职责 | 输入 | 输出 | 依赖 |
|---|---|---|---|---|
| Frontend Web Console | 提供初始化、登录、AI 工作台、模型主窗口、底部对话窗口、侧边文件资源管理器、顶部打开文件夹/上传入口、按需文件页、来源色块、数据源管理、问答/生成、搜索调试、模型与 Prompt 管理、日志和状态页面 | 用户操作、文件夹/文件、查询、配置 | 页面状态、任务进度、答案、来源、source_markers、token | HTTP API |
| Backend Core | 编排领域服务、权限、事务、错误处理、审计 | API/MCP 请求、Worker 回调 | 统一响应、任务、审计日志 | Auth、DB、Storage、各领域模块 |
| File Service | 管理文件生命周期、版本、托管路径、本地目录文件、下载鉴权、删除清理 | 上传文件、目录事件、文件操作请求 | file 记录、任务、下载流、状态变更 | DB、Storage、Task Queue、Audit |
| Folder Structure / Scope Service | 构建侧边文件资源管理器所需的文件树和文件夹级上下文块 | data_sources、files、路径、解析状态、文件元数据 | folder_nodes、folder_scope_blocks、目录聚合状态、source marker 锚点 | DB、File Service、Parser、Index |
| Document Parser | 将不同格式文件解析为统一结构 | 原始文件、文件类型、解析配置 | file_document、chunks、解析错误 | Storage、Parser Adapter |
| Index Service | 基于文件夹、文件名、路径、标题、正文、结构和元数据建立非向量索引 | folder_scope_blocks、files、file_documents、chunks、metadata | Folder Scope Index、Document Index、全文索引、Evidence Annotation 基础数据 | DB、Search Index |
| Document Intelligence Service | 文件解析后使用同一模型生成后台文档智能卡片 | file_document、chunks、文件元数据、token 预算 | 摘要、主题、实体、时间范围、关系线索、高价值片段提示 | LLM Service、Prompt、DB、Token Usage |
| Knowledge Navigation Service | 生成 Retrieval Hint，而不是裁剪唯一输入范围 | 查询、过滤条件、预算、调用方、Folder Scope Block、Document Intelligence Card | 关注文件夹、文件、正文块、重要性分数、置信度、原因、冲突来源 | Search Index、LLM Service、Trace |
| Context Assembly Service | 根据策略装配 LLM Reasoning Space | 查询、Knowledge Universe、Retrieval Hint、预算模式 | assembled_context、attention_hints、source_markers、过滤内容、冲突来源、资料不足信号、模型通用补充标记、token 估算 | Navigation、Token Counter |
| LLM Service | 统一封装云端 OpenAI-compatible API、豆包等大模型 API 与 Ollama | prompt、messages、模型配置、任务类型 | 文档智能卡片、查询理解、导航重排、模型输出、usage、错误状态 | Model Config、Prompt Config、Token Usage |
| API Service | 对开发者和 Web Console 暴露 /api/v1 接口 | HTTP 请求、Session/API Token | JSON、文件流、任务状态 | Backend Core、Auth |
| MCP Service | 以 MCP Tool 形式暴露知识检索、上下文、问答、生成和文件能力 | MCP tool call、MCP Token | Tool result、结构化来源 | Backend Core、Auth |
| Async Worker | 异步执行上传后处理、文件夹结构整理、解析、索引、删除清理、重建索引、AI 长任务 | tasks 表任务 | 状态更新、folder_scope、解析结果、索引结果、AI 结果 | DB、Storage、Folder Scope、Parser、Index、LLM |
| Prompt Service | 管理默认和自定义提示词版本 | 管理员配置、任务变量 | 生效 prompt、版本记录 | DB、Audit |
| Audit Service | 记录安全和业务操作 | 操作上下文、结果、错误 | audit_logs | DB |

## 3. 核心数据流

### 3.1 文件接入到索引

1. 文件通过 Web 上传或本地目录监听进入 File Service。
2. File Service 创建 files 记录和任务。
3. Folder Structure / Scope Service 维护 folder_nodes 和 folder_scope_blocks，形成侧边文件资源管理器所需的文件夹树与目录级上下文块。
4. Worker 调用 Document Parser 解析文本和结构。
5. Parser 输出统一 file_documents 与 Locator Chunks。chunk 用于全文索引、来源定位、上下文长度控制、命中片段、正文色块和证据引用，不用于构建核心向量库，也不作为默认过滤边界。
6. Index Service 建立 Folder Scope Index、Document Index、全文索引和 Evidence Annotation：Folder Scope 覆盖目录名、路径、文件清单、时间线、类型分布和权威/旧版提示；Document Index 覆盖文件名、路径、标题、来源、时间、权威标记和版本；Evidence Annotation 覆盖正文、标题路径、页码、行号、Sheet、Slide、结构定位和重要性标签。
7. Document Intelligence Service 使用同一 LLM Adapter 后台生成 Document Intelligence Card，包括摘要、主题、实体、时间范围、关系线索和高价值片段提示。该过程默认不在前端单独展示。
8. 文件状态变为 ready，可进入共享知识库问答；若文档智能卡片失败，文件仍可 ready，但导航 trace 必须标记降级。

### 3.2 知识导航到问答

1. 用户、API 或 MCP 发起问题。
2. 同一 LLM Adapter 做 Query Understanding，判断任务类型、时间范围、实体线索和期望输出。
3. Knowledge Navigation Service 基于 Folder Scope、Document Index、全文索引、Evidence Annotation、Document Intelligence Card、时间、权威、版本和结构生成 Retrieval Hint。
4. 同一 LLM Adapter 对 Retrieval Hint 做 Navigation/Rerank，输出 important_score、confidence 和 reason，不输出硬性的 selected=true。
5. Context Assembly Service 根据策略装配 LLM Reasoning Space：
   - Global Reasoning Mode：默认高质量模式，尽可能保留更大文件/段落范围，Retrieval Hint 作为注意力提示。
   - Efficient Retrieval Mode：成本优先模式，才更积极使用 Hint 缩小范围。
6. LLM Service 在严格知识库模式下进行全局理解和回答/生成。
7. Evidence Verification 将输出事实与来源定位对齐，补充引用、冲突来源和资料不足信号。
8. 系统返回内容、来源、source_markers、attention_hints、上下文过滤原因、冲突来源、资料不足信号、模型通用补充标记和 token_usage。

## 4. 为什么 MVP 不以向量数据库为核心

PRD 的关键问题是“找不准”和“不可追溯”。纯向量召回在项目代号、人名、合同编号、版本号、金额、日期、文件名、路径、代码模块名等场景容易召回语义相似但事实错误的内容。MVP 因此把核心知识库建立在可解释、可审计、可定位的非向量索引上：

- 文件名、路径和标题直接承载用户记忆线索。
- 文件夹树和目录级 Scope Block 承载项目空间、同目录关系和时间线线索。
- 正文全文和结构字段支持精确关键词、编号、日期、术语命中。
- 页码、行号、Sheet、Slide 在索引阶段保留，避免答案阶段补不回来源。
- 修改时间和权威标记参与排序，解决多版本和可信来源优先问题。
- Retrieval Hint 只是帮助模型导航，不应替代模型对更大上下文的理解。
- 高质量模式下，系统宁愿付出更高 token 成本，也不应过早丢弃可能相关信息。

向量能力未来可以作为可选辅助召回，但不能在 MVP 中成为核心知识库或唯一召回依据。

## 5. 部署形态

| 模式 | 入口 | 文件来源 | 模型 | 存储 | 说明 |
|---|---|---|---|---|---|
| 本地模式 | localhost Web Console、API、MCP | 本地目录、页面上传 | Ollama 优先，可选云端大模型 API | 本机 data 目录 | 适合个人电脑、隐私敏感用户和开发者 |
| 云服务器模式 | 浏览器、API、MCP | 页面上传、服务器目录 | OpenAI-compatible/豆包等大模型 API 优先，可选 Ollama | 服务器托管目录 | 适合小团队和业务系统调用 |

## 6. 演进边界

MVP 内部模块边界应按包和接口保持清晰：

- Parser Adapter 可以扩展新文件格式。
- LLM Adapter 可以扩展新模型提供商。
- Knowledge Navigation Service 可以未来接入可选语义辅助召回或外部搜索引擎，但检索结果仍应作为 Attention Hint，而不是默认裁剪边界。
- Worker 可以从 DB-backed queue 演进为 Redis Queue 或独立任务系统。
- Storage 可以从本地磁盘演进为 S3-compatible 对象存储。

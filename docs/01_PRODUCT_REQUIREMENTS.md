# Recollo（拾卷）MVP PRD 分析

本文档对应 Phase 1：只分析 PRD，不进入技术方案设计。

## 0. Retrieval Philosophy

Recollo MVP 不采用“Embedding + Vector Database”作为核心知识库架构，也不应被实现成传统 RAG 的“检索 Top-K chunks 后回答”。Recollo 更准确的定位是：

> Long-context Native Knowledge Engine（长上下文原生知识引擎）。

核心假设是：长上下文模型比传统检索器更擅长理解复杂文件之间的逻辑关系。因此检索不是为了替代模型判断，也不是为了过早裁剪知识空间，而是帮助模型导航、标注重点、保留来源和控制成本。

切分仍然必要，但切分不应只理解为“单文档内部切 chunk”。Recollo 需要两类切分：

- Folder-level Scope Block：按数据源、文件夹、项目目录和路径层级形成目录级上下文块，用于全局导航、项目范围识别、文件关系定位和前端文件树展示。
- Document-level Locator Chunk：按页、段落、Sheet、Slide、行号等形成文档内定位块，用于精确引用、命中片段、上下文预算和来源标记。

其中 Document-level Locator Chunk 的目的不是为向量数据库生产 embedding，而是：

- 建立全文索引。
- 保留来源定位。
- 控制上下文长度。
- 提供命中片段。
- 让 LLM 可以引用依据。
- 作为 Evidence Annotation 的承载单位。

Recollo 的核心思想是：结构化全局索引 + 全文索引 + 元数据加权 + 时间优先 + 权威标记 + 模型辅助 Document Intelligence + Retrieval Hint + 长上下文 Context Assembly + LLM Global Reasoning + Evidence Verification。

系统需要分三层理解知识空间：

1. Knowledge Universe：所有数据源、文件夹结构、Folder Scope Blocks、文件、文档结构、chunks、元数据、版本、来源和关系都存在于系统中。
2. Knowledge Navigation Layer：通过 Folder Scope、Document Index、Evidence Annotation、Document Intelligence Card、时间、权威、路径、全文命中和关系线索，为模型生成重点关注区域。
3. LLM Reasoning Space：根据任务和 token 预算装配尽可能大的上下文，让模型进行全局理解，再做来源校验。

Folder Scope Block 是目录级导航单位，File 是主要知识单位，Document-level Locator Chunk 是最小引用单位、全文索引单位、命中片段单位和上下文预算单位。chunk 不是过滤边界，也不是系统的唯一知识单位。候选证据不等于输入范围；候选证据只是 Attention Hint，用来告诉模型“这些文件夹、文件和段落值得重点看”。在高质量模式下，系统应尽量保留更大的目录、文件和段落范围，让 LLM 自己理解文件之间的逻辑关系。

MVP 从智能能力启动时就必须接入模型：文件解析后，后台使用和问答相同的大模型 API 生成 Document Intelligence Card；用户提问时，同一模型参与 Query Understanding、Knowledge Navigation、Context Assembly 辅助、最终回答和 Evidence Verification。该后台导航过程默认不在前端单独展示，用户可见体验是打开文件夹或上传文件后，在 AI 工作台的对话窗口中提问，并在模型主窗口查看回答。

界面定位也必须服从这个产品判断：Recollo 不是文档阅读器，也不是文件管理器套一个聊天框，而是一个面向文件上下文的大模型问答工作台。默认主窗口应是模型输出/回答/生成区域；文件夹树、文件列表、正文色块和来源小红点是辅助上下文管理与来源检查能力。用户需要查看文件时，文件正文应像 IDE 页面/标签一样按需打开，而不是长期占据主工作区。

## 1. 产品核心领域模型

Recollo 的核心不是一个普通知识库页面，而是一个以文件为原始事实源的上下文引擎。核心领域对象如下：

| 领域对象 | 含义 | 关键属性 |
|---|---|---|
| User | 使用系统的人 | 管理员、普通用户、登录状态 |
| DataSource | 文件来源 | 托管上传、本地目录、服务器目录、监听状态 |
| FolderNode | 文件夹节点 | 数据源、父子路径、深度、显示名、文件数量、处理状态 |
| FolderScopeBlock | 文件夹级上下文块 | 目录范围、子目录、文件清单、时间线、类型分布、权威/旧版提示 |
| File | 被系统接入的原始文件 | 文件名、来源、路径、大小、修改时间、上传人、权威标记、版本 |
| FileDocument | 文件解析后的结构化文档 | 解析状态、正文、标题结构、页/Sheet/Slide/行等结构信息 |
| Chunk | 文档内定位、全文索引、命中片段和预算单位 | 内容、定位信息、标题路径、页码、行号、Sheet、Slide、token 估算 |
| DocumentIndex | 文件级索引 | 文件名、路径、标题、来源、时间、上传人、权威标记、版本关系 |
| EvidenceAnnotation | 证据标注 | chunk 内容、来源定位、重要性标签、命中原因、置信度 |
| DocumentIntelligenceCard | 文档智能卡片 | 摘要、主题、实体、时间范围、文档类型、关系线索、高价值片段提示 |
| AIWorkspace | 大模型问答工作台 | 顶部打开文件夹/上传入口、模型主窗口、底部对话窗口、侧边文件资源管理器、按需打开的文件页 |
| SourceMarker | 来源可视化标记 | 来源引用在文件树、文件、chunk 或正文位置上的可视化锚点 |
| RetrievalHint | 检索导航提示 | important_score、confidence、reason、attention_targets |
| ContextAssembly | 上下文装配 | 用户问题、知识范围、重点提示、全文/段落/证据、token 预算、过滤原因 |
| NavigationTrace | 一次知识导航的可解释过程 | 查询理解、导航提示、关注区域、过滤原因、成本取舍 |
| LLMTask | 问答、重排、生成等模型任务 | 模型、提示词、输入、输出、耗时、token 消耗 |
| PromptConfig | 可配置提示词 | 全局规则、意图判断、检索重排、最终输出 |
| AccessToken | API/MCP 访问凭证 | Token 哈希、作用域、过期时间、调用方 |
| AuditLog | 可审计操作记录 | 操作人、对象、结果、失败原因 |

## 2. 核心业务边界

| 边界 | Recollo 负责 | Recollo 不负责 |
|---|---|---|
| 文件接入 | 上传文件托管、本地/服务器目录接入、文件变化监听 | 网盘接入、S3/OSS/WebDAV 接入 |
| 文件解析 | 常见办公文档和文本文件的文本/结构提取、目录树构建、文件夹级结构划分 | OCR、图片/音视频理解、复杂 Excel 计算 |
| 知识导航 | Folder Scope、Document Index、Evidence Annotation、Document Intelligence Card、Retrieval Hint、结构化索引、全文匹配、元数据排序、模型辅助导航 | 向量数据库作为核心知识库；Top-K chunk 作为唯一输入；纯关键词匹配作为唯一智能判断 |
| AI 问答 | 基于 Context Assembly 回答、资料不足说明、来源绑定 | 无来源事实编造、长期记忆 |
| 文档生成 | 无模板自由生成、支持外部任务级提示词 | 内置复杂模板系统、专用业务前端 |
| 开放能力 | HTTP API、MCP Server、Context Assembly、问答、生成 | 业务系统自身的项目/客服/规范管理逻辑 |
| 权限 | 管理员/普通用户、登录鉴权、API/MCP Token | 多级 RBAC、部门权限、文件级权限、私有知识库 |
| 部署 | 本地电脑模式、云服务器模式 | Kubernetes、微服务、复杂分布式基础设施 |

## 3. 核心技术挑战

1. Knowledge Navigation 不能退化成 Top-K RAG  
   PRD 明确反对向量数据库作为核心知识库，也不希望检索器过早丢弃信息。系统应基于文件、正文、结构、元数据、时间、权威和版本关系生成 Retrieval Hint，而不是把候选结果当作唯一输入范围。

2. Knowledge Navigation 不能只是关键词匹配  
   很多文件名、路径和显式关键词无法表达真实业务关系。MVP 智能闭环阶段必须引入同一大模型 API 做文档智能预处理、查询理解和导航重排。纯规则/关键词只能作为可解释基础信号和降级路径。

3. 来源定位不能只停留在文档内部  
   Recollo 的主界面不应是“文档阅读器”，而应是 AI 问答工作台。Sprint 3 必须建立数据源、文件夹、文件、文档结构、Locator Chunk 的层级定位，让后续回答既能引用具体页/行/Sheet/Slide，也能在侧边文件资源管理器、按需打开的文件页和正文色块中标出来源。

4. 来源定位必须贯穿全链路  
   解析、切分、索引、知识导航、Context Assembly、LLM 输出和 Evidence Verification 都必须携带来源信息，否则无法满足页码、行号、Sheet、Slide、命中片段、修改时间、权威标记等可信要求。

5. 多格式解析的一致抽象  
   Word、PDF、Excel、PPT、Markdown、TXT、CSV、JSON/YAML、代码文件结构差异很大，但后续检索和引用必须使用统一模型。

6. 文件生命周期与异步状态复杂  
   文件上传、本地监听、解析、索引、删除、重试、失败原因展示都需要可观测任务状态。

7. 本地模式与云服务器模式差异明显  
   本地模式强调目录监听和 Ollama；云端模式强调浏览器上传、文件托管、鉴权和外部 API/MCP。

8. Token 预算直接影响可信度和成本  
   高质量模式下宁愿更高成本也要保留更大知识范围；高效模式下才更积极裁剪。Context Assembly 必须支持全局推理模式和高效检索模式。

9. 外部调用不是简单页面复用  
   API/MCP 必须稳定输出结构化上下文装配结果、Retrieval Hint、来源、导航详情和 token 记录，便于 Agent 和业务系统调用。

## 4. 隐含工程需求

| 隐含需求 | 原因 |
|---|---|
| 文件内容哈希和版本识别 | 同名文件、路径变更、重复上传、旧版本降权都依赖版本/哈希 |
| 统一文件状态机 | 页面需要展示上传、转换、索引、失败、删除状态 |
| 任务可重试 | PRD 要求失败任务记录原因并支持管理员重试 |
| 文件稳定检测 | 本地目录监听时必须避免处理写入中的文件 |
| 路径脱敏 | 普通用户不应看到敏感绝对路径 |
| Folder Scope 持久化 | 文件夹层级、目录块、文件数量、类型分布和状态聚合需要落库，供导航和前端文件树使用 |
| 来源引用不可后补 | 如果 chunk 阶段不记录定位，问答阶段无法可靠补来源 |
| UI 来源锚点 | 回答中的来源需要映射到侧边文件资源管理器、按需打开的文件页和正文色块，后续可用小红点等标记展示 |
| Knowledge Navigation Trace | 必须记录查询理解、Retrieval Hint、关注区域、过滤原因和成本取舍 |
| 冲突来源识别 | 多版本、旧文件和非权威文件可能与新文件冲突，Context Assembly 需要记录冲突来源 |
| 检索调试数据持久化 | 搜索调试、导航详情、外部可解释调用都需要 trace |
| Document Intelligence Card | 需要持久化模型后台理解文件后的摘要、主题、实体、关系线索和高价值片段提示 |
| 同一 LLM Adapter | 同时支持 OpenAI-compatible API、豆包等大模型 API 与 Ollama，调用、token、错误处理要统一 |
| Prompt 版本管理 | 管理员可编辑和恢复默认，任务需要知道使用了哪个版本 |
| 存储配额 | 单文件、单次上传、总容量、磁盘不足都需要配置和统计 |
| 安全审计 | 登录、下载、上传、删除、API/MCP 调用、模型/Prompt 修改都要入日志 |

## 5. MVP 范围判断

MVP 必须闭环的能力：

- 单一共享知识库。
- 管理员/普通用户两类角色。
- Web Console：初始化、登录、AI 工作台、顶部打开文件夹/上传入口、文件资源管理、数据源管理、搜索调试、问答/生成、模型设置、Prompt 管理、API/MCP 设置、日志和存储状态。
- 文件来源：页面上传托管文件、本地/服务器目录。
- 文件类型：Word、PDF、Excel、PPT、Markdown、TXT、CSV、JSON/YAML、基础代码文件。
- 文件处理：异步解析、降级、目录结构整理、文件夹级 Scope Block、索引、删除同步清理、失败重试。
- Web Console AI 工作台：中央模型输出/回答/生成主窗口，底部对话输入窗口，侧边文件资源管理器；顶部紧凑入口用于本地模式直接打开文件夹、云端模式上传文件或连接数据源；文件正文和按色块区分的 Locator Chunk 像 IDE 页面/标签一样按需打开，来源可映射到侧边文件树、文件页和正文位置。
- 知识导航：Document Index + Evidence Annotation + Document Intelligence Card + Retrieval Hint。
- 上下文装配：全局推理模式 + 高效检索模式。
- AI：同一大模型 API 支持后台文档智能预处理、查询理解、模型辅助导航、严格知识库问答、自由文档生成、资料不足说明、可选模型通用补充和 Evidence Verification。
- 可信输出：来源、定位、命中片段、source_markers、权威标记、修改时间、token 消耗；模型通用补充必须单独标明不来自已上传文件。
- 开放能力：HTTP API + MCP Server。
- 部署：本地模式支持 Ollama；云服务器模式支持浏览器上传与 API/MCP 调用。

MVP 明确不进入：

- 向量数据库作为核心知识库。
- OCR。
- Excel 公式计算、透视表、统计分析、BI。
- 固定模板系统。
- 项目管理系统、客服系统、规范文档系统。
- 多级权限、文件级权限、团队空间、私有知识库。
- 高级知识图谱、长期记忆。
- 图片、音视频理解。
- 网盘接入。
- Kubernetes、微服务、Kafka、复杂分布式系统。

## 6. 技术风险

| 风险 | 严重度 | 说明 |
|---|---:|---|
| 过早裁剪知识空间 | 高 | 如果把 Retrieval Hint 当成唯一输入范围，会回到传统 RAG 的高漏召风险 |
| Retrieval Hint 覆盖不足 | 高 | Hint 可以不决定输入范围，但会影响模型注意力和成本 |
| 模型预处理成本过高 | 高 | 文档智能卡片和导航重排会在上传后与提问时消耗 token，需要预算、并发和降级策略 |
| 模型导航质量不稳定 | 高 | Document Intelligence Card 和 Navigation/Rerank 可能误判重要性，必须保留全局推理模式和 trace |
| 来源定位丢失 | 高 | 页码、行号、Sheet、Slide 等来源字段必须在解析阶段生成 |
| 文件解析差异大 | 高 | PDF、Excel、PPT、代码文件的结构抽取质量差异明显 |
| LLM 幻觉 | 高 | 必须默认严格知识库模式，并要求资料不足时明确拒答 |
| 大文件撑爆上下文 | 高 | Excel/CSV/PDF 必须降级，Context Assembly 必须有预算和策略模式 |
| 本地目录监听不可靠 | 中 | 写入中、重命名、批量复制、权限不足都可能导致重复或漏处理 |
| 云端文件安全 | 中 | 上传、下载、路径、Token、CORS、反向代理 HTTPS 都要有边界 |
| Token 成本不可控 | 中 | 需要按任务记录消耗、过滤原因和预算模式 |
| MVP 页面范围偏大 | 中 | PRD 中管理页面较多，需要按 Sprint 控制深度 |
| 未来规模增长 | 中 | 10 万文件/100 万 chunk 仍可单机运行，但索引、分页、任务队列和检索 trace 需要控制体积 |

# 核心流程设计

## 1. 文件上传流程

```mermaid
flowchart TD
    A["用户登录 AI 工作台"] --> B["顶栏小窗口选择/拖拽上传文件"]
    B --> C["API 校验类型/大小/数量/配额"]
    C -->|失败| X["返回错误并写 audit_logs"]
    C -->|通过| D["File Service 保存到托管目录"]
    D --> E["创建 files 记录: uploading/stored"]
    E --> F["创建 upload/convert/folder_scope_update/index tasks"]
    F --> G["前端轮询任务状态"]
    G --> H["Worker 异步解析、文件夹结构整理、索引和文档智能预处理"]
    H --> I["文件状态 ready 或 failed"]
    I --> J["页面展示可检索/失败原因"]
```

关键规则：

- 上传文件默认进入共享知识库。
- 上传入口不应做成独立主页面；Web Console 顶部工具栏提供紧凑上传小窗口，上传完成后文件进入侧边文件资源管理器。
- 下载原文件必须鉴权。
- 普通用户只能删除自己上传的文件，管理员可删除任意上传文件。
- 所有失败必须记录失败原因并支持管理员重试。

## 2. 本地目录监听流程

```mermaid
flowchart TD
    A["有权限用户在顶栏点击打开文件夹"] --> B["路径安全校验"]
    B -->|不通过| X["拒绝并记录原因"]
    B -->|通过| C["创建 data_sources"]
    C --> D["启动文件系统监听"]
    D --> E{"事件类型"}
    E -->|新增| F["等待文件稳定"]
    E -->|修改| G["等待文件稳定"]
    E -->|删除| H["标记文件删除并清理索引"]
    E -->|重命名| I["旧文件删除 + 新文件新增"]
    F --> J["计算 hash / mtime"]
    G --> J
    J --> K["识别新版本或重复文件"]
    K --> L["创建 files 版本记录"]
    L --> M["创建 convert/folder_scope_update/index/document_intelligence tasks"]
    M --> N["Worker 处理"]
```

关键规则：

- 使用文件系统监听，不做心跳扫描。
- 本地模式的主要文件接入方式是直接打开文件夹；打开成功后创建 data_source，并在侧边文件资源管理器展示目录树。
- 写入中的文件必须等待稳定后进入队列。
- MVP 可先限制管理员添加本地目录；本地个人模式中管理员通常就是当前使用者。
- 普通用户不展示敏感绝对路径。

## 3. 文件夹结构整理流程

```mermaid
flowchart TD
    A["文件上传或目录监听事件"] --> B["规范化 data_source 和 display_path"]
    B --> C["拆分路径层级"]
    C --> D["创建或更新 folder_nodes"]
    D --> E["聚合直接文件和子目录"]
    E --> F["生成 Folder Scope Block"]
    F --> G["统计文件类型、时间线、权威/旧版提示、解析状态"]
    G --> H["写 folder_scope_blocks"]
    H --> I["前端文件树可刷新"]
```

关键规则：

- Sprint 3 不只做单文档解析，也要建立数据源/文件夹/文件/文档结构/chunk 的层级定位。
- 托管上传遵循用户真实选择：直接上传文件时文件停留在 Workspace Root；上传文件夹时保留原始相对路径并创建对应 `folder_nodes`。系统不凭空套用 `Uploads/yyyy/mm` 等虚拟层级。
- Folder Scope Block 是目录级导航单位，用于后续模型理解项目空间、同目录关系、时间线和来源范围。
- Folder Scope Block 不替代文件原文，也不替代文档内 Locator Chunk；它负责“知道在哪个文件夹/项目空间看”。
- 前端主工作区默认展示模型输出/回答；folder_nodes 作为侧边文件资源管理器展示。点击文件或回答来源时，文件正文像 IDE 页面/标签一样按需打开，正文按 Locator Chunk 渲染为色块，并承接 source_markers 小红点/徽标定位。

## 4. 文件解析流程

```mermaid
flowchart TD
    A["Worker 获取 convert task"] --> B["加载 files 元数据和原文件"]
    B --> C{"文件类型"}
    C -->|DOCX| D["Word Parser: 标题/段落/基础表格"]
    C -->|PDF| E["PDF Parser: 可复制文本/页码"]
    C -->|XLSX/CSV| F["Table Parser: Sheet/表头/前若干行/规模"]
    C -->|PPTX| G["PPT Parser: Slide 标题和文本"]
    C -->|MD/TXT/Code| H["Text Parser: 标题/段落/行号/代码块"]
    C -->|JSON/YAML| I["Structured Parser: key 和文本"]
    C -->|扫描 PDF| J["标记不可提取，不 OCR"]
    D --> K["统一 ParserResult"]
    E --> K
    F --> K
    G --> K
    H --> K
    I --> K
    J --> K
    K --> L["写 file_documents"]
    L --> M["切分 Locator Chunks 并写来源定位/UI 锚点"]
    M --> N["更新 convert_status"]
    N --> O["创建或唤醒 folder_scope_update/index task"]
```

统一 ParserResult 必须包含：

- 文档标题、标题结构、正文预览。
- chunk 列表。chunk 是文档内最小引用单位、全文索引单位、命中片段单位、正文色块单位和 token 预算单位，不是向量数据库单元，也不是默认裁剪边界。
- 每个 chunk 的 page、line、sheet、row、slide、char offset 等定位字段。
- 每个 chunk 的 ui_anchor，用于前端在正文色块中定位来源。
- 降级和警告信息。

## 5. 索引流程

```mermaid
flowchart TD
    A["Worker 获取 index task"] --> B["读取 folder_scope_block、file、file_document、chunks"]
    B --> C["构造文件夹级 scope_text"]
    C --> D["构造文件级索引字段"]
    D --> E["构造 evidence chunk search_text"]
    E --> F["写入/更新文件夹级、文件级和证据级索引字段"]
    F --> G["提交事务"]
    G --> H["更新 files.index_status=succeeded"]
    H --> I["创建或唤醒 document_intelligence task"]
    I --> J["文件进入 ready 状态"]
```

文件夹级 scope_text 用于 Folder Scope / Knowledge Navigation，建议包含：

- 文件夹名和脱敏路径。
- 直接子文件名和子目录名。
- 文件类型分布。
- 修改时间线。
- 权威文件、旧版本和冲突提示。
- 解析/索引状态聚合。

文件级索引用于 Document Index / Knowledge Navigation，建议包含：

- 文件名。
- 脱敏路径/来源。
- 文档标题。
- 来源类型。
- 修改时间、上传时间。
- 权威标记。
- 版本关系。

证据级 search_text 用于 Evidence Annotation / Attention Hint，建议包含：

- chunk 标题路径。
- chunk 正文。
- Sheet/Slide/Page/行号等结构标签。

## 6. Sprint 4 拆分执行规则

Sprint 4 的业务流程必须按工程子阶段逐步打通，避免一次性同时实现模型调用、文档智能、导航、上下文装配、问答和前端工作台。

```mermaid
flowchart TD
    A["4A 模型基础设施"] --> B["4B Document Intelligence"]
    B --> C["4C Knowledge Navigation"]
    C --> D["4D Context Package"]
    D --> E["4E Ask API + AI 工作台"]
```

关键规则：

- 4A 只验证模型调用、任务、Prompt、token 和错误处理，不做用户问答。
- 4B 只让文件生成后台文档智能结果，不回答用户问题。
- 4C 只生成 attention_hints 和 navigation_trace，不装配最终答案。
- 4D 只生成 Context Package，明确 included、filtered、token、conflict 和 source_markers。
- 4E 才把 Ask API、Evidence Verification 和 AI 工作台完整串起来。
- 每个子阶段都必须有独立验收和可回归测试；前一阶段不稳定时，不进入后一阶段。

## 7. 文档智能预处理流程

```mermaid
flowchart TD
    A["Worker 获取 document_intelligence task"] --> B["读取 folder_scope_block、file_document、chunks 和文件级索引"]
    B --> C["按 token 预算构造文件理解上下文"]
    C --> D["调用同一 LLM Adapter"]
    D --> E["生成 Document Intelligence Card"]
    E --> F["抽取摘要、主题、实体、时间范围、关系线索"]
    F --> G["标注高价值页/段落/Sheet/Slide/chunk"]
    G --> H["写 document_intelligence_cards"]
    H --> I["记录 token_usage 和失败/降级信息"]
```

关键规则：

- 该流程使用和后续问答相同的模型配置，MVP 不额外部署切分模型、Embedding 模型或轻量分类模型。
- Document Intelligence Card 是后台导航输入，不是最终事实来源；最终引用仍必须来自 files/file_documents/chunks。
- 前端默认不展示卡片内容，只展示文件处理状态。调试页、API 或管理员 trace 可查看。
- 卡片生成失败不阻塞文件 ready，但 Knowledge Navigation 必须在 trace 中记录降级原因。
- 对大文件可先使用标题、摘要、页级/Sheet 级概览和高 token 片段生成卡片，不做硬性 Top-K 裁剪。

## 8. Knowledge Navigation 流程

```mermaid
flowchart TD
    A["用户/API/MCP 提交 query"] --> B["权限与 Token 校验"]
    B --> C["同一 LLM Adapter 做 Query Understanding"]
    C --> D["Folder Scope Scoring"]
    C --> E["Document Index Scoring"]
    C --> F["Evidence Annotation Scoring"]
    C --> G["读取 Document Intelligence Cards"]
    G --> H["Relationship Hint"]
    D --> I["生成 attention_hints"]
    E --> I
    F --> I
    H --> I
    I --> J["同一 LLM Adapter 做 Navigation/Rerank"]
    J --> K["识别冲突来源、时间线和资料不足风险"]
    K --> L["写 navigation_traces / retrieval_traces"]
    L --> M["返回 attention_hints、source_markers 和可解释原因"]
```

Knowledge Navigation 结果必须返回来源字段：文件夹、文件名、路径/上传来源、页码、行号、Sheet、Slide、命中片段、修改时间、权威标记，以及可映射到侧边文件资源管理器、按需文件页和正文色块的 source_markers。

关键规则：

- Navigation 的第一目标是帮助模型知道哪些文件夹、文件和正文块值得重点看，不是决定模型只能看什么。
- Evidence Annotation 是标签，不是裁剪器。
- LLM Navigation/Rerank 是 Sprint 4 智能闭环的一部分，不创造来源，也不输出硬性的 selected=true；它输出重要性、置信度和原因。
- 低分内容在高质量模式中仍可能进入上下文。
- 纯关键词/规则打分只能作为基础信号和降级路径，不能作为用户问答的唯一判断依据。

## 9. Context Assembly Package 流程

```mermaid
flowchart TD
    A["输入 query + attention_hints"] --> B["读取 Folder Scope / Document / Evidence Annotation"]
    B --> C["选择预算模式"]
    C --> D["Global Reasoning Mode: 保留更大范围"]
    C --> E["Balanced Mode: 高分提示前置"]
    D --> F["装配 included_folders / included_documents / evidence_annotations"]
    E --> F
    F --> G["计算 token_budget 和 token_estimate"]
    G --> H["记录 filtered_content 和 filter_reasons"]
    H --> I["识别 conflicting_sources 和 insufficient_evidence"]
    I --> J["生成 source_markers"]
    J --> K["写 context_assemblies"]
    K --> L["输出 Context Package"]
```

关键规则：

- Context Package 是 Ask、Generate、API、MCP 的稳定中间产物。
- Context Package 不是 Top-K chunks；它必须保留文件夹、文件、大段内容、重点证据、过滤原因和来源定位。
- Global Reasoning Mode 是 MVP Web 问答的默认质量优先策略。
- Efficient Retrieval Mode 可以后续优化，但不能影响 4D 对 Global Reasoning 的验收。

## 10. 问答流程

```mermaid
flowchart TD
    A["用户输入问题"] --> B["意图判断: ask"]
    B --> C["同一 LLM Adapter 做 Query Understanding"]
    C --> D["Knowledge Navigation 生成 attention_hints"]
    D --> E["Context Assembly 选择质量优先策略"]
    E --> E1["Global Reasoning Mode: 默认更大范围上下文"]
    E --> E2["Efficient Retrieval Mode: 成本优先上下文"]
    E1 --> F["LLM Global Reasoning"]
    E2 --> F
    F --> G["同一 LLM Adapter 做 Evidence Verification"]
    G --> H{"依据是否足够"}
    H -->|不足| I["生成资料不足回答"]
    H -->|足够| J["生成可信答案"]
    I --> K["绑定来源和引用"]
    J --> K
    K --> L["生成 source_markers"]
    L --> M["记录 token_usage、navigation_trace、context_assembly"]
    M --> N["返回答案/来源/attention_hints/source_markers/token"]
```

关键规则：

- 默认只基于 Context Assembly 纳入的知识空间回答。
- 用户可见体验是 AI 工作台：中央模型主窗口展示答案/生成结果，底部对话窗口输入问题，侧边文件资源管理器管理文件夹和文件；后台的文档智能卡片、导航、重排和上下文装配默认不作为独立前端步骤展示。
- 无依据必须说明资料不足，不得编造。
- 可允许模型给出通用补充回答，但必须与“基于知识库的回答”分区展示，并标明“不来自已上传文件”。通用补充不能带伪造来源，也不能覆盖知识库证据。
- source_markers 应能在 AI 工作台中把来源标到侧边文件树节点、文件页标签/文件名和按需打开的正文色块。点击答案来源时，应打开或聚焦对应文件页，并跳转到对应 Locator Chunk。
- Context Assembly 必须保留用户问题、知识范围、attention_hints、来源定位、token 预算、被过滤内容、过滤原因、冲突来源和资料不足信号。

## 11. 文档生成流程

```mermaid
flowchart TD
    A["用户输入生成要求"] --> B["意图判断: generate"]
    B --> C["Query Understanding"]
    C --> D["Knowledge Navigation 生成主题/人名/项目/时间 attention_hints"]
    D --> E["Context Assembly 装配长上下文推理空间"]
    E --> F["LLM Global Reasoning 和结构生成"]
    F --> G["Evidence Verification 和冲突检查"]
    G --> H["校验来源覆盖和资料不足声明"]
    H --> I["记录 token_usage / navigation_trace / context_assembly"]
    I --> J["返回 Markdown 文档、来源、attention_hints、token"]
```

MVP 只做无模板自由生成。API 可以接收外部任务级提示词、模板要求和输出格式要求，但这些输入不能覆盖安全规则和来源规则。

## 12. API 调用流程

```mermaid
flowchart TD
    A["外部应用请求 /api/v1"] --> B["校验 API Token"]
    B -->|失败| X["401/403 + audit_logs"]
    B -->|通过| C["校验 scope 和 app_id"]
    C --> D["执行业务能力: search/context/ask/generate/files"]
    D --> E["记录 audit_logs"]
    E --> F["记录 token_usage 或 retrieval_trace"]
    F --> G["返回结构化 JSON"]
```

API 返回必须适合外部业务前端直接消费：

- content/result。
- assembled_context_summary。
- attention_hints。
- sources。
- source_markers。
- token_usage。
- trace_id。
- task_id（异步任务）。

## 13. MCP 调用流程

```mermaid
flowchart TD
    A["MCP Client 调用 Tool"] --> B["MCP Server 校验 MCP Token"]
    B -->|失败| X["返回 MCP 权限错误"]
    B -->|通过| C["根据 Tool 语义构造领域请求"]
    C --> D["调用 Knowledge Navigation/Context Assembly/LLM/File 服务"]
    D --> E["转换为 Agent 友好的 Tool Result"]
    E --> F["记录 audit_logs、retrieval_traces、token_usage"]
    F --> G["返回结构化结果和来源"]
```

MCP Tool 不只是 API 的薄包装。它需要面向 Agent 使用场景提供：

- 默认 Context Assembly 预算。
- 可直接引用的来源。
- 明确的资料不足信号。
- 精简但完整的文件摘录。
- 可选 trace_id 方便调试。

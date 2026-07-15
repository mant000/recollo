# MVP 开发路线

路线按 Sprint 拆分。每个 Sprint 都应产生可运行、可验收的增量，避免一次性实现所有页面和模块。

## Sprint 0：工程初始化

| 项目 | 内容 |
|---|---|
| 目标 | 建立可运行的 Monorepo、开发环境和基础规范 |
| 开发内容 | backend/frontend/mcp-server 目录；配置管理；PostgreSQL；迁移框架；日志；基础 CI；.env.example；Docker Compose 雏形 |
| 验收标准 | 本地可启动 Backend health check；Frontend 可打开空壳；数据库迁移可执行 |
| 依赖 | 无 |

## Sprint 1：用户系统与初始化

| 项目 | 内容 |
|---|---|
| 目标 | 完成管理员初始化、登录和普通用户管理 |
| 开发内容 | users、Session、密码哈希、初始化页、登录页、用户管理 API 和页面、基础 audit_logs |
| 验收标准 | 首次启动可创建管理员；管理员可创建/禁用普通用户；未登录无法访问受保护页面 |
| 依赖 | Sprint 0 |

## Sprint 2：文件上传与托管存储

| 项目 | 内容 |
|---|---|
| 目标 | 云服务器模式核心文件入口可用 |
| 开发内容 | 文件上传 API；单/多文件上传；顶栏上传小窗口；拖拽上传；文件状态机；托管目录；文件列表；下载；删除；配额基础配置 |
| 验收标准 | 普通用户可通过顶栏小窗口上传、查看、下载、删除自己的文件；管理员可管理全部上传文件；操作写日志 |
| 依赖 | Sprint 1 |

## Sprint 3：文件夹结构与文件解析定位系统

| 项目 | 内容 |
|---|---|
| 目标 | 常见格式进入统一解析抽象，同时建立文件夹级结构划分，形成后续模型回答和前端来源定位的基础 |
| 开发内容 | ParserResult 抽象；DOCX/PDF/XLSX/PPTX/MD/TXT/CSV/JSON/YAML/代码文件 Parser；扫描 PDF 降级；file_documents；Locator Chunks；folder_nodes；folder_scope_blocks；folder_scope_update 任务；侧边文件资源管理器基础；按需打开的文件页；正文 chunk 色块预览；解析任务 |
| 验收标准 | 每种 MVP 格式可提取文本或明确标记不可提取；chunk 带页码/行号/Sheet/Slide 等来源定位和 ui_anchor；明确 chunk 用于全文索引、来源定位、正文色块、命中片段、Evidence Annotation 和 token 预算，不用于核心向量库，也不是默认裁剪边界；上传文件和本地目录文件能生成可浏览的文件夹树；点击文件或来源时可像 IDE 页面/标签一样打开文件正文，并查看按色块区分的正文 chunk；folder_scope_blocks 能聚合目录文件清单、类型分布、时间线和处理状态 |
| 依赖 | Sprint 2 |

## Sprint 4：Knowledge Intelligence MVP（拆分执行）

Sprint 4 不作为一个“大爆炸式”交付执行，而拆成 4A-4E 五个可独立验收的小阶段。该拆分只是工程交付拆分，不改变现有统一 LLM Adapter 设计。

### Sprint 4A：模型基础设施与可观测骨架

| 项目 | 内容 |
|---|---|
| 目标 | 先让模型调用、Prompt、token、任务和错误处理稳定可测，不进入问答闭环 |
| 开发内容 | LLM Adapter；OpenAI-compatible/豆包等大模型 API；Ollama 兼容；模型配置与连接测试；Prompt 配置读取；AI task 类型扩展；token_usage 记录；模型调用失败重试/降级记录；最小模型状态页 |
| 验收标准 | 管理员可配置模型并完成连接测试；一次测试调用能记录 provider/model/latency/token/错误；Worker 能执行 AI 类任务并可重试；模型不可用时不会影响文件解析、文件夹树和文件页 |
| 依赖 | Sprint 3 |

### Sprint 4B：Document Intelligence Layer

| 项目 | 内容 |
|---|---|
| 目标 | 让已解析文件获得后台文档理解结果，但不回答用户问题 |
| 开发内容 | document_intelligence task；Document Intelligence Card 生成；文档摘要、主题、实体、时间范围、文档类型、关系线索、高价值页/段落/Sheet/Slide/chunk；卡片状态与失败降级；token_usage 绑定；调试查看入口 |
| 验收标准 | 文件解析完成后可异步生成 Document Intelligence Card；卡片失败不阻塞文件 ready；结果只作为后台导航输入和 trace，不作为最终事实来源；所有高价值片段必须回指 file/chunk/source location |
| 依赖 | Sprint 4A |

### Sprint 4C：Knowledge Navigation Layer

| 项目 | 内容 |
|---|---|
| 目标 | 用户问题进入系统后，先生成可解释的 attention_hints，而不是直接回答 |
| 开发内容 | Query Understanding；Folder Scope Scoring；Document Index；全文索引；Evidence Annotation Scoring；Relationship Hint；LLM Navigation/Rerank；navigation_traces/retrieval_traces；搜索调试最小入口 |
| 验收标准 | 输入一个问题后，系统能返回重要文件夹、重要文件、重要正文块、原因、置信度和来源定位；attention_hints 只是注意力提示，不输出 selected=true；低分不等于排除；纯关键词/规则打分只能作为基础信号和降级路径 |
| 依赖 | Sprint 4B |

### Sprint 4D：Context Assembly Package

| 项目 | 内容 |
|---|---|
| 目标 | 把 Navigation 结果装配成可审计、可复用的 Context Package，但暂不要求最终问答 UI 完整 |
| 开发内容 | context_assemblies；Context Package Schema；Global Reasoning Mode；Balanced Mode 最小实现；token 预算；included_folders/included_documents/evidence_annotations；filtered_content/filter_reasons；conflicting_sources；insufficient_evidence 预判断；source_markers 生成 |
| 验收标准 | 给定 query 和 attention_hints，系统能生成 Context Package；输出包含纳入范围、过滤内容、过滤原因、token 预算、冲突来源和 source_markers；默认不退化为 Top-K chunks；Global Reasoning Mode 可保留更大范围上下文 |
| 依赖 | Sprint 4C |

### Sprint 4E：Ask API 与 AI 工作台闭环

| 项目 | 内容 |
|---|---|
| 目标 | 基于前四段能力打通用户可见问答闭环 |
| 开发内容 | Ask API；Evidence Verification；answer_sections；严格知识库回答；资料不足回答；可选模型通用补充分区；AI 工作台主界面；中央模型输出窗口；底部对话窗口；顶栏打开文件夹/上传入口；侧边文件资源管理器与按需文件页联动；source_markers 点击定位 |
| 验收标准 | 用户前端看到的是 AI 工作台：中央模型主窗口展示答案，底部对话窗口继续交互，顶栏可打开文件夹或上传文件，侧边文件资源管理器展示文件夹/文件状态；点击答案来源时打开或聚焦对应文件页，并在侧边文件树、文件页和正文色块上显示 source_markers；复杂问题可进入 Global Reasoning Mode；无依据时说明资料不足；可选通用补充必须标明不来自文件 |
| 依赖 | Sprint 4D |

## Sprint 5：自由文档生成

| 项目 | 内容 |
|---|---|
| 目标 | 无模板自由生成可用 |
| 开发内容 | Generate API；生成模式意图判断；任务级提示词；输出格式；来源绑定；复制结果；重新生成 |
| 验收标准 | 用户自然语言输入即可生成 Markdown 文档；内容基于 Context Assembly 的长上下文推理空间；来源可展开；attention_hints 可查看；token 可见 |
| 依赖 | Sprint 4E |

## Sprint 6：HTTP API 完整开放

| 项目 | 内容 |
|---|---|
| 目标 | 外部业务系统可调用 Recollo |
| 开发内容 | API Token；scope；Knowledge Navigation/Context Assembly/Ask/Generate/Files/Token Usage/System Status 接口；API 调用日志；OpenAPI 文档 |
| 验收标准 | 无 Token 请求被拒绝；外部系统可获取 attention_hints、装配上下文、问答、生成；返回结构化来源、冲突来源、资料不足信号、过滤原因和 trace_id |
| 依赖 | Sprint 5 |

## Sprint 7：MCP Server

| 项目 | 内容 |
|---|---|
| 目标 | Agent 可通过 MCP 使用知识底座 |
| 开发内容 | MCP Token；search_knowledge、get_context、ask_knowledge、generate_document、get_file_detail、get_file_excerpt、list_folder_tree、get_folder_scope、list_files、list_sources、get_model_status、get_token_usage、get_retrieval_trace |
| 验收标准 | MCP 客户端可鉴权调用；Tool 输出 attention_hints、assembled_context_summary、source_markers、来源、资料不足信号、模型通用补充标记、冲突来源和 token；调用写日志 |
| 依赖 | Sprint 6 |

## Sprint 8：本地目录监听与部署完善

| 项目 | 内容 |
|---|---|
| 目标 | 本地模式和云端模式都可验收 |
| 开发内容 | data_sources；顶栏打开文件夹入口；目录安全校验；文件系统监听；文件稳定检测；新增/修改/删除/重命名处理；存储状态；部署文档；反向代理 HTTPS 示例 |
| 验收标准 | 有权限用户可在 AI 工作台顶栏直接打开本地文件夹；新增/修改/删除同步到索引和侧边文件资源管理器；本地 Ollama 可用；云端浏览器上传可用 |
| 依赖 | Sprint 3；顶栏集成依赖 Sprint 4E，可与 Sprint 5-7 部分并行 |

## Sprint 9：MVP 稳定化

| 项目 | 内容 |
|---|---|
| 目标 | 完成验收、补测试、处理风险 |
| 开发内容 | 格式样例测试；大文件降级测试；权限测试；任务重试；错误提示；移动端基础适配；性能压测；文档补齐 |
| 验收标准 | PRD 验收标准全部通过；10k 文件级别基础搜索性能可接受；失败任务可诊断和重试 |
| 依赖 | Sprint 0-8 |

## 开发优先级提醒

- 先保证文件夹结构、文件解析和来源定位，再做漂亮的问答。
- Sprint 3 必须产出可浏览的文件夹树、按需打开的文件页和正文 chunk 色块，给后续 source_markers 留锚点。
- Sprint 4 必须分段交付：4A 模型基础设施，4B 文档智能，4C 知识导航，4D Context Package，4E Ask 与 AI 工作台。
- Sprint 4E 才要求产出 AI 工作台主路径：中央模型输出窗口、底部对话窗口、顶栏打开文件夹/上传入口、侧边文件资源管理器和来源联动。
- Sprint 4 必须引入模型能力：不要把 Knowledge Navigation 做成纯关键词匹配，但也不要在 4A-4D 阶段提前堆完整前端闭环。
- 先保证 Document Intelligence、Knowledge Navigation 和 Context Assembly 分别可测，再组装问答闭环和成本优化。
- 先保证 Context Assembly 支持 Global Reasoning Mode，再做 Efficient Retrieval Mode。
- 先保证非向量导航可解释，再调 LLM 生成效果。
- 先完成严格知识库模式，再考虑通用辅助模式。
- 先完成上传托管路径，再扩展本地目录监听。
- API/MCP 的返回结构要稳定，避免后续 Agent 接入频繁破坏。

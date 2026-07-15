# MCP 设计

MCP Server 面向 AI Agent，不是 HTTP API 的简单包装。它应提供更适合 Agent 调用的工具语义：默认 Context Assembly 预算、attention_hints、结构化来源、资料不足信号、可引用摘录、检索 trace 和权限隔离。

MCP 侧同样遵循 Long-context Native Knowledge Engine 思路：Knowledge Navigation 输出 Attention Hint，Context Assembly 装配较大的 LLM Reasoning Space。Agent 不应把 Recollo 理解为向量 Top-K chunk 服务，也不应把它理解成单文档阅读器。Folder Scope Block 和后台 Document Intelligence Card 可参与导航，但它们只是理解线索，不是事实来源；Agent 引用事实仍必须使用 SourceRef，并可使用 source_markers 定位到 AI 工作台的侧边文件树、文件页或正文色块。

## 1. MCP Server 基本约定

| 项目 | 设计 |
|---|---|
| 鉴权 | MCP Token，建议通过环境变量或 Authorization header 传入 |
| 权限 | token scopes 控制 tool 可用范围 |
| 默认模式 | strict_knowledge=true，budget_mode 默认 high_quality/global_reasoning |
| 输出原则 | 所有事实性回答必须携带来源或说明资料不足 |
| 路径策略 | 默认返回脱敏路径；管理员 scope 可返回完整路径 |
| 记录 | 每次调用写 audit_logs；Knowledge Navigation/Context Assembly 写 traces；LLM 调用写 token_usage |

## 2. Tool: search_knowledge

用途：让 Agent 查找相关文件和片段，不直接生成最终答案。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ query: string, filters?: object, limit?: number, rerank?: boolean, use_folder_scope?: boolean, use_document_intelligence?: boolean, include_trace?: boolean }` |
| 输出 Schema | `{ attention_hints: AttentionHint[], source_markers: SourceMarker[], results: SearchHit[], retrieved_folders: FolderSummary[], retrieved_files: FileSummary[], trace_id?: string, token_usage?: object, insufficient_evidence?: boolean, conflicting_sources?: object[] }` |
| 权限要求 | `search:read` |
| 使用场景 | Agent 需要先了解有哪些资料、定位事实来源、做多步推理前的资料发现 |

SearchHit 必须包含 chunk_id、file_id、file_name、folder_id、excerpt、source、source_marker、score_reasons、is_authoritative、modified_at。`attention_hints` 是首选字段，表达重点关注区域；`results`、`retrieved_folders` 和 `retrieved_files` 为兼容摘要。

## 3. Tool: get_context

用途：获取可直接放入 Agent/LLM 提示词的 Context Assembly。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ query: string, filters?: object, budget_mode?: "low_cost"|"balanced"|"high_quality", max_context_tokens?: number, max_files?: number, include_trace?: boolean }` |
| 输出 Schema | `{ assembled_context: string, context_text: string, attention_hints: AttentionHint[], included_folders: object[], included_documents: object[], evidence_annotations: ContextChunk[], sources: SourceRef[], source_markers: SourceMarker[], filtered_content: object[], filter_reasons: object[], conflicting_sources: object[], insufficient_evidence: boolean, token_budget: object, token_estimate: object, assembly_mode: string, trace_id?: string }` |
| 权限要求 | `context:read` |
| 使用场景 | Agent 要把 Recollo 作为外部记忆，自己负责后续推理或生成 |

与 search_knowledge 的区别：get_context 会做去重、预算控制、上下文装配、冲突来源识别、资料不足判断和来源整合，输出的是 LLM Reasoning Space，而不是简单 chunk 列表。

## 4. Tool: ask_knowledge

用途：基于知识库直接回答问题。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ question: string, filters?: object, budget_mode?: string, strict_knowledge?: boolean, allow_model_supplement?: boolean, return_sources?: boolean }` |
| 输出 Schema | `{ answer: string, answer_sections: object, insufficient_evidence: boolean, model_supplement_used: boolean, sources: SourceRef[], source_markers: SourceMarker[], attention_hints: AttentionHint[], assembled_context_summary: object, retrieved_folders: FolderSummary[], retrieved_files: FileSummary[], conflicting_sources: object[], token_usage: object, trace_id: string }` |
| 权限要求 | `ask:write` |
| 使用场景 | Agent 需要快速获得带来源的可信答案，或在工作流中调用 Recollo 作为事实回答器 |

规则：

- 默认 strict_knowledge=true。
- 资料不足时 answer 必须明确说明不足。
- 如果 allow_model_supplement=true，可以单独输出模型通用补充，但必须标明不来自已上传文件。
- 不允许输出数据库不存在的来源。

## 5. Tool: generate_document

用途：基于知识库生成文档草稿、报告、说明、客服答复、项目总结等。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ instruction: string, output_format?: "markdown"|"plain"|"json", style_requirements?: string, task_prompt?: string, filters?: object, budget_mode?: string, strict_knowledge?: boolean, allow_model_supplement?: boolean }` |
| 输出 Schema | `{ document: string, format: string, insufficient_evidence: boolean, model_supplement_used: boolean, sources: SourceRef[], source_markers: SourceMarker[], attention_hints: AttentionHint[], assembled_context_summary: object, retrieved_folders: FolderSummary[], retrieved_files: FileSummary[], conflicting_sources: object[], token_usage: object, trace_id: string }` |
| 权限要求 | `generate:write` |
| 使用场景 | 外部规范文档生成器、项目管理 Agent、客服内容 Agent 需要生成可追溯文档 |

外部 task_prompt 只能补充任务要求，不能覆盖安全规则、来源规则和知识库严格模式。

## 6. Tool: get_file_detail

用途：获取文件元数据、版本、解析状态和结构摘要。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ file_id: string, include_versions?: boolean, include_parse_summary?: boolean, include_intelligence_summary?: boolean }` |
| 输出 Schema | `{ file: FileDetail, versions?: FileSummary[], parse_summary?: object, intelligence_summary?: object }` |
| 权限要求 | `files:read` |
| 使用场景 | Agent 需要确认文件是否权威、是否当前版本、是否解析成功、包含哪些结构 |

## 7. Tool: get_file_excerpt

用途：获取某个文件的指定页、行、Sheet、Slide 或 chunk 附近摘录。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ file_id: string, chunk_id?: string, page?: number, line_start?: number, line_end?: number, sheet?: string, slide?: number, around?: number }` |
| 输出 Schema | `{ excerpts: FileExcerpt[], sources: SourceRef[] }` |
| 权限要求 | `files:read` |
| 使用场景 | Agent 已知来源后，需要展开原文附近上下文以核验细节 |

## 8. Tool: list_folder_tree

用途：获取 AI 工作台侧边文件资源管理器所需的文件夹树，帮助 Agent 或前端确认知识空间结构。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ data_source_id?: string, root_folder_id?: string, max_depth?: number }` |
| 输出 Schema | `{ nodes: FolderNode[], roots: string[] }` |
| 权限要求 | `files:read` |
| 使用场景 | Agent 需要先了解项目目录结构、范围边界和文件分布 |

## 9. Tool: get_folder_scope

用途：获取一个文件夹的目录级上下文块。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ folder_id: string, include_files?: boolean, include_children?: boolean }` |
| 输出 Schema | `{ folder: FolderNode, scope_block: FolderScopeBlock, files?: FileSummary[], children?: FolderNode[] }` |
| 权限要求 | `context:read` |
| 使用场景 | Agent 已知目录范围后，需要展开该项目空间的文件清单、时间线和状态聚合 |

## 10. Tool: list_files

用途：按条件列出知识库文件。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ q?: string, source_type?: string, extension?: string, status?: string, authoritative?: boolean, page?: number, page_size?: number, sort?: string }` |
| 输出 Schema | `{ items: FileSummary[], total: number }` |
| 权限要求 | `files:read` |
| 使用场景 | Agent 做文件发现、范围确认、批量检查解析状态 |

## 11. Tool: list_sources

用途：列出可用数据源和状态。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ status?: string, include_stats?: boolean }` |
| 输出 Schema | `{ items: DataSourceSummary[] }` |
| 权限要求 | `sources:read` |
| 使用场景 | Agent 判断知识库覆盖范围、排查目录监听状态 |

普通 MCP Token 默认只能看到脱敏数据源信息。

## 12. Tool: get_model_status

用途：查询当前模型是否可用。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ include_config?: boolean }` |
| 输出 Schema | `{ provider: string, model: string, available: boolean, is_local: boolean, latency_ms?: number, last_error?: string }` |
| 权限要求 | `status:read` |
| 使用场景 | Agent 调用 ask/generate 前确认模型状态，或在失败时诊断 |

## 13. Tool: get_token_usage

用途：查询调用成本和 token 消耗。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ task_id?: string, from?: string, to?: string, page?: number, page_size?: number }` |
| 输出 Schema | `{ items: TokenUsage[], summary: object }` |
| 权限要求 | `usage:read` |
| 使用场景 | Agent 或管理员查看本次/近期调用消耗 |

Token 只能查看当前 MCP Token 自己的记录，除非具备 admin scope。

## 14. Tool: get_retrieval_trace

用途：获取一次检索的调试信息。

| 项目 | 内容 |
|---|---|
| 输入 Schema | `{ trace_id: string }` |
| 输出 Schema | `{ query, filters, query_understanding, folder_scope_refs, document_intelligence_refs, attention_hints, folder_scope_scores, document_index_scores, evidence_annotations, relationship_hints, source_markers, filtered_content, filter_reasons, conflicting_sources, insufficient_evidence, assembly_mode, token_budget }` |
| 权限要求 | `trace:read` |
| 使用场景 | Agent 调试为什么提示某些文件/段落、为什么过滤某些内容、为什么资料不足 |

## 15. MCP 输出原则

- 事实内容必须和 SourceRef 对齐。
- 不返回不可验证的“模型猜测来源”。
- 大字段默认截断，提供 get_file_excerpt 展开。
- 对资料不足、模型不可用、文件解析失败使用显式结构字段。
- Tool 输出应优先暴露 attention_hints 和 assembled_context_summary，让 Agent 理解“导航提示 -> 长上下文推理空间”的路径。
- Tool 输出应返回 source_markers，让 Agent 或前端能把来源挂到侧边文件树、按需打开的文件页和正文色块。
- 所有 Tool 的错误输出应包含 code、message、retryable。

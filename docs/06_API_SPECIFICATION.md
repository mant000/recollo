# API 设计

所有 API 使用 `/api/v1/` 前缀。Web Console 使用 Session Cookie；外部系统使用 `Authorization: Bearer <api_token>`。管理员接口需要 admin 角色或 admin scope。

## 1. 通用约定

### 1.1 通用响应

| 字段 | 类型 | 说明 |
|---|---|---|
| success | boolean | 是否成功 |
| data | object/null | 成功数据 |
| error | object/null | 错误信息 |
| request_id | string | 请求 ID |

错误对象：

| 字段 | 类型 | 说明 |
|---|---|---|
| code | string | 错误码 |
| message | string | 可读错误 |
| details | object | 可选详情 |

### 1.2 通用来源对象 SourceRef

| 字段 | 类型 | 说明 |
|---|---|---|
| file_id | string | 文件版本 ID |
| file_name | string | 文件名 |
| folder_id | string/null | 文件夹节点 ID |
| folder_path | string/null | 脱敏文件夹路径 |
| chunk_id | string/null | 文档内定位块 ID |
| source_type | string | uploaded/local/server |
| source_path | string | 脱敏路径或上传来源 |
| page | integer/null | PDF 页码 |
| line_start | integer/null | 起始行 |
| line_end | integer/null | 结束行 |
| sheet | string/null | Excel Sheet |
| slide | integer/null | PPT Slide |
| excerpt | string | 命中片段 |
| modified_at | string | 文件修改时间 |
| is_authoritative | boolean | 是否权威 |
| ui_anchor | object/null | AI 工作台侧边文件树/文件页/正文色块定位锚点 |

### 1.3 通用来源标记 SourceMarker

| 字段 | 类型 | 说明 |
|---|---|---|
| id | string | 标记 ID |
| marker_type | string | folder/file/chunk/page/sheet/slide/line |
| folder_id | string/null | 文件夹节点 |
| file_id | string/null | 文件 |
| chunk_id | string/null | 按需文件页中的正文色块或定位块 |
| source_ref | SourceRef/null | 对应来源；folder-only 导航标记可为空，事实引用必须非空 |
| severity | string | normal/important/conflict/insufficient |
| position | object | 前端定位信息，如 tree node、block id、offset、range |
| label | string | 短标签，供小红点 hover 展示 |

## 2. Auth

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/auth/init-status` | none | `{ initialized: boolean }` | Public |
| POST | `/api/v1/auth/init` | `{ email, password, display_name, data_dir?, model_config? }` | `{ user, initialized: true }` | Public when no admin exists |
| POST | `/api/v1/auth/login` | `{ email, password }` | `{ user, expires_at }` | Public |
| POST | `/api/v1/auth/logout` | none | `{ logged_out: true }` | Session |
| GET | `/api/v1/auth/me` | none | `{ user }` | Session |
| GET | `/api/v1/auth/api-tokens` | query: `{ page?, page_size? }` | `{ items, total }` | Admin Session |
| POST | `/api/v1/auth/api-tokens` | `{ name, app_id, scopes, expires_at? }` | `{ token, token_record }` | Admin Session |
| DELETE | `/api/v1/auth/api-tokens/{id}` | none | `{ revoked: true }` | Admin Session |
| GET | `/api/v1/auth/mcp-tokens` | query: `{ page?, page_size? }` | `{ items, total }` | Admin Session |
| POST | `/api/v1/auth/mcp-tokens` | `{ name, client_name, scopes, expires_at? }` | `{ token, token_record }` | Admin Session |
| DELETE | `/api/v1/auth/mcp-tokens/{id}` | none | `{ revoked: true }` | Admin Session |

说明：Token 只在创建时返回明文，数据库仅保存 hash。

## 3. Users

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/users` | query: `{ page?, page_size?, role?, status? }` | `{ items, total }` | Admin Session |
| POST | `/api/v1/users` | `{ email, password, display_name, role }` | `{ user }` | Admin Session |
| GET | `/api/v1/users/{id}` | none | `{ user }` | Admin Session |
| PATCH | `/api/v1/users/{id}` | `{ display_name?, role?, status? }` | `{ user }` | Admin Session |
| POST | `/api/v1/users/{id}/reset-password` | `{ new_password }` | `{ updated: true }` | Admin Session |

## 4. Files

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| POST | `/api/v1/files/upload` | multipart: `files[]`, fields: `{ folder_id?, virtual_path? }` | `{ files: FileSummary[], tasks: TaskSummary[] }` | Session or API token `files:write` |
| GET | `/api/v1/files` | query: `{ q?, source_type?, status?, extension?, authoritative?, page?, page_size?, sort? }` | `{ items: FileSummary[], total }` | Session or API token `files:read` |
| GET | `/api/v1/files/{id}` | none | `{ file: FileDetail }` | Session or API token `files:read` |
| GET | `/api/v1/files/{id}/download` | none | file stream | Session or API token `files:read` |
| GET | `/api/v1/files/{id}/content` | query: `{ format?: "text"|"json", include_chunks?: boolean }` | `{ document, chunks_preview, source_markers? }` | Session or API token `files:read` |
| GET | `/api/v1/files/{id}/chunks` | query: `{ page?, page_size? }` | `{ items: Chunk[], total }` | Session or API token `files:read` |
| GET | `/api/v1/files/{id}/intelligence` | none | `{ card }` | Admin Session or API token `trace:read` |
| GET | `/api/v1/files/{id}/versions` | none | `{ items: FileSummary[] }` | Session or API token `files:read` |
| POST | `/api/v1/files/{id}/reindex` | `{ force?: boolean }` | `{ task_id }` | Admin Session or API token `files:write` |
| PATCH | `/api/v1/files/{id}/authority` | `{ is_authoritative: boolean }` | `{ file }` | Admin Session |
| DELETE | `/api/v1/files/{id}` | `{ delete_original?: boolean }` | `{ deleted: true, task_id? }` | Owner Session, Admin Session, or API token `files:write` |

FileSummary：

| 字段 | 类型 | 说明 |
|---|---|---|
| id | string | 文件版本 ID |
| logical_file_id | string | 逻辑文件 ID |
| version_no | integer | 版本号 |
| original_name | string | 文件名 |
| source_type | string | uploaded/local/server |
| source_path | string | 脱敏路径 |
| folder_id | string/null | 所属文件夹 |
| folder_path | string/null | 脱敏文件夹路径 |
| extension | string | 扩展名 |
| size_bytes | integer | 大小 |
| modified_at | string | 修改时间 |
| uploaded_at | string | 上传时间 |
| uploaded_by | object/null | 上传人 |
| file_status | string | 生命周期状态 |
| convert_status | string | 转换状态 |
| index_status | string | 索引状态 |
| intelligence_status | string | 文档智能预处理状态，普通前端可只展示为处理中/可用 |
| is_authoritative | boolean | 权威标记 |
| text_extractable | boolean | 是否可提取文本 |
| ui_anchor | object/null | 侧边文件树/文件页定位锚点 |

说明：`/files/{id}/intelligence` 面向管理员调试、API 集成排障和 trace 分析。普通 Web Console 不应把 Document Intelligence Card 当成用户必须整理或阅读的知识库页面。

### 4.1 Data Sources

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/data-sources` | query: `{ page?, page_size?, status? }` | `{ items, total }` | Admin Session or API token `sources:read` |
| POST | `/api/v1/data-sources` | `{ name, source_type, root_path, allowed_extensions? }` | `{ data_source, task_id? }` | Admin Session |
| GET | `/api/v1/data-sources/{id}` | none | `{ data_source, stats }` | Admin Session |
| PATCH | `/api/v1/data-sources/{id}` | `{ name?, status?, allowed_extensions? }` | `{ data_source }` | Admin Session |
| DELETE | `/api/v1/data-sources/{id}` | `{ remove_index?: boolean }` | `{ deleted: true, task_id? }` | Admin Session |
| POST | `/api/v1/data-sources/{id}/resync` | `{ force?: boolean }` | `{ task_id }` | Admin Session |

### 4.2 Folder Tree / Folder Scope

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/folders/tree` | query: `{ data_source_id?, root_folder_id?, max_depth? }` | `{ nodes: FolderNode[], roots: string[] }` | Session or API token `files:read` |
| GET | `/api/v1/folders/{id}` | none | `{ folder, children, files, scope_block }` | Session or API token `files:read` |
| GET | `/api/v1/folders/{id}/scope` | none | `{ scope_block }` | Session or API token `context:read` |
| POST | `/api/v1/folders/{id}/refresh-scope` | `{ recursive?: boolean }` | `{ task_id }` | Admin Session |

FolderNode：

| 字段 | 类型 | 说明 |
|---|---|---|
| id | string | 文件夹节点 ID |
| parent_id | string/null | 父节点 |
| data_source_id | string | 数据源 |
| name | string | 文件夹名 |
| display_path | string | 脱敏路径 |
| depth | integer | 深度 |
| file_count | integer | 直接文件数 |
| descendant_file_count | integer | 子树文件数 |
| parse_status_summary | object | 解析状态聚合 |
| index_status_summary | object | 索引状态聚合 |
| ui_anchor | object | 侧边文件树定位锚点 |

## 5. Search

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| POST | `/api/v1/search` | `SearchRequest` | `SearchResponse` | Session or API token `search:read` |
| GET | `/api/v1/search/traces/{trace_id}` | none | `{ trace: RetrievalTrace }` | Admin Session or API token `trace:read` |

SearchRequest：

| 字段 | 类型 | 说明 |
|---|---|---|
| query | string | 查询 |
| filters | object | 文件类型、来源、时间、权威标记等 |
| limit | integer | 返回数量，默认 20 |
| rerank | boolean | 是否启用 LLM rerank，默认 true |
| use_folder_scope | boolean | 是否使用文件夹级 Scope Block，默认 true |
| use_document_intelligence | boolean | 是否使用后台 Document Intelligence Card，默认 true |
| include_trace | boolean | 是否返回 trace_id |

SearchResponse：

| 字段 | 类型 | 说明 |
|---|---|---|
| attention_hints | array | Retrieval Hint / Attention Hint，包含文件夹、文件、段落、命中原因、置信度 |
| source_markers | SourceMarker[] | 可映射到侧边文件树、文件页和正文色块的来源标记 |
| results | array | 兼容字段：命中结果摘要 |
| retrieved_folders | array | 兼容字段：文件夹提示摘要 |
| retrieved_files | array | 兼容字段：文件提示摘要 |
| trace_id | string/null | 检索 Trace |
| token_usage | object/null | navigation/rerank token |
| insufficient_evidence | boolean | 是否资料不足 |
| conflicting_sources | array | 冲突来源 |

说明：`/search` 返回的是 Knowledge Navigation 结果，用于调试、外部系统导航或 Agent 注意力提示。它不是传统 Top-K chunk 召回接口。`rerank=false` 仅用于降级和调试，不代表 MVP 问答可以只依赖关键词匹配。

## 6. Context

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| POST | `/api/v1/context` | `ContextRequest` | `ContextAssembly` | Session or API token `context:read` |

ContextRequest：

| 字段 | 类型 | 说明 |
|---|---|---|
| query | string | 用户问题或生成要求 |
| filters | object | 检索范围 |
| budget_mode | string | efficient/balanced/global_reasoning；Web 问答默认质量优先，API 可显式覆盖 |
| max_context_tokens | integer | 可选覆盖预算 |
| max_files | integer | 最终文件数限制 |
| strict_knowledge | boolean | 默认 true |
| allow_model_supplement | boolean | 资料不足时是否允许模型给出通用补充，必须标明非文件依据 |
| include_trace | boolean | 是否返回 trace_id |

说明：路径沿用 `/context`，但语义是 Context Assembly。它不是简单拼接 Top-K chunks，而是在 token 预算内装配 LLM Reasoning Space，并把 Retrieval Hint 作为注意力提示。

ContextAssembly：

| 字段 | 类型 | 说明 |
|---|---|---|
| query | string | 原始问题 |
| assembled_context | string | 完整审计上下文快照，不应原样塞入最终 LLM prompt |
| context_text | string | 兼容字段：默认等同 assembled_context |
| llm_context | string | 经过模型窗口预算和分层压缩后的 LLM prompt 上下文 |
| llm_context_summary | object | LLM 上下文 token、压缩等级和覆盖范围摘要 |
| attention_hints | array | 重点关注文件/段落/证据提示 |
| included_folders | array | 进入上下文的文件夹 Scope Blocks |
| included_documents | array | 进入上下文的文档或大段内容 |
| evidence_annotations | array | 被标注为重点证据的片段 |
| chunks | array | 兼容字段：证据标注摘要 |
| sources | SourceRef[] | 来源 |
| source_markers | SourceMarker[] | 前端侧边文件树/文件页/正文色块来源标记 |
| retrieved_files | array | 兼容字段：文件提示摘要 |
| filtered_content | array | 被过滤文件/片段 |
| filtered_files | array | 兼容字段：被过滤文件和原因 |
| filter_reasons | array | 过滤原因 |
| conflicting_sources | array | 冲突来源 |
| insufficient_evidence | boolean | 资料是否不足 |
| token_estimate | object | token 估算 |
| token_budget | object | token 预算 |
| assembly_mode | string | global_reasoning/balanced/efficient |
| trace_id | string | 检索 Trace |

## 7. Ask

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| POST | `/api/v1/ask` | `AskRequest` | `AskResponse` | Session or API token `ask:write` |

AskRequest：

| 字段 | 类型 | 说明 |
|---|---|---|
| question | string | 问题 |
| filters | object | 检索范围 |
| budget_mode | string | efficient/balanced/global_reasoning；默认 global_reasoning 或质量优先自动模式 |
| strict_knowledge | boolean | 默认 true |
| allow_model_supplement | boolean | 默认 true；资料不足时允许单独输出模型通用补充 |
| return_sources | boolean | 默认 true |
| return_attention_hints | boolean | 默认 true |
| return_retrieved_files | boolean | 兼容字段 |
| task_prompt | string/null | 外部任务级提示词 |
| async | boolean | 是否异步返回 task_id |

AskResponse：

| 字段 | 类型 | 说明 |
|---|---|---|
| task_id | string | 任务 ID |
| answer | string/null | 同步结果 |
| answer_sections | object | `{ knowledge_based, model_supplement? }`，模型补充必须标明非文件依据 |
| sources | SourceRef[] | 来源 |
| source_markers | SourceMarker[] | 前端侧边文件树/文件页/正文色块来源标记 |
| attention_hints | array | Retrieval Hint / Attention Hint |
| assembled_context_summary | object | 上下文装配摘要 |
| retrieved_files | array | 兼容字段：文件提示摘要 |
| token_usage | object | token 消耗 |
| model_status | object | 模型状态 |
| trace_id | string | 检索 Trace |
| insufficient_evidence | boolean | 资料是否不足 |
| model_supplement_used | boolean | 是否使用模型通用补充 |
| conflicting_sources | array | 冲突来源 |

## 8. Generate

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| POST | `/api/v1/generate` | `GenerateRequest` | `GenerateResponse` | Session or API token `generate:write` |

GenerateRequest：

| 字段 | 类型 | 说明 |
|---|---|---|
| instruction | string | 生成要求 |
| output_format | string | markdown/plain/json |
| style_requirements | string/null | 风格要求 |
| task_prompt | string/null | 外部任务级提示词 |
| filters | object | 检索范围 |
| budget_mode | string | efficient/balanced/global_reasoning；默认 global_reasoning 或质量优先自动模式 |
| strict_knowledge | boolean | 默认 true |
| allow_model_supplement | boolean | 默认 true；资料不足时允许单独输出模型通用补充 |
| return_sources | boolean | 默认 true |
| async | boolean | 是否异步 |

GenerateResponse：

| 字段 | 类型 | 说明 |
|---|---|---|
| task_id | string | 任务 ID |
| document | string/null | 生成内容 |
| format | string | 输出格式 |
| sources | SourceRef[] | 来源 |
| source_markers | SourceMarker[] | 前端侧边文件树/文件页/正文色块来源标记 |
| attention_hints | array | Retrieval Hint / Attention Hint |
| assembled_context_summary | object | 上下文装配摘要 |
| retrieved_files | array | 兼容字段：文件提示摘要 |
| token_usage | object | token 消耗 |
| trace_id | string | 检索 Trace |
| insufficient_evidence | boolean | 是否资料不足 |
| model_supplement_used | boolean | 是否使用模型通用补充 |
| conflicting_sources | array | 冲突来源 |

## 9. Model Config

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/model-config` | none | `{ active_config, configs }` | Admin Session |
| POST | `/api/v1/model-config` | `{ provider, name, base_url, api_key?, model_name, context_window_tokens?, max_output_tokens?, price_config?, is_active? }` | `{ config }` | Admin Session |
| PATCH | `/api/v1/model-config/{id}` | `{ name?, base_url?, api_key?, model_name?, context_window_tokens?, max_output_tokens?, price_config?, is_active? }` | `{ config }` | Admin Session |
| POST | `/api/v1/model-config/{id}/test` | none | `{ status, latency_ms?, error? }` | Admin Session |
| GET | `/api/v1/model-status` | none | `{ provider, model, available, latency_ms?, last_error?, context_window_tokens?, max_output_tokens? }` | Session or API token `status:read` |

`provider` 支持 `openai_compatible`、`doubao`、`ollama`。云端 MVP 推荐配置豆包或其他大模型 API；本地模式可配置 Ollama，但需要接受上下文长度、速度和 usage 估算的降级。

## 10. Prompt Config

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/prompt-configs` | query: `{ prompt_type? }` | `{ items }` | Admin Session |
| GET | `/api/v1/prompt-configs/{id}` | none | `{ prompt_config }` | Admin Session |
| POST | `/api/v1/prompt-configs` | `{ prompt_type, name, content, variables_schema?, is_active? }` | `{ prompt_config }` | Admin Session |
| PATCH | `/api/v1/prompt-configs/{id}` | `{ name?, content?, variables_schema?, is_active? }` | `{ prompt_config }` | Admin Session |
| POST | `/api/v1/prompt-configs/{id}/restore-default` | none | `{ prompt_config }` | Admin Session |
| POST | `/api/v1/prompt-configs/{id}/test` | `{ variables, sample_input }` | `{ rendered_prompt, test_result? }` | Admin Session |

`prompt_type` 至少覆盖：`global`、`intent`、`document_intelligence`、`query_understanding`、`navigation_rerank`、`context_assembly`、`evidence_verification`、`final_output`。

## 11. Token Usage

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/token-usage` | query: `{ user_id?, task_id?, provider?, model?, from?, to?, page?, page_size? }` | `{ items, total, summary }` | Session own records; Admin all |
| GET | `/api/v1/token-usage/{id}` | none | `{ token_usage }` | Session own records; Admin all |

## 12. System Status

| Method | Path | Request Schema | Response Schema | Authentication |
|---|---|---|---|---|
| GET | `/api/v1/status/health` | none | `{ status: "ok" }` | Public |
| GET | `/api/v1/status` | none | `{ files, folders, tasks, storage, model, document_intelligence, api, mcp }` | Session or API token `status:read` |
| GET | `/api/v1/status/storage` | none | `{ originals_bytes, extracted_bytes, index_bytes, total_bytes, free_bytes, limits }` | Admin Session |
| GET | `/api/v1/tasks` | query: `{ status?, task_type?, file_id?, page?, page_size? }` | `{ items, total }` | Session own tasks; Admin all |
| GET | `/api/v1/tasks/{id}` | none | `{ task }` | Session owner; Admin; API owner |
| POST | `/api/v1/tasks/{id}/retry` | none | `{ task_id }` | Admin Session |
| GET | `/api/v1/audit-logs` | query: `{ action?, actor?, from?, to?, page?, page_size? }` | `{ items, total }` | Admin Session |

## 13. 安全要求

- 所有文件下载都必须鉴权。
- API/MCP Token 只保存 hash。
- 外部任务级提示词不能覆盖严格知识库、安全、权限、来源和 token 限制。
- 普通用户不能管理模型、Prompt、数据源、API/MCP Token。
- 路径输入必须做规范化和安全范围检查。
- 云端部署必须在部署文档中说明通过反向代理配置 HTTPS。

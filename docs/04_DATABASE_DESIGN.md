# 数据库设计

数据库使用 PostgreSQL。主键默认使用 UUID，时间字段默认使用 timestamptz。枚举可用数据库 enum 或受控 varchar 实现，MVP 以迁移和兼容性优先。

## 1. users

用途：系统用户。MVP 只支持 admin 和 user 两类角色。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 用户 ID |
| email | varchar(255) | unique | 登录账号 |
| display_name | varchar(100) |  | 显示名 |
| password_hash | text |  | 密码哈希 |
| role | varchar(20) | idx | admin/user |
| status | varchar(20) | idx | active/disabled |
| last_login_at | timestamptz |  | 最近登录 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 2. data_sources

用途：记录文件来源。上传托管可作为 built-in hosted_upload source；本地/服务器目录由管理员添加。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 数据源 ID |
| name | varchar(200) | idx | 展示名称 |
| source_type | varchar(30) | idx | hosted_upload/local_directory/server_directory |
| root_path | text |  | 目录绝对路径，上传源可为空 |
| display_path | text |  | 脱敏展示路径 |
| status | varchar(30) | idx | active/disabled/error |
| watcher_status | varchar(30) |  | running/stopped/error |
| allowed_extensions | jsonb | gin | 允许文件类型 |
| created_by | uuid fk users.id | idx | 创建人 |
| last_scan_at | timestamptz |  | 最近扫描/监听时间 |
| last_error | text |  | 最近错误 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 3. folder_nodes

用途：保存数据源下的文件夹树节点，支撑 AI 工作台侧边文件资源管理器、目录级范围选择、来源小红点挂载和文件夹级上下文定位。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 文件夹节点 ID |
| data_source_id | uuid fk data_sources.id | idx | 所属数据源 |
| parent_id | uuid fk folder_nodes.id | idx | 父文件夹 |
| path | text | gin_trgm | 规范化相对路径 |
| display_path | text |  | 脱敏展示路径 |
| name | varchar(500) | gin_trgm | 文件夹名 |
| depth | int | idx | 目录深度 |
| file_count | int |  | 当前文件数量 |
| descendant_file_count | int |  | 子树文件数量 |
| total_size_bytes | bigint |  | 子树文件大小 |
| latest_modified_at | timestamptz | idx | 子树最近修改时间 |
| parse_status_summary | jsonb |  | 子树解析状态聚合 |
| index_status_summary | jsonb |  | 子树索引状态聚合 |
| metadata | jsonb | gin | UI 展开状态、图标类型等 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

建议索引：

- `(data_source_id, parent_id)`
- `(data_source_id, path)`
- `gin_trgm(name)`

## 4. folder_scope_blocks

用途：保存文件夹级上下文块。它不是文件内容切块，而是对一个目录范围的结构化整理，用于帮助后续模型理解项目空间、时间线、文件关系和来源定位。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 文件夹上下文块 ID |
| folder_node_id | uuid fk folder_nodes.id | unique | 对应文件夹节点 |
| data_source_id | uuid fk data_sources.id | idx | 所属数据源 |
| scope_path | text | gin_trgm | 目录范围 |
| scope_name | varchar(500) | gin_trgm | 目录显示名 |
| direct_file_ids | jsonb |  | 直接子文件 ID |
| child_folder_ids | jsonb |  | 子文件夹 ID |
| file_type_summary | jsonb | gin | 文件类型分布 |
| timeline_summary | jsonb |  | 修改/上传时间线 |
| latest_modified_at | timestamptz | idx | 目录范围内最近修改时间 |
| authority_summary | jsonb |  | 权威文件、旧版本、冲突提示 |
| parse_index_summary | jsonb |  | 解析/索引状态聚合 |
| scope_text | text | gin_trgm | 目录名、路径、文件名、标题和摘要拼接的检索文本 |
| source_anchor | jsonb |  | 前端文件树定位锚点 |
| token_count_estimate | int | idx | token 估算 |
| metadata | jsonb | gin | 目录级辅助信息 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

建议索引：

- `(data_source_id, scope_path)`
- `gin_trgm(scope_text)`
- `(latest_modified_at)`

## 5. files

用途：文件版本级记录。一个逻辑文件的多个版本使用 logical_file_id 关联。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 文件版本 ID |
| logical_file_id | uuid | idx | 同一文件多版本分组 |
| version_no | int | unique(logical_file_id, version_no) | 版本号 |
| previous_file_id | uuid fk files.id | idx | 前一版本 |
| data_source_id | uuid fk data_sources.id | idx | 来源 |
| folder_node_id | uuid fk folder_nodes.id | idx | 所属文件夹 |
| source_type | varchar(30) | idx | uploaded/local/server |
| original_name | varchar(500) | gin_trgm | 原始文件名 |
| source_path | text | gin_trgm | 本地/服务器路径或上传来源 |
| display_path | text |  | 脱敏展示路径 |
| storage_key | text | unique | 托管存储位置 |
| mime_type | varchar(200) | idx | MIME |
| extension | varchar(30) | idx | 文件扩展名 |
| size_bytes | bigint | idx | 文件大小 |
| content_hash | varchar(128) | idx | 内容哈希 |
| modified_at | timestamptz | idx | 文件系统修改时间 |
| uploaded_at | timestamptz | idx | 上传/接入时间 |
| uploaded_by | uuid fk users.id | idx | 上传人 |
| is_current | boolean | idx | 是否当前版本 |
| is_authoritative | boolean | idx | 权威标记 |
| text_extractable | boolean | idx | 是否可提取文本 |
| file_status | varchar(30) | idx | uploading/stored/pending_convert/converting/pending_index/indexing/ready/failed/deleted |
| convert_status | varchar(30) | idx | pending/running/succeeded/failed/skipped |
| index_status | varchar(30) | idx | pending/running/succeeded/failed/deleted |
| failure_reason | text |  | 失败原因 |
| metadata | jsonb | gin | 格式特定信息 |
| ui_anchor | jsonb |  | 前端侧边文件树/按需文件页定位锚点 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |
| deleted_at | timestamptz | idx | 软删除 |

建议索引：

- `(data_source_id, source_path, is_current)`
- `(folder_node_id, is_current)`
- `(is_current, file_status, index_status)`
- `gin_trgm(original_name)`
- `gin_trgm(source_path)`
- `(is_authoritative, modified_at desc)`

## 6. file_documents

用途：文件解析后的文档级结构和提取结果。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 解析文档 ID |
| file_id | uuid fk files.id | unique | 对应文件版本 |
| parser_name | varchar(100) | idx | 使用的 parser |
| parser_version | varchar(50) |  | parser 版本 |
| parse_status | varchar(30) | idx | pending/running/succeeded/failed/skipped |
| language | varchar(30) | idx | zh/en/mixed/unknown |
| title | text | gin_trgm | 文档标题 |
| outline | jsonb | gin | 标题结构 |
| extracted_text_path | text |  | 提取全文文件路径 |
| extracted_text_preview | text | gin_trgm | 预览摘要 |
| page_count | int | idx | PDF 页数 |
| sheet_count | int |  | Excel Sheet 数 |
| slide_count | int |  | PPT Slide 数 |
| row_count | int |  | 表格总行数 |
| column_count | int |  | 表格列数 |
| chunk_count | int |  | chunk 数 |
| token_count_estimate | int |  | 文档 token 估算 |
| parse_warnings | jsonb |  | 扫描 PDF、超大文件降级等 |
| error_message | text |  | 解析错误 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 7. chunks

用途：文档内最小引用单位、全文索引单位、命中片段单位、正文色块单位和 token 预算单位。所有来源定位必须在这里保存。chunk 不是系统的唯一知识单位，也不是为了 embedding/vector database 而存在；它服务于全文索引、来源定位、Evidence Annotation、上下文长度控制、命中片段、前端正文色块和 LLM 引用依据。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | Chunk ID |
| file_id | uuid fk files.id | idx | 文件版本 |
| file_document_id | uuid fk file_documents.id | idx | 解析文档 |
| chunk_index | int | unique(file_document_id, chunk_index) | 文档内序号 |
| chunk_type | varchar(30) | idx | paragraph/page/table/sheet/slide/code/metadata |
| title_path | text | gin_trgm | 标题层级 |
| content | text | gin_trgm | 原文片段 |
| normalized_content | text | gin_trgm | 归一化检索文本 |
| search_text | text | gin_trgm | 文件名/标题/正文/结构拼接的检索文本 |
| page_start | int | idx | PDF 起始页 |
| page_end | int |  | PDF 结束页 |
| line_start | int | idx | 文本/代码起始行 |
| line_end | int |  | 文本/代码结束行 |
| sheet_name | varchar(200) | idx | Excel Sheet |
| row_start | int | idx | Excel/CSV 起始行 |
| row_end | int |  | Excel/CSV 结束行 |
| column_start | int |  | 表格起始列 |
| column_end | int |  | 表格结束列 |
| slide_no | int | idx | PPT Slide 编号 |
| char_start | int |  | 原文字符起点 |
| char_end | int |  | 原文字符终点 |
| token_count_estimate | int | idx | token 估算 |
| quality | varchar(30) | idx | normal/summary/degraded/empty |
| metadata | jsonb | gin | 表头、代码语言、命中辅助字段 |
| ui_anchor | jsonb |  | 按需打开的文件页正文色块定位锚点，包含 block_id、color、offset 等 |
| created_at | timestamptz | idx | 创建时间 |

建议索引：

- `gin_trgm(search_text)`
- `gin_trgm(title_path)`
- `(file_id, chunk_index)`
- `(page_start) where page_start is not null`
- `(sheet_name) where sheet_name is not null`
- `(slide_no) where slide_no is not null`

## 8. document_intelligence_cards

用途：保存文件解析后由同一 LLM Adapter 后台生成的文档智能卡片。它为 Knowledge Navigation 提供模型理解过的摘要、主题、实体、关系线索和高价值片段提示，但默认不直接在前端展示。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 文档智能卡片 ID |
| file_id | uuid fk files.id | unique | 对应文件版本 |
| file_document_id | uuid fk file_documents.id | idx | 对应解析文档 |
| folder_scope_block_id | uuid fk folder_scope_blocks.id | idx | 所属文件夹上下文 |
| model_config_id | uuid fk model_configs.id | idx | 使用的模型配置 |
| task_id | uuid fk tasks.id | idx | 生成任务 |
| status | varchar(30) | idx | pending/running/succeeded/failed/skipped |
| summary | text | gin_trgm | 模型生成的文件摘要 |
| document_type | varchar(100) | idx | 合同/会议纪要/方案/表格/代码等 |
| topics | jsonb | gin | 主题、项目、业务域 |
| entities | jsonb | gin | 人名、组织、项目代号、金额、日期、版本号等实体 |
| time_range | jsonb |  | 文档涉及时间范围 |
| possible_questions | jsonb |  | 该文件可能回答的问题 |
| high_value_sections | jsonb |  | 值得重点关注的页/段落/Sheet/Slide/chunk 及原因 |
| relationship_hints | jsonb | gin | 与其他文件可能存在的版本、引用、主题、时间线关系 |
| authority_hint | varchar(50) | idx | authoritative/candidate/outdated/conflicting/unknown |
| confidence | numeric(5, 4) | idx | 模型对卡片质量的置信度 |
| prompt_version | int |  | 使用的 document_intelligence prompt 版本 |
| token_usage_id | uuid fk token_usage.id | idx | token 记录 |
| error_message | text |  | 失败原因 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

建议索引：

- `(file_id, status)`
- `gin(topics)`
- `gin(entities)`
- `gin(relationship_hints)`
- `(document_type, confidence desc)`

约束：

- 卡片是导航输入，不是事实来源本身。最终回答引用仍必须绑定 files/file_documents/chunks 的系统来源定位。
- 卡片生成失败不应阻塞文件进入 ready，但应降低模型导航质量并在 trace 中记录。

## 9. tasks

用途：异步任务和 AI 任务统一状态表。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 任务 ID |
| task_type | varchar(40) | idx | upload/convert/folder_scope_update/index/document_intelligence/delete/reindex/query_understanding/navigation_rerank/context_assembly/evidence_verification/ask/generate |
| status | varchar(30) | idx | queued/running/succeeded/failed/canceled |
| priority | int | idx | 优先级 |
| file_id | uuid fk files.id | idx | 关联文件 |
| user_id | uuid fk users.id | idx | 发起人 |
| api_token_id | uuid fk api_tokens.id | idx | API 调用方 |
| mcp_token_id | uuid fk mcp_tokens.id | idx | MCP 调用方 |
| payload | jsonb | gin | 任务输入 |
| result | jsonb |  | 任务结果 |
| progress | int |  | 0-100 |
| error_code | varchar(100) | idx | 错误码 |
| error_message | text |  | 错误详情 |
| retry_count | int |  | 重试次数 |
| max_retries | int |  | 最大重试 |
| locked_by | varchar(100) | idx | Worker 锁 |
| locked_at | timestamptz | idx | 锁时间 |
| started_at | timestamptz |  | 开始时间 |
| finished_at | timestamptz |  | 完成时间 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 10. token_usage

用途：记录每次 LLM 调用和任务级 token 消耗。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 记录 ID |
| task_id | uuid fk tasks.id | idx | 关联任务 |
| user_id | uuid fk users.id | idx | 使用人 |
| api_token_id | uuid fk api_tokens.id | idx | API 调用 |
| mcp_token_id | uuid fk mcp_tokens.id | idx | MCP 调用 |
| provider | varchar(50) | idx | openai_compatible/doubao/ollama |
| model | varchar(100) | idx | 模型名 |
| mode | varchar(30) | idx | document_intelligence/query_understanding/navigation_rerank/context_assembly/evidence_verification/ask/generate/intent |
| prompt_tokens | int |  | 系统/任务提示词 token |
| context_tokens | int |  | 上下文 token |
| completion_tokens | int |  | 输出 token |
| total_tokens | int | idx | 总 token |
| token_is_estimated | boolean |  | 是否估算 |
| latency_ms | int | idx | 调用耗时 |
| estimated_cost | numeric(12, 6) |  | 预估费用 |
| included_folder_ids | jsonb |  | 进入 LLM Reasoning Space 的文件夹 Scope |
| included_file_ids | jsonb |  | 进入 LLM Reasoning Space 的文件 |
| included_chunk_ids | jsonb |  | 进入 LLM Reasoning Space 或被标注为重点的片段 |
| filtered_files | jsonb |  | 被过滤文件和原因 |
| filtered_chunks | jsonb |  | 被过滤证据片段和原因 |
| created_at | timestamptz | idx | 创建时间 |

## 11. api_tokens

用途：HTTP API 调用鉴权。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | Token ID |
| name | varchar(100) | idx | 名称 |
| token_hash | varchar(255) | unique | Token 哈希 |
| prefix | varchar(20) | idx | 展示前缀 |
| scopes | jsonb | gin | search/context/ask/generate/files/sources/status/trace/usage/admin |
| app_id | varchar(100) | idx | 外部应用标识 |
| created_by | uuid fk users.id | idx | 创建管理员 |
| last_used_at | timestamptz | idx | 最近使用 |
| expires_at | timestamptz | idx | 过期时间 |
| status | varchar(20) | idx | active/revoked |
| created_at | timestamptz | idx | 创建时间 |
| revoked_at | timestamptz |  | 吊销时间 |

## 12. mcp_tokens

用途：MCP Server 调用鉴权。与 API Token 分离，便于独立吊销和审计。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | MCP Token ID |
| name | varchar(100) | idx | 名称 |
| token_hash | varchar(255) | unique | Token 哈希 |
| prefix | varchar(20) | idx | 展示前缀 |
| scopes | jsonb | gin | list/search/context/ask/generate/files/sources/status/trace/usage |
| client_name | varchar(100) | idx | MCP 客户端名称 |
| created_by | uuid fk users.id | idx | 创建管理员 |
| last_used_at | timestamptz | idx | 最近使用 |
| expires_at | timestamptz | idx | 过期时间 |
| status | varchar(20) | idx | active/revoked |
| created_at | timestamptz | idx | 创建时间 |
| revoked_at | timestamptz |  | 吊销时间 |

## 13. audit_logs

用途：安全和业务审计。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 日志 ID |
| actor_user_id | uuid fk users.id | idx | 操作人 |
| actor_type | varchar(30) | idx | user/api/mcp/system |
| api_token_id | uuid fk api_tokens.id | idx | API Token |
| mcp_token_id | uuid fk mcp_tokens.id | idx | MCP Token |
| action | varchar(100) | idx | login/file.upload/model.update 等 |
| target_type | varchar(50) | idx | file/folder/source/user/task/source_marker |
| target_id | uuid | idx | 对象 ID |
| success | boolean | idx | 是否成功 |
| error_message | text |  | 失败原因 |
| ip_address | inet | idx | IP |
| user_agent | text |  | User-Agent |
| metadata | jsonb | gin | 附加信息 |
| created_at | timestamptz | idx | 操作时间 |

## 14. prompt_configs

用途：管理和版本化提示词。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | Prompt ID |
| prompt_type | varchar(50) | idx | global/intent/document_intelligence/query_understanding/navigation_rerank/context_assembly/evidence_verification/final_output |
| name | varchar(100) | idx | 名称 |
| version | int | unique(prompt_type, version) | 版本 |
| content | text |  | 提示词内容 |
| variables_schema | jsonb |  | 变量说明 |
| is_default | boolean | idx | 是否内置默认 |
| is_active | boolean | idx | 是否生效 |
| created_by | uuid fk users.id | idx | 创建/修改人 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 15. retrieval_traces

用途：记录一次 Knowledge Navigation、Context Assembly、问答或生成过程，支持调试和审计。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | Trace ID |
| task_id | uuid fk tasks.id | idx | 关联任务 |
| user_id | uuid fk users.id | idx | 用户 |
| api_token_id | uuid fk api_tokens.id | idx | API 调用 |
| mcp_token_id | uuid fk mcp_tokens.id | idx | MCP 调用 |
| query | text | gin_trgm | 原始查询 |
| normalized_query | text | gin_trgm | 归一化查询 |
| mode | varchar(30) | idx | search/context/ask/generate |
| filters | jsonb | gin | 检索范围参数 |
| query_understanding | jsonb |  | 任务类型、实体、时间范围、输出目标 |
| folder_scope_refs | jsonb |  | 本次导航使用的文件夹 Scope Block |
| document_intelligence_refs | jsonb |  | 本次导航使用的文档智能卡片 ID、摘要和关系线索摘要 |
| attention_hints | jsonb |  | Retrieval Hint / Attention Hint，包含 important_score、confidence、reason |
| folder_scope_scores | jsonb |  | 文件夹名、路径、目录时间线、类型分布等目录级分数 |
| document_index_scores | jsonb |  | 文件名、路径、标题、来源、时间、权威标记、版本关系等文件级分数 |
| evidence_annotations | jsonb |  | 正文、标题路径、页码、行号、Sheet、Slide 等证据标注 |
| relationship_hints | jsonb |  | 版本、时间线、同目录、共同实体、引用线索 |
| initial_candidates | jsonb |  | 兼容字段：初始提示摘要 |
| scoring_details | jsonb |  | 兼容字段：综合打分摘要 |
| rerank_model | varchar(100) |  | 重排模型 |
| rerank_result | jsonb |  | LLM navigation/rerank 结果，不能作为硬过滤唯一依据 |
| included_documents | jsonb |  | 进入 LLM Reasoning Space 的文档或大段 |
| included_folders | jsonb |  | 进入 LLM Reasoning Space 的文件夹 Scope |
| highlighted_chunks | jsonb |  | 被标注为重点关注的证据 chunks |
| source_markers | jsonb |  | 映射到侧边文件树节点、文件页、chunk 或正文色块的来源标记 |
| filtered_files | jsonb |  | 被过滤文件和原因 |
| filtered_chunks | jsonb |  | 被过滤 chunks 和原因 |
| conflicting_sources | jsonb |  | 版本冲突、时间冲突、权威/非权威冲突 |
| insufficient_evidence | boolean | idx | 是否资料不足 |
| allow_model_supplement | boolean |  | 是否允许模型通用补充 |
| model_supplement_used | boolean | idx | 是否实际使用模型通用补充 |
| assembly_mode | varchar(30) | idx | global_reasoning/balanced/efficient |
| context_budget | jsonb |  | token 预算、单文件预算、输出预算 |
| token_usage_id | uuid fk token_usage.id | idx | token 记录 |
| created_at | timestamptz | idx | 创建时间 |

## 16. context_assemblies

用途：持久化交给 LLM 或 Agent 的上下文装配摘要。完整大文本可按任务结果或对象存储保存，数据库只保存结构化摘要和引用。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | Context Assembly ID |
| task_id | uuid fk tasks.id | idx | 关联任务 |
| retrieval_trace_id | uuid fk retrieval_traces.id | idx | 对应检索 Trace |
| user_id | uuid fk users.id | idx | 用户 |
| query | text | gin_trgm | 用户问题或生成要求 |
| attention_hints | jsonb |  | 重点关注文件/段落/证据提示 |
| included_folders | jsonb |  | 进入上下文的文件夹 Scope Blocks |
| included_documents | jsonb |  | 进入上下文的文档或大段 |
| evidence_annotations | jsonb |  | 被标注为重点证据的 chunks |
| sources | jsonb |  | 结构化来源 |
| source_markers | jsonb |  | 前端来源小红点/徽标定位数据 |
| token_budget | jsonb |  | token 预算 |
| token_estimate | jsonb |  | token 估算 |
| included_content_ref | text |  | 上下文文本快照路径，可为空 |
| filtered_content | jsonb |  | 被过滤内容 |
| filter_reasons | jsonb |  | 过滤原因 |
| conflicting_sources | jsonb |  | 冲突来源 |
| insufficient_evidence | boolean | idx | 是否资料不足 |
| allow_model_supplement | boolean |  | 是否允许模型通用补充 |
| model_supplement_used | boolean | idx | 是否实际使用模型通用补充 |
| assembly_mode | varchar(30) | idx | global_reasoning/balanced/efficient |
| created_at | timestamptz | idx | 创建时间 |

## 17. model_configs

用途：保存模型配置。PRD 要求模型配置和状态可见，虽未强制列为表，但工程上需要持久化。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| id | uuid pk | pk | 配置 ID |
| provider | varchar(50) | idx | openai_compatible/doubao/ollama |
| name | varchar(100) | idx | 配置名称 |
| base_url | text |  | Base URL |
| api_key_encrypted | text |  | 加密保存的 API Key |
| model_name | varchar(100) | idx | 模型名 |
| context_window_tokens | integer |  | 管理员配置的模型上下文窗口 |
| max_output_tokens | integer |  | 模型级最大输出 token |
| is_active | boolean | idx | 是否当前生效 |
| is_local | boolean | idx | 是否本地模型 |
| price_config | jsonb |  | 输入/输出单价 |
| last_test_status | varchar(30) | idx | success/failed/unknown |
| last_test_at | timestamptz |  | 最近测试 |
| last_error | text |  | 最近错误 |
| created_by | uuid fk users.id | idx | 配置人 |
| created_at | timestamptz | idx | 创建时间 |
| updated_at | timestamptz |  | 更新时间 |

## 18. system_settings

用途：保存系统级限制和部署配置。

| 字段 | 类型 | 索引 | 用途 |
|---|---|---|---|
| key | varchar(100) pk | pk | 配置键 |
| value | jsonb |  | 配置值 |
| updated_by | uuid fk users.id | idx | 修改人 |
| updated_at | timestamptz |  | 更新时间 |

典型配置：

- data_dir
- max_file_size_mb
- max_upload_count
- total_storage_limit_gb
- max_context_tokens
- max_output_tokens
- max_tokens_per_file
- max_tokens_per_folder_scope
- attention_hint_limit
- folder_scope_enabled
- folder_scope_max_depth
- document_intelligence_enabled
- document_intelligence_max_tokens_per_file
- document_intelligence_concurrency
- final_context_file_limit
- cors_origins
- public_base_url

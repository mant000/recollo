# Recollo Progress Log

## Sprint 0 - 工程初始化

日期：2026-07-07

状态：已完成

范围：

- 建立 Monorepo 基础目录。
- 建立 Backend FastAPI 空壳与 health check。
- 建立 Frontend React/Vite 空壳。
- 建立 MCP Server TypeScript 空壳。
- 建立 PostgreSQL 16 Docker Compose 雏形。
- 建立 Alembic 迁移框架和初始基础迁移。
- 建立配置管理、日志基础、`.env.example` 和基础 CI。

明确未进入范围：

- 用户初始化、登录、用户管理。
- 文件上传、解析、索引、检索。
- LLM、问答、文档生成。
- API Token、MCP Token 和 MCP tools。
- 向量数据库、Kafka、Kubernetes、Redis、微服务。

验收记录：

- Backend 单元测试：通过，`1 passed in 0.24s`。
- Backend health check：通过，临时启动 Uvicorn 后 `GET /api/v1/status/health` 返回 `{"status":"ok"}`。
- Frontend 空壳：通过，Vite dev server 返回 HTTP 200，空壳 HTML 正常加载。
- Frontend/MCP 统一构建：通过，`npm run build` 成功构建 frontend 与 mcp-server。
- 数据库迁移：通过。PostgreSQL 16 容器 healthy，在线 `alembic upgrade head` 已执行到 `0001_foundation (head)`，数据库中存在 `pgcrypto` 与 `pg_trgm` 扩展。

已知问题：

- PowerShell 禁止直接运行 `npm.ps1`，Windows 本机请使用 `npm.cmd` 或调整执行策略。
- 当前 `.git` 元数据存在但 `git status` 报 `not a git repository`，本次未处理 Git 元数据。

下一步建议：

- Sprint 1 进入管理员初始化、登录、普通用户管理、Session、密码哈希与基础 audit_logs。

## Sprint 1 - 用户系统与初始化

日期：2026-07-07

状态：已完成

范围：
- 新增 users、user_sessions、audit_logs 数据表迁移。
- 新增管理员初始化 API：`GET /api/v1/auth/init-status`、`POST /api/v1/auth/init`。
- 新增 Session Cookie 登录 API：`POST /api/v1/auth/login`、`POST /api/v1/auth/logout`、`GET /api/v1/auth/me`。
- 新增管理员用户管理 API：`GET /api/v1/users`、`POST /api/v1/users`、`GET /api/v1/users/{id}`、`PATCH /api/v1/users/{id}`、`POST /api/v1/users/{id}/reset-password`。
- 新增 Argon2id 密码哈希。
- 新增 DB-backed Session，支持登出、过期和禁用用户后拒绝访问。
- 新增基础 audit_logs，覆盖初始化、登录、登出、创建用户、修改用户、重置密码等操作。
- 新增前端初始化页、登录页、受保护首页、管理员用户管理页。
- 前端 API Client 已启用 `credentials: "include"`，支持 Session Cookie。

明确未进入范围：
- 文件上传、文件解析、搜索、LLM、API Token、MCP Token、MCP Tool。
- 向量数据库、Kafka、Kubernetes、微服务。

验收记录：
- 后端测试：通过，`4 passed`。
- 数据库迁移：通过，`alembic upgrade head` 已执行到 `0002_sprint1_users`。
- 前端/MCP 统一构建：通过，`npm run build` 成功构建 frontend 与 mcp-server。

已知问题：
- `fastapi.testclient` 输出 StarletteDeprecationWarning：当前测试仍可通过，后续可按依赖生态升级到推荐的 httpx2。
- 当前 Session Cookie 默认 `secure=false`，适合本地开发；云端部署需要通过环境变量启用安全 Cookie 并配置 HTTPS 反向代理。

下一步建议：
- Sprint 2 进入文件上传与托管存储，仅在 Sprint 1 登录态和权限基础上实现上传、文件列表、下载、删除和文件操作审计。

## Sprint 2 - 文件上传与托管存储

日期：2026-07-07

状态：已完成

范围：
- 新增托管上传文件表 `files`、内置托管数据源表 `data_sources`、系统配置表 `system_settings`。
- 新增文件上传 API：`POST /api/v1/files/upload`，支持单文件和多文件 multipart 上传。
- 新增文件列表 API：`GET /api/v1/files`，普通用户仅查看自己的文件，管理员查看全部文件。
- 新增文件详情 API：`GET /api/v1/files/{id}`。
- 新增文件下载 API：`GET /api/v1/files/{id}/download`，下载经过 Session 鉴权，不暴露真实磁盘路径。
- 新增文件删除 API：`DELETE /api/v1/files/{id}`，执行软删除并删除托管原文件。
- 新增本地/服务器托管目录规则：`data/originals/yyyy/mm/{file_id}/1/original.ext`，临时上传使用 `data/temp`。
- 新增基础配额配置：`RECOLLO_MAX_FILE_SIZE_MB=100`、`RECOLLO_MAX_UPLOAD_COUNT=20`、`RECOLLO_TOTAL_STORAGE_LIMIT_GB=10`。
- 上传、下载、删除及上传失败均写入 `audit_logs`。
- 新增前端 Files 页面，支持拖拽上传、多文件选择、文件列表、筛选、下载、删除。
- 新增前端 multipart API client 支持。
- 新增 `python-multipart` 后端依赖，用于 FastAPI multipart 文件上传。

明确未进入范围：
- 未实现 Sprint 3 文件解析。
- 未创建 `file_documents` 或 `chunks`。
- 未创建解析任务、索引任务或全文检索。
- 未实现 LLM 问答、Context Assembly、API Token、MCP Token 或 MCP Tool。
- 未引入向量数据库、Kafka、Kubernetes、微服务或对象存储。

验收记录：
- 后端测试：通过，`7 passed, 1 warning in 2.00s`。
- 数据库迁移：通过，`alembic upgrade head` 已执行到 `0003_sprint2_files`。
- Frontend 构建：通过，`npm.cmd run build --workspace frontend` 成功。
- MCP Server 构建：通过，`npm.cmd run build --workspace mcp-server` 成功。
- 上传依赖安装：已安装 `python-multipart 0.0.32` 到项目 `.venv`。

已知问题：
- `fastapi.testclient` 仍输出 StarletteDeprecationWarning；测试可通过，后续可在依赖升级时处理。
- 当前上传为同步保存，不支持断点续传、服务端上传进度流或后台上传任务；Sprint 2 验收范围内可接受。
- 删除策略当前会删除托管原文件并软删除数据库记录；未实现回收站恢复。
- 当前文件状态在 Sprint 2 到 `stored` 即完成；完整 `pending_convert/ready/failed` 解析链路留给 Sprint 3 之后扩展。

下一步建议：
- Sprint 3 进入文件解析系统：新增 ParserResult、`file_documents`、`chunks`、解析状态流转、基础格式解析和来源定位。

## Sprint 3 - 文件解析系统

日期：2026-07-07

状态：已完成

范围：
- 新增统一 `ParserResult` / `ParserChunk` 抽象，明确 chunk 是 Evidence Chunk，不是 embedding/vector database chunk。
- 新增 `file_documents`、`chunks`、`tasks` 三组数据库模型与 Alembic 迁移 `0004_sprint3_parsing_tasks`。
- 新增 DB-backed `parse` 任务，上传文件后自动创建解析任务；Worker 通过 `python -m app.workers.runner --once` 消费 queued parse task。
- 新增 DOCX、PDF、XLSX、PPTX、MD、TXT、CSV、JSON、YAML、基础代码文件 Parser。
- 扫描/空文本 PDF 明确降级为不可提取：`parse_status=skipped`、`text_extractable=false`，不做 OCR。
- Evidence Chunk 保留来源定位字段：page、line、sheet、row、column、slide、char offset、title_path、metadata。
- Chunk 持久化 `content`、`normalized_content`、`search_text`、`quality`、`token_count_estimate`，为后续全文索引、命中片段展示、来源定位、Evidence Annotation 和 Context Assembly 做准备。
- 新增文件内容 API：`GET /api/v1/files/{id}/content`。
- 新增文件 chunk API：`GET /api/v1/files/{id}/chunks`。
- 新增任务 API：`GET /api/v1/tasks`、`GET /api/v1/tasks/{id}`、`POST /api/v1/tasks/{id}/retry`。
- 文件页新增解析状态、可提取状态、上传后 parse task 提示、解析内容预览与 Evidence Chunk 预览。
- 删除文件时同步清理已落库解析结果和 extracted 文本快照。
- 新增解析依赖：`python-docx`、`pypdf`、`openpyxl`、`python-pptx`、`PyYAML`。

明确未进入范围：
- 未实现 Sprint 4 模型辅助知识导航与问答闭环。
- 未实现全文搜索、Document Intelligence Card、Knowledge Navigation、Context Assembly 或 traces。
- 未实现 AI 问答、Navigation Rerank、Evidence Verification。
- 未实现 embedding。
- 未引入向量数据库。
- 未引入 Kafka、Kubernetes、Redis、微服务。
- 未实现 OCR。

验收记录：
- 后端测试：通过，`11 passed, 1 warning in 3.01s`。
- 数据库迁移：通过，`alembic upgrade head` 已执行到 `0004_sprint3_parsing_tasks`。
- Frontend 构建：通过，`npm.cmd run build --workspace frontend` 成功。
- MCP Server 构建：通过，`npm.cmd run build --workspace mcp-server` 成功。
- 覆盖解析格式测试：
  - TXT/MD/代码：通过，保留行号、标题路径或代码语言 metadata。
  - CSV：通过，保留 row/column/line 定位。
  - JSON/YAML：通过，保留结构 path，YAML 可定位基础行号。
  - DOCX：通过，提取标题、段落和基础表格。
  - XLSX：通过，提取 Sheet/row/column。
  - PPTX：通过，提取 Slide 文本与 slide_no。
  - PDF：通过，空白/扫描 PDF 明确标记不可提取，不 OCR。

已知问题：
- DOCX 不提供真实页码，当前使用标题路径、段落和表格位置作为来源定位。
- PDF 文本提取依赖 PDF 自身是否有可复制文本；扫描 PDF 只降级标记，不做 OCR。
- XLSX 当前不计算公式，不处理透视表、图表和复杂样式语义。
- PPTX 当前只提取基础 shape/text 文本。
- JSON/YAML 行号为 best-effort；结构 path 是主要定位依据。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，测试可通过。
- 安装依赖时 pip 在全局用户环境提示过其他非 Recollo 包的版本冲突；项目 `.venv` 已安装并用于本轮测试。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- 解析 Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- 解析 Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- 前端：`npm.cmd run dev --workspace frontend`

下一步建议：
- Sprint 4 按 4A-4E 拆分执行，先完成模型基础设施与可观测骨架，再逐步进入 Document Intelligence、Knowledge Navigation、Context Package 和 Ask 闭环。
- 优先让每个子阶段独立可测：Document Intelligence Card、attention_hints、Context Package、Ask API 不要一次性同时实现。
- 使用 Sprint 3 已持久化的 `search_text`、`normalized_content`、`title_path`、来源定位字段建设 PostgreSQL pg_trgm/full-text 索引。
- 保持 chunk 用于全文索引输入、命中片段展示、来源定位、Evidence Annotation 和 Context Assembly，不用于核心向量库，也不是默认裁剪边界。

## 架构调整记录 - Folder Scope

日期：2026-07-07

状态：已确认设计调整，尚未编码实现

调整原因：

- 仅做单文档 chunk 切分会偏向传统 RAG，不符合 Recollo 的文件上下文引擎定位。
- Recollo 需要先理解数据源、文件夹、项目空间、文件、文档结构和正文定位块的层级关系。
- 前端最终应呈现为 AI 工作台，而不是文档阅读器：中央主窗口展示模型回答/生成结果，底部是对话窗口，侧边是文件资源管理器；点击文件或答案来源时，文件正文像 IDE 页面/标签一样按需打开，并展示按色块区分的正文 Locator Chunk，后续回答来源可用 source_markers 映射到侧边文件树、文件页和正文色块。

对 Sprint 3 的影响：

- Sprint 3 范围从“文件解析系统”提升为“文件夹结构与文件解析定位系统”。
- 需要新增 `folder_nodes`、`folder_scope_blocks` 和 `folder_scope_update` 任务。
- 需要为 `chunks` 增加 `ui_anchor`，作为正文色块和来源小红点锚点。
- 当前已完成的 Sprint 3 解析能力仍有效，但只覆盖文档内定位；后续实现应补齐 Folder Scope、侧边文件资源管理器和按需文件页能力，并在 Sprint 4 收敛到 AI 工作台主路径。

## Sprint 3 - 文件夹结构与文件解析定位系统补齐

日期：2026-07-07

状态：已完成

范围：
- 新增 `folder_nodes` 与 `folder_scope_blocks` 数据模型和 Alembic 迁移 `0005_sprint3_folder_scope`。
- `files` 新增 `folder_node_id` 与 `ui_anchor`，上传文件进入虚拟目录 `Uploads/yyyy/mm`。
- `chunks` 新增 `ui_anchor`，Locator Chunk 可直接映射到前端正文色块。
- 新增 Folder Scope 服务，聚合目录文件清单、子目录、类型分布、时间线、权威/版本概要、解析状态和索引状态。
- 新增 `folder_scope_update` DB-backed task，Worker 可刷新目录 Scope Block；解析任务完成后同步刷新所在目录和父目录。
- 新增 Folder API：`GET /api/v1/folders/tree`、`GET /api/v1/folders/{id}`、`GET /api/v1/folders/{id}/scope`、`POST /api/v1/folders/{id}/refresh-scope`。
- `GET /api/v1/files` 支持 `folder_id` 范围过滤；文件响应增加 `folder_id`、`folder_path`、`ui_anchor`、`intelligence_status`。
- 前端 Files 页面阶段性改为文件夹侧栏 + 文件列表/正文色块预览区；右侧 paragraph 列表已移除。该页面是来源管理和定位能力的过渡形态，不应成为最终主界面；Sprint 4 应以 AI 工作台为主入口。
- 正文预览按完整 Locator Chunk 列表渲染色块，并使用 `ui_anchor.block_id` 与 `ui_anchor.color` 作为后续 source marker 锚点。

明确未进入范围：
- 未实现 Sprint 4 全文搜索、Knowledge Navigation、Context Assembly、Document Intelligence Card 或 LLM 问答。
- 未实现 embedding。
- 未引入向量数据库。
- 未引入 Kafka、Kubernetes、Redis 或微服务。
- 未实现 OCR。

验收记录：
- 数据库迁移：通过，`alembic upgrade head` 已升级到 `0005_sprint3_folder_scope`。
- 后端测试：通过，`12 passed, 1 warning in 4.29s`。
- 前端构建：通过，`npm.cmd run build --workspace frontend` 成功。
- Worker 单次验证：通过，`python -m app.workers.runner --once` 正常结束。

已知问题：
- 已存在但未重新访问的历史文件可能没有 `folder_node_id`；访问 `/api/v1/folders/tree` 时会按当前用户可见文件进行补齐。
- Hosted upload 当前统一进入 `Uploads/yyyy/mm` 虚拟目录，尚未提供用户自选项目目录。
- Folder Scope 是确定性目录聚合，不包含 Sprint 4 的 LLM 语义摘要或检索排序。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。

下一步建议：
- Sprint 4 按 4A-4E 拆分执行，先做 4A 模型基础设施与可观测骨架，再进入 Document Intelligence、Knowledge Navigation、Context Package 和 Ask 闭环。
- 保持 chunk 作为 Locator Chunk / Evidence Annotation 单元，不把它升级为核心向量数据库边界。
- 每个子阶段必须独立验收，避免一次性同时实现模型调用、导航、Context Assembly、Ask 和前端闭环。

## 架构调整记录 - AI 工作台主界面

日期：2026-07-08

状态：已确认设计调整，尚未编码实现

调整原因：

- Recollo 不是简单文档阅读器，也不是文件管理器附带聊天框，而是大模型问答工作台。
- 用户主路径应是打开文件夹或上传文件后直接提问，由模型在后台完成高价值导航和长上下文推理。
- 文件夹树、文件列表、正文色块和小红点是上下文管理与来源检查能力，不应抢占模型主窗口。

界面约定：

- 顶部工具栏提供紧凑入口：打开文件夹、上传文件、连接数据源、模型配置。
- 中央主窗口展示模型回答、生成结果、资料不足说明、通用补充分区和来源摘要。
- 底部对话窗口用于输入问题、继续追问和发起生成任务。
- 侧边文件资源管理器展示本地文件夹、上传目录、处理状态和 source_markers 小红点。
- 文件正文像 IDE 页面/标签一样按需打开；点击侧边文件或答案来源时打开/聚焦文件页，并跳转到对应 Locator Chunk 色块。

对后续 Sprint 的影响：

- Sprint 4 的前端验收应以 AI 工作台为主，而不是以 Files 页面为主。
- Sprint 3 的文件夹树和正文色块继续保留，但定位为来源检查能力。
- 本地模式优先实现“打开文件夹”，云端模式保留“上传文件”；二者都进入统一 data_sources/files/folder_nodes 流程。

## Sprint 3 - AI 工作台主界面与文件夹逻辑补齐

日期：2026-07-08

状态：已完成

范围：
- 将登录后的默认入口从传统文件管理页改为 IDE 式深色 AI 工作台。
- 新增中央模型输出区域、底部对话窗口、右侧 Explorer 文件资源管理器和按需打开的文件标签页。
- Explorer 支持目录树浏览、目录切换、文件点击打开、文件处理和下载入口。
- 文件正文页按 Locator Chunk 渲染完整色块正文，不再使用右侧 paragraph 列表作为主要展示。
- 上传文件后通过 FastAPI BackgroundTasks 自动执行 parse/folder_scope_update 任务，同时保留单文件 Process 按钮。
- 上传文件夹时保留 `webkitRelativePath`，后端写入 `metadata.relative_path` 并生成对应 `folder_nodes` 层级。
- 新增占位 Ask API：`POST /api/v1/ask`，接收问题、当前 folder scope 和已打开文件列表；暂不调用 LLM，仅返回 Sprint 4 可接入的上下文摘要、占位 answer、source_markers 空数组和 `insufficient_evidence=true`。
- 后台任务执行器支持传入当前应用 DB bind，避免测试环境绕过 FastAPI DB override。

明确未进入范围：
- 未实现真实 LLM 调用。
- 未实现全文搜索、检索排序、Context Assembly、Evidence Verification。
- 未实现 embedding。
- 未引入向量数据库、Kafka、Kubernetes、Redis 或微服务。
- 未新增数据库迁移；本次复用 Sprint 3 已有 `folder_nodes`、`folder_scope_blocks`、`chunks.ui_anchor` 和任务表。

验收记录：
- 后端测试：通过，`13 passed, 1 warning in 3.41s`。
- 前端构建：通过，`npm.cmd run build --workspace frontend` 成功。
- Worker 单次验证：通过，`python -m app.workers.runner --once` 正常结束。
- 本地服务验证：后端 `GET /api/v1/status/health` 返回 200；前端 Vite 首页返回 200。

已知问题：
- Ask API 当前只是占位契约，不具备真实回答能力。
- 浏览器原生目录上传依赖 `webkitdirectory`，适合 Chrome/Edge，本地桌面文件夹直连能力后续仍需按产品形态补齐。
- Explorer 的 Process 按钮会触发已有解析任务或重试失败任务；完整队列监控、进度流和取消能力留给后续 Sprint。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。

下一步建议：
- Sprint 4 从 4A 模型基础设施开始：LLM Adapter、模型配置、连接测试、AI task、token_usage 和失败重试先稳定。
- 4A 通过后再依次进入 4B Document Intelligence、4C Knowledge Navigation、4D Context Package、4E Ask 与 AI 工作台闭环。
- Ask 返回应逐步补齐 `attention_hints`、`sources`、`source_markers`，并能映射到 Explorer 文件节点和正文 Locator Chunk 色块。
- 在不引入向量数据库的前提下，基于 PostgreSQL 全文/pg_trgm 为 Locator Chunk 与 Folder Scope 建立可解释检索能力。

## 架构调整记录 - Sprint 4 拆分执行

日期：2026-07-08

状态：已确认设计调整，尚未编码实现

调整原因：

- 原 Sprint 4 同时包含 LLM Adapter、Document Intelligence、Knowledge Navigation、Context Assembly、Ask API、AI 工作台和 trace，工程面过大。
- 如果一次性实现，容易出现模型链路未稳定、UI 先堆起来、trace 不可解释、Context Assembly 退化为 Top-K chunks 的风险。

拆分结果：

- Sprint 4A：模型基础设施与可观测骨架。
- Sprint 4B：Document Intelligence Layer。
- Sprint 4C：Knowledge Navigation Layer。
- Sprint 4D：Context Assembly Package。
- Sprint 4E：Ask API 与 AI 工作台闭环。

执行约束：

- 该拆分是工程交付拆分，不改变统一 LLM Adapter 设计。
- 4A-4D 先保证后端可测和 trace 可查，4E 再完成用户可见闭环。
- Context Package 是 Ask/API/MCP 复用的稳定中间产物，不能被实现成简单 Top-K chunk 列表。

## Sprint 3 - 上传层级语义修正

日期：2026-07-08

状态：已完成

调整原因：
- 用户上传单个或多个文件时，这些文件应停留在 Workspace Root，不应被系统自动迁移到 `Uploads/yyyy/mm` 等虚拟目录。
- 用户上传文件夹时，目录树应保留浏览器提供的原始 `webkitRelativePath` 结构。
- 用户可以多次上传文件和多个文件夹；根层文件与顶层文件夹应在 Explorer / Files 页面并列呈现。

范围：
- 停止在 `/folders/tree` 中为历史无目录文件自动补齐虚拟文件夹。
- 修改 hosted upload 归属规则：只有 `relative_path` 包含目录段时才创建 `folder_nodes`；普通文件保持 `folder_node_id=null`。
- 新增文件列表根层过滤语义：`GET /api/v1/files?folder_id=__root__` 返回 Workspace Root 下的 loose files。
- AI 工作台 Explorer 新增 Workspace Root 入口，默认停留根层，不再自动跳转到第一个文件夹。
- Files 页面新增 Workspace Root 入口和 Choose folder 入口；根层显示 loose files，点击真实文件夹后显示该文件夹范围。

验收记录：
- 后端测试：通过，`14 passed, 1 warning in 3.83s`。
- 前端构建：通过，`npm.cmd run build --workspace frontend` 成功。
- Worker 单次验证：通过，`python -m app.workers.runner --once` 正常结束。

已知问题：
- 本次不迁移或清理历史已经生成的 `Uploads/yyyy/mm` 虚拟目录；用户可在 Files 页面删除旧文件，后续如需批量整理应单独设计迁移/清理工具。
- 文件夹重命名尚未实现；文件夹递归删除已在后续文件管理修正中补齐。

## Sprint 3 - 文件管理与 IDE 文件夹树修正

日期：2026-07-08

状态：已完成

范围：
- 新增共享 IDE 风格文件夹树组件，Workspace Explorer 和 Files 管理页复用同一套展开/收起逻辑。
- 文件夹树支持箭头展开/收起、层级缩进、文件夹图标、选中态和固定高度滚动。
- Workspace Explorer 移除重复的扁平子文件夹列表，文件夹只在树中呈现；下方仅显示当前目录文件。
- Files 页面改为文件管理工作台：当前目录、文件表和操作按钮为主体；文件夹树通过弹窗查看，不再撑长页面。
- Files 页面轮询任务状态时改为静默刷新，避免表格反复进入 Loading 状态导致页面跳到顶部。
- 新增 `DELETE /api/v1/folders/{folder_id}`，递归删除目录下当前用户可见文件，并清理空目录节点。
- 保留单文件删除按钮；删除后的文件/文件夹不再进入后续模型参考范围。
- 已清理当前开发库历史测试数据：可见旧文件 16 个、旧目录 3 个已删除；清理后可见文件 0、目录 0。

验收记录：
- 后端测试：通过，`15 passed, 1 warning in 3.87s`。
- 前端构建：通过，`npm.cmd run build --workspace frontend` 成功。
- Worker 单次验证：通过，`python -m app.workers.runner --once` 正常结束。

## Sprint 4A - 模型基础设施与可观测骨架

日期：2026-07-08

状态：已完成

范围：
- 新增 `model_configs`、`prompt_configs`、`token_usage` 数据模型和 Alembic 迁移 `0006_sprint4a_llm_foundation`。
- 新增统一 LLM Adapter 骨架，支持 `openai_compatible`、`doubao` 和 `ollama` provider。
- OpenAI-compatible/豆包兼容分支调用 `/chat/completions`；Ollama 分支调用 `/api/chat`；provider 未返回 usage 时使用本地 token 估算并标记 `token_is_estimated=true`。
- 新增模型配置 API：`GET /api/v1/model-config`、`POST /api/v1/model-config`、`PATCH /api/v1/model-config/{id}`、`POST /api/v1/model-config/{id}/test`、`GET /api/v1/model-status`。
- 新增 Prompt 配置 API：`GET /api/v1/prompt-configs`、`GET /api/v1/prompt-configs/{id}`、`POST /api/v1/prompt-configs`、`PATCH /api/v1/prompt-configs/{id}`、`POST /api/v1/prompt-configs/{id}/restore-default`、`POST /api/v1/prompt-configs/{id}/test`。
- 新增默认 Prompt seed，覆盖 `global`、`intent`、`document_intelligence`、`query_understanding`、`navigation_rerank`、`context_assembly`、`evidence_verification`、`final_output`。
- 新增 token usage API：`GET /api/v1/token-usage`、`GET /api/v1/token-usage/{id}`，记录 provider/model/mode/latency/token/cost/success/error。
- 扩展 DB-backed Worker，支持 `model_connection_test` AI task，并复用现有 `/api/v1/tasks/{id}/retry` 重试能力。
- 新增管理员最小模型状态页 `/model`，可配置模型、设为 active、测试连接、查看最近 token usage。
- `httpx` 从 dev 依赖提升为 backend runtime 依赖，用于模型 provider HTTP 调用。

明确未进入范围：
- 未实现 Document Intelligence Card 生成。
- 未实现 Query Understanding、Knowledge Navigation、Navigation Rerank。
- 未实现 Context Assembly。
- 未把 Ask API 从占位改为真实问答。
- 未实现 Evidence Verification。
- 未引入 embedding 或向量数据库。
- 未实现 API Token、MCP Token 或 MCP Tools。

验收记录：
- 后端测试：通过，`18 passed, 1 warning in 4.44s`。
- 数据库迁移：通过，`alembic upgrade head` 已升级到 `0006_sprint4a_llm_foundation`。
- 前端构建：通过，`npm.cmd run build --workspace frontend` 成功。
- MCP Server 构建：通过，`npm.cmd run build --workspace mcp-server` 成功。
- Worker 单次验证：通过，`python -m app.workers.runner --once` 正常结束。

已知问题：
- API Key 当前使用基于 `session_secret` 的可逆保护层写入 `api_key_encrypted`，满足 4A 本地 MVP 可测；生产级密钥管理后续可替换为 KMS/Fernet 等正式方案。
- 真实公网模型连接测试需要管理员在 `/model` 配置 provider、base URL、model 和 API key；本轮自动测试使用 mock provider，不依赖真实大模型 key。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。

下一步建议：
- Sprint 4B 进入 Document Intelligence Layer，基于本次 LLM Adapter、Prompt 和 token_usage 生成后台文档智能卡片。

## 临时模块记录 - Raw Model Chat

日期：2026-07-08

状态：临时可用，后续可删除

范围：
- 新增 `/api/v1/ask/raw`，直接调用当前 active model，返回原生大模型回答。
- Workspace 底部输入区新增 `Raw` 开关；开启后走原生模型回答，关闭后仍走当前占位 Answer。
- Raw 模式不读取文件、不执行 Document Intelligence、Knowledge Navigation、Context Assembly 或 Evidence Verification。
- Raw 模式返回 `sources=[]`、`source_markers=[]`、`insufficient_evidence=true`，并在前端标记 `Not grounded in uploaded files`。
- Raw 模式记录 `token_usage.mode=raw_chat`，用于验证模型真实调用、token 和延迟。

删除条件：
- Sprint 4E 正式 Ask API 与 AI 工作台闭环完成后，可删除 `/api/v1/ask/raw` 和前端 `Raw` 开关，重新让 Answer 只走正式知识库问答链路。

设计备注：
- 该模块只用于调试和体验原生模型能力，不代表 Recollo 已完成基于文件上下文的可信问答。

## Sprint 4B - Document Intelligence Layer

日期：2026-07-09

状态：已完成

范围：
- 新增 `document_intelligence_cards` 数据模型和 Alembic 迁移 `0007_sprint4b_doc_intel`。
- 新增后端 `app/modules/document_intelligence` 模块，包含 Card 模型、Schema、Service 和管理员调试 API。
- 新增 `document_intelligence` DB-backed task，纳入 Worker 可执行任务类型。
- 解析任务成功或降级完成后自动排队 Document Intelligence task；文件 `ready` 不等待 Card 完成。
- Document Intelligence 调用复用 Sprint 4A 的 active model config、`document_intelligence` Prompt 和统一 LLM Adapter。
- Document Intelligence Card 保存摘要、主题、实体、时间范围、文档类型、可能问题、关系线索、权威提示、置信度和后台导航候选锚点。
- 高价值片段语义调整为“后台导航候选锚点 / background attention anchors”：只作为后续 4C/4D attention hints 候选输入，不作为最终事实来源，也不作为 Context Assembly 的硬过滤边界。
- 后台导航候选锚点必须回指真实 `file_id`、`file_document_id`、`chunk_id`、`chunk_index`、source location 和 `ui_anchor`；模型返回无法匹配到已提供 chunk 的锚点会被丢弃。
- Card 生成成功和失败均绑定 `token_usage.mode=document_intelligence`；记录 provider/model/token/latency/cost、included file/chunk 和 filtered chunks。
- Card 生成失败、无 active model、模型输出非法或无可提取文本均不阻塞文件 ready；文件 metadata 中保留 `intelligence_status` 供后台状态判断。
- 新增管理员调试 API：`GET /api/v1/files/{file_id}/intelligence`、`POST /api/v1/files/{file_id}/intelligence/rebuild`。该入口用于后端排障和 trace，不作为普通前端用户必须阅读的知识库页面。
- 修正 Worker 状态流转：只有 `parse` 任务会修改 `files.file_status/convert_status`；`document_intelligence` 不会把 ready 文件重新置为 converting。

明确未进入范围：
- 未实现 Query Understanding。
- 未实现 Knowledge Navigation、Navigation/Rerank、attention_hints 输出。
- 未实现 Context Assembly。
- 未把 Ask API 从占位改为真实知识库问答。
- 未实现 Evidence Verification。
- 未在前端专门展示 Document Intelligence Card；Card 是后端知识导航层的一部分。
- 未引入 embedding、向量数据库、Kafka、Redis、Kubernetes 或微服务。

验收记录：
- 后端测试：通过，`22 passed, 1 warning in 11.84s`。
- 数据库迁移：通过，`alembic upgrade head` 已升级到 `0007_sprint4b_doc_intel`。
- 前端 + MCP 统一构建：通过，`npm.cmd run build` 成功。
- 新增 4B 测试覆盖：
  - 解析完成后自动生成 `document_intelligence` task。
  - mock LLM 生成 Card 后绑定 token_usage。
  - 后台导航候选锚点全部回指真实 file/chunk/source location。
  - 模型返回无效 chunk/index 的锚点不会入库。
  - 无 active model 或模型失败时文件仍保持 ready，Card/task 标记 failed，并可通过任务重试恢复。

已知问题：
- Document Intelligence 质量依赖当前 active model 与 Prompt；本轮自动化测试使用 mock LLM，不验证真实模型理解质量。
- 大文件当前使用顺序预算选择候选 chunks，适合作为 4B 的成本保护；后续 4C/4D 需要结合 Folder Scope、全文索引和 query 重新生成 attention_hints，不能依赖 4B Card 做硬裁剪。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。
- 直接运行 `compileall app alembic` 时遇到 Windows 环境下 `__pycache__` 临时 pyc 写入 PermissionError；完整 pytest 与构建均已通过。

下一步建议：
- Sprint 4C 进入 Knowledge Navigation Layer：基于 Folder Scope、Document Index、全文索引、Document Intelligence Card 和规则信号生成 attention_hints。
- 4C 中必须保持 Document Intelligence Card 的定位：它只提供后台候选导航线索，不输出 `selected=true`，也不替代 query-specific 判断。
- 优先实现 `retrieval_traces`/`navigation_traces`，把 Card 使用情况、规则分数、LLM rerank 原因和降级路径记录清楚。

## Sprint 4C - Knowledge Navigation Layer

日期：2026-07-09

状态：已完成

范围：
- 新增 `retrieval_traces` 数据模型和 Alembic 迁移 `0008_sprint4c_nav`，用于记录 query understanding、候选生成、规则分数、LLM rerank、来源定位和降级路径。
- 新增 Alembic 迁移 `0009_sprint4c_ft_idx`，为文件名/路径、文档标题/预览、正文 chunk、Folder Scope 建立 PostgreSQL `pg_trgm` GIN 搜索索引。
- 新增后端 `app/modules/knowledge_navigation` 模块，按用户问题生成 query-specific `attention_hints`，不直接生成最终回答。
- 新增后端 `app/modules/retrieval` 搜索调试 API：`POST /api/v1/search` 与 `GET /api/v1/search/traces/{trace_id}`。
- `attention_hints` 覆盖重要文件夹、重要文件、重要正文块和关系线索，包含原因、置信度、分数、来源定位、`ui_anchor` 和 `source_markers`。
- 实现 Query Understanding：优先调用 active model 与 `query_understanding` Prompt；无模型、调用失败或非法输出时降级到规则抽取。
- 实现 Folder Scope Scoring：基于 `folder_nodes` 与 `folder_scope_blocks` 的目录名称、路径、scope text 和权威摘要生成文件夹注意力提示。
- 实现 Document Index Scoring：结合 `files`、`file_documents` 与 Document Intelligence Card 的摘要、主题、实体、关系线索和文档元数据生成文件注意力提示。
- 实现全文索引/正文块评分：复用 Sprint 3 的 `chunks.search_text`、`normalized_content`、`title_path`、source location 和 `ui_anchor`，先用数据库层模糊命中生成候选，再用规则评分解释原因，不引入 embedding 或向量数据库。
- 实现 Evidence Annotation Scoring：对命中的正文块输出可解释原因、置信度和来源定位；低分仅表示弱信号，不代表排除。
- 实现 Relationship Hint：同目录上下文和 Document Intelligence Card 关系线索作为导航提示参与候选生成。
- 实现 LLM Navigation/Rerank：优先让模型对候选 hint 重新排序和补充理由；模型输出的 `selected`/`selected=true` 会被递归剥离，不进入响应或 trace。
- 实现 rerank 引用解析：模型若返回 `hint_id`、`file_id`、`chunk_id`、`folder_id`、`file_document_id + chunk_index`、`ui_anchor.block_id`、唯一文件名或路径等真实引用，系统会尽量解析到真实可见来源。
- 模型若编造无法解析的引用，输出会被忽略并记录到 trace 的 `unresolved_rerank_references`，避免 trace 出现不存在的来源。
- 配置项新增 `RECOLLO_NAVIGATION_MAX_SCAN_CHUNKS`、`RECOLLO_NAVIGATION_RERANK_CANDIDATE_LIMIT`、`RECOLLO_NAVIGATION_RERANK_MAX_OUTPUT_TOKENS`。
- 更新默认 Prompt：`query_understanding` 与 `navigation_rerank` 明确只产生导航信号，不回答用户、不声明硬选择边界。

明确未进入范围：
- 未把正式 Ask API 从占位改为真实知识库问答；4C 只输出后台导航提示和 trace。
- 未实现 Context Assembly Package、Evidence Verification 或最终回答生成。
- 未在普通前端展示评分、打分过程或 hint 列表；4C 保持后端能力。
- 未引入 embedding、向量数据库、Kafka、Redis、Kubernetes 或微服务。
- 未把 `attention_hints` 作为知识库边界；用户上传文件整体仍是后续模型回答的核心知识材料。

验收记录：
- 后端 4C 测试：通过，`2 passed, 1 warning`。
- 后端完整测试：通过，`24 passed, 1 warning in 5.50s`。
- 数据库迁移：通过，`alembic upgrade head` 已升级到 `0009_sprint4c_ft_idx`。
- 新增 4C 测试覆盖：
  - 输入问题后返回 query-specific `attention_hints`、`source_markers`、重要正文块来源定位和 `trace_id`。
  - LLM rerank 返回真实 `file_id` 但非候选 `hint_id` 时，系统可解析回真实候选来源。
  - LLM rerank 返回不存在的 chunk/reference 时，系统忽略该引用并写入 trace。
  - 模型返回 `selected=true` 时，响应和 trace 中不会出现 `selected` 字段。
  - 无 active model 时，系统仍能使用规则信号降级生成导航提示。

已知问题：
- 当前全文检索使用 PostgreSQL `pg_trgm` GIN 索引、数据库模糊命中和 Python 可解释评分；尚未实现 `tsvector` ranking、查询计划观测或大数据量性能治理。
- 真实导航质量依赖 active model 与 Prompt；自动化测试使用 mock LLM，不验证真实模型语义质量。
- `attention_hints` 只是后续 Context Assembly 与 Ask 的导航输入，当前不会单独提升最终回答质量，需等待 4D/4E 闭环。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。
- 当前 `.git` 元数据在本机执行 `git status` 仍报 `not a git repository`，本轮未处理 Git 元数据问题。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- 搜索调试入口：登录后调用 `POST /api/v1/search`
- Trace 调试入口：登录后调用 `GET /api/v1/search/traces/{trace_id}`

下一步建议：
- Sprint 4D 进入 Context Assembly Package：把 4C 的 `attention_hints` 转换成可被 Ask/API/MCP 复用的上下文包，同时保持高召回和可解释来源。
- 4D 应明确区分“导航提示”和“实际上下文材料”：低分不排除，hint 不决定硬边界，最终上下文仍应能覆盖用户上传文件的整体语义。
- Sprint 4E 再把正式 Ask API 接入 Query Understanding、Knowledge Navigation、Context Assembly、Evidence Verification 和最终回答生成，并在回答中对原材料缺失的通用补充做清晰标注。

## Sprint 4D - Context Assembly Package

日期：2026-07-09

状态：已完成

范围：
- 新增 `context_assemblies` 数据模型和 Alembic 迁移 `0010_sprint4d_context_assembly`，用于持久化 Context Package 的纳入范围、证据标注、过滤内容、过滤原因、冲突来源、token 预算和来源标记。
- 新增后端 `app/modules/context_assembly` 模块，包含 Context Package Schema、组装服务和 API 路由。
- 新增 `POST /api/v1/context`，输入 `query`、`attention_hints`、可选 `trace_id`、`budget_mode` 和 token/file 预算后生成可审计上下文包。
- 支持 Global Reasoning Mode 与 Balanced Mode 最小实现：Global Reasoning 会从导航 hint 扩展到文件夹 scope 与更多同文档上下文；Balanced Mode 使用更小文件数和 token 窗口，保留过滤记录。
- 实现 token 预算对象：记录 `max_context_tokens`、`max_output_tokens`、`available_context_tokens`、单文件预算、单 Folder Scope 预算和最大文件数。
- 输出 `included_folders`、`included_documents`、`evidence_annotations`、`sources`、`source_markers`、`filtered_content`、`filter_reasons`、`conflicting_sources` 与 `insufficient_evidence` 预判断。
- `attention_hints` 只作为导航输入，不作为 Top-K chunk 硬边界；当没有 hint 时可先调用 4C Knowledge Navigation 生成 hint，再进入上下文组装。
- Context Package 会写出 markdown 快照到 `data/context_assemblies/{context_assembly_id}.md`，响应和数据库通过 `included_content_ref` 引用。
- 组装过程记录 `token_usage.mode=context_assembly`，在没有 active model 时使用本地 token estimator，并记录 included/filtered folder/file/chunk。
- `retrieval_traces` 会回写 4D 组装结果，包括 included scope/documents、highlighted chunks、source markers、filtered items、conflicts、insufficient evidence、context budget 和 token usage。
- Worker 支持 `context_assembly` task，可从任务 payload 生成 Context Package，供后续 Ask/API/MCP 异步链路复用。
- Worker 失败路径补齐：`context_assembly` 组装失败会写回 task failed；缺失目标目录的陈旧 `folder_scope_update` 任务会标记失败，不再导致 worker 进程退出。

明确未进入范围：
- 未把正式 Ask API 从占位改为完整知识库问答；4D 只生成上下文包，不生成最终自然语言答案。
- 未实现 Evidence Verification、最终回答引用校验或模型回答后处理。
- 未新增普通前端 Context Package 调试页；当前能力通过后端 API 与测试验证。
- `efficient` mode 仅保留 schema/兼容入口，当前核心验收覆盖 Global Reasoning 和 Balanced Mode。
- 未引入 embedding、向量数据库、Kafka、Redis、Kubernetes 或微服务。

验收记录：
- 后端 4D 测试：通过，`3 passed, 1 warning in 2.66s`。
- 后端完整测试：通过，`27 passed, 1 warning in 22.23s`。
- 数据库迁移：通过，`alembic upgrade head` 已从 `0009_sprint4c_ft_idx` 升级到 `0010_sprint4d_context`。
- Worker 单次启动验证：通过，`python -m app.workers.runner --once` 正常退出。
- Frontend + MCP 统一构建：通过，`npm.cmd run build` 成功。
- 新增 4D 测试覆盖：
  - 给定 `query`、4C `attention_hints` 和 `trace_id` 后生成 Context Package，并返回纳入范围、证据标注、source markers、token budget 和 trace 回写。
  - Balanced Mode 在紧 token 预算下保留 included document，同时记录 `filtered_content` 与 `filter_reasons`。
  - 多版本、过期版本和权威/非权威混用文件会生成 `conflicting_sources`。

已知问题：
- Balanced Mode 当前是最小可用实现，主要依赖文件数、chunk 窗口和 token 预算裁剪；后续可继续加入更细的语义覆盖策略。
- Context Package 已持久化结构化审计字段并写出 markdown 快照，但尚未提供专门的读取/对比/重放 API。
- `insufficient_evidence` 仍是规则预判断，尚未结合 Evidence Verification 或最终回答阶段的事实校验。
- 真实上下文质量依赖 4C 的 navigation hints、Folder Scope 质量和解析结果；自动化测试不验证真实模型语义质量。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- Context Package 调试入口：登录后调用 `POST /api/v1/context`
- 上游搜索/导航入口：登录后调用 `POST /api/v1/search`
- 前端：`npm.cmd run dev --workspace frontend`

下一步建议：
- Sprint 4E 进入正式 Ask 闭环：串联 Query Understanding、Knowledge Navigation、Context Assembly、Evidence Verification 和最终回答生成。
- 4E 应复用 `context_assembly_id`、`source_markers` 和 `included_content_ref`，让回答、证据、侧边文件定位和 token usage 能追溯到同一个 Context Package。
- Evidence Verification 应明确区分“来自上传文件的证据”和“模型通用知识补充”，并在证据不足时强制标注不足而不是编造来源。

## Sprint 4E - Ask API 与 AI 工作台闭环

日期：2026-07-09

状态：已完成

范围：
- 将正式 `POST /api/v1/ask` 从占位接口升级为知识库问答闭环，串联 4C Knowledge Navigation、4D Context Assembly、最终回答生成和 Evidence Verification。
- 新增后端 `app/modules/ask/service.py`，负责同步 Ask 编排、`ask` task 记录、Context Package 绑定、token_usage 记录、trace 回写和资料不足策略。
- 升级 Ask 响应契约：返回 `answer_sections.knowledge_based`、可选 `answer_sections.model_supplement`、`sources`、`source_markers`、`attention_hints`、`assembled_context_summary`、`context_assembly_id`、`trace_id`、`insufficient_evidence`、`model_supplement_used`、`conflicting_sources` 和 `evidence_verification`。
- 实现严格知识库回答：`knowledge_based` 只允许基于 Context Package 中的上传文件上下文生成；当 Context Assembly 或 Evidence Verification 判断证据不足时，强制输出资料不足说明。
- 实现可选模型通用补充分区：仅在资料不足且 `allow_model_supplement=true` 时保留，并强制标注“不来自已上传文件”；通用补充不绑定 `sources` 或 `source_markers`。
- 实现 Evidence Verification：调用统一 LLM Adapter 与 `evidence_verification` Prompt，校验 `knowledge_based` 是否由真实 Context Package 来源支持；模型返回的来源绑定会被过滤到真实 `sources` 集合内，避免编造 file/chunk/source。
- 复用 4D 的 `context_assembly_id`、`source_markers` 与 `included_content_ref`，并回写 `retrieval_traces` 的 Ask 状态、source markers、模型补充标记、证据不足状态和 token usage。
- 更新默认 Prompt：`final_output` 和 `evidence_verification` 默认要求结构化 JSON 输出，明确严格知识库回答、资料不足和通用补充规则。
- 前端 AI 工作台接入正式 Ask 响应：中央模型窗口展示“基于上传文件”的回答分区和可选“通用补充”分区。
- 前端来源联动完成：答案来源按钮可打开或聚焦对应文件页，并根据 `source_markers` 定位到正文 Locator Chunk 色块。
- 侧边 Explorer 文件夹树和文件行显示 source marker 计数；文件正文页显示来源色块标记和 focused marker 高亮。
- 前端移除 Raw 开关，默认 Answer 只走正式知识库问答链路；后端 `/api/v1/ask/raw` 暂保留为隐藏调试入口并兼容新响应结构。
- 无 active model 时，正式 Ask 不再回退到旧占位接口；系统会返回模型未配置或资料不足说明，并保持响应结构稳定。

明确未进入范围：
- 未实现 Generate API 的完整文档生成闭环，留给 Sprint 5。
- 未开放 API Token / MCP Token 和完整外部 API/MCP 能力，留给 Sprint 6/7。
- 未实现 Ask 异步任务返回 `task_id` 后轮询的完整路径；当前 Web 主路径为同步 Ask。
- 未新增数据库迁移；4E 复用现有 `tasks`、`retrieval_traces`、`context_assemblies` 和 `token_usage` 表。
- 未引入 embedding、向量数据库、Kafka、Redis、Kubernetes 或微服务。
- 未实现真实本地目录监听；当前“Open folder”仍基于浏览器目录上传能力。

验收记录：
- 后端 4E 测试：通过，`2 passed, 1 warning in 1.24s`。
- 后端完整测试：通过，`29 passed, 1 warning in 6.37s`。
- Frontend 单独构建：通过，`npm.cmd run build --workspace frontend` 成功。
- Frontend + MCP 统一构建：通过，`npm.cmd run build` 成功。
- Worker 单次启动验证：通过，`python -m app.workers.runner --once` 正常退出。
- 新增 4E 测试覆盖：
  - Ask 返回 `answer_sections`、`sources`、`source_markers`、`trace_id` 与 `context_assembly_id`。
  - 有文件证据时，知识库回答可通过 Evidence Verification 并记录 `token_usage.mode=ask` 与 `token_usage.mode=evidence_verification`。
  - 资料不足时，`knowledge_based` 明确说明资料不足，`model_supplement` 独立分区并标明不来自已上传文件。
  - 旧 Ask 占位测试已更新为正式 4E 响应契约。

已知问题：
- Evidence Verification 的真实质量依赖 active model 与 Prompt；自动化测试使用 mock LLM，不验证真实模型语义质量。
- 当前 Ask 为同步链路，复杂大上下文问题可能等待较久；异步 Ask、进度流和取消能力后续可补。
- 后端 `/api/v1/ask/raw` 暂保留隐藏调试能力，前端入口已移除；后续稳定后可删除该接口。
- Source marker 点击定位依赖解析阶段生成的 `ui_anchor.block_id`；不可提取文件或无 chunk 的文件只能打开文件页，无法定位到正文色块。
- 文件树 marker 计数已显示，但当前没有专门的来源详情 hover 卡片或 trace 可视化面板。
- `fastapi.testclient` 仍有 StarletteDeprecationWarning，不影响当前测试。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- 前端：`npm.cmd run dev --workspace frontend`
- 正式问答入口：登录后在 AI 工作台底部对话框提问，或调用 `POST /api/v1/ask`

下一步建议：
- Sprint 5 进入自由文档生成：基于 Context Assembly 与 Evidence Verification 实现 `POST /api/v1/generate`、Markdown 输出、复制结果、重新生成和来源绑定。
- 在 Sprint 5 中复用 4E 的 `answer_sections/source_markers` 思路，确保生成内容仍区分文件依据与模型通用补充。
- 后续 Sprint 6/7 再开放 API Token、MCP Token、Ask/Generate 外部调用和 MCP tools，避免提前破坏当前 Web 主路径契约。
- 在稳定化阶段补 source marker hover 详情、trace 可视化、异步 Ask、真实模型提示词调优和大文件上下文性能治理。

## Sprint 4E Stabilization - Source Marker 语义修复与 Intent Router 骨架

日期：2026-07-09

状态：已完成

范围：
- 修复 Ask 闭环中 `source_markers` 误标问题：最终红点现在只来自 Evidence Verification 通过的 `source_bindings`，不再来自 Context Assembly 的 `included_documents`、`included_chunks`、`evidence_annotations` 或 Knowledge Navigation 的 `attention_hints`。
- Context Assembly 仍保留大量 `sources`、`included_documents` 和 `evidence_annotations` 供模型阅读与审计，但响应和持久化的 `source_markers` 现在为空，避免把“模型可能读过”误显示为“答案实际引用”。
- 将上下文内部易混淆的 `source_marker` 改为 `source_anchor`，用于表达 UI 定位锚点而非最终答案来源。
- Ask 响应的 `sources` 与 `source_markers` 改为从净化后的 `evidence_verification.source_bindings` 反查真实文件/chunk 后生成；非法、空白或不在 Context Package 范围内的绑定会被丢弃。
- 收紧 Evidence Verification 默认提示词：明确禁止返回所有 sources 或所有 context chunks，只能返回实际支撑最终回答 claim 的 file/chunk 绑定。
- 新增轻量 Intent Router 基础骨架：对问候、文档可见性、当前文件清单类问题短路处理，避免简单问题进入完整 Knowledge Navigation + Context Assembly + Global Reasoning 流程；普通知识问题仍默认进入知识库问答链路。
- Intent Router 修复英文问候词级匹配，避免 `hi` 误命中 `this` 这类普通英文词。

验收记录：
- 后端定向测试：通过，`7 passed, 1 warning in 2.35s`。
- 后端完整测试：通过，`31 passed, 1 warning in 17.61s`。
- 新增/更新测试覆盖：
  - Context Assembly 返回 `source_markers=[]`，且 `evidence_annotations` 不再携带 `source_marker`。
  - 多 chunk 上下文中，Ask 最终只标记 verifier 绑定的 1 个 chunk，不会把所有 included chunks 显示为红点。
  - “你好，可以看到上传的文档吗” 会被 Intent Router 短路为 `intent_routed`，不产生 `context_assembly_id`、`trace_id`、`token_usage` 或 `source_markers`。

已知问题：
- Knowledge Navigation 自身仍保留 search 阶段的 `source_markers` 输出作为导航高亮兼容字段；正式 Ask 前端红点只能消费 AskResponse 的 `source_markers`。
- Intent Router 当前为确定性规则骨架，覆盖问候和文档可见性问题；更复杂的任务分类、生成意图、异步/大上下文路由策略仍需后续 Sprint 扩展。
- 真实 Evidence Verification 质量仍依赖 active model 与提示词表现；当前自动化测试使用 mock LLM 验证契约与过滤逻辑。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- 前端：`npm.cmd run dev --workspace frontend`
- 正式问答入口：登录后在 AI 工作台底部对话框提问，或调用 `POST /api/v1/ask`

下一步建议：
- 将 Intent Router 扩展为可配置策略：区分闲聊、知识库问答、生成任务、文件操作、系统状态查询和需要 Global Reasoning 的复杂问题。
- 为 `source_markers` 增加来源详情 hover/trace 面板，展示 claim、verifier 状态、chunk excerpt 和证据不足原因。
- 为真实模型补一组提示词评测样例，专门压测“只返回实际证据绑定，不返回所有上下文 chunk”的行为。

## Sprint 4E Stabilization - Context Window 与大知识空间处理

日期：2026-07-10

状态：已完成

范围：
- 修复 Ask 闭环中上下文窗口超限问题：最终回答阶段不再把 `assembled_context`、`prompt_config`、`sources`、`evidence_annotations` 重复塞入一次 LLM request。
- 明确区分 full trace 与 LLM prompt：`assembled_context/context_text` 保留为完整审计快照，新增 `llm_context` 和 `llm_context_summary` 作为经过预算和分层压缩的模型输入。
- 新增模型级窗口配置：`model_configs.context_window_tokens` 与 `model_configs.max_output_tokens`，并在前端 Model 配置页提供输入。
- 新增迁移 `0011_sprint4e_ctx_budget`，为模型配置表增加上下文窗口和输出窗口字段。
- 新增 `app/modules/llm/budget.py`，统一估算多语言文本/消息 token、计算模型窗口预算、识别上下文超限错误。
- Context Assembly 使用 active model 的上下文窗口生成 `token_budget`；无 active model 时使用 `default_model_context_window_tokens` 作为保守默认。
- 实现分层压缩策略：优先保留 Folder Knowledge Map、Document Cards、Document Preview、关键证据锚点；预算足够时保留更多正文 chunk，预算不足时自动降级，不退化为传统 Top-K chunk RAG。
- Ask 调用 LLM 前执行 preflight 预算检查；若估算超窗，自动重建更紧的 `llm_context`；若 provider 仍返回上下文超限错误，再执行一次更激进压缩重试。
- Token usage 中 `context_tokens` 改为记录实际发送给模型的 `llm_context` tokens，而不是完整审计快照 tokens；Ask 响应 `assembled_context_summary` 暴露 `llm_context_summary`。
- Evidence Verification prompt 改为紧凑 source catalog + compact evidence annotations，避免验证阶段再次放大上下文。
- 更新默认 `final_output` Prompt，避免模板直接嵌入完整 context。

验收记录：
- 迁移验证：通过，`..\.venv\Scripts\python.exe -m alembic upgrade head` 已升级到 `0011_sprint4e_ctx_budget`。
- 后端定向测试：通过，`13 passed, 1 warning in 3.82s`。
- 后端完整测试：通过，`32 passed, 1 warning in 7.57s`。
- Frontend + MCP 统一构建：通过，`npm.cmd run build` 成功。
- 新增/更新测试覆盖：
  - 模型配置可保存并返回 `context_window_tokens` 与 `max_output_tokens`。
  - Context Assembly 返回 `llm_context` 与非 Top-K 的 `llm_context_summary`。
  - Ask 最终 LLM payload 不再包含 `assembled_context` 或完整 `evidence_annotations`。
  - 18 个长文档的文件夹级知识空间可在大窗口模型配置下完成 Ask 闭环，并保留 18 个 document cards。

已知问题：
- Token 估算仍是本地近似算法，不等同于各家 provider tokenizer；已通过更保守的 CJK 估算和 provider 超限重试降低风险。
- 分层压缩当前是规则策略，尚未引入模型生成的跨文件综合摘要；后续可以把 Document Intelligence Card 和 Folder Scope 做成更强的层级摘要。
- Ask 仍为同步调用；超大上下文在真实长上下文模型上可能等待较久，后续应补异步 Ask、进度流和取消能力。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- 数据库迁移：`cd backend && ..\.venv\Scripts\python.exe -m alembic upgrade head`
- 前端：`npm.cmd run dev --workspace frontend`
- 正式问答入口：登录后在 AI 工作台底部对话框提问，或调用 `POST /api/v1/ask`

下一步建议：
- 为 Model Config 增加常用模型预设，例如 32k、128k、200k、1M，并自动推荐输出窗口。
- 将分层压缩策略升级为可审计的 Map-Reduce/Folder Summary Pipeline，但继续保留文件夹级知识空间而不是 Top-K RAG。
- 在 AI 工作台显示 `llm_context_summary`，让管理员看到实际发送 token、压缩等级、覆盖文件数和证据锚点数。

## Sprint 4E Stabilization - 长超时与问答阶段反馈

日期：2026-07-10

状态：已完成

范围：
- 将默认模型 provider 调用超时从隐含 30 秒调整为可配置的 `RECOLLO_LLM_DEFAULT_TIMEOUT_SECONDS`，默认值为 `30000` 秒。
- 新增 `RECOLLO_ASK_PIPELINE_TIMEOUT_SECONDS` 配置项，当前作为 Ask 总链路超时策略的基础配置保留；本轮不强制中断同步 Ask。
- 将 LLM adapter 和 `ModelChatOptions.timeout_seconds` 的默认/上限同步放宽到 `30000` 秒，避免调试或直连模型时仍被 30 秒限制。
- Ask 同步链路新增阶段记录，写入现有 `tasks.result` JSON：`intent_routing`、`knowledge_navigation`、`context_assembly`、`llm_context_budgeting`、`final_answer_generation`、`evidence_verification`、`source_marker_binding`、`completed/failed`。
- Intent Router 短路路径也记录阶段轨迹，且不会出现 `knowledge_navigation` 等完整知识流水线阶段。
- AI 工作台新增请求中阶段反馈：中央模型输出窗口显示阶段队列、当前阶段说明和耗时；底部对话窗口显示当前阶段与等待时间。

验收记录：
- 后端定向测试：通过，`11 passed, 1 warning in 4.08s`。
- 后端完整测试：通过，`33 passed, 1 warning in 8.16s`。
- Frontend + MCP 统一构建：通过，`npm.cmd run build` 成功。
- 新增/更新测试覆盖：
  - `call_chat_completion` 默认使用 `settings.llm_default_timeout_seconds`，不再回退到 30 秒。
  - Ask 成功任务会保留完整阶段轨迹并以 `completed` 收尾。
  - Intent Router 短路任务只记录 `intent_routing` 与 `completed`，避免简单问题误跑完整知识流水线。

已知问题：
- 当前 Ask 仍是同步 HTTP 请求；前端阶段反馈是基于请求中状态和阶段时间线推进，尚未接入真实 task 轮询或 SSE。
- `ask_pipeline_timeout_seconds` 已预留配置，但本轮未实现后端总链路强制取消；真实中断/取消能力应与异步 Ask 一起实现。
- 即使后端 provider timeout 放宽到 30000 秒，浏览器、反向代理、部署网关或模型厂商侧仍可能存在独立超时限制。

启动命令：
- 后端 API：`cd backend && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Worker 单次消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner --once`
- Worker 持续消费：`cd backend && ..\.venv\Scripts\python.exe -m app.workers.runner`
- 前端：`npm.cmd run dev --workspace frontend`
- 正式问答入口：登录后在 AI 工作台底部对话框提问，或调用 `POST /api/v1/ask`

下一步建议：
- 将 Ask 改为真正异步任务：`POST /ask` 返回 task_id，前端通过轮询或 SSE 展示后端真实阶段、token 预算、压缩等级和模型调用状态。
- 增加取消按钮、失败重试和阶段级错误展示，避免长上下文请求只能等待或刷新页面。
- 将管理员 Model 页面补充 timeout 配置输入项，并提供常用模型 preset，将 context window、max output、timeout 作为一个模型能力配置组合。

## Sprint 5 - Ask 链路开放式回答与可审计推导许可

日期：2026-07-10

状态：已完成后端最小闭环

范围：
- 不新增独立自由文档生成任务模块，不接入新的前端生成入口；Sprint 5 能力聚合到当前 Ask/模型回答链路。
- 扩展最终回答提示词，允许在严格知识库模式下基于已上传文件事实进行开放式总结、报告式回答、对比、排序、计算和跨文件综合判断。
- 引入 Derivation Permission 契约：直接事实必须来自文件 chunk；推导结论可以由多个文件事实经过比较、排序、计算或归纳得到，但回答正文必须说明推导依据、样本范围、缺失项和限制。
- 扩展 Evidence Verification 返回结构，新增 `direct_evidence`、`derived_evidence` 和 `derivation_traces`，并保留 `source_bindings`。
- 后端只接受 Context Assembly 中真实存在的 file/chunk 绑定，清理非法或不可访问来源，避免模型伪造来源。
- `source_markers` 继续只挂到真实原始 chunks；对于推导结论，小红点标记参与直接或间接推导的正文证据 chunk，不为推导结论本身创建虚拟 marker。

验收记录：
- 后端定向测试：通过，`6 passed, 1 warning in 3.35s`。
- 后端完整测试：通过，`34 passed, 1 warning in 8.79s`。
- 新增测试覆盖：多份学生报告中各自包含负性事件分数，回答给出跨文件排序推导结论；原文没有直接写出排名时不再误判资料不足，`derived_evidence` 和 `derivation_traces` 返回推导审计数据，`source_markers` 覆盖所有参与推导的原始 chunk。

明确未进入范围：
- 未新增 `/api/v1/generate` 独立产品接口。
- 未修改前端交互或新增 direct/derived 分区。
- 未引入专用 ranking 功能；排名仅作为跨文件逻辑推导许可的测试样例。

## Sprint 5 Fix - Claim Evidence Source Marker Binding

日期：2026-07-10

状态：已完成后端修复

排查结论：
- 当前 Ask 红点链路不是最终答案直接匹配 chunk，而是 `LLM Answer -> Evidence Verification -> source_bindings -> build_verified_sources_and_markers`。
- 原有缺口是 Evidence Verification 仍要求模型返回精确 `file_id/chunk_id`；真实模型如果不稳定输出这些 ID，后端会清洗掉无效绑定，导致最终没有 `source_markers`。
- 当前 Context Assembly 在 `global_reasoning` 下会从 folder/file scope 扩展纳入文档，不是传统 Top-K RAG；但真正发送给最终回答模型的是 `llm_context`。当 `llm_context_summary.compression_level >= 2` 或 `emergency_trimmed=true` 时，正文 chunk 数值可能被压缩掉，导致真实模型更容易生成错误数值。

修复范围：
- Evidence Verification prompt 不再要求模型必须输出 chunk id；模型可以输出 `direct_evidence`、`derived_evidence.input_facts`、`derivation_traces` 等可读证据事实。
- 历史排查阶段曾尝试系统侧 source binding resolver；该方案已在后续 Correction 中降级移除，不再让后端用 claim 文本相似度做语义证据判断。
- `source_markers` 仍只标记真实原始 chunk；derived conclusion 本身不生成虚拟 marker，参与推导的直接或间接 evidence chunks 会生成红点。
- 若 verifier 宣称证据充分，但既没有合法 source id，后端也无法把证据事实匹配到任何已纳入 chunk，则将该回答转为 `insufficient_evidence=true`，避免错误数值无红点通过。
- Evidence Verification payload 增加 `llm_context` 与 `llm_context_summary`，便于 verifier 按最终回答模型真实输入进行校验。

验收记录：
- 后端 Ask 定向测试：通过，`8 passed, 1 warning in 3.66s`。
- 新增测试覆盖：
  - 历史兜底测试曾覆盖 verifier 不返回 `file_id/chunk_id` 时的系统反向解析；该验收已被后续“模型声明稳定 chunk_id”契约替代。
  - verifier/answer 输出错误数值且无法匹配原文 chunk 时，回答被标记为证据不足且不生成 source markers。

## Sprint 5 Correction - LLM-Guided Global Reading 与稳定 Chunk 来源声明

日期：2026-07-10

状态：已完成后端契约修正

架构修正：
- Recollo 不应退化为系统机械召回 Top-K，再让模型围绕少量片段回答；系统职责是上传/解析阶段保留全文 chunk 定位，并通过 Document Intelligence / Folder Scope 沉淀知识库理解。
- Ask 阶段的 Knowledge Navigation 只提供注意力提示，不作为知识空间硬边界；`global_reasoning` 下 Context Assembly 会从完整可见文件空间纳入文件，hint 只影响优先级。
- 模型负责语义导航、推导、证据选择；后端不再用 claim 文本相似度替模型判断证据是否支持结论。
- Context Assembly 继续暴露解析阶段已有的稳定 `chunk_id`，不为每次问题生成新的临时证据编号。
- Evidence Verification 要求模型声明参与直接事实或间接推导的稳定 `chunk_id`，支持 `source_bindings`、`chunk_ids`、`evidence_ids`、`participating_chunk_ids` 等字段。
- 后端只校验模型声明的来源 id 是否真实、可访问、属于本次上下文，并映射为 `source_markers`；如果模型没有声明可校验来源，则标记证据不足而不是由系统猜测。

验收记录：
- 后端 Ask 定向测试：通过，`8 passed, 1 warning in 3.61s`。
- 后端完整测试：通过，`36 passed, 1 warning in 9.26s`。
## Sprint 5 Implementation - Multi-Pass Global Reading Ledger

日期：2026-07-10

状态：已完成后端实现

范围：
- 新增 `app/modules/global_reading` 后端服务，用于在 Ask 全局范围超过安全单次 prompt 或文档范围较大时，按稳定 `chunk_id` 批次把完整 scope chunks 交给模型阅读。
- 多轮阅读阶段不让模型直接回答用户问题，而是输出可审计 `reading_ledger`：`observations`、`direct_evidence`、`derived_evidence_inputs`、`entity_facts`、`candidate_source_bindings`、`uncertainties` 与 coverage 摘要。
- Ask 链路新增 `global_knowledge_reading` task stage；该阶段只在需要时触发，小型知识库仍保留原单次上下文路径。
- 最终回答阶段在存在 reading ledger 时切换为 `knowledge_source_mode=global_reading_ledger`，不再把巨大 `llm_context` 直接发送给最终回答模型。
- 最终回答 prompt 要求模型同时输出 `source_bindings`、`direct_evidence`、`derived_evidence` 与 `derivation_traces`，以便后续审计和 source marker 绑定。
- Evidence Verification 默认改为使用最终回答声明的 evidence chunk ids，后端加载对应 chunk 原文组成 `evidence_context` 后交给 verifier；不再默认二次发送完整知识库。
- Global Reading 覆盖过的 chunk source refs 会合并进当前 context 的可验证来源集合，因此模型在 ledger/final answer 中声明这些稳定 chunk ids 时，后端可以校验并 materialize 小红点。

契约说明：
- 系统职责：完整 scope 分批、token 安全切片、稳定 chunk id 保留、模型调用编排、ledger 保存、source id 校验、source marker materialization。
- 模型职责：阅读批次原文、生成 observation、判断哪些 chunk 参与直接事实或推导、在最终回答与验证中声明稳定 chunk ids。
- 默认 verification 不重新全库阅读；召回由 Global Reading 阶段保证，核查由 evidence-only verification 保证。
- 全库二次核查可作为后续 high-assurance 模式扩展，但不作为默认链路。

验收记录：
- 后端 Ask 定向测试：通过：`8 passed, 1 warning in 3.82s`。
- 后端完整测试：通过：`36 passed, 1 warning in 10.05s`。

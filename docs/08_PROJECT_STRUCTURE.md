# 工程目录设计

MVP 使用 Monorepo。Backend、Frontend、MCP Server、文档和测试在同一仓库，便于统一版本、统一接口契约和本地部署。

```text
recollo/
  backend/
    app/
      main.py
      core/
      modules/
        auth/
        users/
        files/
        data_sources/
        folder_scope/
        parsing/
        indexing/
        retrieval/
        context/
        document_intelligence/
        knowledge_navigation/
        context_assembly/
        llm/
        prompts/
        tokens/
        audit/
        system/
      workers/
      db/
      storage/
      api/
      schemas/
      tests/
    alembic/
    pyproject.toml
  frontend/
    src/
      app/
      pages/
      components/
      features/
        auth/
        ai-workspace/
        files/
        file-explorer/
        source-markers/
        sources/
        search/
        ask-generate/
        model-config/
        prompt-config/
        audit/
        system/
      lib/
      api/
    package.json
  mcp-server/
    src/
      server/
      tools/
      auth/
      client/
      schemas/
    package.json
  docs/
    01_PRODUCT_REQUIREMENTS.md
    02_SYSTEM_ARCHITECTURE.md
    03_TECH_STACK.md
    04_DATABASE_DESIGN.md
    05_BUSINESS_FLOW.md
    06_API_SPECIFICATION.md
    07_MCP_SPECIFICATION.md
    08_PROJECT_STRUCTURE.md
    09_DEVELOPMENT_ROADMAP.md
    10_TECH_RISK.md
    11_ARCHITECTURE_REVIEW.md
  tests/
    integration/
    fixtures/
      files/
      expected/
    e2e/
  docker/
    Dockerfile.backend
    Dockerfile.frontend
    docker-compose.yml
    nginx.example.conf
  scripts/
    dev/
    ops/
  data/
    .gitkeep
  README.md
  .env.example
```

## 1. backend/

后端模块化单体。负责 Web API、领域服务、数据库、任务、解析、索引、Knowledge Navigation、Context Assembly、LLM、审计。

| 子目录 | 职责 |
|---|---|
| app/core | 配置、日志、异常、权限、通用工具 |
| app/modules/auth | 登录、Session、API/MCP Token |
| app/modules/users | 用户管理 |
| app/modules/files | 文件生命周期、版本、下载、删除 |
| app/modules/data_sources | 本地/服务器目录管理和监听 |
| app/modules/folder_scope | folder_nodes、folder_scope_blocks、侧边文件资源管理器、目录级上下文块和来源锚点 |
| app/modules/parsing | Parser 抽象和各格式 Adapter |
| app/modules/indexing | search_text 构建、索引状态、重建索引 |
| app/modules/retrieval | 兼容检索接口、全文查询、调试入口 |
| app/modules/context | 兼容上下文接口、token 预算通用能力 |
| app/modules/document_intelligence | 后台 Document Intelligence Card 生成、状态、降级、token 记录 |
| app/modules/knowledge_navigation | Folder Scope、Document Index、Evidence Annotation、Retrieval Hint、navigation trace |
| app/modules/context_assembly | Global Reasoning/Balanced/Efficient 三种上下文装配策略、过滤原因、冲突来源、资料不足信号 |
| app/modules/llm | OpenAI-compatible、豆包/火山方舟和 Ollama Adapter |
| app/modules/prompts | Prompt 配置、版本、测试 |
| app/modules/tokens | token_usage 记录、成本估算 |
| app/modules/audit | audit_logs |
| app/modules/system | 健康检查、存储、任务状态 |
| app/workers | Worker 入口和任务执行器 |
| app/db | SQLAlchemy models、session、migration 支持 |
| app/storage | 本地文件存储 Adapter |
| app/api | /api/v1 路由 |
| app/schemas | API DTO / Pydantic schemas |

### Sprint 4 子阶段目录边界

Sprint 4 拆分为多个工程子阶段时，应尽量按下表控制改动范围。除非接口契约必须调整，不要在一个子阶段同时大改 LLM、Navigation、Context Assembly 和前端问答 UI。

| 子阶段 | 主要目录 | 允许触碰 | 不应提前实现 |
|---|---|---|---|
| Sprint 4A 模型基础设施 | `app/modules/llm`、`app/modules/tokens`、`app/modules/prompts`、`app/workers`、`app/api` | 模型配置、连接测试、AI task、token_usage、失败重试和最小状态页 | Document Intelligence、问答 UI、Context Assembly |
| Sprint 4B Document Intelligence | `app/modules/document_intelligence`、`app/modules/files`、`app/modules/parsing`、`app/workers` | Document Intelligence Card、文档理解任务、卡片状态、调试读取 | 用户问答、Navigation/Rerank、Context Package |
| Sprint 4C Knowledge Navigation | `app/modules/knowledge_navigation`、`app/modules/indexing`、`app/modules/retrieval` | Query Understanding、Folder Scope Scoring、Document Index、Evidence Annotation Scoring、attention_hints、traces | 最终回答生成、AI 工作台完整界面 |
| Sprint 4D Context Assembly | `app/modules/context_assembly`、`app/modules/context`、`app/modules/tokens` | Context Package、Global Reasoning Mode、预算、过滤原因、冲突来源、source_markers | Ask API 的完整答案生成和前端闭环 |
| Sprint 4E Ask 与 AI 工作台 | `app/modules/llm`、`app/modules/context_assembly`、`app/api`、`frontend/src/features/ai-workspace`、`frontend/src/features/ask-generate`、`frontend/src/features/source-markers` | Ask API、Evidence Verification、answer_sections、资料不足、模型通用补充分区、来源点击定位 | 文档生成、完整 API/MCP 开放 |

实现约束：

- 4A-4D 优先后端可测和 trace 可查，4E 再做完整用户可见闭环。
- `document_intelligence` 的输出是导航输入，不是事实来源；事实来源仍来自 `files`、`file_documents` 和 `chunks`。
- `knowledge_navigation` 输出 attention_hints，不输出硬性的 selected=true。
- `context_assembly` 输出 Context Package，不退化成 Top-K chunk 列表。
- `ai-workspace` 是 4E 的主界面模块，不应在 4B/4C 阶段提前堆复杂 UI。

## 2. frontend/

Web Console。面向普通用户和管理员。

| 子目录 | 职责 |
|---|---|
| src/pages | 页面级组件 |
| src/components | 通用 UI 组件 |
| src/features/auth | 初始化、登录、当前用户 |
| src/features/ai-workspace | AI 工作台主界面：中央模型输出窗口、底部对话窗口、顶部打开文件夹/上传小窗口、会话状态、source_markers 联动 |
| src/features/files | 上传、列表、详情、下载、权威标记 |
| src/features/file-explorer | 侧边文件资源管理器、文件夹树、按需打开的文件页、正文 chunk 色块来源检查视图 |
| src/features/source-markers | 来源小红点/徽标、hover 来源详情、跳转到文件树、文件页和正文块 |
| src/features/sources | 数据源管理 |
| src/features/search | 搜索调试、trace 展示 |
| src/features/ask-generate | 问答、自由生成、模型主窗口渲染、来源折叠、token 展示 |
| src/features/model-config | 模型配置和连接测试 |
| src/features/prompt-config | Prompt 管理 |
| src/features/audit | 操作日志 |
| src/features/system | 仪表盘、任务、存储状态 |
| src/api | API Client |
| src/lib | 工具函数、格式化、权限判断 |

## 3. mcp-server/

MCP Server。面向 Agent 和 MCP Client。

| 子目录 | 职责 |
|---|---|
| src/server | MCP Server 启动和协议绑定 |
| src/tools | search_knowledge、get_context、ask_knowledge 等工具 |
| src/auth | MCP Token 校验 |
| src/client | 调用 Backend API 或内部服务的客户端 |
| src/schemas | Tool 输入输出 Schema |

MVP 可以让 MCP Server 通过 HTTP 调用 Backend API，保持进程独立但业务逻辑不重复。未来如需更低延迟，可与 Backend 共进程部署。

## 4. tests/

| 子目录 | 职责 |
|---|---|
| integration | API、Parser、Folder Scope、Document Intelligence、Knowledge Navigation、Context Assembly、LLM Adapter 集成测试 |
| fixtures/files | Word/PDF/Excel/PPT/Markdown/TXT/CSV/JSON/YAML/代码样例 |
| fixtures/expected | 解析结果、来源定位、搜索结果预期 |
| e2e | Web Console 基础流程测试 |

重点测试：

- 文件解析来源定位。
- Folder Scope 的文件夹树、目录聚合和 source_markers 锚点。
- Document Intelligence Card 的后台生成、失败降级和 token 记录。
- Knowledge Navigation 的 attention_hints 覆盖率和可解释性。
- Context Assembly / Context Package 的装配范围、预算、过滤、冲突和资料不足信号。
- 资料不足回答。
- Token 记录。
- API/MCP 鉴权。

Sprint 4 测试顺序：

- 4A：模型连接测试、AI task 重试、token_usage 记录。
- 4B：解析完成后生成 Document Intelligence Card，失败不阻塞 ready。
- 4C：输入 query 后生成 attention_hints 和 navigation_trace，不触发最终回答。
- 4D：给定 attention_hints 后生成 Context Package，并记录 included/filtered/token/conflict。
- 4E：Ask API 和 AI 工作台端到端回答，来源点击能定位到侧边文件树、文件页和正文色块。

## 5. docker/

本地和云服务器部署参考。

| 文件 | 职责 |
|---|---|
| Dockerfile.backend | Backend + Worker 镜像 |
| Dockerfile.frontend | Web Console 构建镜像 |
| docker-compose.yml | PostgreSQL、Backend、Worker、Frontend |
| nginx.example.conf | HTTPS 反向代理示例 |

## 6. docs/

本目录即架构设计与开发指导文档。后续编码 Agent 应先阅读相关文档，再进入实现。

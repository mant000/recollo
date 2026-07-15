# 架构评审

本文档对当前 MVP 架构做自我挑战。

## 1. 当前架构最大风险是什么？

最大风险有四个：第一，工程实现滑回传统 RAG，把 Retrieval Hint 当成裁剪边界，只给 LLM 少量 Top-K chunks；第二，Knowledge Navigation 被实现成纯关键词/规则匹配，模型只在最后回答时出现；第三，把 Recollo 做成单文档阅读器，只重视文档内 chunk，而忽略文件夹/项目空间级结构；第四，即使做了文件夹树，也把主界面做成文件管理器，而不是大模型问答工作台。

本架构刻意不把向量数据库作为核心知识库，这是符合 PRD 的正确约束，但更深层的约束是：检索不应替代模型判断。Recollo 应让长上下文模型理解尽可能大的知识空间，Knowledge Navigation 只负责提示哪里重要、为什么重要、哪些来源冲突。

因此 Sprint 4/5 不应拆成“先纯检索、后 AI 问答”。MVP 智能能力应一次打通同一大模型 API：文件后台 Document Intelligence、Query Understanding、Navigation/Rerank、Context Assembly、最终回答和 Evidence Verification。

因此 MVP 的技术成败取决于：

- Context Assembly 是否支持 Global Reasoning Mode，而不是只支持小 Top-K 输入。
- Attention Hint 是否只是导航提示，而不是 selected=true 的硬过滤。
- Folder Scope Block 是否能表达文件夹、项目空间、同目录关系、时间线和文件类型分布。
- 文件名、路径、标题、来源、修改时间、上传时间、权威标记和版本关系是否能支撑知识导航。
- 正文、标题路径、页码、Sheet、Slide、行号是否能支撑 Evidence Annotation。
- Document Intelligence Card 是否能把文件摘要、主题、实体、时间范围、关系线索和高价值片段提示稳定写入后台。
- 中文、编号、日期、版本号、项目代号等是否能被稳定匹配。
- 搜索权重是否可解释、可调试。
- traces 是否记录 query understanding、attention_hints、上下文装配范围、过滤原因、冲突来源和资料不足信号。
- source_markers 是否能稳定映射到侧边文件树节点、文件页和正文色块。
- Web Console 是否以 AI 工作台为主：中央模型输出窗口、底部对话窗口、顶栏打开文件夹/上传入口、侧边文件资源管理器、按需打开的文件页。

如果只能优先打磨一个能力，应优先打磨 Sprint 4 的“模型辅助知识导航与问答闭环”和 AI 工作台主路径，而不是先扩展更多 UI、单独做纯搜索页面或把文件阅读器做重。

## 2. 哪些设计可能过度？

| 设计 | 过度风险 | MVP 控制方式 |
|---|---|---|
| Prompt 管理 | 做成完整 Prompt Studio 会拖慢进度 | 只做四类提示词的查看、编辑、恢复默认、测试 |
| Token 成本统计 | 不同模型价格和 usage 口径复杂 | 先支持配置价格和估算，精度逐步提高 |
| API/MCP Token scope | scope 太细会增加实现成本 | MVP 使用 search/context/ask/generate/files/status/trace/admin 粗粒度 |
| Trace | 记录过细会导致数据膨胀 | 保存 attention_hints、装配摘要和打分原因，不保存完整大文本 |
| Folder Scope Block | 做成复杂知识图谱会拖慢 MVP | Sprint 3 只做目录树、文件清单、类型分布、时间线、状态聚合和 scope_text |
| Document Intelligence Card | 可能被做成用户可见的“自动整理知识库”产品功能 | MVP 只作为后台导航输入和调试 trace，不做前端主流程 |
| 文件页/正文色块 | 做成主工作区会把产品带回文档阅读器 | 只作为按需打开的来源检查页；默认主工作区是模型输出 |
| 数据源监听 | 跨平台文件事件边界复杂 | MVP 只做新增、修改、删除、重命名基础路径，异常进入失败任务 |
| 文档生成 | 做模板系统会过度 | MVP 只做无模板自由生成，外部可传任务级提示词 |

## 3. 哪些地方未来需要重构？

| 未来触发条件 | 可能重构方向 |
|---|---|
| 文件数超过单机 PostgreSQL 舒适区 | 引入独立搜索引擎，如 Tantivy/OpenSearch，但仍保留结构化来源模型 |
| Worker 任务积压严重 | 从 DB-backed queue 迁移到 Redis Queue/Celery 或独立任务服务 |
| 文件存储超过单机磁盘 | Storage Adapter 接入 S3-compatible 对象存储 |
| 多团队/私有知识库需求出现 | 引入 workspace/knowledge_base/file_acl 等权限模型 |
| 需要 OCR 和图片理解 | 独立 OCR/vision pipeline，解析结果仍写入 file_documents/chunks |
| 需要更强表格问答 | 引入表格专用索引和计算执行层，不让 LLM 直接猜数 |
| Agent 调用量大 | MCP Server 可独立扩容，并增加结果缓存和限流 |
| 文件夹层级成为核心导航入口 | Folder Scope 可演进为 workspace/project_scope 层，但仍保持来源定位模型 |
| 文档智能预处理成本过高 | 拆分轻量模型、批处理、缓存或按需生成 Document Intelligence Card |
| 需要可选语义召回 | 增加辅助语义索引，但输出仍作为 Attention Hint，不能替代长上下文推理 |

## 4. 如果规模达到 10 万文件、100 万 Chunk，是否还能工作？

结论：可以作为单机增强版继续工作，但需要严格控制索引、分页、attention_hints 数量和 trace 体积；不能再按“小型 MVP”默认参数运行。

### 4.1 可以工作的原因

- 100 万 chunk 对 PostgreSQL 并不是不可接受的规模。
- pg_trgm、B-tree、JSONB 索引配合合理分页可以支撑中小团队检索。
- folder_nodes 和 folder_scope_blocks 可把大量文件先聚合成目录级导航入口，减少直接面对海量 chunk 的压力。
- Knowledge Navigation 只生成压缩的 attention_hints，不需要把全量 chunk 交给 rerank。
- Document Intelligence Card 可提前压缩文件级理解，减少提问时的导航冷启动成本。
- Context Assembly 有 token 预算，最终 LLM Reasoning Space 规模可控。
- 文件解析和索引是异步任务，不阻塞 Web 请求。

### 4.2 必须满足的条件

| 条件 | 说明 |
|---|---|
| PostgreSQL 参数调优 | shared_buffers、work_mem、maintenance_work_mem、autovacuum 需要配置 |
| 索引策略克制 | 不给所有大 text 字段无限建索引，监控 GIN/GiST 体积 |
| 查询必须分页 | 文件列表、chunk 列表、trace 列表都不能无上限返回 |
| Hint 上限固定 | attention_hints 数量和摘要长度必须有限制 |
| 文件夹树懒加载 | 深目录和大目录不能一次性返回全部节点 |
| Document Intelligence 并发受控 | 上传高峰时限制模型预处理并发和单文件预算，避免拖垮问答链路 |
| Trace 控制体积 | 保存摘要、分数和 ID，不保存完整 Context Assembly 副本 |
| Worker 可并发 | 解析和索引 Worker 可以多进程，但要避免同一文件重复处理 |
| 大文件降级 | 大型 PDF/Excel/CSV 必须限制上下文膨胀并保留过滤原因 |

### 4.3 可能出现的瓶颈

| 瓶颈 | 表现 | 处理 |
|---|---|---|
| pg_trgm 索引体积 | 磁盘增长快，写入慢 | 限制被 trgm 索引的字段长度；对超长 chunk 使用摘要索引 |
| 搜索延迟 | 多字段 OR 查询变慢 | 拆分 Document Index、Evidence Annotation、Relationship Hint 查询，应用层合并；增加 explain 分析 |
| 文件夹树/Scope 查询慢 | 大目录打开慢 | folder_nodes 组合索引、子节点分页、Scope Block 物化聚合 |
| Worker 积压 | 大批量导入后长时间 pending | 增加 Worker 并发、优先级、批处理 |
| 模型预处理积压 | 文件 ready 但智能卡片 pending | 允许降级导航；状态页展示积压；高优先级保留给用户问答 |
| Trace 表膨胀 | 调试数据占用高 | 定期归档或保留最近 N 天 |
| 文件列表慢 | 管理页面卡顿 | 强制分页、组合索引、异步统计 |

### 4.4 规模结论

| 规模 | 判断 |
|---|---|
| 1 万文件 / 10 万 chunk | MVP 架构应轻松支撑 |
| 10 万文件 / 100 万 chunk | 单机 PostgreSQL 可支撑，但需要调优和限流 |
| 100 万文件 / 1000 万 chunk | 应考虑独立搜索引擎、对象存储、独立 Worker 集群和分区表 |

## 5. 架构取舍复盘

当前方案的核心取舍是：用可解释、可追溯、结构化的 Knowledge Navigation 牺牲一部分“最快检索”的便利性，换取办公场景中更重要的全局理解、可调试性和来源可信。该取舍要求系统先尊重文件和上下文关系，再用 chunk 承担证据引用和预算控制。

加入 Folder Scope 后，架构进一步明确：Recollo 的第一知识单位不是 chunk，而是用户真实工作空间中的文件夹和文件。chunk 仍然有价值，但它承担的是定位、正文色块、证据引用和预算控制。

引入 Document Intelligence 后，架构进一步牺牲了一部分上传后成本和后台延迟，换取模型在提问前已经拥有文件级理解线索。这符合“宁愿高成本也要更好回答质量”的 MVP 初衷，但必须用 token_usage、并发限制和降级策略约束。

这是符合 Recollo 产品定位的取舍。MVP 不应追求“看起来智能”的泛化回答，而应优先证明：

- 用户无需整理文件也能让模型获得可导航的知识空间。
- 用户在 AI 工作台中完成问答，文件夹结构像 IDE 资源管理器一样辅助上下文管理。
- 用户点击答案来源后，能像打开 IDE 页面/标签一样查看文件正文，并在正文色块上看到来源标记。
- 答案有来源。
- 错误导航提示能被解释和修正。
- API/MCP 可以把 attention_hints 和 Context Assembly 可靠交给外部 Agent。

## 6. 评审结论

该架构适合作为 Recollo MVP 的第一版技术底座。

建议进入人工评审时重点看三件事：

1. Sprint 4 的模型辅助知识导航与问答闭环是否足够清晰，避免被实现成纯关键词搜索。
2. AI 工作台主路径是否足够清晰：中央模型输出、底部对话、顶栏打开文件夹/上传入口、侧边文件资源管理器、按需文件页。
3. Sprint 3 的 Folder Scope、文件树、Locator Chunk 和 source_markers 是否足够支撑后续模型来源定位。
4. 数据库来源定位字段是否覆盖所有 PRD 要求。
5. API/MCP 的 Context Assembly 是否足够稳定，能被外部 Agent 长期依赖。

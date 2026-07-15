# 技术风险分析

## 1. 文件解析风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| PDF 文本顺序错乱 | 来源片段不连贯，问答质量下降 | 按页解析，保留 page；低质量页标记 warning |
| 扫描 PDF 无文本 | 无法进入正文检索 | 不做 OCR，明确标记不可提取文本 |
| Word 表格/复杂样式丢失 | 表格事实可能缺失 | MVP 提取基础表格文本，保留解析 warning |
| Excel 大文件过大 | 解析慢、上下文爆炸 | 只提取 Sheet、表头、前若干行、行列规模 |
| PPT 文本框顺序不稳定 | Slide 内容可能顺序不佳 | 按 Slide 聚合，保留 slide_no 和标题 |
| 代码文件语言差异大 | 深层结构无法识别 | MVP 只做基础文本、行号、代码块，不做深度 AST |

验收重点：每个 chunk 必须有可追溯定位和 UI 锚点。chunk 是文档内最小引用单位、全文索引单位、正文色块单位、命中片段单位和 token 预算单位，不是向量数据库单元，也不是默认裁剪边界。解析质量可以降级，来源定位不能丢。

## 2. 文件夹结构风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| Folder Scope 失真 | 文件夹级摘要误导模型理解项目范围 | Sprint 3 先做结构化聚合，不做模型摘要；Folder Scope 只表达目录、文件清单、类型分布、时间线和状态 |
| 上传层级失真 | 系统凭空制造目录会误导用户和后续模型理解；完全无目录又会削弱文件夹级导航 | 直接上传文件保留在 Workspace Root；上传文件夹保留原始相对路径并生成真实 folder_nodes，不自动套用 Uploads/yyyy/mm |
| source_markers 错位 | 前端小红点指向错误文件或正文块 | SourceMarker 只由系统锚点生成，保存 folder_id/file_id/chunk_id/ui_anchor，前端不自行猜测 |
| 主界面变成文档阅读器 | 用户把 Recollo 当成文件管理/阅读工具，模型问答主路径被削弱 | 默认路由和 Sprint 4 验收以 AI 工作台为中心：中央模型主窗口、底部对话窗口、顶栏打开文件夹/上传入口、侧边文件资源管理器；文件正文只作为按需打开的来源页 |
| 文件夹树过深 | UI 难用，查询变慢 | max_depth、分页/懒加载、目录状态聚合 |
| 路径脱敏后不可定位 | 用户看不到敏感路径但仍需辨认文件夹 | 保存 source_path 供服务端使用，display_path 供前端展示 |

## 3. Knowledge Navigation 风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 过早裁剪知识空间 | 回到传统 RAG，复杂跨文件问题漏掉关键关系 | Global Reasoning Mode 默认允许更大上下文；Retrieval Hint 不作为唯一输入范围 |
| 只做关键词匹配 | 文件名和显式关键词不足以表达真实业务逻辑，导航质量不达标 | Sprint 4 引入同一大模型 API 做 Document Intelligence、Query Understanding 和 Navigation/Rerank |
| 忽略 Folder Scope | 回到单文档 chunk 视角，丢失项目空间和同目录关系 | Knowledge Navigation 必须包含 Folder Scope Scoring |
| Attention Hint 覆盖不足 | 模型注意力被错误引导，成本上升或答案变差 | Hint 高召回优先；记录 important_score、confidence、reason；低分不等于排除 |
| Document Intelligence Card 误导 | 后台模型预处理可能给出错误主题或关系线索 | 卡片只作为导航输入，不作为事实来源；回答引用必须回到系统来源定位 |
| 中文分词不稳定 | 正文全文搜索效果下降 | 使用 pg_trgm 模糊/短语匹配补足 full-text search |
| 权重策略初期不准 | 注意力提示不稳定 | navigation_traces 记录打分原因，搜索调试页面支持调参 |
| 旧版本干扰 | 回答引用过期内容 | is_current 加权；旧版本降权但不屏蔽 |
| 权威文件滥用 | 错误权威标记导致偏置 | 仅管理员可标记；audit_logs 记录变更 |

风险判断：这是 MVP 最大技术风险。Recollo 的目标不是最快检索，而是在可接受性能内让模型获得足够大的知识空间。Navigation 只能帮助模型看重点，不能替代模型理解。

## 4. LLM 幻觉风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 模型编造未检索到的事实 | 用户不可信 | 默认严格知识库模式；Prompt 明确禁止无依据事实 |
| 模型生成虚假来源 | 来源体系失效 | 来源只由系统从 chunk 注入和返回，LLM 不能自由生成 source_id |
| 文档智能卡片被当成事实 | 后续回答引用模型摘要而不是原文 | Prompt 和服务端校验要求最终 SourceRef 必须来自 files/file_documents/chunks |
| 资料不足时强答 | 错误答案 | insufficient_evidence 字段和资料不足模板 |
| 模型通用补充被误认为文件依据 | 用户混淆知识库事实和模型常识 | answer_sections 分区；model_supplement_used 标记；通用补充不允许带文件 SourceRef |
| 外部 task_prompt 覆盖安全规则 | API/MCP 被绕过 | 系统提示词优先级高于外部提示词，服务端强制校验 |
| Rerank JSON 不可靠 | 排序异常 | JSON schema 校验；失败则回退初始排序并记录 warning |

## 5. Token 风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 大文件进入 Context Assembly 过多 | 成本高、超模型限制 | Context Assembly 强制预算、单文件 token 限制、模式化策略 |
| Ollama 不返回 usage | token 不透明 | 本地估算 token，并标记 token_is_estimated |
| 高质量模式成本不可控 | 用户成本异常 | 预算模式可见，展示预估费用 |
| 文档智能预处理消耗隐性 token | 上传后后台成本不可见，云端账单增长 | document_intelligence 单独记录 token_usage；限制并发、单文件预算和重试次数 |
| Navigation/Rerank 提示过多 | 隐性 token 消耗 | attention_hints 上限和压缩摘要，记录 token_usage |

## 6. 大文件风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 单文件解析耗时过长 | Worker 阻塞 | 单文件大小限制、任务超时、失败可重试 |
| CSV/Excel 行数过多 | 内存压力 | 流式读取，限制预览行数 |
| PDF 页数过多 | 索引体积大 | 按页/段落 chunk，限制单页最大文本 |
| 大文件挤占上下文 | 小文件关系被挤出 | Context Assembly 按文件多样性、时间线和权威性控制预算 |

## 7. 安全风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 路径穿越 | 任意文件读取/下载 | 所有路径通过 Storage/File Service 解析，不信任用户路径 |
| 本地目录越权 | 暴露系统敏感目录 | 管理员目录添加也受安全范围限制 |
| Token 泄漏 | 外部接口被滥用 | Token hash 保存、前缀展示、可吊销、scope 限制 |
| 文件下载未鉴权 | 文件泄漏 | 下载 API 必须鉴权并记录 audit_logs |
| CORS 配置过宽 | 浏览器侧风险 | 默认同源，明确配置允许来源 |
| 云端模型隐私 | 文件片段发送第三方 | 云端模型配置页必须提示隐私风险 |

## 8. 部署风险

| 风险 | 影响 | MVP 应对 |
|---|---|---|
| 本地用户不熟悉 PostgreSQL | 安装门槛 | 提供 Docker Compose；文档说明本地模式 |
| Ollama 未启动 | AI 功能不可用 | 模型状态检测，上传/解析/索引仍可继续 |
| 云端大模型 API 不稳定 | 文档智能预处理和问答失败 | 任务重试、超时、降级为规则导航并记录 trace；模型状态页展示最近错误 |
| 云端未配置 HTTPS | Token/文件传输风险 | 提供 Nginx 反向代理示例，文档明确要求 |
| 磁盘不足 | 上传/解析失败 | 存储占用统计、总容量限制、磁盘不足提示 |
| Worker 未运行 | 文件不进入 ready | 系统状态展示 Worker/任务积压 |

## 9. 风险优先级

| 优先级 | 风险 | 必须在 MVP 前解决到什么程度 |
|---|---|---|
| P0 | 来源定位丢失 | 所有 folder/file/chunk 持久化来源字段和 UI 锚点；答案只引用系统来源 |
| P0 | Folder Scope 缺失 | Sprint 3 必须完成文件夹树、folder_scope_blocks、按需文件页和正文色块预览 |
| P0 | AI 工作台主次倒置 | 主界面必须以模型输出和对话为中心；文件管理、正文色块和来源小红点是辅助面板/文件页 |
| P0 | 过早裁剪知识空间 | Global Reasoning Mode 不以 Top-K chunks 作为唯一输入；所有裁剪有原因 |
| P0 | 缺少模型辅助导航 | Sprint 4 必须完成同一模型的文档智能预处理、查询理解和 Navigation/Rerank |
| P0 | Attention Hint 不准 | Knowledge Navigation 可解释，文件/段落/来源/时间/权威/结构提示可调试 |
| P0 | 权限和文件下载安全 | 未授权不能访问文件和管理接口 |
| P1 | 大文件 token 爆炸 | Context Assembly 和降级策略生效 |
| P1 | 文档智能预处理成本 | 单独预算、并发限制、token_usage 和失败降级生效 |
| P1 | LLM 幻觉 | 严格知识库模式和资料不足机制生效 |
| P1 | 模型补充混淆 | 通用补充必须分区展示，不能伪装为知识库来源 |
| P2 | 本地目录监听边界 | 新增/修改/删除可用，复杂异常可记录失败 |
| P2 | 成本统计精度 | 云端 usage 精确，本地 usage 可估算 |

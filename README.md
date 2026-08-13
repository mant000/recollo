# Recollo（拾卷）

面向团队私有资料的可溯源 AI 知识工作台：上传文件或完整目录，Recollo 自动解析、切分并建立文档理解卡；提问时先定位相关文件，再读取原文生成带来源标记的回答。

> 当前仓库是可运行的产品原型。核心 Web 流程已经实现；`mcp-server` 目前仍是工程壳，不代表完整 MCP 集成已经交付。

## 产品界面

### 基于资料回答，并标出原文来源

![Recollo 基于文件生成可溯源回答](docs/assets/recollo-grounded-answer.png)

回答会关联文件和证据块；点击来源可以回到对应文件、页码、行号、表格行或幻灯片。

### 查看解析后的证据块

![Recollo 文件切分和证据定位](docs/assets/recollo-chunk-evidence.png)

### 配置和测试推理模型

![Recollo 模型配置](docs/assets/recollo-model-config.png)

## 主要能力

- 管理员初始化、登录会话、用户创建、禁用和密码重置。
- 单文件或整个目录上传，保留文件夹层级并展示文件处理状态。
- 解析 PDF、Office 文档、表格、纯文本、代码、JSON/YAML、图片和视频。
- 按格式生成可定位的证据块，不依赖向量数据库或 embedding 服务。
- 为文件及文件夹生成可复用的 Document Intelligence Card，帮助模型先导航再读原文。
- 在选中文件夹内问答，执行上下文预算、来源绑定、证据不足提示和冲突来源提示。
- 支持 OpenAI-compatible、豆包和 Ollama 模型配置，记录调用状态、延迟和 token 用量。
- 后台任务负责解析、文件夹范围刷新及文档理解，应用重启后可以继续处理队列。

## 五分钟启动（推荐：Docker Compose）

### 1. 前置要求

- Git。
- Docker Engine / Docker Desktop，且支持 Compose v2（即 `docker compose` 命令）。
- 至少 4 GB 可用内存；启用本地语音识别或大模型时建议 8 GB 以上。
- 一个可用的推理模型：OpenAI-compatible/豆包 API，或已经运行的 Ollama。模型和 API Key 不随仓库提供。

Docker 镜像已包含 Python 3.12、Node.js 22 构建环境、PostgreSQL 16 和 FFmpeg，无需在宿主机单独安装这些运行时。

### 2. 克隆并准备配置

```bash
git clone https://github.com/mant000/recollo.git
cd recollo
cp .env.example .env
```

Windows PowerShell 使用：

```powershell
git clone https://github.com/mant000/recollo.git
Set-Location recollo
Copy-Item .env.example .env
```

首次启动前至少修改 `.env` 中的下列值：

```dotenv
POSTGRES_PASSWORD=replace-with-a-strong-database-password
RECOLLO_SESSION_SECRET=replace-with-a-long-random-secret
```

`RECOLLO_SESSION_SECRET` 用于会话签名和模型密钥保护。部署后必须保持稳定；修改它会使已有会话和已保存的模型密钥失效。可使用 `openssl rand -hex 32` 生成随机值。

### 3. 构建并启动

```bash
docker compose -f docker/docker-compose.yml up -d --build
```

启动过程会自动：

1. 创建 PostgreSQL 数据库；
2. 执行全部 Alembic 数据库迁移；
3. 启动 FastAPI 和内置后台任务 worker；
4. 构建 React 前端，并由 Nginx 在同一站点代理 `/api/v1`。

查看状态：

```bash
docker compose -f docker/docker-compose.yml ps
docker compose -f docker/docker-compose.yml logs -f backend
```

健康检查：

```text
Web:     http://localhost:5173
API:     http://localhost:5173/api/v1/status/health
OpenAPI: http://localhost:8000/docs
```

健康接口应返回：

```json
{"status":"ok"}
```

### 4. 完成首次初始化

1. 打开 `http://localhost:5173`。
2. 首次进入会看到 **Create admin**；填写管理员邮箱、显示名和至少 8 位密码。
3. 进入顶部 **Model** 页面，新建一个模型配置。
4. 点击 **Test**，确认状态变为 `success`，再点击 **Activate**（或创建时勾选 Active）。

常用模型配置：

| 场景 | Provider | Base URL | API protocol | API Key |
| --- | --- | --- | --- | --- |
| OpenAI 或兼容服务 | `openai_compatible` | 服务商给出的兼容 API 根地址，通常以 `/v1` 结尾 | `chat_completions` | 按服务商要求 |
| 豆包 | `doubao` | 默认 `https://ark.cn-beijing.volces.com/api/v3` | `responses` 或 `chat_completions` | 需要 |
| 宿主机 Ollama（Docker 部署） | `ollama` | `http://host.docker.internal:11434` | `chat_completions` | 不需要 |
| Ollama（本地开发部署） | `ollama` | `http://localhost:11434` | `chat_completions` | 不需要 |

填写正确的模型名称、上下文窗口、最大输入和最大输出 token。图片 OCR 和视频画面字幕识别需要模型支持视觉输入；纯文本模型仍可处理普通文档和已内嵌字幕的视频。

### 5. 上传和提问

1. 在 **Workspace** 或 **Files** 页面选择文件，也可以选择整个目录。
2. 等待文件状态完成解析和文档理解；大文件、图片或视频耗时会更长。
3. 在右侧 Explorer 选择一个文件夹范围。
4. 在底部输入问题并发送。
5. 查看答案、来源数量和证据标记；点击来源打开对应原文证据块。

## 工作流程

### 文件进入知识库

```mermaid
flowchart LR
    A["上传文件或目录"] --> B["保存原文件与目录关系"]
    B --> C["后台解析任务"]
    C --> D["格式感知切分"]
    D --> E["证据块与原文定位"]
    E --> F["文件理解卡"]
    F --> G["文件夹理解卡"]
```

解析结果会记录页面、行号、工作表和行范围、幻灯片编号等位置。当前切分是确定性的格式规则：文本段落最多约 3000 字符、代码最多 80 行、CSV/XLSX 每 25 行一块；PDF 按页、PPTX 按幻灯片、JSON/YAML 按标量路径切分。块之间不做 overlap。

### 从问题到可溯源回答

```mermaid
flowchart LR
    Q["用户问题 + 文件夹范围"] --> I["问题理解"]
    I --> N["读取文件夹/文件理解卡"]
    N --> S["选择相关文件"]
    S --> R["按原顺序读取证据块"]
    R --> B["上下文预算与批次编排"]
    B --> W["模型生成答案"]
    W --> V["来源绑定与证据检查"]
    V --> A["答案 + 来源标记"]
```

Document Intelligence Card 只用于导航，不直接作为事实证据；最终来源绑定到解析后的原文块。资料不足时响应会标记 `insufficient_evidence`，检测到来源间明显冲突时也会单独返回冲突信息。

## 系统架构

Recollo 采用模块化单体架构：部署简单，但认证、文件、解析、模型、检索和问答仍按后端模块分开。

```mermaid
flowchart TB
    U["浏览器"] --> N["Nginx / React SPA"]
    N -->|"/api/v1"| API["FastAPI"]

    subgraph Backend["Python 后端"]
        API --> AUTH["认证与用户"]
        API --> FILES["文件与文件夹"]
        API --> ASK["知识问答编排"]
        FILES --> TASKS["后台任务 worker"]
        TASKS --> PARSE["多格式解析器"]
        TASKS --> DI["Document Intelligence"]
        ASK --> NAV["知识导航与上下文装配"]
        NAV --> LLM["统一模型适配层"]
        PARSE --> LLM
        DI --> LLM
    end

    AUTH --> DB[("PostgreSQL")]
    FILES --> STORE["data/ 文件存储"]
    PARSE --> DB
    DI --> DB
    NAV --> DB
    LLM --> CLOUD["兼容云模型 / 豆包"]
    LLM --> LOCAL["Ollama"]
```

| 层 | 技术与职责 |
| --- | --- |
| Web | React 18、TypeScript、Vite、Tailwind CSS；工作台、文件管理、模型和用户管理 |
| API | FastAPI、Pydantic；REST API、Cookie 会话、权限和任务编排 |
| 数据 | PostgreSQL 16、SQLAlchemy 2、Alembic；业务数据、证据块、追踪和用量记录 |
| 文件 | 宿主机 `data/`；原文件、提取文本、临时媒体帧和可选模型缓存 |
| 文档解析 | pypdf、python-docx、openpyxl、python-pptx、PyYAML 和规则化文本解析器 |
| 媒体 | FFmpeg/ffprobe、视觉模型 OCR、可选 faster-whisper 音频转写 |
| 模型 | OpenAI-compatible、豆包、Ollama 适配器；上下文与输出预算 |

当前没有独立向量数据库。导航主要结合文件夹/文档理解卡、结构化元数据、文本信号和模型重排，然后读取选中文件的原始 chunks。

## 支持的文件

| 类型 | 扩展名 | 处理方式 |
| --- | --- | --- |
| 文档 | `.pdf`, `.docx`, `.pptx` | PDF 按页；DOCX 按标题/段落及表格；PPTX 按幻灯片 |
| 表格 | `.xlsx`, `.csv`, `.tsv` | 按工作表/表格行分块 |
| 文本与数据 | `.txt`, `.md`, `.markdown`, `.json`, `.yaml`, `.yml` | 段落、标题路径或结构化字段路径 |
| 代码 | `.py`, `.js`, `.ts`, `.tsx`, `.jsx`, `.java`, `.go`, `.rs`, `.c`, `.cpp`, `.cs`, `.sql`, `.sh` 等 | 按行数和字符预算切分 |
| 图片 | `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.bmp`, `.svg` | 读取尺寸/格式；有可用视觉模型时执行 OCR/图像阅读 |
| 视频 | `.mp4`, `.m4v`, `.mov`, `.webm`, `.mkv`, `.avi` | 依次尝试内嵌字幕、视频帧 OCR、可选音频转写 |

默认限制是单文件 100 MB、一次最多 30 个文件、总存储 10 GB，可在 `.env` 调整。扫描 PDF 当前没有本地 OCR；可先转换成图片上传，或后续接入专用 OCR。

## 视频语音识别（可选）

Docker 镜像已安装 `faster-whisper` 和 FFmpeg，但默认不下载语音模型。要在没有字幕时启用音频转写，在 `.env` 设置：

```dotenv
RECOLLO_VIDEO_AUDIO_WHISPER_MODEL=small
RECOLLO_VIDEO_AUDIO_WHISPER_LANGUAGE=auto
RECOLLO_VIDEO_AUDIO_WHISPER_DEVICE=cpu
RECOLLO_VIDEO_AUDIO_WHISPER_COMPUTE_TYPE=int8
```

首次使用模型名称（如 `small`）时需要联网下载，缓存保存在 `data/models/huggingface`。离线环境请预先下载模型，并把 `RECOLLO_VIDEO_AUDIO_WHISPER_MODEL` 指向容器内可见的模型目录；若使用仓库 `data/` 下的模型，容器内路径以 `/app/data/` 开头。

## 本地开发启动

如果不使用完整 Docker 部署，需要自行准备：

- Python 3.12；
- Node.js 22 和 npm；
- PostgreSQL 16；
- FFmpeg/ffprobe（视频解析需要），并确保命令在 `PATH` 中；
- 可选的 Ollama 或云模型 API。

### 1. 配置并启动数据库

```bash
cp .env.example .env
docker compose -f docker/docker-compose.yml up -d postgres
```

默认本地数据库地址已经写入 `.env.example`：

```text
postgresql+psycopg://recollo:recollo@localhost:5432/recollo
```

如果修改了 `POSTGRES_PASSWORD`，也要同步修改 `RECOLLO_DATABASE_URL` 中的密码。对于已经创建的数据卷，改变 `.env` 不会自动修改数据库内部密码；可删除开发数据卷重建，或在 PostgreSQL 内修改用户密码。

### 2. 后端

Linux/macOS：

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

Windows PowerShell：

```powershell
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

如果 PowerShell 禁止执行激活脚本，可以不激活环境，直接使用 `.\.venv\Scripts\python.exe -m pip ...` 和 `.\.venv\Scripts\python.exe -m uvicorn ...`。

### 3. 前端

另开一个终端，在仓库根目录执行：

```bash
npm install
npm run dev --workspace frontend
```

Windows 若 `npm.ps1` 被执行策略阻止，可将上面命令中的 `npm` 换成 `npm.cmd`。

前端默认请求 `http://localhost:8000/api/v1`。需要其他地址时，在启动前设置：

```dotenv
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

### 4. MCP 工程壳（可选）

```bash
npm run build --workspace mcp-server
npm run dev --workspace mcp-server
```

当前 MCP 包只输出 ready 状态，尚未暴露完整的 Recollo 工具，不是 Web 产品运行的必要组件。

## 关键环境变量

完整默认值见 [`.env.example`](.env.example)。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `RECOLLO_DATABASE_URL` | 本地 PostgreSQL | SQLAlchemy 数据库连接串；Docker Compose 内部会覆盖为 `postgres` 服务 |
| `RECOLLO_DOCKER_DATABASE_URL` | 空 | 可选的 Docker 外部数据库连接串；留空时使用 Compose PostgreSQL |
| `RECOLLO_DATA_DIR` | `./data` | 原文件、提取结果、临时文件和调试产物根目录 |
| `RECOLLO_SESSION_SECRET` | 开发占位值 | 会话和模型密钥保护密钥；生产必须更换并固定 |
| `RECOLLO_CORS_ORIGINS` | `http://localhost:5173` | 本地分离式开发允许的前端来源，多个来源用逗号分隔 |
| `RECOLLO_MAX_FILE_SIZE_MB` | `100` | 单文件大小上限 |
| `RECOLLO_MAX_UPLOAD_COUNT` | `30` | 单次上传文件数上限 |
| `RECOLLO_TOTAL_STORAGE_LIMIT_GB` | `10` | 托管上传总空间上限 |
| `RECOLLO_TASK_WORKER_ENABLED` | `true` | 是否启用 API 进程内后台任务 worker |
| `RECOLLO_DEBUG_LLM_IO_ENABLED` | `false` | 是否落盘模型输入输出调试数据；可能包含敏感原文 |
| `RECOLLO_VIDEO_SUBTITLE_MAX_FRAMES` | `12` | 视频字幕 OCR 最多抽帧数 |
| `RECOLLO_VIDEO_AUDIO_WHISPER_MODEL` | 空 | faster-whisper 模型名称或本地模型目录；空表示关闭音频转写 |
| `BACKEND_PORT` | `8000` | Docker 暴露的 API/OpenAPI 端口 |
| `FRONTEND_PORT` | `5173` | Docker 暴露的 Web 端口 |

## 数据持久化、更新与停止

Docker 部署的数据位置：

- PostgreSQL：Docker volume `recollo_postgres_data`；
- 上传文件和解析产物：仓库下的 `data/`；
- Whisper 下载缓存：`data/models/huggingface/`。

停止服务但保留数据：

```bash
docker compose -f docker/docker-compose.yml down
```

拉取新版本并更新：

```bash
git pull --ff-only
docker compose -f docker/docker-compose.yml up -d --build
```

后端容器会在启动时自动执行新增迁移。升级前建议同时备份 PostgreSQL 和 `data/`。

> `docker compose ... down -v` 会删除 PostgreSQL 数据卷。除非明确要清空数据库，不要附加 `-v`。

## 测试与交付检查

后端测试：

```bash
cd backend
pytest
```

前端和 MCP 构建：

```bash
npm run build --workspace frontend
npm run build --workspace mcp-server
```

Compose 配置检查：

```bash
docker compose -f docker/docker-compose.yml config
```

完整镜像验证：

```bash
docker compose -f docker/docker-compose.yml up -d --build
docker compose -f docker/docker-compose.yml ps
```

## 常见问题

### 后端日志出现数据库表不存在

新版 Compose 会自动运行 `alembic upgrade head`。本地开发需在 `backend/` 手动执行该命令，并确认激活的 `.env` 中数据库地址正确。

### Docker 中无法连接宿主机 Ollama

模型 Base URL 不要填 `localhost`；容器里的 `localhost` 指向容器自身。使用 `http://host.docker.internal:11434`，并确认 Ollama允许来自 Docker 网络的连接、目标模型已经下载。

### 文件已上传但问答没有内容

先在 Files/Workspace 查看解析状态。确认扩展名受支持、模型配置已激活且测试成功；图片文字读取需要视觉模型，扫描 PDF 目前不自动 OCR，视频音频转写还需要配置 Whisper 模型。

### 修改数据库密码后容器无法连接

PostgreSQL 初始化变量只在第一次创建数据卷时生效。开发环境可以在确认不需要旧数据后重建 volume；生产环境应在数据库内修改密码，并同步更新连接串。

### 上传返回 413

确认请求经过仓库自带的 Nginx 配置，并检查 `RECOLLO_MAX_FILE_SIZE_MB`。若前面还有云网关或反向代理，也要同步调大其请求体限制。

## 生产部署注意事项

- 修改数据库密码和 `RECOLLO_SESSION_SECRET`，不要提交真实 `.env` 或 API Key。
- 在外层反向代理配置 HTTPS，并设置 `RECOLLO_SESSION_COOKIE_SECURE=true`。
- 根据正式域名配置 CORS 和 Cookie SameSite 策略。
- 限制数据库、API 8000 端口和数据目录的外部访问；公开访问通常只暴露 HTTPS Web 入口。
- 模型调用会把相关文档内容发送到你配置的模型服务。涉及敏感资料时应使用符合组织策略的服务或本地模型。
- `RECOLLO_DEBUG_LLM_IO_ENABLED=true` 会保存模型输入输出，只应在受控调试环境短期开启。
- 当前模型密钥保护机制依赖 `RECOLLO_SESSION_SECRET`，不应替代生产环境的专用密钥管理系统。
- 当前后台 worker 位于 API 进程内，适合单实例原型部署；多实例和大规模生产负载应拆分为独立队列 worker。

## 项目结构

```text
recollo/
├── backend/             FastAPI、领域模块、Alembic 和 pytest
├── frontend/            React/Vite Web 应用
├── mcp-server/          MCP 工程壳
├── docker/              Compose、镜像和 Nginx 配置
├── docs/                产品、架构、API 和设计资料
├── data/                本地运行数据（内容默认不进入 Git）
├── .env.example         配置模板
└── README.md            产品与部署入口
```

更细的设计资料：

- [产品需求](docs/01_PRODUCT_REQUIREMENTS.md)
- [系统架构](docs/02_SYSTEM_ARCHITECTURE.md)
- [技术栈](docs/03_TECH_STACK.md)
- [数据库设计](docs/04_DATABASE_DESIGN.md)
- [业务流程](docs/05_BUSINESS_FLOW.md)
- [API 说明](docs/06_API_SPECIFICATION.md)
- [项目结构](docs/08_PROJECT_STRUCTURE.md)
- [进度记录](docs/99_PROGRESS_LOG.md)

## 当前边界

- 尚未提供完整 MCP 工具服务。
- 没有内置模型，云模型费用和可用性由所配置的服务商负责。
- 扫描 PDF 没有本地 OCR；图片/视频 OCR 依赖已激活模型的视觉能力。
- Compose 配置适合本地或单机部署；高可用、对象存储、独立任务队列和集中式密钥管理需要在生产化阶段补充。

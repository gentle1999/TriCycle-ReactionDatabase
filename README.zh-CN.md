# TriCycle Reaction Database

[English](README.md) | [简体中文](README.zh-CN.md) | [Documentation / 文档](docs/README.md)

TriCycle Reaction Database 是面向量子化学反应路径计算的拓扑优先数据库与 Web 应用。它导入
计算 artifact，保留原始溯源，重建分子图，存储可复用几何构象，并通过 Web UI、REST、
GraphQL 和 MCP 提供反应、结构及计算数据。

项目仍处于 1.0 前的活跃开发阶段。数据库迁移、API 行为和导入策略都有版本与测试；下游集成
应固定发布版本，不应假定未版本化的 `main` 分支稳定。

## 主要能力

- 导入 MolOP 支持的 Gaussian、ORCA 等计算输出，并将原始字节保存到兼容 S3 的 RustFS。
- 持久化每个可恢复 segment 和计算 frame 的 parser、软件、方法、坐标、频率、能量和数组溯源。
- 经 MolGR 按 frame 重建分子图；拓扑来自重建结果，不从文件名或目录推断。
- 去重复用 formula、topology 与 geometry。Geometry 身份包含 topology、坐标、总电荷和
  自旋多重度；一个计算 frame 内的源原子对应关系保持不变。
- 从虚频推断合格的过渡态端点，保留推断证据，并连接到 logical/mapped reaction 路径；不会
  自动指定任何反应类别。
- 查询与浏览反应、mapped reaction、topology、geometry、calculation frame 和 artifact；
  结构查询受输入、候选数、超时与限流预算保护。
- 在浏览器检查三维 Geometry，并下载带电荷/多重度元数据的 Geometry 专属 XYZ 与 SDF。
- 支持项目范围授权、开发身份、生产 OIDC 登录、邀请加入成员和独立 MCP access token。

## 范围

TriCycle 保存和提供计算化学记录。它不是 HPC 调度器、通用反应发现引擎、电子实验记录本或
文献/产率数据库，也不会为了匹配预设反应标签而改变计算产生的化学事实。

## 架构

```text
计算文件
  -> ArtifactFile (PostgreSQL) + 按内容寻址的原始对象 (RustFS)
  -> ParseRevision -> CalculationSegment -> CalculationFrame
  -> MolecularFormula -> MolecularTopology -> Geometry
  -> TS 端点推断 -> LogicalReaction -> MappedReaction -> 路径节点

Vue 3 应用 <-> FastAPI / NexusX <-> PostgreSQL + RDKit cartridge
                                      \-> RustFS（原始 artifact）
```

化学身份轴为 `MolecularFormula -> MolecularTopology -> Geometry`，溯源轴为
`ArtifactFile -> ParseRevision -> CalculationSegment -> CalculationFrame`。它们在 frame
对 Geometry 的绑定处相交，从而同时保留可复用化学事实和观察到这些事实的计算 frame。

## 技术栈

| 层 | 组件 |
| --- | --- |
| 后端 | Python 3.12、FastAPI、SQLModel、SQLAlchemy、Pydantic、Alembic |
| 化学 | MolOP、MolGR、RDKit、RDKit PostgreSQL cartridge、MolAlchemy |
| 存储 | PostgreSQL 18 + RDKit、RustFS S3-compatible object storage |
| 前端 | Vue 3、Vite、Vue Router、TanStack Vue Query、ChemDoodle |
| 查询传输 | REST/OpenAPI、NexusX GraphQL、MCP Streamable HTTP、Voyager |
| 运维 | Docker Compose、Caddy、Prometheus metrics、GitHub Actions |

## 快速开始

### 前置条件

- Python 3.12 和 [uv](https://docs.astral.sh/uv/)
- Node.js 20 或更高版本以及 npm
- Docker Engine 与 Docker Compose，用于本地 PostgreSQL/RDKit、RustFS 和开发 Keycloak

克隆仓库后安装锁定依赖：

```bash
uv sync --python 3.12
npm --prefix frontend ci
```

启动本地基础设施、执行迁移、创建开发组织/项目/用户，并在宿主机上运行支持热更新的 API 和
Vite 前端：

```bash
make dev-stack
```

打开 <http://127.0.0.1:5173/>。Vite 开发服务会将 `/api`、`/health`、`/docs`、`/graphql`
和 `/nexusx/*` 代理到宿主机 `8000` 端口的 API。`Ctrl-C` 只停止 API 和前端；基础设施容器和
数据卷保持运行。

若基础设施已经运行，使用 `make dev`。常用生命周期命令为：

```bash
make infra-up                 # PostgreSQL/RDKit、RustFS、开发 Keycloak
make migrate                  # Alembic upgrade head
make bootstrap-development    # 开发组织、项目和用户
make dev                      # 宿主机 API + Vite 热更新
make infra-down               # 停止本地基础设施
```

### 完整 Compose 栈

如需运行打包的 API、前端和 Caddy，而不是宿主机开发服务：

```bash
cp .env.example .env
make stack-up
curl --insecure https://localhost/health/ready
```

`localhost` 使用 Caddy 的内部开发 CA。生产环境必须使用外部 OIDC、经过 TLS 验证的
PostgreSQL/RustFS endpoint、secret 管理与部署专属品牌配置；不要将开发 `.env` 值直接提升到
生产，请遵循[部署指南](docs/deployment-configuration.md)。

## 使用应用

浏览器 UI 提供项目切换、artifact 上传和重解析状态、反应与 Geometry 目录、结构化筛选、排序、
缓存分页、计算 frame 详情、三维 Geometry 检查和源文件预览。

本地开发中，登录后可通过同一 origin 使用：

| 接口 | 本地路径 | 适用场景 |
| --- | --- | --- |
| Web 应用 | `/` | 交互式目录、上传与检查 |
| OpenAPI | `/docs` | REST API 发现与请求测试 |
| Direct-list GraphQL | `/nexusx/graphql` | 小型只读探索查询 |
| Paginated GraphQL | `/nexusx/paginated-graphql` | 筛选与分页数据访问 |
| MCP | `/nexusx/mcp/` | MCP 客户端访问 |
| Voyager | `/nexusx/voyager/` | 数据模型浏览 |

访客无需登录即可浏览公开项目的反应、构象、计算帧、文件预览和统计。上传、下载、导出和删除仍需登录并具备对应权限。项目管理员或组织管理员可在「项目 → 编辑」中切换「公开项目」。迁移 `0075` 会将已有项目设为公开，归档项目保持不可访问，新项目默认私有。

生产环境使用 OIDC。开发模式也默认匿名，配置 `TRICYCLE_DEVELOPMENT_ACCESS_TOKEN` 后才可使用开发账户登录，详见[认证与授权](docs/development.md#认证与授权)。

## 导出文件和计算帧信息

登录后，具有项目下载权限的用户可以导出 JSONL，每行对应一个文件或一帧。

- 在原始文件或计算帧详情中，点击「导出文件信息」或「导出帧信息」。
- 在原始文件列表勾选文件，可导出文件信息或这些文件的全部可见帧。在文件详情中可勾选部分帧导出。单次最多选 500 条。
- 在「数据导出 → 文件与计算帧信息」按顶部浏览范围批量导出。仅包含有下载权限的项目，按来源分别列出，不套用列表筛选条件。

文件的最新解析记录在 `latest_revision` 中，`segment_protocols` 按计算段排列。帧通过 `artifact_file_id` 关联文件。时间单位为秒，`cpu_time_source` 标记实测或估算。没有频率数据时 `negative_frequency_count` 为空，有频率且没有负频时为 0。原文件和科学数组需单独下载。

## 导入已有文件

浏览器上传队列和本地导入器共用同一 application upload service。CLI 的区别仅在来源：它直接
读取已有路径，而不是接收浏览器临时文件。

```bash
IMPORT_MODE=development \
IMPORT_PROJECT_ID=<project-uuid> \
IMPORT_ROOTS='/data/calculations /data/supplemental' \
IMPORT_STATE_FILE=.tmp/artifact-import.jsonl \
IMPORT_PIPELINE_WINDOW_FILES=64 \
IMPORT_COMMIT_BATCH_FILES=16 \
IMPORT_STREAM_QUEUE_SIZE=64 \
make import-artifacts
```

检查点是 append-only 的，使用源路径、大小、mtime 和 SHA-256 支持断点续跑。没有可恢复
calculation frame 的文件会以 `filtered` artifact 保留；一个文件或 frame 失败不会丢弃已解析的
frame 或不相关文件。

本地导入器只是暂存客户端，不负责解析。它把校验后的字节写入 RustFS，并将 durable queue
item 标记为 `staged`；唯一的 `tricycle-upload-worker` 会持续领取任务，保持共享 MolOP
进程池有工作，并把完成结果交给统一的微批持久化消费者。客户端窗口只负责暂存背压；因此，
单文件本地导入在暂存之后与浏览器、远程 API、MCP 上传走完全相同的后端路径。

导入器刻意分离四种控制：

| 控制 | 默认值 | 作用 |
| --- | ---: | --- |
| `TRICYCLE_MOLOP_BATCH_N_JOBS` | `-1` | 共享 MolOP 进程数；`-1` 使用 worker 可见的全部 CPU 核 |
| `TRICYCLE_UPLOAD_WORKER_PREFETCH_FILES` | `0` | 共享 worker 领取/预取上限；`0` 按 MolOP 进程池自动计算 |
| `IMPORT_PIPELINE_WINDOW_FILES` | `64` | RustFS 暂存候选窗口大小 |
| `IMPORT_COMMIT_BATCH_FILES` | `16` | 已废弃的 CLI 兼容参数；持久化微批由 worker 管理 |
| `IMPORT_STREAM_QUEUE_SIZE` | `64` | 发现/指纹阶段的有界缓冲大小 |

`TRICYCLE_MOLOP_BATCH_N_JOBS=-1` 会使用 worker 容器可见的全部 CPU 核；只有需要为其他负载
预留 CPU 时才设置正整数。worker 会连续补充解析任务，完成结果按 8 个文件或 128 帧组成
持久化微批。应限制 `OMP_NUM_THREADS`、`OPENBLAS_NUM_THREADS` 和 `MKL_NUM_THREADS`（提供的
开发配置均为 `1`），避免嵌套 native thread 过度订阅。

专用部署算力主机可保持 `TRICYCLE_MOLOP_BATCH_N_JOBS=-1`、native thread `1 / 1 / 1`，
若主机还有其他负载再设置正整数。完整调参表以及浏览器/upload-worker 的独立设置见[开发环境：
推荐的导入超参数](docs/development.md#推荐的导入超参数)。

单文件 timeout 以 `TRICYCLE_MOLOP_FILE_PARSE_TIMEOUT_SECONDS` 作为 10 MiB 源文件基准；
更大文件按体积获得比例更高的预算。超时文件独立失败并释放 worker 槽位。导入参数、重解析行为
与生产配置见[开发环境：直接批量导入存量文件](docs/development.md#直接批量导入存量文件)。

## 配置

只有在覆盖开发默认值或运行 Compose 栈时才需要从 `.env.example` 创建 `.env`。前端构建期设置
见 `frontend/.env.example`。重要配置分组包括：

| 分组 | 示例 |
| --- | --- |
| 应用品牌与环境 | `TRICYCLE_ENVIRONMENT`、`TRICYCLE_APP_NAME`、`VITE_APP_NAME` |
| 数据库 | `TRICYCLE_DATABASE_URL`、`TRICYCLE_QUERY_STATEMENT_TIMEOUT_MS` |
| 原始文件存储 | `TRICYCLE_RUSTFS_*` |
| 身份与会话 | `TRICYCLE_AUTH_MODE`、`TRICYCLE_OIDC_*`、`TRICYCLE_SESSION_*` |
| 导入资源 | `TRICYCLE_MOLOP_BATCH_N_JOBS`、`TRICYCLE_MOLOP_FILE_PARSE_TIMEOUT_SECONDS`、`OMP_NUM_THREADS` |
| 查询保护 | `TRICYCLE_*_RATE_LIMIT_*`、`TRICYCLE_STRUCTURE_*` |

生产启动会拒绝 development auth、默认 session secret、不安全 cookie、明文数据服务 endpoint
或未设置的必需 OIDC 配置。完整说明和多主机配置见[部署与配置指南](docs/deployment-configuration.md)。

## 维护命令

可以用以下命令修复旧批量导入流程可能遗漏的反应参与组分与 Geometry 绑定：

```bash
# 只检查预计工作量，不提交数据库改动。
uv run tricycle-reconcile-reaction-geometries --dry-run

# 每批处理 100 个确实缺少绑定的候选反应。
uv run tricycle-reconcile-reaction-geometries --batch-size 100

# 直接检查一个 mapped reaction。
uv run tricycle-reconcile-reaction-geometries \
  --mapped-reaction-id 00000000-0000-7000-8000-000000000000
```

该命令可重复执行，以有界分页读取候选，并为每个反应使用独立事务。化学回填在可替换的
worker 进程中运行；原生库崩溃或超过 `--reaction-timeout-seconds` 时会记录失败并继续扫描。
可通过 `--start-after UUID` 从 UUID 游标恢复扫描，通过 `--scan-all` 检查未被缺失候选查询
选中的反应。对应的 Make 入口是 `make reconcile-reaction-geometries`，可选变量使用 Makefile
中列出的 `RECONCILE_*` 前缀。

## 开发与测试

```bash
make lint
make type
make test
make frontend-check
make frontend-build
```

数据库与对象存储集成测试还需要运行基础设施：

```bash
make infra-up
make migrate
make test-db
make test-storage
make test-infra
```

迁移只通过 Alembic 执行；不要在应用启动时调用 `SQLModel.metadata.create_all()`。更新 MolOP、
MolGR、OpenBabel 或 RDKit 后，重新锁定依赖，并运行 `make check` 与 `make test-db`。

## 仓库布局

```text
src/tricycle_reaction_db/  FastAPI adapter、application service、domain、DB model、ingestion
frontend/                  Vue 3 应用和 Playwright 测试
migrations/                Alembic schema migration
tests/                     Unit、integration、storage 与 contract 测试
docs/                      架构、开发、部署与运维指南
infra/                     Caddy、systemd、监控、Keycloak 与部署资源
scripts/                   验证、benchmark、审计与运维辅助工具
```

## 文档

文档索引提供中文与英文配对版本，并将当前运行契约与带日期的计划/验收记录分开。

- [文档索引 / Documentation index](docs/README.md)
- [开发环境与本地导入](docs/development.md) / [Development environment](docs/en/development.md)
- [部署与配置指南](docs/deployment-configuration.md) / [Deployment and configuration](docs/en/deployment-configuration.md)
- [高性能导入配置指南](docs/performance-tuning.md) / [High-performance import configuration](docs/en/performance-tuning.md)
- [数据模型与存储边界](docs/data-model.md) / [Data model and storage boundaries](docs/en/data-model.md)
- [业务模型](docs/business-model.md) / [Business model](docs/en/business-model.md)
- [生产运维与恢复 Runbook](docs/operations-runbook.md) / [Operations and recovery runbook](docs/en/operations-runbook.md)

## 安全

Artifact 文件可能包含受限的计算细节。生产公开前请保持 RustFS bucket 私有，在可信 edge
终止 TLS，并配置 OIDC 与 Redis-backed rate limit。请私下向维护者报告漏洞；不要在公开 issue
中提交凭据、access token 或原始受限计算文件。

## 贡献

保持改动范围清晰，并添加与风险相称的测试。schema 改动需要 Alembic migration；后端改动应
保持 application service 边界；前端改动应通过 Vue build 与相关 browser test。提交前查看
`git status`，不要纳入 `.env`、对象存储数据、测试输出或本地数据库卷。

## 许可证

除非仓库根目录的 `LICENSE` 另有说明，代码与文档的使用、再分发及贡献均受该许可证约束。

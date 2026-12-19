# Vue 3 前端

使用 Vue 3、TypeScript、Vue Router、TanStack Vue Query 和 Vite。下面的命令从仓库根目录运行。后端启动、示例数据和代理配置见[开发指南](../docs/development.md)。

| 命令 | 用途 |
| --- | --- |
| `make frontend-install` | 按锁文件安装依赖，需要 Node.js 22 或更高版本 |
| `make serve-frontend` | 启动 Vite，默认地址为 `http://127.0.0.1:5173` |
| `npm --prefix frontend run test:unit` | 运行查询参数、缓存范围和上传队列等纯函数测试 |
| `make frontend-check` | 校验配置，执行 Vue 类型检查并构建到 `frontend/dist/` |
| `make frontend-test-e2e` | 使用 Chromium 验证路由、权限、交互和响应式布局 |

首次运行端到端测试前，执行 `npm --prefix frontend exec playwright install chromium`。使用带示例数据的测试 API，在测试终端导出与 API 一致的 `TRICYCLE_DEVELOPMENT_ACCESS_TOKEN`。测试默认启动本地 Vite，也可以通过 `PLAYWRIGHT_BASE_URL` 指向已有的预览服务。开发令牌登录仅用于默认本地地址。

只验证上传流程时，运行 `npm --prefix frontend run test:e2e -- uploadQueue.spec.ts`。[上传测试](e2e/uploadQueue.spec.ts)覆盖文件夹拖放、并发限制、中断恢复、重试和取消。

## 状态从哪里来

- [App.vue](src/App.vue) 提供会话和项目上下文。页面通过 `useSession()` 和 `useProjectContext()` 读取同一份权限与浏览范围。[路由表](src/router.ts) 按需加载页面。路由元数据 `requiresAuth` 和 `projectScoped` 控制访问检查，`catalog` 和 `detail` 决定导航归属与详情链接的资源所有者。
- [目录页面](src/views/ReactionCatalogView.vue)使用 URL 保存已应用的筛选条件、排序和页码。输入中的草稿保留在筛选组件内。修改每页条数时，`useCatalogPagination` 记录用户偏好并回到第一页。
- [usePaginatedQuery](src/composables/usePaginatedQuery.ts) 使用同一组参数生成查询键和请求函数，当前页与预取页共用这套逻辑。[catalogKey](src/catalogCache.ts) 区分单项目与跨项目数据。跨项目预览中的 `project_id` 只指定详情所属项目。写操作完成后，`invalidateCatalogs` 只刷新包含变更项目的目录。
- [api.ts](src/api.ts) 是页面和组合式函数调用的 API 入口。[client/](src/client/) 集中处理请求、CSRF、文件传输与下载。各页面通过组合式函数管理异步请求及清理工作。

## 上传批次

[UploadView.vue](src/views/UploadView.vue) 组合文件选择、队列和历史记录。`useUploadBatch` 管理批次及文件关联，`useUploadTransfer` 管理开始、暂停、重试与取消，`useUploadProgress` 同步服务端解析进度。文件分组、进度计算和重试逻辑位于 [uploads/](src/uploads/)。

切换页面后，已经提交的请求会继续传输。重新打开历史批次时，文件列表按页从服务端读取。刷新浏览器后，如果仍有待上传文件，用户需要重新选择，前端按相对路径和文件大小匹配。重试时以服务端返回的文件状态为准，已恢复并等待解析的文件无需再次传输。

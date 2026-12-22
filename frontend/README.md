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

## 合规页脚

所有字段默认留空。只显示已配置的项目，全部留空时不渲染页脚。配置值会随网页公开，请使用对外公布的信息。

Docker Compose 部署在仓库根目录的 `.env` 中设置，直接运行 Vite 时在 `frontend/.env` 中设置。修改后重新构建并发布前端镜像，开发环境重启 Vite 即可。可复制 [环境变量模板](.env.example) 中的 `VITE_FOOTER_*` 字段。

| 变量 | 显示内容 |
| --- | --- |
| `VITE_FOOTER_OPERATOR` | 主办单位名称，标签随界面语言切换 |
| `VITE_FOOTER_COPYRIGHT` | 完整版权文字，按填写内容显示 |
| `VITE_FOOTER_CONTACT_EMAIL` | 公开联系邮箱，点击可写邮件 |
| `VITE_FOOTER_ICP_NUMBER` | ICP 备案号原文，链接到[工信部备案系统](https://beian.miit.gov.cn/) |
| `VITE_FOOTER_PUBLIC_SECURITY_NUMBER` | 公安备案号原文，取其中的数字生成[公安备案查询链接](https://beian.mps.gov.cn/) |
| `VITE_FOOTER_PUBLIC_SECURITY_ICON_URL` | 公安备案图标的站内路径，仅在配置公安备案号后出现 |
| `VITE_FOOTER_PRIVACY_URL` | 隐私政策链接 |
| `VITE_FOOTER_TERMS_URL` | 使用条款链接 |
| `VITE_FOOTER_LICENSE_URL` | 软件许可链接 |

政策、条款和许可可以使用 `https://`、`http://` 地址或以单个 `/` 开头的站内路径。站内文件需由网站提供，例如将文件放到 `frontend/public/legal/` 后引用 `/legal/privacy.pdf`。页脚不会自动生成政策、图标或备案号。

## 状态从哪里来

- [App.vue](src/App.vue) 提供会话和项目上下文。页面通过 `useSession()` 和 `useProjectContext()` 读取同一份权限与浏览范围。[路由表](src/router.ts) 按需加载页面。路由元数据 `requiresAuth` 和 `projectScoped` 控制访问检查，`catalog` 和 `detail` 决定导航归属与详情链接的资源所有者。
- [目录页面](src/views/ReactionCatalogView.vue)使用 URL 保存已应用的筛选条件、排序和页码。输入中的草稿保留在筛选组件内。修改每页条数时，`useCatalogPagination` 记录用户偏好并回到第一页。
- [usePaginatedQuery](src/composables/usePaginatedQuery.ts) 使用同一组参数生成查询键和请求函数，当前页与预取页共用这套逻辑。[catalogKey](src/catalogCache.ts) 区分单项目与跨项目数据。跨项目预览中的 `project_id` 只指定详情所属项目。写操作完成后，`invalidateCatalogs` 只刷新包含变更项目的目录。
- [api.ts](src/api.ts) 是页面和组合式函数调用的 API 入口。[client/](src/client/) 集中处理请求、CSRF、文件传输与下载。各页面通过组合式函数管理异步请求及清理工作。

## WebGL 资源管理

几何构象、文件帧动画和过渡态虚频动画都通过 [useChem3D](src/chem/useChem3D.ts) 管理。单页最多同时使用 6 个上下文，视口宽度不超过 900 px 时最多使用 4 个。[调度器](src/chem/useWebGLSlot.ts) 优先照顾最上层弹窗、可见视图和最近操作的画布。每个浏览器动画帧最多初始化一个新视图，快速滚出时会取消排队任务。名额不足时可点“启用 3D”切换交互视图。几何构象目录仍使用静态 SVG。

动画离屏或被弹窗遮挡时暂停。离开 320 px 预加载范围后，空闲名额可保留 250 ms，以减少布局切换时的重建。页面隐藏或组件卸载会释放上下文。组件仍在时，重新显示可复用分子数据并恢复旋转方向、当前帧和播放选择。切换数据源或项目会取消旧请求并清空模型。

[渲染适配层](src/chem/chem3DViewer.ts) 使用前向渲染，绘图缓冲区像素比最高为 2，单画布最多约 100 万像素。当前视图不使用阴影、环境光遮蔽和轮廓后处理。启用这些效果或升级 ChemDoodle 时，需复核 `ForwardCanvas` 的场景初始化和 `labelMesh` 清理。

调试时查看元素的 `data-webgl-state` 和 `data-webgl-recovery-count`。正常回收不会增加丢失计数。连续故障时自动重试 3 次，间隔依次为 200、400、800 ms，之后可手动重试。使用开发测试 API 和示例数据运行以下回归测试，覆盖上下文数量、恢复后的像素和 WebGL 错误、播放状态及高分屏缩放。

```bash
npm --prefix frontend run test:e2e -- -g 'WebGL|3D buffers|TS frame detail|expanded artifact|reaction cards render'
```

## 上传批次

[UploadView.vue](src/views/UploadView.vue) 组合文件选择、队列和历史记录。`useUploadBatch` 管理批次及文件关联，`useUploadTransfer` 管理开始、暂停、重试与取消，`useUploadProgress` 同步服务端解析进度。文件分组、进度计算和重试逻辑位于 [uploads/](src/uploads/)。

切换页面后，已经提交的请求会继续传输。重新打开历史批次时，文件列表按页从服务端读取。刷新浏览器后，如果仍有待上传文件，用户需要重新选择，前端按相对路径和文件大小匹配。重试时以服务端返回的文件状态为准，已恢复并等待解析的文件无需再次传输。

# 数据模型与存储边界

> 当前实现契约。英文版见 [English](en/data-model.md)。带日期的设计和验收记录在
> `refactor-plan.md`、`technical-roadmap.md` 等文件中；它们是历史证据，不应代替本文。

## 领域轴

```text
原始事实
RustFS object -> ArtifactFile -> ParseRevision -> CalculationSegment -> CalculationFrame
                                      |                                  |
                                      `-> ArtifactIngestion               `-> Geometry

化学身份
MolecularFormula -> MolecularTopology -> Geometry
                         |                 `-> MolecularTopologyDerivation
                         `-> MolecularTopologyAbstraction
                              specific_topology -> general_topology

反应路径
TransitionStateInference -> LogicalReaction -> MappedReaction -> Node -> NodeGeometry -> Geometry

逻辑组分与具体化
LogicalReactionParticipant -> LogicalParticipantConcreteTopology -> concrete MolecularTopology
MappedReactionParticipant -> concrete MolecularTopology
```

`ArtifactFile`、`ParseRevision` 和 `CalculationFrame` 是文件及解析溯源，不是化学或反应
身份。`MolecularFormula -> MolecularTopology -> Geometry` 是可复用的化学事实；二者在
CalculationFrame 对 Geometry 的绑定处相遇。组织、项目、成员和外部身份独立组成访问控制轴。

ArtifactFile.notes 是项目管理元数据，用于记录原始文件内容之外的实验批次、来源说明或
后续处理信息；它不参与 RustFS 对象内容哈希，也不会被重解析覆盖。MolOP 0.2.18 的
统一 `comments` 容器则作为解析事实保存：文件级容器位于 `ParseRevision.comments`，帧级
容器位于 `CalculationFrame.comments`，均保留有序的 `items` 及每项的文本、语义类型、来源
格式、原始拼写和格式扩展 metadata。两者都是解析修订的只读结果，不与用户可编辑的
`ArtifactFile.notes` 混用；重解析会用新 revision 的容器替换旧解析结果。

## Formula、Topology 和 Geometry

`MolecularFormula` 仅描述元素与同位素组成。权威范围检索数据是按原子序数排列的
`element_count_vector`；常见精确组成还投影为 GIN 索引的 `element_count_tokens`。电荷、
自由基、键和立体化学属于 topology，不属于 formula。

`MolecularTopology` 保存 MolGR 重建出的分子图、形式电荷、自由基电子数、片段数、立体
状态和图哈希。对 MolGR 产出的可信图，数据库只清理临时属性、初始化 RDKit ring info，并
保留 MolGR 给出的原子顺序和电子标记；**不**再执行 `SanitizeMol`、补氢、自由基推断或
规范原子重排。这样不会改变量化计算坐标的原子对应关系。`suspicious_fallback` 仍会入库并
带有相应 provenance，但不能作为 TS 前后体端点。

`canonical_isomeric_smiles` 是为 API 兼容保留的字段名，实际存储的是 MolGR 图的显式氢
isomeric SMILES；它不是骨架 SMILES，也不是另一个隐式氢表示。无法生成 SMILES 的图仍可
以二进制 Mol 与 `graph_hash` 保存、展示并参加适用的结构检索。`graph_hash` 的输入是版本化
图序列化，包含元素、同位素、键、形式电荷、自由基、立体信息和显式氢；它不以文件名、
目录或坐标为身份依据。`MolecularTopologyDerivation` 记录 MolOP/MolGR 版本、配置和重建
证据，因此重建过程与图身份可独立审计。

`Geometry` 是同一 topology 下的 E(3)-不变坐标等价类。它保存一个展示用 RDKit 3D Mol、
保真内部坐标矩阵及其检索投影。几何身份由 topology、版本化内部坐标和**总电荷、总自旋
多重度**共同决定：坐标完全相同但 charge 或 multiplicity 不同，必须是两个 Geometry。
CalculationFrame 保留源 Cartesian 坐标、打印精度、source-to-geometry permutation 和刚体
变换；振动、梯度和 Hessian 始终解释为该帧源原子顺序下的数组。XYZ 下载在 comment 行写出
Geometry 的全局电荷和多重度。

分子拓扑卡片的几何结构总数（`geometry_count`）按可见的 Geometry 去重。
其中有热力学数据的几何计入 `thermodynamic_geometry_count`。构象数（`conformer_count`）
还要求至少有一份非空频谱，且所有可见非空频谱的虚频数一致。绑定到 TS 节点时须恰有
1 个虚频，其他情况须有 0 个虚频。仅有反应物或产物绑定不算 TS。

Geometry 匹配限定在同一项目、拓扑、规范化版本、总电荷和自旋多重度内。v5 按坐标打印精度
筛选内坐标。若二面角任一平面的键角距 0° 或 180° 不足 30°，则按两个平面中较小的
正弦值加权周期角差。共线时忽略未定义的扭转角，距离和键角仍须匹配。

对于不同哈希的候选，按拓扑原子顺序做平移和正旋转对齐。坐标分量的均方根误差不得
超过精度容差，最大绝对误差不得超过该容差的 2.2 倍。通过校验后优先使用具有非空频率
数据的几何，即使另一候选的哈希完全相同。同优先级按精确哈希、均方根误差、最大误差
和几何 ID 确定归属。此过程保留源坐标、拓扑、立体化学和原子映射。

### 立体拓扑抽象与具体成员

分子拓扑有两种语义，但都保存为独立的 `MolecularTopology` 行：

- **严格具体拓扑（concrete topology）**：由 MolGR 从实际计算端点重建，保留该三维构型
  能够证明的原子、键、显式氢、电子标记和立体标记；它是 Geometry 和严格
  `MappedReaction` 的事实源。
- **逻辑抽象拓扑（general/logical topology）**：只在某一条已确定的抽象需求出现时，从
  严格拓扑复制并选择性清除指定 stereo feature；它用于 LogicalReaction 检索，不承载
  计算坐标，也不能反过来覆盖严格拓扑。

严格拓扑到抽象拓扑的关系保存在 `MolecularTopologyAbstraction` 中，方向固定为：

```text
specific concrete topology -> general abstract topology
```

一条边必须满足以下条件：候选拓扑具有相同的元素/同位素组成、原子数、形式电荷和连接图；
抽象端保留的原子/键立体约束必须被具体端满足；具体端至少比抽象端多一个已指定的原子或
键立体特征。写入时使用立体感知的图匹配，拒绝自环和会形成回边的环。边同时记录
abstraction policy、匹配 schema、原子对应和被抽象的 feature，便于审计和按版本重算。

`molecular_topology.is_stereo_abstraction_upstream` 是“允许作为抽象上游”的显式能力标记。
它不能由 `unknown`、`unassigned`、`ambiguous` 或普通解析失败状态推断；只有由受审查的
抽象投影产生的拓扑才可以设置为 true。找不到已标记且匹配的上游时，有效上游退化为自身，
但不写入自边。

该关系是延迟物化的 DAG，而不是构型生成器：

- 创建严格拓扑时，只检索当前已经存在且被标记的同组成上游并注册匹配边；
- 创建抽象拓扑时，反向检查已经存在的具体下游并补建边；
- 从抽象节点检索具体成员时，沿 `general_topology -> specific_topology` 反向遍历已有边；
- 不枚举理论上所有 stereo feature 的幂集，也不创建未被请求的假想构型。

保留源原子顺序的解析把关系发现延迟到行已刷新的协调步骤。具体化扩展先补建已存在
严格拓扑到抽象根的经验证关系，再读取本次最新的具体成员；前体先导入时缓存的空结果
不能遮蔽后创建的反应。旧拓扑遍历若存在立体原子对应可证明的等价序列化，只作为一个
扩展候选，优先使用已有 Geometry 的记录，不修改源拓扑、坐标或 atom-map 数组。

普通导入、源原子顺序导入和旧批量导入标记均使用同一逻辑抽象身份；导入模式只影响
原子映射权威性及协调时机，不能另建以严格构型为逻辑身份的重复反应。

因此一个含两个独立立体中心的分子可以形成菱形 DAG：两中心具体拓扑分别连接到“只明确
中心 A”和“只明确中心 B”，再连接到“不明确中心”的共同抽象节点。同一具体拓扑可以有
多个抽象上游，同一抽象拓扑也可以汇聚多个具体下游。

抽象投影只清除规则明确选中的 feature。清除 E/Z 时，同时移除 RDKit 用来书写该 E/Z 的
相邻单键方向；与规则无关的 E/Z、R/S 和其他立体信息必须保留。不能使用全局
`useChirality=False` 或“只要是 N 就清除全部 stereo”来代替选择性投影。

当前化学规则是代码拥有的版本化配置，位于
`src/tricycle_reaction_db/core/chemistry_config.py`：

| 配置 | 当前版本/值 | 语义 |
| --- | --- | --- |
| `CALCULATION_PROTOCOL_VERSION` | `calculation-protocol-v3` | 计算协议身份；大小写无关地统一 functional、basis_set 与 dispersion_model |
| `FORMULA_COMPOSITION_VERSION` | `formula-composition-v1` | 分子式/同位素组成身份 |
| `TOPOLOGY_IDENTITY_VERSION` | `topology-identity-v1` | 严格分子图身份 |
| `TOPOLOGY_SOURCE_ORDER_STEREO_IDENTITY_VERSION` | `topology-source-order-stereo-identity-v1` | 源原子顺序与立体身份 |
| `TOPOLOGY_DERIVATION_VERSION` | `topology-derivation-v1` | 拓扑重建证据版本 |
| `GEOMETRY_CANONICALIZATION_VERSION` | `geometry-internal-coordinates-v1` | Geometry 内坐标身份 |
| `STEREO_ABSTRACTION_POLICY_VERSION` | `topology-stereo-abstraction-v1` | DAG 边和抽象投影策略 |
| `STEREO_ABSTRACTION_MATCH_SCHEMA_VERSION` | `topology-stereo-abstraction-match-v1` | 抽象匹配证据格式 |
| `INVERSION_STEREO_PROJECTION_POLICY_VERSION` | `reaction-inversion-stereo-projection-v5` | 反应级双侧 inversion 投影 |
| `LOGICAL_PARTICIPANT_CONCRETE_MATCH_POLICY_VERSION` | `logical-participant-concrete-match-v1` | 逻辑组分到具体拓扑匹配 |
| `GEOMETRY_MATCH_POLICY_VERSION` | `geometry-internal-coordinate-match-v5` | Geometry 匹配策略 |
| `REACTION_GEOMETRY_LINK_METHOD` | `topology-identity` | 反应 Geometry 联系方法 |
| `REACTION_GEOMETRY_LINK_POLICY_VERSION` | `reaction-geometry-link-v1` | 反应 Geometry 联系策略 |
| `GEOMETRY_ENERGY_POLICY_VERSION` | `geometry-energy-view-v1` | Geometry 能量派生视图 |
| `MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION` | `mapped-reaction-thermodynamics-v1` | mapped reaction 热力学派生策略 |

当前登记的可翻转规则有三组原子 SMARTS：`[#8,#16,#34;X3;v3;+1]`、
`[#7,#15,#33;X3;v3;+0]` 和 `[#9,#17,#35,#53;X3;v3;+2]`。这是原子规则，不是键规则；
规则匹配到原子后，再检查该原子所在的相邻键及其 stereo reference atom，从而找到受该中心
影响的 C=N E/Z 或其他邻接 stereo feature。新增或调整可翻转中心必须增加经过审查的规则
和版本，不能通过环境变量静默改变持久化化学身份。

## 项目身份与导入清单

项目的 `slug` 是组织内稳定的 canonical slug，`name` 是展示名称；新建项目同时记录
认证用户作为 `owner_user_id` 和 `created_by_user_id`。`data_source`、`model_checkpoint`
和 `calculation_protocol` 保存创建时确认的来源、模型/checkpoint 与计算协议 JSON。
历史项目允许这些身份字段暂为空，并由迁移或下一次显式管理操作补齐；这些字段不能由
文件名或导入 worker 推断。

归档导入必须先形成 `ArtifactManifest`。每个条目固定保存 `archive_sha256`、归档相对路径、
受控 staging 路径、文件 SHA-256、大小、媒体类型、Gaussian 标记和选择状态。注册与启动前
都会重新检查普通文件、路径 containment、链数和 SHA-256；只有 `selected` 条目进入导入，
其他条目仍作为 filtered/rejected 记录保留。staging 路径是部署位置，不属于 manifest 身份
摘要，因此移动 staging 根目录不会制造重复任务。

数据库中的 `UploadBatch` 是 canonical `ImportJob`，`UploadBatchItem` 是 `ImportJobItem`；
项目、归档、相对路径和文件 SHA-256 共同形成稳定 item 身份。MCP 只注册、启动、暂停、恢复、
取消、重试和查询任务，不接收 tar 字节或任意服务器路径；文件字节仍由受控 staging worker
读取。任务和条目状态、错误代码、artifact/revision 引用以及审计事件都持久化在数据库中。

## 导入与解析状态

浏览器上传、批量上传、显式 reparse 和本地 `tricycle-import-artifacts` CLI 共用同一个
application upload service；CLI 只把本地路径作为字节来源。所有入口都先建立 durable
batch/item，并把核验后的原始对象暂存到 RustFS；计算 ingestion 保持 `pending`，条目进入
`staged`。独立的 `tricycle-upload-worker` 连续小页领取 staged 项，使用由
`TRICYCLE_UPLOAD_WORKER_PREFETCH_FILES` 控制的有界预取，并调用共享 MolOP 进程池和统一持久化
路径。它不会再次上传对象，也不会为每个请求/会话新增解析器。MolOP 不在 HTTP 请求或浏览器
生命周期内运行，因此刷新页面、切换路由、API 重启或 worker 重启都不会丢失已经 staged 的文件。
对象和内容哈希不可原地覆盖。成功 reparse 会在
解析前删除该 Artifact 的全部旧 ParseRevision、segment、frame、推断及相关派生绑定，再从
空白状态建立新的物化结果；失败时保留 RustFS 原始对象并将 ingestion 标记为 `failed`，不
恢复旧解析结果。

文件级 ingestion 在 RustFS 暂存完成后保持 `pending`，表示等待 worker；worker 从 staged
条目领取对象并开始 MolOP/帧处理时切换为 `processing`。处理租约由 worker 心跳续期；租约
过期会回收为 `pending`，因此前端不会把等待队列误报为正在解析。

上传批次条目状态的唯一流转为：

```text
queued -> uploading -> staged -> processing -> succeeded
                                      \-> failed
```

`queued` 只表示 manifest 已登记，浏览器尚未把文件字节交给服务端；这类文件在浏览器刷新
后必须重新选择，服务端不可能凭空取得本地文件。`UploadBatchItem.content_sha256` 在进入
`uploading` 时由服务端计算并持久化。若进程恰好在 RustFS 写成功、条目关联提交前崩溃，
worker 的 `recover_stale` 会按项目、文件大小、artifact kind 和该哈希找回可用对象并恢复
为 `staged`，避免产生“对象已存在但队列卡住”的孤立状态。worker 领取使用数据库行锁、
`SKIP LOCKED` 和带过期时间的 lease；心跳只延长当前 lease，过期结果不能覆盖新的领取者。

批次上的 `uploading_count`、`staged_count`、`processing_count` 与三个终态计数共同构成
进度，不再用一个“请求仍在处理”的计数猜测解析进度。前端按批次 `updated_at` 增量同步
条目状态，避免一个条目在两次轮询之间跨越多个状态而永久停留在旧状态。

一次解析创建一个 `ParseRevision`，尽可能保留所有可恢复 segment 和 frame。单个帧的
归一化/持久化错误不会丢弃同一文件中已成功的帧；文件没有可恢复计算帧时，Artifact 仍保存，
但 ingestion 标记为 `filtered`，而不是 `succeeded`。`ArtifactIngestion` 的可见状态为
`pending`、`processing`、`succeeded`、`partial`、`filtered` 或 `failed`，前端据此区分等待解析、正在解析、部分成功、
无计算帧与真正失败。显式 reparse 先删除该 Artifact 的全部旧 revision、segment、frame 和
推断结果，再创建新的 revision；因此同一帧不会同时有两种口径。解析或持久化失败时，旧结果
不会被恢复，文件保持 `failed`，等待下一次从 RustFS 重新领取。

`ParseRevision.running_time_seconds` 保存 MolOP 报告的文件级计算用时；
`CalculationFrame.running_time_seconds` 保存逐帧用时。两者语义不同，文件级用时不能用逐帧用时
求和替代。

本地导入是 RustFS 暂存候选队列：`IMPORT_PIPELINE_WINDOW_FILES` 决定暂存预取窗口；CLI
不运行 MolOP。worker 内的 `TRICYCLE_MOLOP_BATCH_N_JOBS` 决定共享进程池的进程数，`-1` 使用
worker 可见的全部 CPU 核；
`IMPORT_COMMIT_BATCH_FILES` 仅作为旧 CLI 参数保留，最终解析提交由 worker 管理。保持
`OMP_NUM_THREADS`、`OPENBLAS_NUM_THREADS` 和 `MKL_NUM_THREADS` 有界，避免共享池中的
native thread 过量。计算输出导入会在暂存前排除明确的 JSON/CSV/结构等旁车文件；身份预约
和暂存都使用有界事务，单个文件的 RustFS 错误不会影响其他文件。

具体的低资源与吞吐优先起始值见[文件导入超参数推荐](development.md#推荐的导入超参数)。

## TS 前后体推断和反应

### TS 端点是三维事实源

全部 frame 都会正常入库。只要 Frame 属于 TS 或 `suspicious_fallback`，系统就会请求 MolOP
沿虚频正、负方向生成候选端点，并保存 `TransitionStateInference` 证据。Frame 本身为
`suspicious_fallback` 仍会尝试推断；任一端点为 `suspicious_fallback` 时，该 inference 拒绝
生成反应。基准坐标、虚频模式和正负位移使用同一源原子顺序，因此端点推断不通过图同构找回
原子对应，也不做规范原子重排。

端点的整体 charge 和 multiplicity 继承 TS；多片段图的形式电荷和自由基电子数从实际原子
标记求和。三维端点按以下顺序形成严格反应事实：

```text
TS frame + imaginary mode
  -> positive/negative displaced 3D endpoints
  -> MolGR endpoint graph with source atom order
  -> strict concrete MolecularTopology and Geometry
  -> exact atom maps from source correspondence
  -> strict MappedReaction and mapped_reaction_smiles
```

`mapped_reaction_smiles` 是严格端点三维图的带 atom map、显式氢和 isomeric stereo 的序列化
投影；它不是拓扑或 Geometry 的来源。不能先从普通 SMILES 投影立体构型，再用该 SMILES
覆盖三维事实。端点的 topology、charge、multiplicity、位移比例和源坐标哈希都属于可审计的
推断证据。前体与后体的图不同是正常结果，不要求两边显式氢 SMILES、去自由基 SMILES 或
graph hash 相等。

前体/后体只是存储顺序约定，不是 inversion 规则的化学方向。虚频正负号本身也不决定化学
方向；方向规则和所有拒绝原因必须保留在 inference evidence 中。

### 已核验的双向 IRC

没有登记 IRC 证据的文件继续按虚频振型推断。对已独立核验的双向 IRC，受信任的入库程序
可用 `verified_irc.register_verified_irc` 登记。登记时需要原始解析结果、同一项目的
辅助 ZIP 文件及其内容、两条轨迹在归档内的路径和摘要、按 TS 源原子顺序对齐的首步和
端点坐标，以及核验过的带映射立体反应。审核者须先确认两条轨迹从同一个 TS 出发并正常
结束。函数会校验归档和两份独立轨迹的 SHA-256。文件名、标题或上传元数据不能触发登记。

登记结果按源文件内帧号保存在 `ArtifactIngestion.verified_irc_evidence`。清理旧解析版本、
重试和重置解析元数据均保留此字段。重新解析和离线重建会检查项目、文件 ID、内容摘要、
附件可用性、TS 坐标、原子顺序、电荷、多重度及唯一虚频的模式和方向。两侧首步和端点
都必须符合方向约定，MolGR 重建的两端立体图必须与审核记录完整匹配。校验失败时保留
登记记录并报告错误，禁止用振型结果补齐其中一侧或覆盖该对端点。

跨项目缓存只保存原始解析结果。写入项目时才在独立副本上恢复已核验的端点。
`TransitionStateInference.inference_settings.endpoint_selection` 为 `verified_irc`，
端点来源中记录证据文件、轨迹摘要、点号和投影。其他帧仍使用各自的推断结果。

### 严格反应、逻辑反应和可翻转中心

`MappedReaction` 表示一条严格的具体反应：每个参与物都有 concrete topology、完整 atom
mapping 和由这些严格拓扑序列化得到的 mapped reaction text。`LogicalReaction` 是其检索
抽象，使用抽象 topology 参与物，不应被当作具体 Geometry 或具体构型。一个
`LogicalReaction` 可以包含多条构型不同的 `MappedReaction`。

逻辑投影只对完整严格 mapping 的反应组件执行，并对两侧对偶处理：

```text
strict mapped endpoints
  -> inspect inversion-labile atoms on both sides
  -> collect their authoritative atom-map numbers
  -> propagate the same map set to both endpoints
  -> clear only stereo features dependent on those atom maps
  -> persist/reuse logical topology and abstraction DAG edges
  -> create/reuse LogicalReaction
```

上述三组 SMARTS 不适用于桥头原子或亚砜硫。无论写作 `S=O` 还是 `[S+][O-]`，即使另一端的同一原子符合可翻转规则，当前端的亚砜硫和桥头构型仍须保留。
对三条路径可区分且呈锥形的三价桥头氮，普通计算帧和 TS 位移端点都按各自的三维坐标确定构型，可信的 MolGR 帧也执行此步骤。匹配可翻转原子后
检查其相邻键、相邻原子和 double-bond stereo reference atom。这样，后体或 TS 中符合规则
的三价原子可以提供 labile atom map，即使前体中的对应原子处于另一种价态，也能清除该 map
依赖的邻接 E/Z。规则同时覆盖前体和后体，不能只按“前体”或“后体”单向判断。

投影时只清除命中的原子手性、相关双键 E/Z 及其书写所需的相邻单键方向；不相关的 E/Z、
R/S、键连接、显式氢、形式电荷和自由基标记全部保留。没有完整 mapping 时不能跨端点传播
规则，也不能伪造一条严格 `MappedReaction`。

### LogicalReaction 与 concrete topology 的双向归属

`LogicalReactionParticipant.topology_id` 保存抽象查询拓扑，
`MappedReactionParticipant.concrete_topology_id` 保存严格具体拓扑。二者通过
`LogicalParticipantConcreteTopology` 独立连接：

```text
LogicalReaction
  -> LogicalReactionParticipant (abstract topology)
      -> LogicalParticipantConcreteTopology
          -> concrete MolecularTopology

MappedReaction
  -> MappedReactionParticipant
      -> concrete MolecularTopology
```

具体成员匹配的候选先按 formula、原子数和形式电荷过滤，再以抽象 topology 作为 query、
具体 topology 作为 target 执行立体感知的分子图匹配。最终关系不是由 topology hash 相等
决定；hash 只能作候选索引。匹配必须保持相同连接图和抽象端的所有剩余立体约束，不能把
不同 fragment、不同电子状态或不同组成当作同一成员。

该成员关系可以在没有完整 reaction mapping 时独立建立，记录 match policy、schema、候选
数量、原子对应和可重算的审计 metadata；它不因此伪造 `MappedReaction`。如果存在多个合法
图匹配，必须保留全部候选，交由反应级 mapping、side 和 occurrence 约束消歧，不能任意取
第一个。

归属必须支持两个创建方向：

1. **先有具体拓扑，后有逻辑反应：** 创建逻辑参与物时，反向遍历当前 DAG 中已经物化的
   具体下游，建立所有匹配的 concrete membership；不展开理论上不存在的构型。
2. **先有逻辑反应，后有具体拓扑：** 新拓扑创建时检索现有逻辑参与物，按同一图匹配建立
   membership；若该 LogicalReaction 下已有完整 mapped reaction template，再补建新的严格
   mapped reaction，否则只保留 concrete membership。

### 新具体构型的 mapping 转移

所有 mapping 归一化和转移都必须通过 canonical 表示组合原子顺序置换，禁止子图匹配，
也不允许以其作为 fallback。Canonical 对应须通过完整图和立体约束验证，不能验证则拒绝
关联；单个对称映射见证不代表穷举了全部候选。

新具体拓扑不需要自己携带一套新的 atom-map 文本。只要它属于某个逻辑参与物，且同一逻辑
反应下存在完整严格 mapping，就通过两次图匹配转移：

```text
source concrete atom
  -> abstract topology temporary atom index
  -> target concrete atom
```

实现上由已有 mapped reaction 提供唯一的源 atom-map 标签；源 concrete topology 和目标
concrete topology 都必须匹配同一个抽象 topology，再组合两条对应关系，得到目标 topology
的完整 atom maps。目标 SMILES 只在 mapping 完成后从目标三维拓扑序列化，绝不作为 mapping
来源。

对称原子采用 canonical 遍历选定的代表对应。组合后的对应必须保留完整反应两侧的图；
若无法验证则拒绝转移，不搜索其他子图嵌入。成功转移后，用目标 strict mapped SMILES
计算 `mapping_hash`，并在同一
`LogicalReaction` 下按 `(logical_reaction_id, mapping_hash)` 做严格文本幂等；相同 canonical
mapped text 不允许重复形成两条 mapped reaction。

自动扩展首先复用各参与物槽位的具体立体拓扑相同、且完整连接图原子对应相同的已有
mapping，避免为已表示的构型继续生成不同的原子—立体中心对应。直接 TS 导入仍采用
严格 mapped identity：具有独立计算来源的不同对应继续保留。清理仅允许移除没有任何
TS inference 引用的冗余派生项，并将已验证的几何证据保留在存续 mapping 上。

由 template 派生的 mapped reaction 只能在同一项目内共享源 mapped reaction 已有的 TS/端点
证据和 Geometry 联系，同时保留自己的 mapped reaction、participant 和 node 记录。跨项目时
必须从获得授权的 `ArtifactFile` 重新物化本项目的派生行；TS、端点、Geometry 和 reaction
关系不得跨项目连接，也不会复制或伪造新的计算事实。

每个 TS Geometry 必须用自己的同一计算帧的两个位移端点独立重建目标映射反应。
先用同一组原子映射严格核验源反应的前体和后体，再按完整原子对应比较目标反应。
仅在共享 TS 时允许上述非桥头可翻转规则覆盖的立体差异，例如另一端非桥头三价氮所控制的
C=N 构型。桥头氮、其他稳定立体中心、同位素和跨侧原子对应必须一致。具体反应及其
前后体几何仍保留各自的严格构型。只匹配一侧、
缺少端点或仅有同一逻辑反应的已验证关联时，均不得复制 TS。参与物拓扑未改变的端点
Geometry 仍可复用。单文件、批量导入和回填均执行此约束。

旧数据可用 `scripts/audit_mapped_reaction_atom_mappings.py` 只读核验。旧版丢失的桥头氮构型
需要从原始计算重新推断并重建映射反应。仅更新 SMILES 或关联策略版本无法补全这些证据。

### Geometry 与反应的双向绑定

Geometry 必须绑定 concrete topology，满足：

```text
Geometry.topology_id == MappedReactionParticipant.concrete_topology_id
```

`MappedReactionNode` 描述反应路径状态，`MappedReactionNodeGeometry` 将节点接到实际
Geometry，`MappedReactionNodeGeometryMapping` 保存 Geometry atom order 与 mapped reaction
atom maps 的对应及验证证据。创建 mapped reaction 时会回溯已有 concrete Geometry、热力学
和无虚频计算帧；创建 Geometry 时也会反向检索已经存在的 mapped reaction participant，补建
节点和 Geometry 联系。逻辑抽象 topology 本身没有三维构象，不能直接充当 Geometry 证据。

### Reaction 身份和校验边界

`LogicalReaction` 以两侧抽象 topology multiset、side/participant 顺序和化学电子标记去重；
它不依赖文件名、目录、坐标、Geometry 或反应名称。`MappedReaction` 以 canonical strict
mapped reaction text 的 `mapping_hash` 作为文本身份，并要求 reaction 两侧原子映射守恒、
参与物数量/角色/计量与逻辑参与物一致。

映射持久化阶段的校验只确认：序列化文本与已经确定的 concrete topology 和 atom maps 一致、
RDKit 表示可解析、canonical text 与 `mapping_hash` 一致、两侧 mapping 覆盖一致。校验不能
重新推断、修正或改写三维来源已经确定的 E/Z、R/S、显式氢或原子对应；发现不一致应拒绝
持久化并保留错误证据，而不是静默改变标记。

系统不会根据三维推断自动赋予“环加成”或其他反应类别。反应和 TS 检索在需要具体构型时按
`MappedReaction` 行进行，再按 `LogicalReaction` 分组展示。

## 查询、可见性和派生值

除不可变 `ArtifactFile` 外，所有 Frame、Geometry、Topology、Reaction、Inference、Formula
和热力学查询都必须同时带显式 `project_id`，并用当前认证用户在该项目上的权限缩小结果集；
缺少项目范围或无权访问时 fail closed（API 返回范围错误，服务查询返回空结果/无对象）。
查询中的用户范围来自当前认证主体，而不是客户端传入的 user id。相同内容 hash、图 hash
或 reaction hash 不能使派生行跨用户/项目复用。无法唯一归属的历史派生行进入隔离台账，
不返回给普通项目查询。唯一例外是原始 `ArtifactFile`：它可以作为 RustFS 对象缓存由多个
项目引用，但引用行仍按 project_id 过滤，且公共读取不带出解析、状态或其他派生元数据。
大规模 Geometry 列表先使用项目几何目录和元素组成等低成本谓词缩小候选，再执行结构、频率
或热化学条件；分页使用确定性排序与页缓存。列表 API 支持明确的排序字段和方向，前端在
请求期间显示查询状态并预取相邻页。

RDKit binary Mol、reaction 和 fingerprint 是查询投影，不替代权威 graph/geometry identity。
`GeometryEnergyView` 与反应热力学 profile 是版本化派生读模型，选择来源 Frame/Protocol 并
标记 `selected`、`missing` 或 `ambiguous`；不会改写原始计算结果。

映射反应详情中的 Gibbs 自由能图按计算方案分别绘制。只有同一方案内前体、TS、产物
的自由能均可用时才形成一条曲线。每条曲线以各自前体为零点，标明计算级别、温度和压力。
默认对比所有完整方案，也可单独查看。没有完整方案时，旧数据可显示单条完整反应边的
节点能量，并明确标出来源。

刷新热力学前，如果参与物仍引用没有计算帧的旧具体拓扑，而同一逻辑槽位中存在有计算帧
的严格等价拓扑，会通过 canonical 原子顺序转换更新参与物引用及 atom maps。必须保留原有
mapped stereo graph；不能把不同立体异构体当作替代来源。已有计算帧的参与物、原始几何、
计算帧和 TS 位移端点记录保持不动。几何映射校验始终使用 Geometry 自身的原子顺序。

独立 profile worker 按 ID 分页循环核查全部映射反应，不依赖刷新队列非空。对于未入队的
反应，若存在上述 canonical 验证通过的旧引用、未物化的 generation 或过期策略版本，
巡检会补入持久化刷新任务；引用、atom maps 和 profile 在实际刷新事务中一起更新。
已有任务沿用租约和重试机制。来源不完整导致的空能量不会单独触发重复刷新。

每个热力学 profile 的 `*_running_time_seconds` 字段记录前体、过渡态、后体和全路径的
文件级 CPU 秒数。以该行电子能级别和热化学级别的并集确定所需计算，按与能量选源一致的
方法、基组、色散和溶剂等协议字段匹配。热化学假设本身不增加计算文件。Gaussian 优化和
频率计算的原生级别只计入该级别的文件。使用 ORCA 单点校正时，还要加上 ORCA 单点文件。

各阶段只统计该映射反应通过 `MappedReactionNodeGeometry` 实际绑定的全部构象所关联的
计算文件，包括非主构象和未入选最低能量的构象。文件归属由绑定节点的角色确定。仅有拓扑
匹配或推断记录不会计入。例如，过渡态优化的中间帧即使与后体拓扑相同，也不会因此产生
后体用时。没有匹配文件的阶段留空，不影响其他阶段的合计。
每个阶段及全路径分别按 `ArtifactFile` 去重，读取匹配来源中最新修订的
`ParseRevision.cpu_time_seconds`。文件 CPU 时间缺失时，相应阶段及全路径保留空值。
不累加帧时间，也不用墙钟时间补缺。CSV 导出按同一规则实时计算并除以 3600，输出
`reactants_cpu_time_hours`、`transition_state_cpu_time_hours`、
`products_cpu_time_hours`、`total_cpu_time_hours`。

导出还提供 `substrate_pair_key`、`substrate_pair_reaction_count`，以及上述四列加
`substrate_pair_` 前缀后的组总值。分组覆盖当前项目有权访问的全部映射反应，按前体的
canonical 立体拓扑及计量数构成无序多重集，忽略 atom-map 编号和底物排列顺序，保留
立体构型；旧、新拓扑 ID 不影响分组。每个阶段跨组内反应合并文件集合，再按文件去重，
全路径对三个阶段文件的并集去重；不能直接相加各 mapping 的成本。组内依赖相同计算级别的行共享
总值，不随导出筛选、能量条件或分页变化。不同级别的行可能共享文件，不能逐行相加。
缺少完整前体定义的记录保留单条成本，组字段为空。所有统计只读取数据，不改写 TS
位移端点或其他原始记录。导出表还包含 `mapped_reaction_url` 列，提供带 `project_id`
的映射反应详情页完整访问链接。

热力学统计与 CSV 导出的结构、具体拓扑和端点兼容性条件逐个作用于 `MappedReaction`，
布尔表达式中的所有条件必须由当前 mapping 满足，不能由同一逻辑反应的不同 mapping
分别满足。能量范围和能量存在性条件作用于当前 profile 行。逻辑反应 key/hash/class 等
身份字段仍作为该 mapping 所属逻辑反应的元数据筛选，不会连带导出其他未命中的 mapping。

## 存储与删除

原始文件在 RustFS/S3，PostgreSQL 保存对象定位、内容哈希、权限与解析结果。RustFS bucket
不公开，所有下载由 API 做项目授权。上传失败时同步补偿清理本次 pending 对象；
`tricycle-rustfs-gc` 是用于崩溃恢复的低频、可审计补偿。删除 Artifact 创建 `retired`
tombstone 并删除受控对象，不抹除已经形成的审计事实。

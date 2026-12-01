# N04 坐标分片协议 v1

事项 35 批准新版部署按目标并发调用模型。仅显式选择 `n04-coordinate-shards/1` 的部署使用本规范。D03 §6.3G 的单次调用限制及 D05 §7.4、§7.10、§8.6 和 §10.2 的旧视觉附件、线包和局部收敛继续用于历史部署。N03 → N04/N05 并行 → N06 与 AST 的依赖关系保持原顺序。

## 声明、发布和安装

- 能力中心通过 `POST /api/v1/capabilities/observation-questions` 创建草稿，通过原版管理接口保存和推进。平台资产拥有 question ID、精确版本、名称、描述和内容摘要。新版本在内部 `structured_prompt.n04_single_answer_v1` 保存 `{target,output}`。唯一的枚举事实字段是给 AST 的确定性投影，新建问题用 `answer` 作为字段键。
- `target` 必须包含文字或数字，长 1–80 Unicode 码点，为单行且无首尾空白、控制字符、URL 和常见裁决、指令绕过用语。语法校验用于控制长度和明显的非视觉内容，观察判据仍由作者负责。 `output` 接受 1–32 个区分大小写的标签，各长 1–48 码点且无空白、控制字符或重复，至少一个是可观察答案。小写 `unknown` 可以在声明中显式列一次，省略时系统在模型有效投影末尾补一项。模型预览、L2、guided schema 和分片对账共享这份有效枚举。`unknown` 对应规范 `UNKNOWN` Fact 和空值，且从 AST 的 `KNOWN` 枚举移除。明示的不适用可作业务枚举，语义为 `KNOWN`。
- 目标 scope 由规则依赖声明。 `GLOBAL` 在有活动规则评估时下发一次并只发布一条整图事实。新版归档持有已锁定的 Bundle 和活跃规则授权，消费前核对部署、规则版本、目标和计划。公共 AST、N06 与 Comparator 继续接收冻结的目标事实形状。图执行为获授权的规则派生可溯源的目标事实视图。AST 与新版 N06 按同一组精确规则依赖独立消费。
- 在 `M3.1/2` 工程配置中将 N04 slot 的 `io_version` 和 `execution_config.n04_protocol` 同时设为 `n04-coordinate-shards/1`。同时将 N06 slot 和安装的适配器、渲染器显式锁定到 `n06-coordinate-jev/1` 或 `n06-coordinate-object-match/1`。历史 N04 与其历史 N06 绑定沿用原协议。 `max_targets_per_shard` 默认 5，`max_concurrent_shards` 默认 2。沿用配置中的 `n04_max_attempts`、`timeout_ms` 和 `n04_capacity_bytes`。`retry_partial` 设为 `false`，因为新协议按严格全片对账决定重试。已有基础配置的 `som_rendering_version` 继续作为兼容字段保存在工程文档。新版执行不读取它。
- 在受信任的部署 registry factory 中创建 `CoordinateObservationRenderer(ChatSettings(...), PhysicalArchive(...))`，调用 `install_coordinate_observation(renderer, endpoint, expected_model=...)`，把返回的 slot 和其它节点 slot 一同注册。安装时比对服务公开的精确模型锁以及 vLLM 版本。工程配置须锁定该 slot 的 `adapter_ref`、`renderer_ref`、`model_binding_ref` 和 `implementation_ref`。通过已有 build → approve → bind 流程选用新发布与新工程版本。
- Bundle 将 Question 的稳定索引映射为补零短键 `Q000000` 等。短键只在当前目录内有意义，精确引用和事实字段单独保存于编译目录和分片请求档。多个规则引用同一目标的同一精确问项时只生成一次任务，保留全部规则来源。同 ID 的不同版本有独立语义和身份，单 Bundle 同时引用时编译阻断，不同 Bundle 各自锁定版本，短键可复用。发布若混合新版问题和历史问题，编译会阻断。历史资产内容摘要、旧配置、旧线包以及旧回放无需改写。

## 工作台来源

| 入口 | 数据来源与范围 |
| --- | --- |
| 能力中心 → 单题模型片段与平台契约 | 已保存问题的精确引用，或服务端校验后的未保存声明。作者枚举与模型有效枚举均保留顺序，重复声明校验失败。显式小写 `unknown` 保留原位，缺省在模型枚举末尾补一次。 |
| 场景与发布 → 六节点编译交接 → N04 | 按精确发布与 Bundle 摘要读取 L1、L2 和短键映射。假定目标模拟用表单中的原图尺寸和定位，视主体匹配的编译规则为已触发，由同一图规划和分片例程生成 L3 及平台映射。模拟没有模型请求、附件、回执或运行记录，原图字节容量门禁只在真实准备请求时执行。 |
| 部署与策略 → 运行态效果回流 → 点位 → 执行记录 | 以索引内的精确部署、点位、任务 ID 和物理归档 ID 读取。HTTP 状态来自物理回执，N04 状态按尝试 ID 和逻辑请求摘要关联执行总结。原图附件独立校验。模型正文须与该尝试锁定的正文摘要一致，物理回包经摘要验证后可展示模型文本或受支持的服务错误码及平台说明。界面分别标记回包未记录、文件缺失、不可校验和已归档但内容不可展示。载荷中的图像数据以归档摘要展示，历史协议沿用其原始消息形状。 |

## 输入、顺序与输出

- L1 固定为视觉事实、框内取证、整图任务、不确定和先证后判指令。L2 是当前场景完整的已编译问题目录，按短键升序，每题只有 `target`、`output`。两层以固定紧凑 UTF-8 JSON 序列化并放进首条 system message。
- user message 先带一份原始 PNG、JPEG 或 WebP，再带 L3 的当前分片任务数组。每项只有按顺序排列的 `i`、`box`、`q`。外层包括模型和生成配置。动态引导 Schema 在 messages 之后，外壳和附件都未进入业务文本。相同场景跨帧跨片的 L1+L2 字节一致。线上 token 缓存命中需另外测量。
- N04 按原图坐标中的 `(cy,cx,target_instance_id)` 给有任务的目标分配整帧 `i=1..N`。组仅用成员框的并集。原图坐标接受 `0 ≤ x1 < x2 ≤ width` 和 `0 ≤ y1 < y2 ≤ height`。按宽高归一化到 0–1000 后左上向下取整，右下向上取整。越界或退化在模型调用前报错。GLOBAL 为 `i=0, box=null`，放在第一片，不占对象额度。只存在 GLOBAL 时仍执行一片。分片按对象数，每个对象携带有序题键，保留整帧索引。
- 每片返回 `{"results":[...]}`。结果按任务顺序展开为 `(i,q)`，每项的 JSON 属性顺序是 `i,q,evidence,answer`。证据为 1–512 Unicode 码点，至少有一个可见的字母、数字、标点或符号。仅空白、零宽控制、组合标记或 Unicode 空白填充的内容非法。正常语言的组合字形和包含可见符号的连写说明可用。Runtime 严格拒绝额外字段、重复 JSON 键、重复或缺额结果、错误次序、未签发键、非法证据和非法答案。证据文本通过原始线包保存。
- vLLM 部署使用 `structured_outputs.json`，建议在服务端显式选择 XGrammar 后端。Schema 用 `prefixItems`、`minItems`、`maxItems`、`items:false`、`const`、`enum`、`required` 和 `additionalProperties:false` 锁定返回。实际出站 HTTP 带这份 Schema。适配器没有普通 JSON 回退，服务拒绝时保留物理回执和错误。验收用 XGrammar 0.2.9 编译并匹配接受和拒绝用例。服务器的后端版本也应具备相同支持。[vLLM Structured Outputs](https://docs.vllm.ai/en/latest/features/structured_outputs/) · [vLLM XGrammar backend](https://docs.vllm.ai/en/latest/api/vllm/v1/structured_output/backend_xgrammar/)

## 归档和失败

每片在同一帧独立重试，重试次数受 `n04_max_attempts` 限制。请求身份锁定图像执行、部署、计划、分片及尝试号。各帧可复用 `i` 与 `q`，回包只按其对应请求的映射对账，按分片序汇集事实，回包到达顺序不影响归属。Runtime 启动分片受帧内并发上限约束，宿主线程池另限制物理连接数，默认 2。安装时可将 `max_connections` 与工程中的分片并发数对齐。Runtime 超时不接纳迟到回复，物理传输仍使用端点自己的 socket 超时并保留已开始的 HTTP 尝试回执。HTTP 408、429、5xx、运输故障及可重试的严格对账错误按预算重试。调用前可按实际 UTF-8 HTTP 请求大小拒绝超限帧。

每片最后一次回包全部有效后，记录一个整帧最终 Attempt，并一次提交该帧的全部 Facts。任一片未通过时，已成功片的线包仍可审计，该帧不产生 Facts，不调用 N06 或 AST。零任务返回本地空 Fact 结果，不准备图片或发送请求。

`examples/n04_coordinate.py` 提供停车和口罩的 `coordinate-1` 发布修订。停车旧双字段拆为盲道关系与停车白线关系，口罩旧双字段拆为脸部可判与可见未戴口罩。新规则把原布尔引用改为对各自精确版本的肯定枚举比较，保留 Kleene 的 unknown 行为。示例的规则、N02 Master 和发布引用均重新签发。历史场景继续使用原版本资产和原有 `jimu_host.replay` 执行路径；物理 v1/v2 回放使用旧的两图附件和原始请求字节。

## N06 候选证据

- 候选按目标 ID 和 Rule 精确版本获取观察。OBJECT 或 OBJECT_GROUP 直接引用本目标事实。GLOBAL 视图在档案中保留 `source_fact_id`，指向唯一的整图事实。目标视图沿用冻结的目标事实结构。即使两个规则引用同一问项版本，其不同作用域的值各自保留。
- `ScopedJEVRenderer` 给每个候选发送自己的观察及证据索引。适配器仍返回 WP-A2 结果，运行时按候选再核对观察索引。跨规则引用得到 `n06_evidence_reference_invalid`，Comparator 保留 AST 结果并标记 JEV 失败。
- `ScopedObjectMatchRenderer` 为每个原生评分对渲染各自的观察。受控或支持引用的适配器可对每个评分返回 `observation_fact_ids`。原生 Stage1 仅提供分数，这时归档的引用数组为空。显式引用若超出该评分对，目标变为 `undetermined`，无匹配裁决。
- 归档根据锁定的 Bundle、最终 N04 和 plan 恢复候选授权。持久任务读回还以已归档的 N06 请求和原始回复复算对账，验证结果与所发布的候选和引用一致。

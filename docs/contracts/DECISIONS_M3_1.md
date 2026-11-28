# M3.1 执行裁定 · N01–N06 单图执行编排与 Adapter 协议

本裁定按独立评审 APPROVE_TO_IMPLEMENT 定稿。签收草案 SHA-256 为 `21a465af4bb8453e15b549f18bf6d324768a325f52e076df1a9633ba485d919a`，实施基线为 `0a327aeb110e448785f695a2b001e4bff65d5e90`。§3 定义运行协议，§4 登记七项裁定，§5 为验收矩阵。[仓库约束][agents] · [M2.2 裁定][m22]

## 1. 图级终态与归档

表中大写名称沿用 D05 枚举成员名，图级 JSON 使用冻结的小写值。`status`、`execution_outcome`、`failure_code` 是三个独立字段。运行面记录图像输入引用及摘要、执行 ID、源 Bundle ID/版本/摘要、实际策略与组件锁、节点执行或跳过原因、最终返回值。[D05 §0.4–0.5][d05clean] · [D05 §10.6][d05result]

| 触发条件 | 图级输出 | 必须可追溯的事实 |
| --- | --- | --- |
| N01 `REJECTED`，或 `DEGRADED` 且 `image_quality_policy.degraded_action=reject` | `REJECTED / null / IMAGE_QUALITY_REJECTED`，`retry_exhausted=false` | 保存质量实测值、原始质量状态、有效拒收原因与策略版本/摘要。N01 质量拒收后跳过下游推理，随后处理适用的终态 Hook。`DEGRADED + continue` 留下降级记录后进入 N02。D05 同时允许 N01/N02 作质量检查。 |
| N02 正常完成且命中 0 条 Rule | `SUCCEEDED / CLEAN_FRAME / null` | N02 的空命中集，N03 状态 `SKIPPED_CLEAN_FRAME`。Planner 记录空候选集及空评估集的摘要。目标数、评估数、违规数均为 0。 |
| N02 已命中，N03 正常完成但目标数为 0 | `SUCCEEDED / CLEAN_FRAME / null` | 保存实际 N02 命中、确已执行的 N03 及其空输出。`ImageTargetCatalog(entries=[])` 进入既有 Planner，封存空观测任务与空工具计划。 |
| N03 有目标，但与命中 Rule 的主体或目标范围匹配后评估集为空 | `SUCCEEDED / CLEAN_FRAME / null` | 保留 N03 的实际目标数与候选集摘要，评估数、违规数为 0。区分 N03 返回空集、返回不匹配主体和 N03 调用失败。 |
| N02 / N03 执行失败 | `FAILED / null / N02_FAILED` 或 `N03_FAILED` | 保留失败调用及已完成上游轨迹。不得把调用故障转成空命中或空目标。 |
| 有有效评估且双路径可完成，AST 回执已齐 | `SUCCEEDED / EVALUATED / null` | 每个有效目标的 AST 归档和目标比较可按引用回读。局部 JEV 失败适用 M1.2 的可用性矩阵。 |

两条 Clean Frame 路径均使用冻结原因 `NO_MATCHED_RULES_OR_NO_ACTIVE_EVALUATIONS`。记录 Planner 版本、候选集／评估集各自的摘要、图计划摘要、逐节点跳过原因、Hook 执行情况与结果。N04、全部 Rule 工具（含 GLOBAL）、N06、AST 与 Comparator 调用数均为 0。`BundleSceneHooks` 按自己的锁定策略运行并归档，保持零违规语义。质量拒收时 `target_count=null`（未 Grounding）、`rule_evaluation_count=0`、`violation_count=null`。Clean Frame 的实际计数随已封存推理结果交付，即使必需 Hook 失败也保持原值。[D05 §0.4.2–0.4.6、§1.3][d05clean] · [D05 §9.3–9.4][d05plan] · [API-01～10、13][d05api]

## 2. 执行顺序与事实边界

### 2.1 工程锁在 N01 前核验

基线清单包含 `image_quality_policy`、`model_binding_refs`、`renderer_refs`、`adapter_refs`、`scene_hooks`。工具资产锁来自 `source_assets[asset_type="tool"].ref` 和 `n05_plan.steps[].tool_ref`。下一版按 §4.1 将角色、请求投影和完整工具契约一起封签。ModelBinding 固定模型及参数，Renderer 生成逻辑请求，Adapter 接入实际执行组件。绑定期和单图入口各自核验锁与注册表身份，只有两次均通过才允许 Hook 或节点调用。[D03 §3.1–3.3][d03eng] · [D03 §7.6][d03manifest] · [D05 §11.10–11.11][d05manifest] · [现有清单][manifest] · [现有 Bundle][bundle]

### 2.2 N02、N03 与 Planner

N02 每图一次联合触发，输出精确的 Rule／Subject 命中引用及依赖线索。N03 对命中主体发一个联合 Grounding 请求，保留原图坐标、视觉证据和版本来源。`OBJECT` 必须有合法 bbox。`OBJECT_GROUP` 保留成员 Object 身份，bbox 可空或取成员并集。图级 Planner 用命中 Rule、目标的实际 `subject_ref`、`applicable_subject_refs` 和目标粒度生成唯一的 `(rule_ref, target_instance_id)` 评估，再调用 `plan_bundle_image`。目标目录保留无关目标供审计。§4.7 的 N06 请求目录只接纳有评估的目标并保留原索引。Runtime 从已核验的 Grounding 内容计算候选／目录摘要，从匹配结果计算评估集摘要。重建外部计划时复核原始身份映射。N04/N05/N06/AST 共用同一份计划。M2.2 的入口接收调用方给出的评估集，`TargetReferenceEntry` 只有索引、目标 ID 和种类，故必须保留富 Grounding 记录来验证主体身份。[D03 §6.1–6.2][d03nodes] · [D05 §7.3–7.4、§9][d05plan] · [Planner 入口][planner] · [现有目标目录][catalog]

D03 §6.5–6.6 中候选与 AST 的早期关系由 D05 §0.3、§14.3 及 WP-A2 §8 细化。N06 与 AST 从同一批最终事实独立出发，N06 排名不筛选 Rule。输出边界止于目标比较与审计，最终业务决定及 HITL 策略归后续。[D03 §6.5–6.6][d03n06] · [D05 §14.3][d05dag] · [WP-A2 §8][a2err] · [WP-A5 §4.5–4.6][a5failure]

### 2.3 N04 与 N05 并行，各自封存最终结果

- **N04** 按 `(target_instance_id, question_id)` 去重，每个模型 Attempt 使用整个计划的一份联合逻辑请求，Question 索引和完整字段集来自 Bundle。原始 Wire 只载目标／问题索引、字段键、`known/unknown` 与值或原因。Runtime 加上 request、attempt、图像、目录摘要、预期任务、原始响应引用以及逐 Task／Field 对账。请求失败映射 `REQUEST_FAILED → UNAVAILABLE`，坏 JSON 映射 `PARSE_FAILED → RECONCILIATION_FAILED`。缺 Task、重复 Task、字段缺失和类型错误分别按 §8.5–8.6 局部处置。冗余未知键记录告警，目录摘要错位或全局响应损坏阻断该 Attempt。Retry Coordinator 只交付最终一次。先前 Attempt 的迟到响应只留原 Attempt 审计，不能补齐最终 Attempt 的字段。[D03 §6.3][d03n04] · [D05 §7.7–7.11、§8][d05n04] · [WP-A3 §1.5][a3facts]
- **N05** 按封签的物理 DAG 等待前驱终态。`GLOBAL` 每图执行一次，`TARGET` 每个激活目标各执行一次。数据取值与纯顺序约束按 §4.3 分开处理，保留 GLOBAL→TARGET 扇出与 TARGET→GLOBAL 汇集。规则的 `detect`／`scan` 可以反查同一物理 `entry_id/tool_run_id/fact_id`，Trace 各自保留局部名。N05 仅消费本图输入、Grounding、锁定参数及实际前驱结果。N04 重试不重跑 N05。[D05 §3.1–3.9、O05-11～13、18、21～23][d05tools] · [M2.2 步骤绑定][m22] · [M1.3 最终事实][m13]
- **共同门禁**要求 N04 为 `CONVERGED`，存在 `final_attempt_id`，最终对账为 `COMPLETED` 或 `PARTIAL_COMPLETED`，且 N05 已进入 `COMPLETED / PARTIAL_FAILED / FAILED / SKIPPED` 之一。N05 仍 `RUNNING` 时两条判断路径均等待。N04 最终不可用或对账失败分别返回 `N04_UNAVAILABLE`、`N04_RECONCILIATION_FAILED`，保留 N01–N03 和已完成的 N05 轨迹，AST/N06/Comparator 调用数为 0。`retry_exhausted` 单列。首次成功或最终可消费的部分成功为 `CONVERGED`，单次不可重试的根因失败按 §10.6 标 `retry_exhausted=false`。N04/N06 联合请求超预算分别用各自 `*_CAPACITY_EXCEEDED`，留预检快照，模型调用和模型重试预算消耗均为 0。空任务对账的精确谓词见 §4.4。[D05 §10.1–10.6][d05retry] · [RETRY-01～12][d05api]

**N05 最终状态进入 AST 的映射**如下。生产报告另核对 Tool Capability 宣告的输出键／类型。只有显式合法的空执行结果可用 `SUCCEEDED_NO_FACT`。普通成功中漏掉一个预期 fact 仍是 `MISSING`。[D05 §3.5–3.9、§8.9][d05toolstatus] · [WP-A3 §1.4–1.9][a3facts] · [WP-A1 §3–5][a1facts]

| 最终产出 | 事实可用性 | Rule 消费 |
| --- | --- | --- |
| 成功且值合法，或显式合法未知，或允许空值 | 分别为 `KNOWN`、`UNKNOWN`、`NULL` | 合法未知参与 Kleene 求值，显式 NULL 使用类型化空值语义。 |
| `SUCCEEDED_NO_FACT` | `UNKNOWN` | Required 也合法，Evidence 可为 `COMPLETE`。单一未知谓词可得 `UNCERTAIN`，也可被其他操作数吸收。 |
| `SKIPPED_PRECONDITION_UNMET` | 有 §3.3 核验通过的 `not_satisfied` 证明为 `NOT_APPLICABLE`，缺证明为 `UNAVAILABLE` | 保留前置条件与证明来源。业务枚举字符串 `not_applicable` 在其声明域内仍为 `KNOWN`。 |
| `FAILED`，含单步超时。`PLAN_ERROR`。成功时缺键／类型非法 | 分别为 `UNAVAILABLE`、`ERROR`、`MISSING`／`ERROR` | Required 使该类别 Evidence 为 `UNAVAILABLE`、Rule 为 `FAILED`，在布尔短路前结束。只有 Optional 失败时 Evidence 为 `PARTIAL`，逻辑可使用 `UNKNOWN`，Trace 保留原失败。 |

每个物理 entry 均有唯一终态。整个工具生产者不可用时，按 entry 保留失败来源。已超时的 entry 冻结最终状态，迟到回包留运维轨迹。其他可用事实继续进入 N06，A4 `PARTIAL_FAILED` 保留其余成功类别。完整汇总表见 §4.3。[D05 §3.8–3.9][d05toolstatus] · [WP-A3 §1.6–1.9、WP-A4 §2.8][a3facts]

D05 §7.4 的正式观测请求携带原图和 `ObservationVisualView`。完整 Grounding 索引按升序投影为 `ObservationMark`，对象标签取 O 加原索引加一的四位零填充十进制，组使用 G 前缀。例如原索引 0 的对象使用 O0001 并保留原图 xyxy。组保留成员 ID、索引、对象标签、原视觉标签、各成员框和由成员计算的并集框。几何以 N01 原图宽高为界。内核在原图坐标系生成透明 SVG 标注层，保存原图摘要、受锁 `som_rendering_version`、可与原图叠加的 UTF-8 正文、SHA-256 摘要和内容地址。Renderer 可以仅凭正式请求定位目标。`utf8_bytes/v1` 在 N04 同时计入渲染文本和独立标注附件的 UTF-8 字节。预检记录（含超限分支）保存完整视图和请求摘要，每个已对账 Envelope 沿用同一份视图。SoM 附件写入抛错时记录 `SOM_ARCHIVE_WRITE_FAILED`，返回的内容地址与预期摘要不符时记录 `SOM_ARCHIVE_DIGEST_MISMATCH`。`N04RetrySummary.preparation_issue.source_ref` 均指向预期 SoM 内容地址，Attempt 数与模型预算消耗均为 0。按 §3.2 第 4 行等待并归档 N05 终态，再交付 `N04_UNAVAILABLE`、`retry_exhausted=false`。恢复准入依据原计划、原图、N01 尺寸和工程锁重建投影。[D05 §7.3–7.4][d05plan]

### 2.4 图级 N06 与全部目标的 AST 归档

共同门禁通过后，同时启动一次全图 N06 分支和所有有效目标的 AST 分支。N06 分支自行封存运输错误、容量记录或一次 `validate_n06_output` 的解析结果，即使另一分支已报告写入失败也完成这项工作。AST 分支对每个目标执行 `evaluate_rule`、`aggregate_judgments`，逐目标保存包含 Trace、Judgment、Evidence 与 A4 摘要的 `TargetASTExecution`。任一分支先失败均须等待另一分支给出可审计结果。是否发布、如何仅重交未确认目标由 §3.2 唯一决定。[D05 §14.3][d05dag] · [WP-A2 §0.3、§2.5][a2wire] · [WP-A1 §9.7][a1trace] · [WP-A4 §2.2–2.4][a4]

回执齐全后，N06 图级失败交付 `FAILED / null / N06_FAILED`、已有子码与完整归档索引，`comparisons=[]`。可对账时按已解析的每个 `TargetValidationOutcome` 复用 `compare_target`，保留 M1.2 的策略 P0、六格可用性和 P3/P4 抢占规则。每个 `summary.rule_judgment_refs` 都可经 `TargetASTExecution.resolve(rule_trace_ref)` 查回同次原记录。旧目标 API 的归档与异常行为见 §4.5。[D05 §10.6][d05result] · [WP-A2 §7][a2err] · [M1.2 裁定][m12] · [目标闭环][target] · [归档对象][astarchive] · [N06 入口][n06]

## 3. 公开契约与模块

绑定与单图执行分属两个公开入口。`bind_deployment(bundle, *, expected_bundle_digest, policy_lock, registry) → BoundDeployment | DeploymentBindFailure`。`run_image(image, *, bundle, bound, expected_bundle_digest, policy_lock, registry, archive) → ImageInferenceResult | ImageExecutionProtocolFailure | N01TechnicalFailure`。调用方提供的期望摘要和策略锁来自独立的部署根。图入口显式接收版本化 Bundle 与只读 RegistrySnapshot，即使错传旧包或其他快照也有类型化拒收路径。`resume_delivery(checkpoint_ref, *, bound, registry, archive)` 对既有产物执行 §3.2 的移交恢复。

| 位置 | 公开契约与职责 |
| --- | --- |
| `contracts/image_execution.py` | `ImageExecutionInput`、`ImageQualityAssessment`、`MatchedRuleSet`、带富目标与来源的 `GroundingResult`、双目录及索引映射、`ImageInferenceResult`、`N01TechnicalFailure`、`ImageExecutionProtocolFailure`、`ExecutionIssue`。校验图级状态三元组及有效目标覆盖。 |
| `contracts/adapter_io.py`、编译态 Bundle 契约 | `NodeAdapterBinding`、`RegistrySnapshotRef`、`BoundDeployment`、`DeploymentBindFailure`、`PendingCallKey`、各节点逻辑请求和运输结果。新 Bundle 含 §4.1 的投影与锁，控制面仅供应声明。 |
| `contracts/observation_execution.py`、`contracts/observation_visual.py` | `N04RawModelOutput`、`ObservationEnvelope`、任务／字段对账、`ModelObservationAttemptRecord`、`ZeroTaskReconciliationRecord`、`N04RetrySummary` 和原图 SoM 视图。模型 Wire 只含响应正文。 |
| `contracts/tool_execution.py` | `ToolExecutionEnvelope`、`N05ExecutionSummary`、依赖边、`PreconditionEvaluationProof`。复用 `ExecutableToolPlan`、`FinalToolOutcome`、`FinalFactRecord` 与 `FinalFactSnapshot`，保留原物理 ID。 |
| `contracts/execution_archive.py` | `ImageExecutionArchive`、`NodeExecutionRecord`、`ArchiveReceipt`、`DeliverySeal`、`ExpectedTargetAST`、`DeliveryCheckpoint`、`PublishedDelivery`、`SceneHookRequest`、`SceneHookReceipt`。内容引用可回读，结果与归档索引采用无环引用。 |
| `runtime/adapters.py`、`runtime/bindings.py` | 注入的 `QualityAdapter.assess`、`TriggerAdapter.select`、`GroundingAdapter.ground`、`ObservationAdapter.observe`、`ToolAdapter.execute`、`JEVAdapter.invoke`、`SceneHookAdapter.execute` 以及 `RequestRenderer` 和 `ExecutionArchive`。使用标准库 `typing.Protocol`。绑定快照只存描述与摘要，实际 callable 由已核验注册表解析。 |
| `runtime/observation_executor.py`、`tool_executor.py`、`orchestrator.py` | 只负责全图执行、入站验证、重试、拓扑调度与归档汇合。复用 `plan_bundle_image`、M1 求值、聚合、N06 分层校验与唯一 Comparator。 |

`ImageInferenceResult` 保留 D05 的 `image_execution_id`、`status`、`execution_outcome`、`failure_code`、`failure_reason`、`final_attempt_id`、`n05_execution_ref`、`retryable`、`retry_exhausted`。`failure_reason` 使用规范化原因。质量拒收和 Clean Frame 的计数遵循 §1。图像输入由只读原内容／可核验句柄交付，校验原图摘要。所有契约继承 `StrictModel`，使用强类型数组和引用。每次 Adapter 回包先按 §3.4 重验。`contracts` 只有数据和不变量。编译层仅经控制面现有公开白名单读取声明，运行内核只依赖 `contracts`、标准库与既有 Pydantic，网络、存储和供应商 SDK 由宿主实现。`M3_1_REQUIRED_SCHEMAS` 纳入独立导出门禁。[D05 §0.2、§10.6][d05result] · [WP-A5 §4.3–4.6][a5failure] · [仓库架构][agents] · [边界门禁][boundaries]

### 3.1 语义顺序与规范摘要

`H(x)` 在全文表示仓库 `jimu.contracts.canonical.digest(x)`。先按字段契约排列无序集合，使用规范 JSON UTF-8 字节计算 `sha256:` 加 64 位小写十六进制。`Digest` 必须匹配 `^sha256:[0-9a-f]{64}$`。公式中的数组有序，字符串前缀、空数组、null 均按原值编码。`AssetVersionRef` 的 ID、版本、内容摘要一起参与身份比较。[M2.2 封签][m22]

| 产物 | 规范顺序 |
| --- | --- |
| 请求 | N04 Master／Section 保留声明序，Question 与输出字段保留编译目录序，渲染任务按 `(target_index, question_index)`。原计划的任务按 `(target_instance_id, question_id)`，两者各自保留摘要。目标索引见 §4.7。 |
| 事实与 Evidence | 观测按 `(target_index, question_index, field_key)`，仅取最终 Attempt。工具 outcome 按 `entry_id`，事实按 `(entry_id, tool_run_id, fact_key)`。就绪 entry 按 `entry_id` 调度。视觉、观测、工具 Evidence 各有独立索引，分别按稳定视觉区域 ID、观测键、物理工具键分配。对异名共享事实，Wire 证据的代表步骤取 `(rule_ref.asset_id, step_key)` 最小的激活绑定，同一物理事实只占一个索引，A1 仍保留全部真实局部名。 |
| 判断与档案 | 有效评估按 `(target_instance_id, category_id)`，A4 分区、A5 Diff 与 Evidence 引用按 `category_id`，A3 失败依赖按 `(source, dependency_id)`。A1 节点保留左、右、父的求值序及 Required Fail-Fast 的空节点轨迹。N06 候选按 `score DESC, category_id ASC`，保留原 `model_position`。同一原始 Wire 的字节与数组位置均保真。诊断和运维字段的规则见 §3.5。 |

[D05 §7.8–7.9、§9.4][d05n04] · [WP-A1 §9.7][a1trace] · [WP-A2 §4.4、§6][a2rank] · [WP-A345 §1.10、§2.7、§4.3][a5prov]

### 3.2 复合失败优先表与归档幂等（P0-2）

以同图已封存的事实判断返回类型。并行分支的完成顺序不进入优先条件。主返回按表中顺序裁决。第 2、7 行得到可交付底层结果时转第 8 行处理终态 Hook。Hook 只在符合 §3.5 的底层终态已封存时执行。`confirmed_receipts` 与 `pending_target_ids` 分别为已核验回执、预期目标减已确认目标，均按目标 ID 排序。

| 优先条件 | 确定的主返回与保留项 |
| --- | --- |
| 1　部署版本、Bundle、独立策略或 Registry 校验失败 | 绑定期返回 `DeploymentBindFailure`，图入口返回 `ImageExecutionProtocolFailure(stage=preflight)`。无底层推理结果。N01–N06、Hook、求值、归档移交、Comparator 调用均为 0。 |
| 2　N01 技术故障，或 N01–N03 提前形成终态 | 技术故障返回 `N01TechnicalFailure`。质量拒收、N02 零命中、N03 零有效评估封存 §1 的底层结果，按第 8 行完成 Hook 交付。N02/N03 执行失败按相应 D05 根因终止。已执行的记录可回查。 |
| 3　Grounding 来源、外部计划投影或空任务证明未通过身份校验 | 返回 `ImageExecutionProtocolFailure(PROVENANCE_MISMATCH)` 并保留具名问题。Grounding／计划错误在 N04/N05 前阻断，空任务证明错误在共同门禁阻断双判断，已完成的合法执行仍可查。 |
| 4　N04 容量预检失败，或最终 Attempt 不可消费，即使 N05 同时部分／全部失败 | 图级根因为 `N04_CAPACITY_EXCEEDED`、`N04_UNAVAILABLE` 或 `N04_RECONCILIATION_FAILED`。记录最终 Attempt（容量预检未派发时只留预检记录）、真实 `retry_exhausted` 和 N05 已完成的 entry/run/事实及局部错误。已启动的独立 N05 分支按原计划收尾至终态或锁定超时，再封存轨迹。N04 重试不重跑 N05。AST 分支、N06 分支及 Comparator 启动数均为 0。 |
| 5　共同门禁通过且仍有预期 AST 回执未确认，包括 N06 先／后报坏 JSON、传输失败或容量超限 | 等两个分支均有终局观察（包括受锁超时）且全部目标均已完成求值／移交尝试，再返回**交付协议失败 `ARCHIVE_WRITE_FAILED`**。输出 `observed_n06`（根因与 Wire 子码／运输原因）、`confirmed_receipts`、`pending_target_ids`、逐项写入错误和 `checkpoint_ref`。`sealed_inference=null`，`comparisons=[]`。一次写入失败不取消 N06 或其他目标的 AST。 |
| 6　回执已齐，N06 整图不可消费 | 交付 `ImageInferenceResult(FAILED, null, N06_FAILED)` 或容量预检的 `N06_CAPACITY_EXCEEDED`，保留原子码与全部 AST 引用，`comparisons=[]`、Comparator 调用为 0。恢复后也走此行。 |
| 7　回执已齐，N06 可按目标对账 | 每个有效目标调用 `compare_target` 一次。缺失、局部失败或未激活类别沿用 WP-A2 与 M1.2 隔离，保存 A4 成功分区。若比较阶段出现目标 P0 协议失败，图级返回 `ImageExecutionProtocolFailure(stage=comparator, code=TARGET_COMPARISON_PROTOCOL_FAILURE)`，保留所有具名 `ComparisonProtocolFailure` 及其目标身份，按目标排序。通过核验的正常路径封存 `SUCCEEDED/EVALUATED`。 |
| 8　交付已封存的质量拒收、Clean Frame 或 EVALUATED | 配置的必需 Hook 失败时，主返回 `ImageExecutionProtocolFailure(REQUIRED_SCENE_HOOK_FAILED)`，`sealed_inference` 携带完整原结果、计数和已有比较。仅可选 Hook 失败则交付原结果与告警。没有适用 Hook 时直接交付原结果。 |

**归档主键**严格为 `(image_execution_id, target_instance_id)`。一次 `put_ast(key, TargetASTExecution)` 先验证图、目标、激活规则完整性及可解析的 `rule_trace_ref`，再计算 `content_digest=H(TargetASTExecution)`。存储对主键原子地写入内容和不可变 `ArchiveReceipt(logical_archive_id, image_execution_id, target_instance_id, content_digest, receipt_ref)`。`receipt_ref="ast-receipt:" + H(["M3.1/ast-receipt/2", logical_archive_id, image_execution_id, target_instance_id])`。调用方回读并校验回执中的主键和摘要才计入确认。摘要仅服务于内容校验与幂等比较。

| 移交时已有记录 | 存储操作与恢复规则 |
| --- | --- |
| 无此键 | 持久化内容及回执后才确认。短暂写入故障或确认丢失将该目标列入 pending。 |
| 同键同摘要且规范内容一致 | 返回第一次的原回执。已落盘但回执丢失时可先按键查证，或仅对该 pending 键重交相同字节。 |
| 同键异摘要或摘要与已存字节不符 | 存储拒绝覆盖并返回 `ARCHIVE_CONFLICT`，附键与期望／实存摘要。图级因回执未齐按第 5 行交付，在逐项原因中保留 `ARCHIVE_CONFLICT`。此项禁止自动覆盖或作为瞬态错误盲重试。 |

移交前按内容暂存每个目标已求值的规范 AST 字节。汇合时若仍有未确认项，以可恢复的 `DeliveryCheckpoint` 一并保存目标 AST、版本锁、受锁计划引用、N04/N05 最终引用、N06 原始响应引用或传输故障、已解析 outcomes／子码及回执状态。检查点与归档接收方的提交独立，`checkpoint_ref` 可解析到这些字节。`resume_delivery` 重新核验来源及存储摘要，逐一只读查证已确认目标，再查证／移交尚未确认的目标。已确认项不再调用 `put_ast`。补齐后的坏 N06 仍返回原 `N06_FAILED` 和原子码，`comparisons=[]`。恢复期间 Adapter、AST 求值、N06 解析的增量次数均为 0。有效 N06 仅在回执齐全后对每个有效目标进入一次比较。完成交付时原子封存结果引用，重复恢复已完成的检查点返回原交付结果。单目标 API 的同步归档约定见 §4.5。[D05 §10.6、§14.3][d05dag] · [WP-A1 §9.7][a1trace] · [M1.3 归档][m13]

首次汇合时归档以 `image_execution_id` 原子写入 `DeliverySeal`。封条锁定完整图像执行输入摘要 `image_execution_input_digest=H(ImageExecutionInput)`（含 `scene_ref` 及全部输入字段）、逻辑归档 ID、部署摘要、Bundle 摘要、独立策略锁、N06 派发槽、原始响应引用、完整 N06 处置摘要（含子码、运输原因或逐目标 outcomes）、请求上下文摘要、除回执外的执行档案摘要，以及按目标 ID 排序的预期 AST 摘要。相同封条重复写入返回原记录。同图异文报 `DELIVERY_SEAL_CONFLICT`。检查点引用独立计算，并携带首次封条摘要。恢复时从当前归档按图读取首次封条，使用检查点的完整输入重算摘要并逐项核对封条。任一不符立即返回 `PROVENANCE_MISMATCH / DELIVERY_SEAL_MISMATCH`。校验通过后才可查询交付缓存、移交待写 AST 或执行终态 Hook。

`ArchiveReceipt.logical_archive_id` 标识逻辑存储。归档对已确认回执作单调提交。即使从较早检查点恢复，内核仍按当前已确认清单逐项读回，存储端核验实际落盘字节的 SHA-256 及规范编码，内核核对逻辑归档、图与目标主键、回执、内容摘要和预期 AST 规范字节，通过后才处理待确认项。归档不符、缺少首次封条、已确认项缺失或冲突分别通过 `LOGICAL_ARCHIVE_MISMATCH`、`DELIVERY_SEAL_MISMATCH`、`CONFIRMED_AST_MISMATCH` 诊断交付 `PROVENANCE_MISMATCH`。无法解析检查点时保留原检查点引用，使用 `CHECKPOINT_UNREADABLE` 和空图 ID。

发布时原子提交结果正文及独立的 `PublishedDelivery`，按图绑定逻辑归档、部署、首次封条摘要、结果类型和结果摘要。缓存命中后按封存类型从纯字段递归重验正文，核对原图和实际部署、全部回执、原 N06 处置及精确结果摘要。任何不符返回交付协议失败 `PROVENANCE_MISMATCH` 和 `CACHED_DELIVERY_MISMATCH`。上述核验不调用 Adapter、AST 求值或 N06 解析器。

### 3.3 可机检的前置条件证明（P1-1）

`PreconditionEvaluationProof` 是内核的执行证据。以下 JSON Schema 使用 Draft 2020-12，列出的字段全部必填。`inputs` 记录解析器实际读取的输入，包含用作失败依据的终态记录。读取前驱 fact 时 `fact_key` 为具体键，读前驱终态时为 null。`source_ref` 指向可从本图档案取回的值或 outcome，`content_digest` 绑定其规范内容。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "PreconditionEvaluationProof", "type": "object", "additionalProperties": false,
  "required": ["image_execution_id","image_plan_digest","entry_id","precondition_digest","evaluator_version_ref","inputs","result","proof_digest"],
  "properties": {
    "image_execution_id": {"$ref":"#/$defs/id"}, "image_plan_digest": {"$ref":"#/$defs/digest"},
    "entry_id": {"$ref":"#/$defs/id"}, "precondition_digest": {"$ref":"#/$defs/digest"},
    "evaluator_version_ref": {"$ref":"#/$defs/revision"},
    "inputs": {"type":"array","items":{"$ref":"#/$defs/input"}},
    "result": {"enum":["satisfied","not_satisfied","unknown","invalid"]},
    "proof_digest": {"$ref":"#/$defs/digest"}
  },
  "$defs": {
    "id": {"type":"string","minLength":1}, "digest": {"type":"string","pattern":"^sha256:[0-9a-f]{64}$"},
    "revision": {"type":"object","additionalProperties":false,"required":["asset_id","version","content_hash"],
      "properties":{"asset_id":{"$ref":"#/$defs/id"},"version":{"$ref":"#/$defs/id"},"content_hash":{"$ref":"#/$defs/digest"}}},
    "run": {"type":"object","additionalProperties":false,"required":["entry_id","tool_run_id","fact_key"],
      "properties":{"entry_id":{"$ref":"#/$defs/id"},"tool_run_id":{"$ref":"#/$defs/id"},"fact_key":{"oneOf":[{"$ref":"#/$defs/id"},{"type":"null"}]}}},
    "input": {"type":"object","additionalProperties":false,"required":["input_path","source","source_ref","content_digest","predecessor_run"],
      "properties":{"input_path":{"$ref":"#/$defs/id"},"source":{"enum":["literal","image","grounding","predecessor"]},
        "source_ref":{"$ref":"#/$defs/id"},"content_digest":{"$ref":"#/$defs/digest"},
        "predecessor_run":{"oneOf":[{"$ref":"#/$defs/run"},{"type":"null"}]}},
      "if":{"properties":{"source":{"const":"predecessor"}}},
      "then":{"properties":{"predecessor_run":{"$ref":"#/$defs/run"}}},
      "else":{"properties":{"predecessor_run":{"type":"null"}}}}
  }
}
```

核验顺序固定。① 从已重建的图计划找唯一 `entry_id`，核对图 ID、计划摘要、条件原文摘要及 Bundle 中的 `evaluator_version_ref` 三元组。② 逐个解析实际输入，检查其归属、类型、内容摘要。前驱必须是本 entry 有权读取的数据边和本图最终 `tool_run_id`。相同读项只存一次，按 `(input_path, source, source_ref, predecessor entry, run, fact_key)` 排序，空值排序规则见 §3.5。③ 用受锁的确定性解析器对真实输入复算 `result` 和实际读集，核对 `proof_digest=H(证明正文去掉 proof_digest)`。回放时以同一顺序核验已归档证明。常量条件可有空读集，空引用或任意非空字符串都不能替代上述检查。

只有核验得到 `not_satisfied`，内核才写 `FinalToolOutcome(status=skipped_precondition_unmet, precondition_result=not_satisfied, not_applicable_proof_ref="precondition-proof:" + proof_digest)`，A3 才得 `NOT_APPLICABLE`。无条件按 `H(null)` 和 `satisfied` 处理。必要数据缺失且条件不能证明为假时得到 `FAILED → UNAVAILABLE`。表达式非法得到 `PLAN_ERROR → ERROR`。只交换图、entry、条件摘要、解析器版本或前驱 run 的证明均拒收并记录 `INVALID_PRECONDITION_PROOF`。Adapter 不能授予不适用状态。以可独立核验的真实输入求值，缺少该证明时不交付 `NOT_APPLICABLE`。[D05 §3.6、§8.9][d05toolstatus] · [WP-A3 §1.6][a3facts] · [WP-A1 §3–5][a1facts]

### 3.4 每次 Adapter 回包的入站门禁（P1-2）

内核派发前保存不可变 `PendingCallKey`，并将它与该次发出的请求／回调槽绑定。公共部分为 `(stage, image_execution_id, deployment_digest, logical_request_digest)`。N01/N02/N03/N04/N06 再含 `attempt_id`，N05 再含 `(entry_id, tool_run_id)`。`logical_request_digest=H(已封存的类型化逻辑请求正文)`。该正文包含本图身份、节点角色、已锁定的实际输入、索引和相应计划引用。供应商自己的 ID 仅作运维记录。Hook 的附加身份见 §3.5。

每次返回立即复制为纯 Python 字段数据，递归展开嵌套 `BaseModel`、Mapping 与列表，保留严格类型和多余键供校验，随后按该阶段的边界 Schema 重新验证。原始 Wire 字节原样保存，按本阶段隔离粒度解析。接收器先核对**该次派发槽**内的期望身份、所有回显字段和请求摘要，再将合规内容移交给对账或后继。不得凭回包所填身份在全局待决表里查找另一槽来接收。M1 的 `model_copy` 嵌套实例回归适用于这里。直接接收同类实例或推迟到归档才校验，均不满足门禁。

| 入站点 | 拒收／隔离与可见效果 |
| --- | --- |
| N01 质量测量 | 配对失败、无有效测量、必填字段／嵌套值非法、超时均返回 `N01TechnicalFailure`，保留归属请求的技术原因。只有经验证的测量才应用质量策略，进入 §1 的拒收或继续分支。 |
| N02 联合触发 | 串包、正文非法或返回非受锁 Rule／Subject 引用，返回 `FAILED/N02_FAILED`。只有合法空命中才能走 Clean Frame A。 |
| N03 Grounding | 串包、跨图对象、非法 bbox、冲突 ID、悬空组成员或未锁定来源，返回 `FAILED/N03_FAILED`，这些数据不进入目录。有效 Grounding 上另造了不符的评估，则在 Planner 前按 §4.7 拒绝。 |
| N04 联合观察 | 对当前槽的身份／目录不符或无法建立全图对账，本 Attempt `RECONCILIATION_FAILED`，其事实集不交付。封存后迟到的旧 Attempt 仅归原尝试审计。逐任务隔离未知 Target／Question 索引。多余未知 `field_key` 单列告警，预期合法字段仍保留。缺键为 `MISSING`，错类型为 `ERROR`，重复任务为该 Task `ERROR`。已知请求失败为 `REQUEST_FAILED/UNAVAILABLE`，坏 JSON 为 `PARSE_FAILED/RECONCILIATION_FAILED`。只有最终 Attempt 的 Runtime 派生事实能进入下游。 |
| N05 单 entry | 身份或整条回包不可验证时拒收该槽的返回。交换两条回包时各按原派发槽拒收，受影响 entry 记录 `FAILED/UNAVAILABLE`。错误回包中的 run、值、证明均禁入事实集，其他 entry 独立。身份可验证的输出按完整工具 Schema 逐键核验，缺失／非法值分别派生 `MISSING`／`ERROR`。Adapter 自报的 `NOT_APPLICABLE` 交由 §3.3 核验。 |
| N06 联合 JEV | 运输回显与待决调用不符，图级 `N06_FAILED` 并保留 `RESPONSE_IDENTITY_MISMATCH` 运输诊断。原始响应按 WP-A2 先验证顶层 `N06RawEnvelope`，再定位并校验各 Target。顶层坏 JSON、实际截断、未下发索引分别使用 `n06_json_parse_failed`、`n06_output_truncated`、`n06_target_reference_invalid`。可定位坏目标生成 `JEV_FAILED` outcome，遗漏已下发目标为 `JEV_MISSING_TARGET`。合法但未激活的类别仅进 `isolated_categories` 并记 `category_out_of_active_scope`，其余合法候选保留。 |

保留受拒原始回包及诊断作为审计材料。事实输入只取通过身份校验的有效值和内核按规则生成的失败状态。旧槽已关闭后的重放、重复响应或超时迟到回包均不能覆盖已封存终态。[D05 §7.10–8.6][d05n04] · [WP-A2 §7.1–7.3][a2err] · [WP-A2 校验入口][n06]

N04 使用保留对象成员对的解码器。顶层重复成员或重复 `target_index/question_index` 导致整个 Attempt 的 `INVALID_OBSERVATION_WIRE`。任务身份可定位时，任务对象的重复成员使该任务进入 `error`；不唯一的 `field_key` 同样隔离该任务。已定位字段内的重复成员（含嵌套值）生成 `DUPLICATE_FIELD_MEMBER` 与字段 `ERROR`，保留合法兄弟字段和任务。成员先后次序不影响诊断与事实，审计保留原始字节。N06 继续使用 WP-A2 的既有解析入口。

### 3.5 BundleSceneHooks、交付与诊断全序（P1-3、P2-1）

`SceneHookAdapter.execute(SceneHookRequest) → SceneHookReply | AdapterFailure`。每个 Bundle Hook 的 `hook_id, hook_version, scope, execution_ref, required`、实际 Adapter 完整版本、非空 `run_on` 阶段集由 `M3.1/2` 封签。允许的阶段仅为 `post_quality_rejected`、`post_clean_frame`（涵盖 A/B）、`post_evaluated`。内核先封存相应底层 `ImageInferenceResult` 再派发适用 Hook，每图每个命中的 Hook 一次，按 `hook_id` 归档。`frame` 使用当前帧，`scene` 另核对受锁场景上下文引用。前置锁失败、N01 技术失败、尚待 AST 交付或 D05 `FAILED` 均无上述适用阶段。Clean Frame 尽管激活集为空，适用 Hook 仍执行，Rule GLOBAL 工具调用数为 0。

`SceneHookRequest` 绑定图 ID、部署摘要、完整 Hook 身份、阶段、`sealed_inference_digest`、输入内容引用及其摘要。`hook_call_id="hook:" + H([image_execution_id, deployment_digest, hook_id, hook_version, phase, sealed_inference_digest])`。回包按 §3.4 复验该调用槽和逻辑请求摘要。`SceneHookReceipt` 的必填字段为 `image_execution_id, deployment_digest, hook_id, hook_version, adapter_ref, scope, phase, required, hook_call_id, logical_request_digest, sealed_inference_digest, status, output_refs, issue`。`status=succeeded` 时 `issue=null`，输出为已核验的类型化引用（允许空数组）。`status=failed` 时 `output_refs=[]`、`issue` 非空。无回包／超时／身份错配时由内核以原请求身份封存失败回执。未配置此阶段仅记录节点跳过原因。Hook 限定写入自己的回执与产物，原图、事实、计数、AST 与已有比较保持封存值。

所有适用 Hook 都完成或到锁定超时后汇总。可选失败收录到 `warnings` 并照常交付。任一必需 Hook 失败均返回 `ImageExecutionProtocolFailure(code=REQUIRED_SCENE_HOOK_FAILED, stage=scene_hook, sealed_inference=<完整底层对象>, hook_receipts=[…], issues=[…])`。完整对象包括底层的状态、原因、计数、归档引用和已有比较。仅传摘要不满足交付。多个失败按下述全序保留，底层质量拒收、零违规 Clean Frame 或 EVALUATED 均可独立 JSON 回读。终态 Hook 的回执保存于交付层，避免与 `sealed_inference_digest` 循环引用。[D05 §0.4.4–0.4.6、API-07][d05clean]

**诊断全序。** `ExecutionIssue` 的规范字段含 `stage, code, target_instance_id, entry_id, path, attempt_index, source_ref, severity, details`。`source_ref` 为稳定来源（请求、任务、entry、Hook 调用、目标归档键或部署锁），`details` 为按错误码区分的类型化规范数据。先取规范正文 `C`，去掉派生摘要及运维信息，再按 `(stage_order, code, target_instance_id, entry_id, path, attempt_index, source_ref, H(C), canonical_bytes(C))` 升序输出。最后一项在摘要相等但正文有别时仍给出确定顺序。整数按数值，字符串按 Unicode 码点，`path` 使用规范路径字符串，字节按无符号字典序，可空项按 `null` 在先。相同语义字节的记录保留出现次数。`stage_order` 从前到后固定为 `bind, preflight, n01, n02, n03, planner, n04, n05, ast, n06, archive_ast, comparator, scene_hook, delivery`。排序只用于交付与摘要，主错误码使用 §3.2 的优先表。

规范档案包含原始模型 Wire 字节的内容引用、运行身份、来源、终态与稳定原因。墙钟时间、耗时、供应商请求／运行 ID、HTTP 头与带这些值的自由文本写入独立运维记录，以稳定调用 ID 关联。规范档案、回执、`H(C)`、计划与部署摘要均排除这些字段及由这些字段派生的引用。跨版本测试直接比较规范档案 UTF-8 原始字节。原始模型输出发生真实变化时仍保留它的新摘要。[WP-A1 §9.7][a1trace] · [WP-A345 §4.3][a5prov]

## 4. 负责人裁定 · M3.1 唯一执行口径

### 4.1 裁定 1　工程投影随 `M3.1/2` Bundle 封签

编译协议固定为 `M3.1/2`。`bundle_hash` 覆盖除自身外的全部语义字段，包含 M2.2 已有资产、策略正文与独立锁、目录、规则与计划，并加入下列只读投影。每个引用使用 `AssetVersionRef` 完整三元组，运行面无控制面回查。[D03 §3.2–3.3、§7.6][d03manifest] · [D05 §11.7–11.11][d05manifest] · [M2.2 封签][m22]

- 逐节点 `NodeAdapterBinding` 明确 `stage`、角色／逻辑槽、I/O 协议版本、实际 Adapter、Renderer、适用的 ModelBinding 及其版本。无模型的角色显式标注。每个可执行工具、前置条件解析器、Hook 均有唯一的受锁绑定。角色名和绑定成员共同参与规范摘要。
- 固化 N02 选择语义、N06 类别候选语义、按确切 Subject 版本解析的 Grounding Profile、Master／Component 有序投影、完整 Tool 输入与输出契约（含所有 fact key 的 Canonical Type 与 nullable）、实现版本与产物摘要。N05 模板仍保留 `expected_output_fact_keys`，Rule 的 Required 沿用 AST 编译依赖。
- 固化条件解析器 `evaluator_version_ref`、条件语言／取值版本、类型化的局部前驱边及其来源，固化执行配置正文与 `execution_config_digest`。清单继续携带质量策略、Renderer、Adapter、ModelBinding 及 Hook。工程正文和角色引用的独立核验先于安装绑定。

`M2.2/1` 由原事实回放入口按原 Schema 读取。`bind_deployment` 与 `run_image` 首先检查编译协议，收到该版本即返回部署域的 `UNSUPPORTED_BUNDLE_VERSION`，所有 Hook、Adapter、模型、AST 与比较次数为 0。旧包不能经补默认字段或外置松散配置进入图核。[现有编译态][bundle] · [M2.2 发布边界][m22]

控制面发布和 `CompiledBundle.model_validate` 共用 `RuleRevisionBody`、`ToolRevisionBody` 的 D03 规范语义摘要。验包从实际选择正文、候选定义、冻结 AST、声明 Question 的 required 位和作用域、局部 ToolPlan 绑定及模板重建 Rule 正文；从完整工具输入、输出、实现标识与版本重建 Tool 正文。输出覆盖所有字段的类型、nullable 和字段说明。两个摘要均与源资产清单中的精确版本引用核对。声明 Question 的 required 位由 `required_question_refs` 保留，AST 字段依赖的 Required 仍取原编译结果。既有 D03 已发布摘要以及 `M2.2/1` 回放格式沿用原口径。

### 4.2 裁定 2　绑定期与图入口分别核验

绑定顺序为版本分派、Bundle 原字段重验及正文封签、核对独立 `expected_bundle_digest`、核对 `policy_lock`（Ranking 与 Mapping 正文及精确引用）、核验执行配置和各角色的安装实物。注册表提供受信安装描述及只读 callable 绑定，描述包含角色、协议及实际产物摘要。核验为元数据／内容读取，不执行组件。每个必需槽恰好解析一次，未绑定、角色不符、版本／摘要不符均产生具名详情。失败返回 `DeploymentBindFailure(code, issues, expected_refs, actual_refs)`。

`RegistrySnapshotRef=(registry_id, revision, snapshot_digest)`，其中 `snapshot_digest=H(["M3.1/registry/1", registry_id, revision, ordered_installed_descriptors])`。描述按 `(stage_or_role, slot_id, asset_id, version, content_hash)` 排序，同一槽的歧义拒收。`BoundDeployment` 固化协议版本、Bundle 摘要、独立策略锁、执行配置摘要、该快照引用和解出的有序角色绑定（含实际产物锁）。`deployment_digest=H(["M3.1/deployment/1", compiler_version, bundle_digest, policy_lock, execution_config_digest, registry_snapshot_ref, ordered_resolved_bindings])`。角色互换会改变身份，即使可执行组件集合相同。序列化描述不是安装凭据，图入口须从实际持有的受信只读快照复核。

`run_image` 在第一个 Hook、Renderer 或 Adapter 前，复算 Bundle、配置、绑定句柄与部署摘要，独立比较调用方的两份期望锁，并与本次注册表的 `registry_id/revision/snapshot_digest` 和实际角色解析逐项核对。绑定 A 的句柄配注册表 B 即拒收，包括相同软件由不同快照身份提供的情况。相同逻辑快照的持久化副本须通过相同验证。冻结的绑定表贯穿该图，禁止中途切换。

| 情况 | 部署域错误码（绑定失败或图级 preflight 失败） |
| --- | --- |
| 编译协议不支持 | `UNSUPPORTED_BUNDLE_VERSION` |
| Bundle 正文封签失败或与外部期望 Bundle 摘要不符 | `BUNDLE_DIGEST_MISMATCH` |
| 独立排序／映射锁与已验 Bundle 不符 | `PROVENANCE_MISMATCH` |
| Registry 快照、执行配置、组件／工具产物、角色或 I/O 版本不符 | `ENGINEERING_LOCK_MISMATCH` |

同一检查发现多项问题时保留其诊断，主码取上述首个可判定阶段。绑定期与图级门禁使用部署协议类型。图级带真实图 ID，无需构造目标。名称相同的枚举值保持所属类型独立。D05 `InferenceFailureCode` 只承载推理终态，WP-A5 `ComparisonErrorCode` 只承载有真实目标的 P0。`DeploymentBindFailure` 和 `ImageExecutionProtocolFailure` 均不构造 D05 业务失败或 WP-A5 业务比较。[D05 §10.6][d05result] · [WP-A5 §3.6、§4.5][a5p0] · [M1.2 策略锁][m12]

### 4.3 裁定 3　N05 边类型、条件与完整汇总

编译态每条边标明 `order_only` 或 `data`。前者没有消费键。后者为每个消费位置锁定 `(predecessor_step, fact_key, consumer_input_path, use)`，其中 `use` 为 `condition` 或 `argument`，并核对生产／消费类型。实例化成 `(predecessor_entry_id, successor_entry_id, kind, reads[])` 后随图计划封签。两类边的并集等于原 `dependency_entry_ids`，保留规则局部来源、GLOBAL/TARGET 扇出与汇集。相同物理边兼有两种用途时保留全部数据读项，顺序约束仍成立。去重继续按 D05 四元组。若合并后同一消费位置出现不能一致解析的生产者、参数或条件输入，阻断编译或拒收外部计划。[D05 §3.3–3.4][d05tools] · [M2.2 工具模板][m22]

调度按以下顺序确定每个 entry 的终态。先等所有实际前驱终态，再用受锁解析器核验表达式及条件输入。表达式非法为 `PLAN_ERROR/ERROR`。能从真实输入证明 `not_satisfied` 的，含一个与结论无关的失败前驱时，按 §3.3 留证跳过。其余情况下，必要的前驱输出不可用或条件为 `unknown`，后继为 `FAILED/UNAVAILABLE`、工具 Adapter 调用 0 次。条件已满足且必要数据可用时执行。纯顺序前驱失败只解除等待，对可独立执行的后继无失败传播。本 entry 超时封存 `FAILED/UNAVAILABLE`，未受影响分支继续。真实工具成功的空结果映射见 §2.3。

`S` 为 `SUCCEEDED` 或 `SUCCEEDED_NO_FACT` 的 entry 数，`K` 为有已验证证明的 `SKIPPED_PRECONDITION_UNMET` 数，`F` 为 `FAILED` 或 `PLAN_ERROR` 数。合法跳过表示对已有 entry 的条件求值得到了终态，空物理计划的 entry 数为零。计划存在时每个 entry 恰有一个最终 outcome。中间态不计入终态数。全表按行判定。

| 物理计划与计数 | `N05ExecutionStatus` |
| --- | --- |
| 已发现整份执行计划非法 | `FAILED`，保留 `PLAN_ERROR` 及可定位 entry 的原因。外部计划身份／封签未通过时直接在 Planner 门禁拒收。 |
| 有效计划，entry 总数为 0 | `SKIPPED` |
| 有 entry 且尚未开始调度 | `PLANNED` |
| 调度已启动，仍有任何 entry 未终结 | `RUNNING` |
| 全部终结，`F=0, S>0`（可有跳过） | `COMPLETED` |
| 全部终结，`F=0, S=0, K>0`（全部合法跳过） | `COMPLETED` |
| 全部终结，`F>0, S+K>0`（含仅跳过与失败、成功＋跳过＋失败） | `PARTIAL_FAILED` |
| 全部终结，`F>0, S+K=0` | `FAILED` |

共同门禁只读取 N05 终态。每条 Rule 如何消费具体事实仍按 A3 的 Required／Optional 判定。[D05 §3.6–3.9、§10.5][d05toolstatus] · [WP-A3 §1.6–1.9][a3facts]

### 4.4 裁定 4　N04 模型 Attempt 与零任务对账

`ObservationAttemptRecord = ModelObservationAttemptRecord | ZeroTaskReconciliationRecord`，以必填 `kind` 为唯一判别字段，两个分支均 `extra="forbid"`。`kind=model_observation_attempt` 对应实际全图模型调用，`provider_called=true`、`attempt_index≥1`，含待决调用身份、调用状态、合法情况下的模型 Envelope 或失败材料及对账。容量预检单列 `CapacityPreflightRecord`。`kind=zero_task_reconciliation` 由 Runtime 本地生成，下面是**完整字段集**。模型 Wire、供应商 Envelope、`invocation_id`、`raw_response_ref`、供应商请求 ID 均不属于这个分支。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ZeroTaskReconciliationRecord", "type": "object", "additionalProperties": false,
  "required": ["kind","image_execution_id","deployment_digest","bundle_digest","plan_digest","active_evaluation_count","expected_task_ids","task_outcomes","facts","attempt_index","final_attempt_id","provider_called","retry_state","final_reconciliation_status","final_invocation_status","retry_exhausted"],
  "properties": {
    "kind": {"const":"zero_task_reconciliation"}, "image_execution_id": {"type":"string","minLength":1},
    "deployment_digest": {"$ref":"#/$defs/digest"}, "bundle_digest": {"$ref":"#/$defs/digest"}, "plan_digest": {"$ref":"#/$defs/digest"},
    "active_evaluation_count": {"type":"integer","minimum":1},
    "expected_task_ids": {"$ref":"#/$defs/emptyList"}, "task_outcomes": {"$ref":"#/$defs/emptyList"}, "facts": {"$ref":"#/$defs/emptyList"},
    "attempt_index": {"type":"integer","const":0}, "final_attempt_id": {"type":"string","pattern":"^n04-zero:sha256:[0-9a-f]{64}$"},
    "provider_called": {"const":false}, "retry_state": {"const":"converged"},
    "final_reconciliation_status": {"const":"completed"}, "final_invocation_status": {"type":"null"}, "retry_exhausted": {"const":false}
  },
  "$defs": {"digest":{"type":"string","pattern":"^sha256:[0-9a-f]{64}$"},"emptyList":{"type":"array","maxItems":0}}
}
```

设 `P` 为从已验 Bundle、原始 Grounding、真实命中与合法评估**重新投影**后，按 §4.7 复算的 `image_plan_digest`。记录的 `plan_digest` 必须等于 P。`final_attempt_id = "n04-zero:" + H(["M3.1/n04-zero/1", image_execution_id, deployment_digest, bundle_digest, P])`。真实模型 Attempt 的 ID 另有命名空间。`attempt_index=0` 专用于本地空对账，物理模型调用数与重试预算消耗均为 0。RetrySummary 的 `attempt_ids=[final_attempt_id]` 指向可读取的本地记录，`final_invocation_status=null`。

**启动谓词。** 前置锁、计划及 N05 终态是共同前提。定义 `A=plan.active_evaluations`、`T=plan.observation_tasks`（即 `expected_n04_tasks`）。零任务对账的必要且充分计划条件为 `expected_n04_tasks == [] and active_evaluations != []`。`A==[]` 在 Planner 处走 Clean Frame，两种记录均不生成。`A!=[]` 时仅以下两行可放行 N06 与 AST。[D05 §10.2–10.5][d05retry] · [WP-A3 §1.5][a3facts]

| 已验计划 | 启动必须满足的条件 |
| --- | --- |
| `A!=[]` 且 `T!=[]` | 必须是最终 `ModelObservationAttemptRecord`，与当前图、部署、计划、确实派发的 Attempt 一致。`CONVERGED`、非空 `final_attempt_id`，且最终对账为 `COMPLETED` 或 `PARTIAL_COMPLETED`。 |
| `A!=[]` 且 `T==[]` | 必须是上述零任务分支，全部常量成立，图／部署／Bundle／P 完全一致，`active_evaluation_count=len(A)>0`，空数组与重建计划逐项一致，`final_attempt_id` 可复算且内容可取回。纯工具 Rule 仍执行实际 N05，常量 Rule 可同时有空工具计划 `SKIPPED`。两者均执行有效目标 AST/N06。 |

把零任务记录放到有真实 T 的计划，或者替换图／计划后自行重算记录 ID，即使 JSON Schema 可以通过，也一律在门禁拒绝并返回 `ImageExecutionProtocolFailure(PROVENANCE_MISMATCH, reason=INVALID_ZERO_TASK_RECONCILIATION)`。M1/M2 纯事实回放中原有的可空 Attempt 引用继续适用。

**零任务 JSON 样例。** 原索引 0 的 `O0001` 有一条常量规则，重建计划有一个有效评估、零观测任务、零工具入口。下列数组是该例上游子摘要已固定时用于复算 P 的完整输入，顺序见 §4.7。它是文档测试向量。生产门禁逐项重建这些上游投影。

```json
[
  "M3.1/image-plan/1",
  "img-zero-001",
  "sha256:acc3b33f287da86ce9a3954d72e5f39533695733c583fe958172eb2e27e4cfb4",
  "sha256:b0da0a0462eba61906c0ac302150ba3bb2b348eb6e70a6e408f7944a15ffa8c1",
  "sha256:fee50791dbcc3bd9df7913cf97decef19672755d092845c2ddce0eadf9d3cab3",
  "sha256:757b99d81f26b90cec19ae7d6e538412047855137ab2a95bc3bddcf80e938e67",
  "sha256:41e88b743041243d16b4bee30703110a82cc0199c8c53f65524ae4df4d823752",
  "sha256:31ec281bb2630b57b826d5ef2f560208e36a7ccc3c0e78b889d2ab76e9cbc87f",
  "sha256:c4bdf91cad6472944ae700868515569db41af820607574dc4b61e3349d2b90e5",
  "sha256:cf4584dd3d94b5e83d484715704fd3e5c83020b73ac15514f6c7f9bd5950362f"
]
```

以下对象即 `ZeroTaskReconciliationRecord` 的完整回读样例。

```json
{
  "kind": "zero_task_reconciliation",
  "image_execution_id": "img-zero-001",
  "deployment_digest": "sha256:acc3b33f287da86ce9a3954d72e5f39533695733c583fe958172eb2e27e4cfb4",
  "bundle_digest": "sha256:b0da0a0462eba61906c0ac302150ba3bb2b348eb6e70a6e408f7944a15ffa8c1",
  "plan_digest": "sha256:4b312c96fe08bff7b5ae4b56a98eab2693643c958551414d8d39cb2a1fd7ac3f",
  "active_evaluation_count": 1,
  "expected_task_ids": [],
  "task_outcomes": [],
  "facts": [],
  "attempt_index": 0,
  "final_attempt_id": "n04-zero:sha256:25f02fc84b3407d6397f002c48b0b51e5d540c7a734413546bac1aee89692844",
  "provider_called": false,
  "retry_state": "converged",
  "final_reconciliation_status": "completed",
  "final_invocation_status": null,
  "retry_exhausted": false
}
```

### 4.5 裁定 5　两路并行、三段共享、按回执发布

单目标 Bundle 入口 `adjudicate_bundle_target` 与 `run_image` 共同复核实际 Bundle／请求的独立策略锁，按对应协议调用同一 Planner 投影并和受锁计划逐项比较（包括任务、前驱、摘要），再从该计划及同图最终 Attempt／Execution 投影各目标的事实与 `(rule_ref, step_key) → template_step_id → entry_id` 绑定。外部计划自行重封签也须通过重建。已有 `adjudicate_target` 直接接收已物化的上下文与快照，复用同一策略比较、身份检查及以下三个函数，保持公开签名。持有 Bundle 的调用方共用上层准备操作。[M2.2 物理计划与锁][m22] · [M1.3 移交][m13] · [目标入口][target]

| 共享函数 | 输入与唯一效果 |
| --- | --- |
| `evaluate_target_ast(verified_target_inputs) → TargetASTExecution` | 仅评估该目标的全部激活规则一次，通过既有 `evaluate_rule`／`aggregate_judgments` 得到 Evidence、节点 Trace、Judgment 和摘要。 |
| `handoff_target_ast(artifact, archive) → ArchiveReceipt` 或具名写入故障 | 仅移交已物化产物，按 §3.2 的主键／摘要核验回执。重交无需模型输入、Raw N06 或 AST 编译对象。旧 API 的 `archive_ast` 继续接受原回调，完成回调即完成其原有同步移交。图级持久回执由正式档案接口返回。 |
| `compare_resolved_target(verified_target_inputs, artifact, outcome, policy_lock)` | 接收一次图级解析得到的 `TargetValidationOutcome`，只构造 Provenance 并调用既有 `compare_target`。继续执行 P0，保留可用性矩阵与索引。 |

单目标调用保留“先交付 AST，再处理调用方给定的原始 N06”的顺序，坏 JSON 仍传播 `N06ImageFailure`。图级调用对 N06 原始 Wire 只解析一次，与 AST 分支独立，按 §3.2 等待归档。重交只操作第二段和持久检查点。两路启动的验收使用互相等待的可控屏障，物理 N06 在 AST 全部归档之前可以开始。[D05 §14.3][d05dag] · [WP-A2 §7][a2err] · [M1.2 执行裁定][m12]

### 4.6 裁定 6　执行配置、容量、N01 技术故障与 run ID

`execution_config_digest=H(规范执行配置正文)` 同时入 Bundle 和部署根。配置按角色固定 N04 重试预算与终止规则、N04/N06 容量估算器版本、联合输入预算及上限、节点／工具超时、N01 质量测量和 SoM 渲染口径。每次预检保留估算、上限、配置摘要和请求摘要。超过上限的对应节点物理模型调用 0 次、模型预算消耗 0、`retryable=false, retry_exhausted=false`，整图根因是 `N04_CAPACITY_EXCEEDED` 或 `N06_CAPACITY_EXCEEDED`，不拆分请求。N06 容量拒绝仍等待已启动的 AST 归档。一次实际派发占用一次模型调用配额，重试预算另按已发起的重试计。N04 的真实响应截断归该 Attempt `RECONCILIATION_FAILED` 再走重试策略。N06 的真实响应截断是已消耗一次调用的 `N06_FAILED/n06_output_truncated`，保留原始响应引用。单次不可重试的 N04 失败和真正耗尽重试的失败分别保留 `retry_exhausted=false/true`，根因不变。[D05 §10.2–10.6][d05result] · [D05 R2-O07/O10/O11][d05open] · [RETRY/API 验收][d05api]

`N01TechnicalFailure` 是图入口独立返回变体，必含 `kind=n01_technical_failure, image_execution_id, deployment_digest, stage=n01, attempt_id, logical_request_digest, issue, trace_refs`。`issue` 区分调用失败、超时、入站身份失配、测量结构非法。其分支不构造质量实测终态或 `InferenceFailureCode`。真实质量测量得到的 `IMAGE_QUALITY_REJECTED` 才生成 D05 `REJECTED`。

`tool_run_id = "tool-run:" + H(["M3.1/tool-run/1", image_execution_id, entry_id, attempt_index])` 由 Runtime 在本图执行时分配。本版每个物理 entry 一次执行决定，序号固定为 1。未调用供应商而证明跳过／本地失败也有终态 run，`provider_called=false`。请求、回包核验、最终事实与 Trace 复用同一 ID。供应商实际 ID 单列运维记录。N04 重试、乱序完成及 AST 重交均不会改变 run ID。[D05 §3.4、§3.7、§10.4][d05tools]

### 4.7 裁定 7　双目录、受锁图计划与 Grounding 来源

入 Planner 前，对每个拟激活评估查当前 N03 原始记录，核对图、`target_instance_id`、`target_kind` 及完整 `evaluation.applicable_subject_ref == grounding_row.subject_ref`，并核对该 Rule 已被 N02 命中、允许该 Subject 与范围。即使替换后的 Subject 也在 Rule 白名单内，来源不等仍拒绝。重复、悬空成员或错图来源不得产生评估。仅对核验后的 `(rule_ref, target_instance_id)` 建立评估。[D03 §6.1–6.2、V11-O01/O12][d03nodes] · [D05 §9.1–9.4][d05plan] · [现有 Planner][planner]

- `grounding_catalog` 覆盖全部实际候选。新建索引按 `(target_kind, target_instance_id)` 分配，已锁定原索引原样保留。富行包含 `target_ref_index, target_instance_id, target_kind, subject_ref, bbox, member_target_ids, visual_anchor, source_ref`，成员按稳定 ID 排序，来源可回查。`G=H(["M3.1/grounding/1", image_execution_id, rich_rows按原索引])`。
- `n06_request_catalog` 是同图有效评估目标的唯一投影，每行只含 `target_ref_index, target_instance_id, target_kind`，保留原稀疏索引。`N=H(["M3.1/n06-targets/1", image_execution_id, request_entries按原索引])`。映射覆盖每个 Grounding 行，字段为 `target_instance_id, grounding_index, n06_index`。被选中时二索引相等，未选中时 `n06_index=null`。`M=H(["M3.1/catalog-map/1", image_execution_id, mapping_rows按grounding_index])`。两目录各自唯一，并校验有效目标到映射的双射。
- 上述目录、映射正文及其摘要同时封签。`base_plan_digest` 是既有 `BundleImagePlan` 的规范投影摘要（`target_planning_snapshot_hash`），固定激活集、任务和物理计划。新字段在外层封签，避免循环摘要。`E=H(["M3.1/physical-edges/1", typed_edges])`，边按 `(successor_entry_id, predecessor_entry_id)` 排，读项按 `(consumer_input_path, fact_key, use)` 排。`plan_digest = image_plan_digest = H(["M3.1/image-plan/1", image_execution_id, deployment_digest, bundle_digest, image_input_digest, base_plan_digest, G, N, M, E])`。`image_input_digest` 是锁定的原图内容摘要。所有摘要和输入数据复算相等后才启动采集。Clean Frame 留富目录与空请求视图的摘要，不构造 WP-A2 非空模型。质量拒收记录 Planner 未执行。

`N06RequestContext.target_catalog` **固定取 `n06_request_catalog`**，其 `entries` 即实际下发的行，`catalog_digest=N`。例如完整图目录为 `{0,1,2}`，本次请求只有 `{0,2}`。返回索引 `1` 时，无法对本次请求对账，整图 `N06_FAILED/n06_target_reference_invalid`，AST 归档齐全后 `comparisons=[]`。同一合法响应仅返回 `0` 时，对应 `2` 的 outcome 为 `JEV_MISSING_TARGET/n06_target_missing`，索引 `0` 正常比较。不得回补 `1`、将 `2` 重编号为 `1`，或从完整目录为未知返回猜目标。Question／Category 的 Bundle 固定索引同样保留。[WP-A2 §2.6–2.7、§7][a2err] · [现有图目录][catalog] · [分层校验][n06] · [D03 OPEN 项来源][d03open]

## 5. 验收矩阵

所有用例从公开入口运行。图级用例将正式编译样本经 JSON 回读后绑定到只读测试注册表，注入记录请求与调用计数的内存 Adapter 与归档接收器。Planner、事实投影、AST、聚合、N06 解析及 Comparator 使用真实实现。每个并发用例用事件屏障控制完成顺序。每个失败用例同时核对主返回类型、原因及副作用。

### 5.1 原有 12 组回归

| 场景 | 必须断言的可观察结果 |
| --- | --- |
| B01　正常全链路，多目标、多类别 | 至少 2 个目标 × 2 个类别。N02/N03/N06 各 1 次，N04 每 Attempt 1 次。准备一个 GLOBAL 前驱和两目标的 TARGET 后继，两侧规则局部名为 `detect`／`scan`。断言 GLOBAL 一次、同一 TARGET 内共享、跨目标物理入口不同、拓扑前驱已终态。两条别名 Trace 反查同一 `entry_id/tool_run_id/fact_id`，每个目标的所有类别归档可读。覆盖一致违规和一致非违规（含 A2 Case 02 的审计候选）。 |
| B02　N01 质量门控 | `REJECTED`、`DEGRADED+reject` 均得质量拒收，后续推理调用为 0，适用的终态 Hook 另行计数。`DEGRADED+continue` 记录质量后继续。模拟 N01 技术故障验证独立错误路径。 |
| B03　N02 零命中。N03 零目标。N03 仅检出无关主体 | 分别断言 N03 调用为 0、1、1，`target_count` 为 0、0、实际检出数。三者评估数与违规数为 0，GLOBAL/TARGET、N04、N06、AST、Comparator 均 0 次。命中、空集摘要、节点 skip 原因和独立 Hook 轨迹可回读。N02/N03 调用异常另断言 `N02_FAILED`／`N03_FAILED`。 |
| B04　工程预检与独立策略锁 | 对 Adapter、Renderer、ModelBinding、Tool、质量策略及外部策略锁逐项进行缺失／错版本／仅改哈希测试。另测相同锁错误角色、绑定歧义、坏 Bundle、全都合规。错锁与坏 N06 响应同时设置时，前置失败胜出，任何 Adapter 调用、AST 移交与业务比较均为 0。复用 M2.2 外部计划重封签仍拒绝的反例。 |
| B05　N04 对账与重试 | 第一次对账失败，第二次完整或部分成功。仅最终 Attempt 的事实可见，N05 执行数和计划摘要相同。分别测未知索引／键、重复任务、缺字段、类型错、全局目录错。不可重试失败和耗尽失败有相同根因码而 `retry_exhausted` 不同。N04 最终失败仍能读到已完成 N05，双判断路径均未启动。 |
| B06　共同门禁与容量 | 用可控执行器先完成 N04 或先完成 N05，两种顺序都在共同门禁后才启动两路。非空评估、空 N04 只凭 §4.4 的本地零任务对账放行。N04/N06 容量超过阈值均保留预检快照且对应 Adapter 调用为 0。区分实际输出截断。 |
| B07　工具单步失败、超时和有效空结果 | 在同图加入无关成功分支，验证它的事实与裁决保留。共享步骤失败时 Required 类别 `UNAVAILABLE/FAILED`，Optional 类别 `PARTIAL` 并可由 `FALSE AND UNKNOWN` 吸收。另测 `SUCCEEDED_NO_FACT`、显式 `UNKNOWN`、nullable `NULL`、有／无不适用证明、`PLAN_ERROR`、成功缺键、迟到的超时回包。逐项核对 outcome、Evidence、Trace、N05 汇总及 `AST_PARTIAL_FAILED` 分区。 |
| B08　DAG 与身份负例 | GLOBAL→TARGET 前驱最后返回仍不能被越过。有 TARGET→GLOBAL 汇集时等待全部对应激活前驱。仅 `precondition_digest` 不同的两个步骤保持隔离。检测外图 fact、错误 run、删除前驱后自重封签的计划以及重复最终 outcome。 |
| B09　N06 图级失败与归档 | 两个有效目标分别含正常／失败 Rule。令 N06 请求异常、超时、坏 JSON、截断、全局无法对账分别先于最后一个 AST 完成。断言每图至多一次 N06 物理请求，归档有效目标集合完全相等，每个目标一次。每个 `rule_trace_ref` 回读原有节点、来源、Judgment 与 Evidence。图级 `FAILED/N06_FAILED`、outcome 空，Comparator 调用为 0，N04/N05 和 N06 尝试可查。为既有单目标 API 提供坏 JSON 时仍抛 `N06ImageFailure`。 |
| B10　N06 局部失败与归档接收故障 | 可识别坏目标、遗漏目标、类别越出激活范围与正常目标同图，验证 A2 隔离、M1.2 P3/P4 及其余目标的业务比较。另令第二份 AST 移交失败，验证主返回 `ARCHIVE_WRITE_FAILED`、已确认和待重交集合分离，重交同文得原回执，异文得 `ARCHIVE_CONFLICT`。 |
| B11　双版本与字节复测 | Python 3.11.14 × Pydantic `2.14.4`／`2.7.0` × `PYTHONHASHSEED=7`／`53`，使用相同原图、执行 ID 和回放记录。对同一份原始回放，反转已解码的目标／评估集合、注册项以及独立工具完成次序。稳定索引、请求字节、已归一的事实／Trace、有效与失败输出及图级归档逐字节相等。Schema 独立导出，所有新型及结果 `model_dump_json()` → `model_validate_json()` 无损。 |
| B12　架构与五项门禁 | 两版运行 `ruff check src/ tests/`、`mypy --strict --no-incremental src/`、`pytest -q tests/architecture/test_layer_boundaries.py`、`pytest -q`、`python -m jimu.contracts.verify_schemas`。静态和干净进程审计 contracts 对三包的 `loaded=[]/imports=[]`，runtime 对 compiler/control_plane 同样为零。图级入口再审计网络客户端及推理 SDK 零导入、无网络运行。 |

### 5.2 二次复审增加的 8 组组合反例

| 场景 | 输入、观察点与必须成立的断言 |
| --- | --- |
| X01　交叉注册表、角色互换与旧包 | 分别合法绑定 A/B。将 A 的句柄与 B 的注册表传给 `run_image`，即使组件内容相同、仅快照身份不同，也须返回 `ImageExecutionProtocolFailure(ENGINEERING_LOCK_MISMATCH)`。分别以相同组件集合、互换两个协议兼容角色的合法安排重新封签，两个 `deployment_digest` 必须不同，交叉使用旧句柄失败。同一 `M2.2/1` 样本通过既有事实回放，交给图绑定或图入口则得 `UNSUPPORTED_BUNDLE_VERSION`。为失败输入预置坏 N06，仍断言 Hook、Renderer、N01–N06、AST、归档和 Comparator 调用全部为 0。 |
| X02　必需 Hook 与三种前置短路 | 同一 `required=true` Hook 在适用阶段各执行一次并返回失败。质量拒收的底层为 `REJECTED/IMAGE_QUALITY_REJECTED`，目标数／评估数／违规数为 `null/0/null`。N02 零命中的底层为 Clean Frame，计数 `0/0/0`、N03 调用 0。N03 真实产生 1 个无关目标的底层同为 Clean Frame，计数 `1/0/0`、N03 调用 1。三者主返回均为 `REQUIRED_SCENE_HOOK_FAILED`，`sealed_inference` 回读与成功 Hook 时的同一底层结果一致，N04、Rule GLOBAL/TARGET、N06、AST、Comparator 调用均为 0。另以 EVALUATED 和同一 Hook 验证已有比较及回执完整。把 Hook 改为可选时仅新增告警。 |
| X03　跨 Attempt 迟到与 N05 并发失败 | Attempt 1 超时，Attempt 2 仅含合法 B，封存后才送达 Attempt 1 的字段 A。同时 N05 一步成功、一步失败。断言仅 Attempt 2 可供消费，A 为 `MISSING`、B 为 `KNOWN`，旧 A 的来源只在 Attempt 1 审计可见。N05 为 `PARTIAL_FAILED`，各 entry 执行一次，原计划摘要及已封存输出不变。再分别让最终请求不可用、最终响应无法对账：主码须为 `N04_UNAVAILABLE`、`N04_RECONCILIATION_FAILED`。单次不可重试与重试耗尽分别为 `retry_exhausted=false/true`。已完成 N05 的成功与失败 entry/run 均可回查，AST、N06、Comparator 启动数全为 0。 |
| X04　真实零任务、伪证及容量／截断 | 编译并运行纯工具 Rule、常量 Rule、Clean Frame。前两者均有真实评估，逐字段 JSON 回读 §4.4 的零任务记录，复算 P 与 `final_attempt_id`，N04 Provider 调用与预算均为 0。纯工具 Rule 的真实 N05 运行，常量 Rule 的空工具计划为 `SKIPPED`，两者均启动 AST/N06。Clean Frame 无 Attempt、无判断。用已派生非空任务的计划伪造自洽的零任务记录并重算 ID，须得到 `PROVENANCE_MISMATCH/INVALID_ZERO_TASK_RECONCILIATION`，双判断零启动。另令 N06 预检超限，须为 `N06_CAPACITY_EXCEEDED`、调用 0、预算消耗 0、不可重试。若响应实际截断，则实际模型调用 1 次，占用一次调用配额，返回 `N06_FAILED/n06_output_truncated` 并有原始响应引用。两次均收齐 AST 回执且没有目标比较。 |
| X05　数据边、顺序边与前置证明 | 同一 GLOBAL 执行失败，一个 TARGET 的必要参数读其输出且无法证明条件为假，另一个只有顺序边。二者都等待 GLOBAL 终态。前者 Adapter 0 次、`FAILED/UNAVAILABLE`，后者 1 次并成功。交换已归档证明的图 ID、`entry_id`、条件摘要或实际前驱 run，即使重算证明摘要也拒收，诊断 `INVALID_PRECONDITION_PROOF`。仅用该 entry 的受锁解析器证实 `not_satisfied` 才写 `NOT_APPLICABLE`。另断言 `invalid → PLAN_ERROR/ERROR`、无法判定且缺必要数据为 `FAILED/UNAVAILABLE`。按 §4.3 逐例断言零入口为 `SKIPPED`，全合法跳过为 `COMPLETED`，跳过＋失败及成功＋跳过＋失败均为 `PARTIAL_FAILED`，全失败为 `FAILED`。 |
| X06　回包串槽、嵌套模型与局部隔离 | 同图两个实际已派发且同工具版本的 entry 互换回包。各原槽均拒收，其他 entry 正常，两份回包中事实均未入集。分别用字典和真实嵌套 `model_copy` 实例携带非法 `AssetVersionRef.version=""`，断言 N03 在发布目录前得同一 `N03_FAILED`，后继调用 0。N04 合法字段伴随未知键时仅冗余键被隔离并告警，若另缺预期字段则该字段为 `MISSING`。三份 N06 数据分别验证：未下发索引 1 为整图 `n06_target_reference_invalid`，可定位坏目标 0 为 `JEV_FAILED` 且合法目标 2 继续，目录内未激活类别仅有 `category_out_of_active_scope`、同目标合法候选保留。 |
| X07　N06 坏响应与第二目标归档写失败 | 令两目标的坏 JSON 与第二目标写入失败分别先完成，两个时序须交付相同主类型 `ImageExecutionProtocolFailure(ARCHIVE_WRITE_FAILED)`、`observed_n06=N06_FAILED/n06_json_parse_failed`、`confirmed_receipts` 仅含第一目标的回执、`pending_target_ids` 仅含第二目标 和相同的规范回执／错误清单。每个 AST 各算 1 次，N06 调用与解析各 1 次，Comparator 为 0。改为第二目标已落盘但回执丢失，恢复时查证全部已确认键，对这个待确认键取回原回执。补齐后发布原 `N06_FAILED`、`comparisons=[]`，模型、求值和解析增量均为 0。首次交付遇到已有异文 AST 行时断言存储 `ARCHIVE_CONFLICT`、原内容及回执不变，未齐的图仍交付 `ARCHIVE_WRITE_FAILED`。同图已存在另一份交付封条时按 §3.2 拒绝异文封条。再以 N06 运输失败重跑，保留独立运输原因。 |
| X08　稀疏目录、诊断全序、双路并发与跨环境字节 | Grounding 有 3 个目标，仅下发原索引 `{0,2}`。合法响应只回 0 时，2 为 `JEV_MISSING_TARGET/n06_target_missing`、0 正常、1 无评估，完整目录仍有 3 行。另用同一 Rule 均允许的两个 Subject 互换目标的评估来源并重算摘要，须在 Planner 前得到 `PROVENANCE_MISMATCH`，采集和判断均未启动。反转先前排序键相同而 `attempt_index`、稳定来源或规范详情不同的诊断，保持相同内容重复次数，比较规范数组原始字节。共同门禁两侧设置独立“已启动／放行”屏障，AST 和 N06 都须在对方允许完成前报告已启动。Python 3.11.14 下让两版 Pydantic × 种子 7/53 各用干净新进程回放，打乱目标输入和并行完成顺序，并改变运维时钟、耗时与供应商 ID。直接比较成功及复合失败规范档案与诊断的 UTF-8 原始字节，四组全部相等。另查 `run_image` 的反向包、网络客户端及宿主推理 SDK 导入和新增加载均为空，录制回放实际网络调用为 0。独立 Schema 进程对另外三包同为 `imports=[]/loaded=[]`。 |

B01–B12 与 X01–X08 均属于实施后的验收门禁，WP-A1、WP-A2 和 WP-A345 归档夹具作为只读基准。[D05 §12][d05tests] · [WP-A345 §5 正反例][a345cases] · [仓库门禁][agents]

[agents]: ../../AGENTS.md#L39
[d05clean]: frozen/D05_R2.2.2.md#L203
[d05result]: frozen/D05_R2.2.2.md#L2482
[d05plan]: frozen/D05_R2.2.2.md#L2202
[d05api]: frozen/D05_R2.2.2.md#L3006
[d05manifest]: frozen/D05_R2.2.2.md#L2832
[d05dag]: frozen/D05_R2.2.2.md#L3103
[d05n04]: frozen/D05_R2.2.2.md#L1801
[d05tools]: frozen/D05_R2.2.2.md#L479
[d05toolstatus]: frozen/D05_R2.2.2.md#L895
[d05retry]: frozen/D05_R2.2.2.md#L2378
[d05open]: frozen/D05_R2.2.2.md#L3038
[d05tests]: frozen/D05_R2.2.2.md#L2873
[d03eng]: frozen/D03_V1.1.md#L499
[d03manifest]: frozen/D03_V1.1.md#L1451
[d03nodes]: frozen/D03_V1.1.md#L746
[d03n06]: frozen/D03_V1.1.md#L1104
[d03n04]: frozen/D03_V1.1.md#L830
[d03open]: frozen/D03_V1.1.md#L1658
[a1facts]: frozen/WP-A1_V1.1.md#L675
[a1trace]: frozen/WP-A1_V1.1.md#L1972
[a2wire]: frozen/WP_A2_Ranking_Schema_V1.1.md#L63
[a2err]: frozen/WP_A2_Ranking_Schema_V1.1.md#L789
[a2rank]: frozen/WP_A2_Ranking_Schema_V1.1.md#L611
[a3facts]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L318
[a4]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L831
[a5p0]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L1405
[a5prov]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L2273
[a5failure]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L2471
[a345cases]: frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#L2527
[m12]: DECISIONS_M1_2.md#L1
[m13]: DECISIONS_M1_3.md#L21
[m22]: DECISIONS_M2_2.md#L3
[manifest]: ../../src/jimu/contracts/engineering_manifest.py#L53
[bundle]: ../../src/jimu/contracts/bundle.py#L86
[catalog]: ../../src/jimu/contracts/image_plan.py#L16
[astarchive]: ../../src/jimu/contracts/wp_a1_trace.py#L401
[planner]: ../../src/jimu/runtime/bundle_planner.py#L137
[target]: ../../src/jimu/runtime/target_adjudication.py#L24
[n06]: ../../src/jimu/runtime/n06_ranking.py#L272
[boundaries]: ../../tests/architecture/test_layer_boundaries.py#L12

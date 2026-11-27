# M1.2 契约执行补充

契约负责人已就 M1.2 评审中的 P0-1、P0-3 作出以下裁定。适用范围为同一 Target 从 N06 判断到 WP-A5 闭环的运行、序列化和验收。凡涉及这两项的冻结示例、§3.9 的优先级说明及工程约束中的 P3 表述，以本页为执行口径。[WP-A2 §5、§9](frozen/WP_A2_Ranking_Schema_V1.1.md) · [WP-A3/A4/A5 §3～5](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md) · [D05 §6、CMP-22](frozen/D05_R2.2.2.md)

## P0-1　NON_VIOLATION 的比较集合与 P5

N06 保存模型原始位置、规范化后的原始排名、策略截取的 `active_ranking` 和 `mapping_audit`。Case 02 的有效候选分为 0.55，非违规分为 0.85，margin 为 0.10。N06 输出 `NON_VIOLATION`，审计排名仍含该候选。

对于 `NON_VIOLATION`，Comparator 的有效违规类别集合 J 取空集。其他判定沿用有序的 `active_ranking`。主状态、类别差异和 Top-K 指标统一使用 J。类别差异覆盖 J 与 AST 四个分区的并集，按 `category_id ASC` 输出。原始 JEV 对象随合法闭环保留。

| Case 02 对应的 AST | 主状态 | 可核对的结果 |
| --- | --- | --- |
| 正常，存在触发类别 | `EXISTENCE_CONFLICT` | 触发类别为 `AST_TRIGGERED_JEV_MISSED`，有效 JEV 计数为 0 |
| 正常，全部未触发 | `AGREE_NON_VIOLATION` | 两侧有效集合均空，分母为零的比率为 null |
| 无触发类别，含不确定类别 | `AST_UNCERTAIN` | 命中 P4，保留不确定类别 |
| 部分求值失败 | `AST_PARTIAL_FAILED` | 命中 P3，保留全部 AST 分区，指标为 null |

D05 的 P3 处理已经报告的执行失败和 AST 聚合失败，P4 处理不确定性。轮到 P5 时，真实的 JEV 内部语义违约按 CMP-22 输出 Target 级 `JEV_FAILED`，例如声明 `VIOLATION` 却没有有效候选。该 Target 的输出 JEV 可用性记为 `FAILED`，闭环中的 JEV 对象、有效引用和 Top-K 指标均为空。可用 AST 及其差异完整保留。上游 N06 审计记录仍可单独追溯。

## P0-3　两侧可用性与闭环

输入和闭环显式携带 `jev_availability`、`ast_availability`。某侧标为 `AVAILABLE` 时，其对象及 Provenance 中对应的引用都必须存在。其余可用性取值要求该侧对象和引用均为 null。对象与引用相矛盾的输入在 P0 返回 `ComparisonProtocolFailure(PROVENANCE_MISMATCH)`。

| JEV | AST | 主状态 | JEV 对象及引用 | AST 对象及引用 |
| --- | --- | --- | --- | --- |
| MISSING | MISSING | `BOTH_MISSING` | null | null |
| AVAILABLE | MISSING | `AST_MISSING` | 必备 | null |
| FAILED | MISSING | `JEV_FAILED` | null | null |
| FAILED | AVAILABLE | 按下节 AST 分区确定 | null | 必备 |
| MISSING | AVAILABLE | `JEV_MISSING_TARGET` | null | 必备 |
| AVAILABLE | AVAILABLE | 按 P3～P7 裁决 | 必备 | 必备 |

最后一行描述双方均可用的输入。若 JEV 模型或语义复检失败，按其实际可用性生成闭环。

## P0-1 复审补充　JEV 失败时的 AST 主状态与输出

P0 先核验策略锁、身份与引用。上游已报告的目标级 `FAILED`，以及 Comparator 将 JEV 导出为 Python 数据后重新校验模型或语义发现的失败，统一记为 `jev_availability=FAILED`。当 `ast_availability=AVAILABLE` 时，主状态和失败侧的字段形状分别按下表和下述约束确定。

| AST 分区 | 主状态 |
| --- | --- |
| 全部失败 | P3 `AST_FAILED` |
| 部分失败，含任意成功分区 | P3 `AST_PARTIAL_FAILED` |
| 全部求值成功，无触发且有不确定类别 | P4 `AST_UNCERTAIN` |
| 其余全部求值成功的组合 | P5 `JEV_FAILED` |

上述四行都要求 `jev_judgment`、`provenance.jev_judgment_ref` 和 `topk_metrics` 为 null，包括 P4。差异仅取自可用 AST 及其证据，按类别排序。AST 失败类别使用 `AST_FAILED`，其余已求值类别使用 `AST_ONLY_JEV_UNAVAILABLE`。每条差异的 `jev_rank` 和 `jev_score` 均为 null，AST 状态和引用完整保留。每种结果都必须通过 `TargetComparisonResult` 严格校验及 JSON 无损回读。JEV 可用时，P3/P4 仍要求通过复检的 JEV 对象和非空审计引用，P4 的 Top-K 指标完整生成。

WP-A345 §5 Case 06 的 O006 属于第二行。冻结夹具记录的主状态为 `JEV_FAILED`，运行验收采用本裁定的 `AST_PARTIAL_FAILED`。该用例的其余字段和 O007 的完整结果逐项按冻结样例核验。

## P0 策略锁与运行入口

`jimu.runtime.comparator.compare_target` 是公开裁决入口。调用方从已锁定的 Bundle/Planner 快照提供 `ComparatorPolicyLock`。对每个传入的 JEV 对象，P0 分别核对 `ranking_policy_ref` 和 `non_violation_mapping_policy_ref`，后者对应锁中的 `mapping_policy_ref`。两份引用均逐项比较 `asset_id`、`version`、`content_hash`。任一不一致即输出 `PROVENANCE_MISMATCH` 并结束该 Target 的比较。接收已生成闭环时，Schema 只验证记录内部一致性。独立的 Bundle/Planner 锁由运行入口核验。

## M1.2 必备导出清单

每个单元格登记该模块须导出 JSON Schema 的类型名。导出门禁按完整模块名和类型名核对以下 43 项，并检查契约包的公开导出。枚举和字段约束随引用它们的模型导出。[机器清单](../../src/jimu/contracts/verify_schemas.py)

| `jimu.contracts` 子模块 | 必备类型 |
| --- | --- |
| `base` | `StrictModel`、`FiniteScore`、`AssetVersionRef` |
| `evaluation` | `RuleTargetEvaluation`、`ResolvedFactRef` |
| `wp_a2_wire` | `FiniteUnitFloat`、`RawCategoryEvidence`、`RawRankedCategory`、`RawTargetJEVResult`、`N06RawModelOutput`、`N06RawEnvelope` |
| `wp_a2_runtime` | `BundleCategoryCatalog`、`BundleCategoryEntry`、`RuntimeTargetReferenceCatalog`、`TargetReferenceEntry`、`EvidenceRef`、`VisualRegionRef`、`ObservationFactEvidenceRef`、`ToolFactEvidenceRef`、`ResolvedCategoryCandidate`、`RuntimeRankedCategory`、`IsolatedCategoryRecord`、`N06RankingPolicy`、`NonViolationMappingPolicy`、`NonViolationMappingAudit`、`TargetJEVJudgment` |
| `wp_a2_validation` | `IndexedEvidence`、`N06RequestContext`、`TargetValidationOutcome` |
| `wp_a3_evidence` | `CompiledRuleFieldDependency`、`CompiledRuleToolDependency`、`EvidenceDependencyRef`、`CategoryEvidenceCompleteness` |
| `wp_a4_ast` | `RuleJudgment`、`CategoryCoverage`、`TargetASTSummary` |
| `wp_a5_comparison` | `ComparatorInput`、`ComparatorPolicyLock`、`ComparisonProvenance`、`ComparisonProtocolFailure`、`PerCategoryDiff`、`TopKMetrics`、`TargetComparisonResult` |

C3 负责 `CompiledBundle` 及不可变编译快照。WP-A1 的 `RuleASTDefinition`、递归 AST 节点及 `TruthValueModel` 归入 R1 的表达式和三值求值契约，C3 消费 AST 定义作静态检查。上述类型登记到后续 M2 集成验收范围，由对应工单扩充必备清单。[WP-A1 §5～7](frozen/WP-A1_V1.1.md) · [里程碑映射](../../AGENTS.md)

## Golden 验收口径

Schema 命令检查导出、输入与期望输出的结构、冻结 JSON 的字节一致性，以及 WP-A2 §9 的文字投影。运行测试通过 N06、证据汇总、AST 聚合及 Comparator 的公开入口逐对核验 11 组样例。WP-A2 Case 02 的输入已经是有效候选，测试用包含 0.55 的阈值重建 Wire 请求。简写的资产引用、执行身份、来源路径和策略锁在测试中补全。WP-A345 Case 06 在同一次 N06 请求内执行两个 Target。[运行级 Golden 测试](../../tests/runtime/test_golden_runtime.py)

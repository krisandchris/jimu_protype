# M2.2　确定性 Bundle 编译与单图实例化

## 发布边界与封签

编译入口先通过 M2.1 发布完整性校验。场景清单中所有资产以类型和精确版本入包。完整 Question 和 Category 目录按业务 ID 升序从 0 编号。场景激活范围选出本次可执行的规则，每条规则由 WP-A1 编译入口检查。运行时 Planner 提供同图评估集，集合只能收紧到场景允许的类别、目标粒度和适用主体。空评估集产生空工具计划，目标沿用 Clean Frame 短路。[D05 §0.2、§4.3、§9、§11](frozen/D05_R2.2.2.md) · [M2.1 发布范围](DECISIONS_M2_1.md)

Bundle 的业务身份取场景 ID，源发布清单的完整版本引用单独保存。协议版本 M2.2/1 固定目录顺序及摘要算法。bundle_hash 覆盖导出的全部字段，仅排除自身，包括输入版本锁、策略全文及比较锁、编译规则、目录和计划。这个值也供 D05 的 bundle_digest 使用。分类目录摘要覆盖有序目录项，Question 目录摘要覆盖完整有序定义，compiled_tool_plan_digest 覆盖协议版本和全部模板。摘要使用 M2.1 的规范 UTF-8 JSON 与带 sha256: 前缀的小写十六进制 SHA-256。对象键排序、负浮点零归一化，集合先按明确的业务键排序，表达式左右位置及参数数组保序。入包字段和运行计划都支持直接校验封签和 JSON 回读。本次交付覆盖 M2.1 发布清单可提供的确定性裁决输入。[D03 §7](frozen/D03_V1.1.md) · [D05 §11.8～11.11](frozen/D05_R2.2.2.md)

所有正式 `CompiledBundle` 均须携带并封签 `engineering_manifest`，已有事实回放也须提供受锁的工程清单。清单包含 ModelBinding、Renderer、Adapter 的完整版本引用、质量策略全文与有序场景 Hook。质量策略摘要覆盖除自身摘要外的所有字段。缺省或传入 null 时，`compile_bundle` 返回 `missing_engineering_manifest`，不签发 Bundle。已有 Bundle 回读时同样要求此字段存在且有效。[D03 §3.2、§7.1](frozen/D03_V1.1.md) · [D05 §0.4～0.5、§11.10～11.11](frozen/D05_R2.2.2.md)

发布封签与 Bundle 回读共用两份策略的语义投影。两者都纳入 `asset_type`、`policy_id`、`version`。Ranking 纳入 `top_k`、`min_candidate_score`、`tie_break_rule`，Mapping 纳入 `mode`、`margin`、`empty_ranking_non_violation_threshold`。策略自身的摘要、描述和声明态展示及生命周期元数据沿用 M2.1 的排除口径。Bundle 对每份策略重新计算正文摘要，核对正文的版本引用、独立 `policy_lock` 及 `source_assets` 中唯一对应的版本引用。重新封签整包仍须通过这项核对。[M2.1 规范哈希](DECISIONS_M2_1.md) · [WP-A2 §4～5](frozen/WP_A2_Ranking_Schema_V1.1.md)

编译器通过公开入口 `validate_declarative_snapshot(..., read_version=1)` 读取发布资产。同一次校验成功后，`snapshot` 提供含未激活资产的完整只读快照，`published_inputs` 提供按业务键排序的声明视图。校验失败时仅交付原发布门禁的问题清单。N04/N05 规划器消费该版本的只读视图，编译层对控制面的导入白名单登记在架构测试中。[发布接口](../../src/jimu/control_plane/publication_v1.py) · [四包边界门禁](../../tests/architecture/test_layer_boundaries.py)

## N04 Question 与字段依赖

Question Definition 按完整生产者版本去重，保留完整 Prompt 和输出字段。O03-06 要求同一 Question ID 的不同版本阻断发布。规则保留原始 Question scope，BOTH 在字段采集计划展开为 OBJECT 和 OBJECT_GROUP。GLOBAL 归属 N05 工具。字段需求键由 Question 版本、字段名、具体目标粒度和查询摘要组成。查询摘要固定观测定义与结构化 Prompt。每个来源保留 category_id、规则版本、AST 路径以及该规则对该字段聚合的 Required。合并行的 Required 取 any，各规则仍使用各自的 Required。单图物理事实身份沿用 (target_instance_id, question_id)，每个 Question 一次输出完整字段。规则在原始 scope 外无法消费其他规则取得的事实，缺失处理沿用 A3。[WP-A1 §2.6](frozen/WP-A1_V1.1.md) · [D05 §7.2、§7.5～7.8、O03-06](frozen/D05_R2.2.2.md)

## N05 模板与单图物理身份

通过 M2.1 完整工具版本锁校验后，编译器严格以 (tool_id, tool_scope, param_digest, precondition_digest) 分组。参数与前置条件分别使用规范 JSON，缺省前置条件取 JSON null 的摘要。O05-22 分离不同前置条件，O05-23 合并四项相同的模板。模板 ID 从精确工具锁、作用域及这两个摘要确定性派生。每条 Rule 保存局部 step_key 到 template_step_id 的绑定及局部前驱。计划保存来源与模板依赖并集，检查合并后的自依赖和环。每个局部工具链须连接到 AST 引用的步骤。同链的前驱可供执行取值，后继可向 N06 提供证据，完全游离的工具链报告 orphan_tool_step。工具可产出的事实键来自已锁定的 Tool Schema。[D05 §3.2～3.3、§11.7、O05-22/23](frozen/D05_R2.2.2.md)

物理 entry_id 在运行面取得图像与有效 Rule × Target 后生成。其签名包含图像执行 ID、模板 ID 和目标 ID，GLOBAL 使用 null。同图同模板的 GLOBAL 执行一次，TARGET 按具体目标分别实例化。当前输入绑定按 M2.1 已锁定的结构化 JSON 字面值实例化。物理依赖按实际激活来源的局部前驱展开，同图 GLOBAL 对 TARGET 前驱收集对应来源的有效目标。单图计划另行封签，包含编译模板摘要、图像、物理入口与实际依赖。tool_run_id 由最终执行记录提供。目标入口将物理绑定交给 M1.3，并在 N06 前通过 archive_ast 移交已完成的 AST 产物。比较继续使用独立的 ComparatorPolicyLock。[D05 §3.4](frozen/D05_R2.2.2.md) · [M1.3 步骤绑定与归档](DECISIONS_M1_3.md) · [M1.2 比较策略锁](DECISIONS_M1_2.md)

O05-23 同时适用于异名局部步骤。两条规则的 `detect` 和 `scan` 四项去重键相同时指向同一模板。同图同作用域的两条归档 Trace 各自保留局部步骤名，并可回查同一物理入口、事实与工具运行记录。[D05 §3.2～3.4、O05-23](frozen/D05_R2.2.2.md)

目标入口可接收整图的最终 N04/N05 记录。它核对图像、最终执行和计划身份，再按目标的观测任务及规则实际绑定的物理入口投影。这样，同图中只供其他目标命中规则使用的 GLOBAL 结果也有明确归属。[D05 §3.4、§7.8](frozen/D05_R2.2.2.md)

图级 `ImageTargetCatalog` 接受 N03 零目标。零目标、零评估时，Planner 输出封签的空 N04 任务集和空 N05 物理计划。目录按原 `target_ref_index` 排序，保留索引与目标的绑定。进入 N06 裁决时才构造 WP-A2 的非空目标目录。[D05 §9.1、§9.4](frozen/D05_R2.2.2.md) · [WP-A2 §2](frozen/WP_A2_Ranking_Schema_V1.1.md)

目标入口先复验 Bundle，再核对调用方提供的独立策略锁。错锁立即返回 P0 `PROVENANCE_MISMATCH`，此时尚未构造事实快照、执行 AST 或读取 N06。锁一致时，入口根据已验 Bundle、该图目标目录及激活集，复用 Planner 重建完整投影，逐项核对 N04 任务与 Question 索引、N05 物理入口、前驱边及两级摘要。外部计划自行重算摘要也必须通过投影校验。通过上述核验后，坏 N06 JSON 仍先完成一次 AST 归档，再传播 `N06ImageFailure`。[D05 §3.4、§6.4、§7.8](frozen/D05_R2.2.2.md) · [M1.3 归档裁定](DECISIONS_M1_3.md)

## 验收入口

| 项目 | 公开入口与回归 |
| --- | --- |
| 问题版本锁 O03-06、工具隔离 O05-22、工具合并 O05-23 | `compile_bundle`。[编译回归](../../tests/compiler/test_bundle_compiler.py) |
| Bundle 与单图计划封签、JSON 回读、27 项 M2.2 必备 Schema | `CompiledBundle`、`BundleImagePlan`、`ImageTargetCatalog`。[模型回归](../../tests/contracts/test_bundle_contracts.py) |
| 单图工具身份与目标裁决、坏 JSON 归档、P0 策略锁 | `plan_bundle_image`、`adjudicate_bundle_target`。JEV 缺失时仍可核对 N06 请求的策略锁。[运行面回归](../../tests/runtime/test_compiled_bundle_closure.py) |

# JIMU 契约索引

## 冻结契约

按仓库约定，优先级 1 最高。同一工作包的实现和验收使用下表所列版本。D05 中引用的 D03 V1.2 在本仓库映射到 D03 V1.1。Batch 02-A 细化条款沿用 D05 R2.2.2 的执行 DAG 和 Comparator Priority 0～7。[仓库工程约束](../../AGENTS.md)

| 优先级 | 冻结契约 | 适用里程碑与条款 |
| --- | --- | --- |
| 1 | [WP-A1 V1.1](frozen/WP-A1_V1.1.md) | M0 资产引用取自 §2.1。R1、C3 使用 Rule AST 类型系统、静态检查与依赖提取。 |
| 1 | [WP-A2 V1.1](frozen/WP_A2_Ranking_Schema_V1.1.md) | §2 定义 Wire 与 Catalog，§3～7 定义运行态判断、版本化策略与错误分级，§9 给出五个验收用例。 |
| 1 | [WP-A3/A4/A5 V1.1](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md) | M0 共用 §0.2 的严格模型配置。R3 使用 §1～2 的证据完整性与 AST 聚合。R4 使用 §3～7 的比较规则与验收用例。 |
| 2 | [D05 R2.2.2](frozen/D05_R2.2.2.md) | 运行态与 C3 的编译基线，§0 定义声明态、编译态与运行态边界。 |
| 3 | [D03 V1.1](frozen/D03_V1.1.md) | C1～C3 的资产与编译基线，§5.1 定义跨资产引用的版本锁定。 |

## M1.2 执行补充

契约负责人裁定了 WP-A2 非违规审计排名在 Comparator 中的解释、P5 语义失败，以及双方可用性与对象引用的六种组合。执行补充同时登记 P0 策略版本锁、43 项必备 Schema 和后续里程碑归属。[M1.2 契约执行补充](DECISIONS_M1_2.md)

## M1.3 与 WP-A1 验收样例

M1.3 实现 R1 表达式、静态检查和运行求值。复审补充登记 Rule 局部步骤到物理 entry 的绑定、N06 前的 AST 归档、数值边界与生产编译上限。§10 的五个编号用例共六对夹具，覆盖合法引用、类型阻断、Required 优先、Optional 未知和 GLOBAL 身份边界。[M1.3 执行约定](DECISIONS_M1_3.md) · [WP-A1 夹具](fixtures/wp_a1/)

## M2.1 声明态与发布门禁

场景发布清单锁定各资产版本、类别选择及 N06 两份策略。控制面在交给编译器前重算语义摘要，核对生命周期、作用域和引用闭合。[M2.1 执行裁定](DECISIONS_M2_1.md)

## M2.2 编译与单图实例化

编译器读取 V1 只读发布快照。所有正式 `CompiledBundle`（含纯事实回放）均须携带并封签 `engineering_manifest`。Bundle 回读分别核对 Ranking、Mapping 正文与独立版本锁。图级 Planner 支持零目标，目标裁决在进入 AST 和 N06 前核对外部策略锁与单图计划投影。M2.2 登记 27 项必备 Schema。[M2.2 执行裁定](DECISIONS_M2_2.md)

## M3.1 图级执行与 Adapter 协议

工程锁、双目录、N04/N05 共同门禁、归档恢复和场景 Hook 遵循七项已签收裁定。M3.1 登记 87 项必备 Schema。图级入口消费 `M3.1/2`，`M2.2/1` 继续用于事实回放。B01–B12 与 X01–X08 构成图级验收矩阵。[M3.1 执行裁定](DECISIONS_M3_1.md)

## WP-A2 验收样例

第 01、04、05 组的输入保存 §9 的完整 Wire JSON。第 02 组使用原文的 Active Ranking 与映射参数。第 03 组使用三个同分类别的无序输入和确定性排名。期望值均来自对应案例的文字说明。[WP-A2 §9](frozen/WP_A2_Ranking_Schema_V1.1.md#9-minimal-positive--negative-json-examples)

| Case | 验收重点 | 输入 | 期望输出 |
| --- | --- | --- | --- |
| 01 | 保留三个 Raw 候选，阈值与 Top-K 后保留两个 Active 候选。 | [输入](fixtures/wp_a2/case_01.input.json) | [输出](fixtures/wp_a2/case_01.expected.json) |
| 02 | `0.85 >= 0.55 + 0.10` 映射为 `NON_VIOLATION`。 | [输入](fixtures/wp_a2/case_02.input.json) | [输出](fixtures/wp_a2/case_02.expected.json) |
| 03 | 同分按 `category_id ASC` 排列。 | [输入](fixtures/wp_a2/case_03.input.json) | [输出](fixtures/wp_a2/case_03.expected.json) |
| 04 | Target 0 同时保留分数越界和 Catalog 外索引两个原因。 | [输入](fixtures/wp_a2/case_04.input.json) | [输出](fixtures/wp_a2/case_04.expected.json) |
| 05 | Target 0 注入运行态字段，产生 Target 级 Schema 校验失败。 | [输入](fixtures/wp_a2/case_05.input.json) | [输出](fixtures/wp_a2/case_05.expected.json) |

**样例与正式 Schema 的边界**

- WP-A2 的 `FiniteUnitFloat` 先通过共享 `FiniteScore` 校验，再将合法数值显式表示为浮点数。A3～A5 和共享基类继续使用保持数值类型的 `FiniteScore`。
- Case 02 保留非空 Active Ranking 供审计。Comparator 将有效违规集合视为空集，按 AST 结果计算主状态、差异和指标。[P0-1 裁定](DECISIONS_M1_2.md)
- §9 省略的 Catalog、版本、执行身份和证据坐标由运行测试的上下文提供。正式入口要求调用方提供请求快照及策略。Evidence Index 在各来源内独立解析，允许稀疏索引。
- §7.3 规定了 Target 状态。此处使用 `target_ref_index`、`status`、`jev_judgment` 与 `error_codes` 记录逐目标结果。多个独立错误按结构校验、Catalog 校验顺序保留。

## WP-A3/A4/A5 验收样例

每行的两个 JSON 文件分别保存 §5 的输入与期望输出。文件保留原文的字段、数组顺序、数值精度和 `null`。这些样例使用已解析的运行态事实投影。[§5 原文](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md#5-minimal-positive--negative-json-examples)

校验器将每对文件与冻结 JSON 逐字节核对，并校验发布的输入与输出结构。运行测试补全省略的引用和身份，核验计数、分区、差异与指标。比率允许集合公式的完整结果，以及 Case 04 示范的十位小数表示。

| Case | 验收重点 | 输入 | 期望输出 |
| --- | --- | --- | --- |
| 01 · A3 | Category 级隔离。A 为 `UNAVAILABLE`，消费 GLOBAL 工具事实的 B 为 `COMPLETE`。 | [输入](fixtures/wp_a345/case_01.input.json) | [输出](fixtures/wp_a345/case_01.expected.json) |
| 02 · A3 | Required `UNKNOWN` 得到 `COMPLETE`，Required `MISSING` 得到 `UNAVAILABLE`。 | [输入](fixtures/wp_a345/case_02.input.json) | [输出](fixtures/wp_a345/case_02.expected.json) |
| 03 · A4 | `PARTIAL_FAILED` 保留成功与失败类别，以及按类别排序的两条 Trace 引用。 | [输入](fixtures/wp_a345/case_03.input.json) | [输出](fixtures/wp_a345/case_03.expected.json) |
| 04 · A5 | AST 触发类别位于 JEV 第 2 名，Top-K 完整覆盖，主状态为 `AGREE_TOPK_RANK_DIFF`。 | [输入](fixtures/wp_a345/case_04.input.json) | [输出](fixtures/wp_a345/case_04.expected.json) |
| 05 · A5 | JEV 判断无违规，AST 触发一个类别，主状态为 `EXISTENCE_CONFLICT`。 | [输入](fixtures/wp_a345/case_05.input.json) | [输出](fixtures/wp_a345/case_05.expected.json) |
| 06 · A5 | 按复审裁定，O006 的 JEV 可用性为 `FAILED`，主状态为 `AST_PARTIAL_FAILED`，O007 独立得到 `AGREE_NON_VIOLATION`。[执行补充](DECISIONS_M1_2.md) | [输入](fixtures/wp_a345/case_06.input.json) | [冻结输出](fixtures/wp_a345/case_06.expected.json) |

## Schema 与夹具验收

在 Python 3.11+ 虚拟环境中，从仓库根目录安装开发依赖并运行门禁。

```bash
python -m pip install -e '.[dev]'
ruff check src/ tests/
mypy --strict src/
pytest -q
pytest -q tests/architecture/test_layer_boundaries.py
python -m jimu.contracts.verify_schemas
```

最后一条命令校验全部 17 对样例，将 JSON Schema 按完整 Python 类型名输出到标准输出，将统计写到标准错误。可用 `--contracts-dir` 指定含 `frozen/` 和 `fixtures/` 的契约目录。样例核对或 Schema 导出失败时，命令以非零状态退出。

## M3.2 停车示例宿主接入

停车场景 v2 发布两条规则的 N02 初筛配置、N03 别名投影及 N04 双 PNG 编码。N06 的联合能力试验保留原始模型回答、归档和试验身份。[M3.2 执行约定](DECISIONS_M3_2.md) · [停车样例与复测说明](../../examples/m3_2_parking/README.md)

对象级 N06 协议共 14 项必备 Schema，包含评分原文归档失败记录和带签发包的工具执行记录。每图一次原生调用，按目标实际激活的 Rule 采集原分，按受锁阈值发布完整命中集合。[N06 协议、阈值与错误分级](DECISIONS_M3_2.md#n06-对象级规则匹配object-rule-matchv1)

N02 v3 默认发布 Router 主体结果，可选在同一次整图调用中发布主体和逐规则原分。新增 4 项正式主体与联合评分 Schema。[N02 模式和派发口径](DECISIONS_M3_2.md#n02-主体与规则候选模式)

N02 v4 将模式接入 `run_image` 的 N01 逐图任务上下文，单一部署同时锁定主体与增强能力。新增 4 项任务输入、规则目录与归档 Schema。[逐图选择与执行身份](DECISIONS_M3_2.md#n02-v4-逐图任务开关)

## 事项 35 N04 坐标分片

新版 N04 由部署显式选择 `n04-coordinate-shards/1`。它定义单答案观察、原图坐标分片和整帧原子提交，沿用旧版的图执行依赖顺序。[N04 坐标分片协议 v1](N04_COORDINATE_SHARDS_V1.md)

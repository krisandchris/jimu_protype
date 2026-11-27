# M1.3　Rule AST 与目标闭环的执行约定

## 编译快照与接口

Rule 级编译上下文提供精确锁定的 Question 字段、Tool 输出及本 Rule 的 ToolPlanStep。可空性来自字段 Schema。字段的 Required 完全由 AST 的声明按 `any` 聚合。每条编译绑定保存 A3 既有依赖、Canonical Type 和可空性，供证据解析、求值和后续 C3 打包共用。操作符注册表版本为 `WP-A1/1.1`，实现 §6–7 的四个一元与十四个二元操作符。枚举比较按值域，数组按元素，Object 按字段名、类型与必备性匹配。数值范围及长度用于校验值。EQ/NE 遵循相同类型签名，混合 Integer/Number 提升适用于有序比较和算术。IS_NULL/IS_NOT_NULL 接受可空事实或显式带类型的 null，IS_NOT_APPLICABLE 检查事实节点。[WP-A1 §1～2、§6～8](frozen/WP-A1_V1.1.md) · [D03 输出字段](frozen/D03_V1.1.md)

根节点深度记 1，编译入口默认最多 64 层、1024 个节点，含数组字面量元素。超限及缺失操作数使用冻结码 `invalid_ast_schema`。节点 ID 和来源路径须唯一，保留作者的来源路径，事实声明路径须与其节点路径一致。结构不完整的输入按 JSON 位置诊断。重复引用同一事实时，保留每个路径。重复的目录键、冲突的绑定与悬空引用产生结构化编译错误。错误按路径、错误码、消息排序。

## 最终事实与证据

求值消费 D05 最终结果的已解析事实快照。每条事实携带生产者精确版本、实际 fact ID、运行身份和最终 N04 attempt 或 N05 execution 引用。快照允许当前目标和同图 GLOBAL 事实。快照可消费 A3 §1.5–1.6 已解析的事实，也可携带 N05 最终步骤的执行结果。工具 FAILED 映射为 UNAVAILABLE，SUCCEEDED_NO_FACT 映射为 UNKNOWN，PLAN_ERROR 映射为 ERROR。跳过步骤须有前置条件不成立及确定性证据引用才映射为 NOT_APPLICABLE。Trace 保留产生该状态的 execution、entry 与 run 引用。缺少事实且无其他终态解释时记为 MISSING。KNOWN 值依编译字段复核，nullable 空值转为 NULL，类型错误转为 ERROR。几何值在此内部接口用坐标数组表达，类型中的 geometry_kind 与 coordinate_system 来自精确锁定的生产者字段。point 为坐标对，bbox 为四个坐标，line 与 polygon 为坐标对序列。对象与数组依锁定的递归字段定义校验。[D05 §8.8](frozen/D05_R2.2.2.md) · [WP-A345 §1.4～1.11](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md)

同一份解析结果生成 A3 EvidenceDependencyRef 和 A1 的逐依赖 Trace。A3 依赖 ID 使用冻结的 `question:field` 或 `tool:step:fact` 格式。Trace 另存完整 ResolvedFactRef、事实状态与 Required 标志。缺行时，Judgment 的不可用引用指向该解析身份。Required 失败时保留全部依赖审计，逻辑节点列表为空。通过预检后按左、右、父节点的后序记录参与求值的节点，两个操作数均求值。除数已知为零时记录该节点的路径、输入来源及冻结错误码。非有限算术结果按 FAILED 处理，错误码为 `ARITHMETIC_NON_FINITE`。[WP-A1 §3～5、§9](frozen/WP-A1_V1.1.md)

## 裁决与验收

A1 直接产生 A4 的类别级 `RuleJudgment`。三值 JSON 为 `true`、`false`、`unknown` 三个字符串，分别映射到 `TRIGGERED`、`NON_TRIGGERED`、`UNCERTAIN`。失败有独立的错误码。规则 Trace 的内容引用连同类别裁决进入 A4，再进入 A5 的类别差异。目标入口核对编译依赖的生产者版本与 Bundle 中的 Question/Tool 锁，按 Planner 的激活集执行，空集跳过该目标。整图 N06 错误沿用整图错误通道。A5 继续使用外部策略锁与 M1.2 的可用性和主状态矩阵。[WP-A345 §2～4](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md) · [M1.2 裁定](DECISIONS_M1_2.md)

WP-A1 §10 的五组原文输入/输出逐字节归档。Case 05 的第二组 GLOBAL 非法输入/输出单列为 `case_05_invalid`，Case 03 的禁止输出由回归测试排除。Case 03/04 的简写事实由测试补上生产者、运行身份和字段 Schema，再经正式编译与求值入口核对。[五组冻结用例](frozen/WP-A1_V1.1.md#10-minimal-positive--negative-json-examples)

## Schema 门禁

M1.3 的显式清单增加 45 项，覆盖 10 项 Canonical Type、26 项 AST／引用／编译结构和 9 项三值／运行审计结构。导出总数为 88。每次运行还验证 §6.3 数组字面量、一元与二元递归节点和嵌套 Canonical Type 的 JSON 回读。[必备清单](../../src/jimu/contracts/verify_schemas.py)

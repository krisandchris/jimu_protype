# M1.3　Rule AST 与目标闭环的执行约定

## 编译快照与接口

Rule 级编译上下文提供精确锁定的 Question 字段、Tool 输出及本 Rule 的 ToolPlanStep。可空性来自字段 Schema。字段的 Required 完全由 AST 的声明按 `any` 聚合。每条编译绑定保存 A3 既有依赖、Canonical Type 和可空性，供证据解析、求值和后续 C3 打包共用。操作符注册表版本为 `WP-A1/1.1`，实现 §6–7 的四个一元与十四个二元操作符。枚举比较按值域，数组按元素，Object 按字段名、类型与必备性匹配。数值范围及长度用于校验值。EQ/NE 遵循相同类型签名，混合 Integer/Number 提升适用于有序比较和算术。IS_NULL/IS_NOT_NULL 接受可空事实或显式带类型的 null，IS_NOT_APPLICABLE 检查事实节点。[WP-A1 §1～2、§6～8](frozen/WP-A1_V1.1.md) · [D03 输出字段](frozen/D03_V1.1.md)

根节点深度记 1，编译入口的硬上限为 64 层、1024 个节点，含数组字面量元素。超限及缺失操作数使用冻结码 `invalid_ast_schema`。节点 ID 和来源路径须唯一，保留作者的来源路径，事实声明路径须与其节点路径一致。结构不完整的输入按 JSON 位置诊断。重复引用同一事实时，保留每个路径。重复的目录键、冲突的绑定与悬空引用产生结构化编译错误。错误按路径、错误码、消息排序。

## 最终事实与证据

求值消费 D05 最终结果的已解析事实快照。每条事实携带生产者精确版本、实际 fact ID、运行身份和最终 N04 attempt 或 N05 execution 引用。快照允许当前目标和同图 GLOBAL 事实。快照可消费 A3 §1.5–1.6 已解析的事实，也可携带 N05 最终步骤的执行结果。工具 FAILED 映射为 UNAVAILABLE，SUCCEEDED_NO_FACT 映射为 UNKNOWN，PLAN_ERROR 映射为 ERROR。跳过步骤须有前置条件不成立及确定性证据引用才映射为 NOT_APPLICABLE。Trace 保留产生该状态的 execution、entry 与 run 引用。缺少事实且无其他终态解释时记为 MISSING。KNOWN 值依编译字段复核，nullable 空值转为 NULL，类型错误转为 ERROR。几何值在此内部接口用坐标数组表达，类型中的 geometry_kind 与 coordinate_system 来自精确锁定的生产者字段。point 为坐标对，bbox 使用 [x1, y1, x2, y2]，要求 x1 < x2 且 y1 < y2，line 与 polygon 为坐标对序列。对象与数组依锁定的递归字段定义校验。[D05 §8.8](frozen/D05_R2.2.2.md) · [WP-A345 §1.4～1.11](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md)

同一份解析结果生成 A3 EvidenceDependencyRef 和 A1 的逐依赖 Trace。A3 依赖 ID 使用冻结的 `question:field` 或 `tool:step:fact` 格式。Trace 另存完整 ResolvedFactRef、事实状态与 Required 标志。缺行时，Judgment 的不可用引用指向该解析身份。Required 失败时保留全部依赖审计，逻辑节点列表为空。通过预检后按左、右、父节点的后序记录参与求值的节点，两个操作数均求值。除数已知为零时记录该节点的路径、输入来源及冻结错误码。非有限算术结果按 FAILED 处理，错误码为 `ARITHMETIC_NON_FINITE`。[WP-A1 §3～5、§9](frozen/WP-A1_V1.1.md)

## 裁决与验收

A1 直接产生 A4 的类别级 `RuleJudgment`。三值 JSON 为 `true`、`false`、`unknown` 三个字符串，分别映射到 `TRIGGERED`、`NON_TRIGGERED`、`UNCERTAIN`。失败有独立的错误码。规则 Trace 的内容引用连同类别裁决进入 A4，再进入 A5 的类别差异。目标入口核对编译依赖的生产者版本与 Bundle 中的 Question/Tool 锁，按 Planner 的激活集执行，空集跳过该目标。整图 N06 错误沿用整图错误通道。A5 继续使用外部策略锁与 M1.2 的可用性和主状态矩阵。[WP-A345 §2～4](frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md) · [M1.2 裁定](DECISIONS_M1_2.md)

WP-A1 §10 的五组原文输入/输出逐字节归档。Case 05 的第二组 GLOBAL 非法输入/输出单列为 `case_05_invalid`，Case 03 的禁止输出由回归测试排除。Case 03/04 的简写事实由测试补上生产者、运行身份和字段 Schema，再经正式编译与求值入口核对。[五组冻结用例](frozen/WP-A1_V1.1.md#10-minimal-positive--negative-json-examples)

## 独立评审后的接口裁定

1. **工具步骤绑定。** Planner 为当前目标提供 `RuleToolEntryBinding`，将精确的 `(rule_ref, step_key)` 锁定到 `template_step_id`、`entry_id`、工具版本和目标身份。相同的局部名称可以绑定不同 entry。多个局部引用显式绑定同一 entry 时共享其唯一最终 run，保留每条 Rule 的本地来源路径、Required 和证据。最终工具事实携带 `entry_id` 和 `tool_run_id`，按该物理执行及 fact_key 读取。缺少计划绑定是身份错误，有绑定且缺少产出时沿用 A3 缺失语义。历史工具投影需由原计划和最终执行记录补齐绑定。[D05 §3.2～3.7](frozen/D05_R2.2.2.md) · [WP-A1 §2.6](frozen/WP-A1_V1.1.md)
2. **AST 产物移交。** 目标入口通过必传的 `archive_ast` 接收函数，在 A4 聚合完成后、调用 N06 前一次性交付 `TargetASTExecution`。产物包含原始规则 Trace、Judgment、Evidence 和有序摘要，可按 `rule_trace_ref` 查回。当 N06 整图失败时，已移交的产物继续可读，调用沿用 `N06ImageFailure` 和原错误码。成功闭环中的相同引用指向同次移交的记录。空评估集沿用短路路径。[D05 §11 与 §14.3](frozen/D05_R2.2.2.md) · [WP-A1 §9.7](frozen/WP-A1_V1.1.md)
3. **数值与几何。** 混合算术及返回 Number 的除法只在整数能无损转为有限 binary64 时提升，否则该节点以 `ARITHMETIC_UNSAFE_PROMOTION` 失败。有序比较直接精确比较整数与 binary64 的值。审计整数的绝对值须小于 10 的 4299 次方。Pydantic 2.7.0 的 JSON 解析器将负号计入 4300 字符上限，4299 位是两版共同支持的对称边界。整数运算越界在产生该值的节点记录 `ARITHMETIC_INTEGER_OUT_OF_RANGE`，保留输入、路径与其他类别的裁决。反向或退化的 xyxy 框为 ERROR，Required 证据为 UNAVAILABLE，Optional 证据为 PARTIAL。[WP-A1 §7.2、§9.6](frozen/WP-A1_V1.1.md) · [WP-A2 §3.2](frozen/WP_A2_Ranking_Schema_V1.1.md)
4. **签名与结构门禁。** 声明方和编译器统一调用 `match_operator_signature`。注册表的 `array_member` 签名须匹配左侧数组的元素类型与右操作数，`operator_spec` 提供冻结形状的元数据。生产编译参数只允许收紧 64/1024 的硬上限，超范围参数和超限输入均返回冻结错误码 `invalid_ast_schema`。[WP-A1 §7～8](frozen/WP-A1_V1.1.md)

## Schema 门禁

M1.3 的显式清单增加 47 项，覆盖 10 项 Canonical Type、26 项 AST／引用／编译结构和 11 项三值／运行审计结构。导出总数为 90。每次运行还验证 §6.3 数组字面量、一元与二元递归节点和嵌套 Canonical Type 的 JSON 回读。[必备清单](../../src/jimu/contracts/verify_schemas.py)

# M2.1 声明态资产与发布前完整性

## 资产归属与场景范围

Subject、Question、Rule、Tool Capability 采用 D03 的业务 ID、版本、内容摘要和生命周期。CategoryDeclaration 的字段内联在 RuleDefinition 中，Rule 拥有 category_id、展示信息和适用的 target_kinds（OBJECT、OBJECT_GROUP 的非空子集）。ScenarioReleaseSpec 用 CategorySelection 登记 category_id 和精确 rule_ref。这个方向既可从 Category 定位 Rule，也可用 Rule 的 category_id 对账，无须两份资产互相嵌入内容摘要。登记的每个类别及 Rule 在整个发布选择内双向唯一，active_category_ids 是该选择的显式子集，可为空。它表达场景允许范围，单图实际激活集由 Planner 决定。[D03 §0、§1–2](frozen/D03_V1.1.md) · [D05 §0.2、§2、§4.3](frozen/D05_R2.2.2.md)

DeclarativeSnapshot 携带一份版本化的场景发布清单及其精确选中的资产本体。清单按类型锁定 Subject、Question、Tool、所选类别的 Rule、Ranking 和 Mapping Policy。Prompt Master 及其有序 Shared Component 引用可以随清单交付。相同字符串 ID 在不同类型有独立命名空间。资产本体、选择和跨资产引用在本快照内闭合。同类型同 ID 只允许一个版本。Subject 的可选 parent_subject_id 按清单中唯一锁定的 Subject 解析，仅表达分类关系。外部工程配置、图像质量策略及 Bundle Manifest 的装配归后续编译里程碑。[D03 §3、§5、§7](frozen/D03_V1.1.md) · [D05 §11](frozen/D05_R2.2.2.md)

已选 Subject 的父关系必须无环。发布校验沿唯一解析的 Subject 锁检查父链，每个环返回一条 `subject_parent_cycle`。错误归属环内 ID 按字典序最小的 Subject，明细从该 ID 沿实际父边走一圈并回到起点。自指也按此规则报告。分类继承与父子版本兼容策略留待后续契约。[D03 §1](frozen/D03_V1.1.md)

## 观测、工具与策略

Question 保存 observation_definition、structured_prompt 和带名字、描述、Required、Nullable、UnknownAllowed 的输出字段。Question 与 Tool 的 data_type 使用 WP-A1 CanonicalType，其中枚举域及嵌套结构在类型内声明。Question 的 OBJECT、OBJECT_GROUP 或 BOTH 作用域由 Rule 的 QuestionDependency 表达。Rule 的 ToolPlanStepDefinition 保存局部 step_key、工具版本、TARGET/GLOBAL、输入参数、前置表达式和局部前驱。工具的 supported_scopes 声明其支持的 OBJECT、OBJECT_GROUP 或 GLOBAL 能力。TARGET 步骤须覆盖该 Rule 的适用目标。GLOBAL 步骤须获工具显式支持。结构化模板中未冻结语法的部分保留为严格 JSON 对象，按字面保存键、值和数组顺序。跨资产锁只出现在有类型的引用字段中。[D03 §2](frozen/D03_V1.1.md) · [D05 §3.2、§3.5、§7.5–7.6](frozen/D05_R2.2.2.md) · [WP-A1 §1–2](frozen/WP-A1_V1.1.md)

D03 的简单类型名会展开为 WP-A1 类型。Question 的 enum_values 和 nested_fields 可表达完整枚举域、子字段的名称、可空性及未知值约定。与显式 Canonical Type 同时提供时须一致。省略 `enum_values` 时从 Canonical Type 展开枚举域。显式提供时必须与该域逐项相符，允许重排，空列表与非空域冲突。类型展开后再计算摘要。工具输出中的数组、枚举或几何须提供完整类型描述。

完整性入口核对声明中已写明的引用，包括 AST 原文的生产者锁。字段依赖生成、Required 聚合、运算符类型推导、步骤合并及编译后 DAG 校验由编译层执行。两种策略复用 WP-A2 的必填参数与同名约束。它们的精确版本引用可直接传给 ComparatorPolicyLock。[D05 §11.3–11.8](frozen/D05_R2.2.2.md) · [WP-A2 §4–5](frozen/WP_A2_Ranking_Schema_V1.1.md) · [M1.3 执行约定](DECISIONS_M1_3.md)

## 内容摘要

摘要为规范 JSON 的 UTF-8 字节经 SHA-256 计算的值，写为 `sha256:` 加 64 个小写十六进制字符。输入包含资产类型、业务 ID、版本及全部功能声明，尤其是每条跨资产引用的三个字段、AST 节点身份与来源路径、Prompt、事实 Schema、候选语义、工具实现版本、参数、前置条件和策略阈值。摘要排除资产自身的 content_hash、lifecycle_status、顶层展示用 name、description、metadata 和 policy_description。模板及输出字段内部的名称、描述参与摘要，因为生产者或模型可能消费它们。[D03 §5.1、§8.3](frozen/D03_V1.1.md)

对象键按 Unicode 码点升序，紧凑 JSON 无空白，无 Unicode 归一化。整数使用精确十进制并遵循 M1.3 正负 4299 位边界。Number 字段的上下界若以整数提供，须能无损提升为有限 binary64。有限 binary64 使用 Python 3.11 可回读的最短十进制表示，负浮点零归一为 0.0。无序字段按元素的规范 JSON 字节排序，保留重复项供校验。无序字段包括清单成员、类别及激活范围、Rule 的主体／Question／步骤和前驱、输出字段、类型定义的对象字段和枚举域、工具适用范围。AST 左右位置、数组字面量、参数数组、Prompt 段落及 Master 的组件组合保持原顺序。发布清单的摘要锁定全部成员引用，校验时另以实际本体重算每个摘要。

## 发布放行

按 D03，创建无摘要的新声明时默认状态为 published。已带摘要的版本和发布快照必须显式携带生命周期，字段缺失会阻断发布。V11-O02/O08 未冻结完整状态机。这里用小写线值保留 draft、candidate、review、approved、published、deprecated、archived，仅 published 可进入新的可编译发布。状态变更保留功能摘要，发布门禁独立核对状态。已发布体及嵌套集合按只读值交付。修改功能需要形成新版本，持有旧锁的调用方重新校验时会得到具名错误。历史引用的读取与发布事务属于资产存储治理。[D03 §2.2、§7.1、§8.3–8.4、§11](frozen/D03_V1.1.md)

结构错误会定位至资产与字段。无序声明集合按逻辑键汇总重复项，各重复键分别报告并稳定排序。同一 Question 的两个输出键发生重复时，调用方可从各自的字段路径定位两个问题。引用错误按错误码、来源资产类型／ID／版本、字段路径、目标引用和明细排序。持有外部已发布清单锁的调用方可用 `verify_asset_ref(release, ref)` 核对发布根引用。

M2.1 复用已有共享类型，新增声明模型均由控制面独立导出和测试。共享 Schema 进程只加载 contracts。控制面和运行入口另在干净解释器中核验依赖方向。

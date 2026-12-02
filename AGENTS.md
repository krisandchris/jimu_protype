# AGENTS.md — JIMU Inspection Platform & Runtime Constitution

本文件为 Codex 及所有自动化开发代理的最高工程约束。开始任何编码前，必须先通读本文件与当前任务对应的冻结契约。

## 工作台前端视觉基准

[工作台原型 V3.2](docs/ui/jimu_v3_2_workbench.html) 是只读视觉基准。开发正式前端时，仅用于参考视觉 Token、布局骨架与交互规范。

- 正式前端须独立实现交互逻辑，禁止直接拷贝原型的单文件 JavaScript 逻辑。
- 禁止将原型右下角的「原型测试视角切换」控件及其切换行为带入正式代码。

## 前端预览与治理信息

1. 能力预览和节点效果预览须隔离模型或执行器的消费视角与平台治理视角。默认业务预览仅展示模型或执行器实际接收的内容，禁止直接序列化控制面资产对象、`AssetRef` 锁对象或接口原始响应。
2. 默认预览禁止显示 `content_hash`、`sha256`、`asset_id`、`asset_type`、`version`、`lifecycle_status`、`metadata`、`subject_id`、`parent_subject_id`、`created_at`、`updated_at` 和其他仅用于平台审计与版本锁定的 ID 与哈希。主要治理入口为「版本与影响」。业务页必要的溯源信息只能放入默认折叠的「技术元数据」。标签、徽标、嵌套 JSON、缺源回退和归档正文同样适用。页面的正常导航、版本选择、编辑能力和正式归档证据照常保留。
3. 能力中心每类现有能力预览及六节点效果预览须使用明确类型和白名单字段的 ViewModel，并追溯到实际编译和适配器或执行器消费路径。版本锁仅用于内部精确解析，禁止以最新同名资产补齐。标题及内容如下。

   | 节点 | 标题 | 默认预览内容 |
   | --- | --- | --- |
   | N01 | 质量门禁规则预览 | 实际生效的检测项、阈值、放行或拦截条件。 |
   | N02 | 触发与路由规则预览 | 生效的触发条件、路由匹配规则、有证据的命中与分流。 |
   | N03 | 模型输入预览 | 实际目标描述和检测短语，过滤空值，保留语义及原顺序。 |
   | N04 | VLM 问项与输出预览 | 问题目录、模型实际消费的目标表达、期望 Schema 或枚举，按协议展示。禁止为了展示向物理请求加入 scope 或类型。 |
   | N05 | 工具入参预览 | 真实下发的入参模板与生效执行配置。 |
   | N06 | 判定与映射规则预览 | 展开实际判定表达式、排序规则、映射表，按协议呈现实际执行路径。 |

   明示停用或省略、依赖未接、运行时才确定、版本锁无法解析等状态。禁止伪造路由命中、工具参数或判定结果。区分编译可确定、假定目标模拟和运行实发的来源。优先复用已有投影，缺少来源时仅补充必要的真实读取接口，并按实际变更同步契约和门禁。冻结契约、冻结用例和历史证据只读。
4. 默认可见预览中出现 `sha256`、`content_hash`、`lifecycle_status`、`asset_id` 或 `asset_type` 任一项即验收失败。能力预览和 N01–N06 分别使用实际组件 DOM 测试及同时含业务值、版本锁或哈希（含嵌套）和治理字段的样本。测试须展开正常业务预览、保持「技术元数据」默认折叠、验证真实业务值可见及全部黑名单字段不可见，并覆盖旧版、草稿和缺源路径。核对历史标题已清除。预览须与受控真实 HTTP 验证的输入一致，并明确区分展示投影和原始线包。

---

## 1. 真理源（Source of Truth）与裁决优先级

`docs/contracts/frozen/` 为**只读冻结契约目录**，严禁修改、删减或重写其中任何文件。

### 契约裁决优先级（由高到低）
1. **D05 Batch 02-A 细化契约（Frozen）**：
   - `docs/contracts/frozen/WP-A1_V1.1.md`
   - `docs/contracts/frozen/WP_A2_Ranking_Schema_V1.1.md`
   - `docs/contracts/frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md`
2. **D05 Batch 01 运行态基线（Frozen）**：
   - `docs/contracts/frozen/D05_R2.2.2.md`
3. **D03 领域与资产管理基线（Frozen）**：
   - `docs/contracts/frozen/D03_V1.1.md`

> **版本对齐说明**：D05 文档头部引用的 `D03 V1.2` 在本仓库中统一映射到 `docs/contracts/frozen/D03_V1.1.md`（若具体字段存在演进差异，以高优先级 D05 文档为准）。
> **冲突红线**：细化契约补充执行细节，但不得推翻 `D05_R2.2.2.md` 已冻结的执行 DAG 与 Comparator Priority 0～7。发现契约冲突必须停止编码并上报，严禁擅自放宽 Schema。

---

## 2. 三层隔离架构与 Import 红线

系统按 **控制面（资产管理）→ 编译层（Bundle 打包）→ 运行面（D05 执行引擎）** 物理隔离，严格区分声明态（Authoring）、编译态（Compiled）与运行态（Runtime）：

```text
src/jimu/
├── contracts/       # 共享契约：StrictModel, FiniteScore, AssetVersionRef, CompiledBundle Schema
├── control_plane/   # 【控制面】Subject/Question/Rule/Tool/Category 资产、版本、引用索引、影响门禁、平台 API
├── compiler/        # 【编译层】WP-A1 静态检查、依赖提取、1:1 校验、冻结不可变 Bundle Snapshot
└── runtime/         # 【运行面】ast_engine(A1), n06_ranking(A2), evidence(A3), aggregation(A4), comparator(A5)
```

### 绝对禁止的跨层依赖
- `src/jimu/runtime/` **严禁** import `src/jimu/control_plane/`，严禁回源读取 Authoring 资产；只能消费 `contracts/` 与编译产出的不可变 Bundle。
- `src/jimu/control_plane/` **严禁** 绕过 `src/jimu/compiler/` 直接构造运行态 Bundle 或手拼 `CompiledRuleFieldDependency` / `CompiledRuleToolDependency`。
- `src/jimu/contracts/` **严禁** import `control_plane/`、`compiler/` 或 `runtime/`。

---

## 3. 全局工程与 Pydantic v2 红线

Python 3.11+ / Pydantic v2 开发必须无条件遵守：

1. **统一基类**：所有核心模型必须继承 `src/jimu/contracts/base.py` 中的 `StrictModel`：
   ```python
   class StrictModel(BaseModel):
       model_config = ConfigDict(
           extra="forbid",
           frozen=True,
           strict=True,
           allow_inf_nan=False,
       )
   ```
2. **禁止裸 `dict`**：核心数据结构、依赖、判断、差异与 Provenance 均须为强类型 Pydantic 模型；JSON 数组统一使用 `list[...]`。
3. **数值与边界**：分数与比例使用 `FiniteScore = Union[StrictFloat, StrictInt]`，显式约束 `ge=0.0, le=1.0`，拒绝 `NaN` / `Infinity` 与隐式类型转换。
4. **确定性排序**：禁止依赖并发返回顺序、数据库顺序或 `set` 遍历顺序：
   - Category 分区与 Diff：`category_id ASC`
   - 失败依赖明细：`(source ASC, dependency_id ASC)`
   - N06 候选排序：`score DESC, category_id ASC`
5. **禁止静默兜底**：重复 Judgment、Identity 不一致、非法枚举、越界索引或协议违约必须显式抛错或输出对应 Protocol Failure，严禁静默去重、覆盖或降级。
6. **JSON Schema 可导出**：所有核心模型必须支持无报错调用 `model.model_json_schema()`。

---

## 4. 各模块核心不变量（不可破坏）

### 控制面与编译层（D03 + Compiler）
- 核心资产：`Subject`、`Question`、`Rule`、`ToolCapability`、`Category`；不引入独立 `Applicability` 对象，适用主体由 Rule 的 `applicable_subject_refs` 维护。
- `Category` 与 `Rule` 严格 **1:1**，禁止多 Rule 投票或优先级覆盖。
- 维护 `asset_reference_index` 反向引用索引，删除或破坏性变更必须经过影响门禁（Impact Gate）。
- 编译期完成 WP-A1 静态检查与依赖提取，锁定 `bundle_digest` 与 `category_catalog_digest`。

### 运行面（D05 R2.2.2 + Batch 02-A）
- **目标范围**：仅支持 `OBJECT` / `OBJECT_GROUP`（无 `TargetKind.IMAGE`）；全图工具事实使用 `GLOBAL` scope；零有效评估走 Clean Frame 短路。
- **WP-A1（Rule AST）**：Kleene 三值逻辑 + Required Fact 缺失 Fail-Fast + 显式 `rule_trace_ref` 溯源。
- **WP-A2（N06 Ranking）**：模型 Wire Output 仅输出索引与分数；Runtime 解析 Catalog 与证据并执行确定性排序与 Policy 映射；图像/目标/类别三级错误隔离。
- **WP-A3（Evidence Completeness）**：仅消费编译态依赖与 N04 Final Attempt / N05 Final Execution；`UNKNOWN` / `NULL` / `NOT_APPLICABLE` 均属合法事实（非失败）；`MISSING` / `ERROR` / `UNAVAILABLE` 触发 `UNAVAILABLE`（Required）或 `PARTIAL`（Optional）；Category 级严格隔离；三类失败列表两两互斥且按 `(source, dependency_id)` 唯一排序；`n04_final_attempt_id` 允许在纯 Tool 依赖或 N04 未执行时为 `None`。
- **WP-A4（AST Aggregation）**：三态聚合 `ALL_SUCCEEDED` / `PARTIAL_FAILED` / `ALL_FAILED`；`PARTIAL_FAILED` 必须无损保留成功类别的 `triggered_categories` / `non_triggered_categories` / `uncertain_categories`。
- **WP-A5（Comparator）**：
  - 严格按 D05 Priority 0～7 判定唯一主状态，同时保留全量 `per_category_diffs`。
  - JEV 内部语义违约必须在 **P3** 拦截为 `JEV_FAILED`，不得泄漏到 P4/P5。
  - JEV 不可用（`FAILED`/`MISSING`）时，非 FAILED 的 AST Category 必须标为 `AST_ONLY_JEV_UNAVAILABLE`，不得误标为 `AST_TRIGGERED_JEV_MISSED`。
  - `TopKMetrics` 在 P1/P2/P3 必须为 `None`，在 P4～P7 且 AST `ALL_SUCCEEDED` 时必须完整生成且不发生除零。
  - **严禁输出 `final_decision` 或 `needs_hitl`**。

---

## 5. 模块与冻结契约映射表

| 里程碑 | 必读冻结契约 | 目标代码目录 | 验收测试 |
| :--- | :--- | :--- | :--- |
| M0 共享基座 | 全部契约 §0 | `src/jimu/contracts/` | `tests/contracts/`、`tests/architecture/` |
| R1 WP-A1 | `docs/contracts/frozen/WP-A1_V1.1.md` | `src/jimu/runtime/ast_engine/` | `tests/runtime/test_wp_a1_ast.py` |
| R2 WP-A2 | `docs/contracts/frozen/WP_A2_Ranking_Schema_V1.1.md` | `src/jimu/runtime/n06_ranking/` | `tests/runtime/test_wp_a2_n06.py` |
| R3 WP-A3/A4 | `docs/contracts/frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md` (§1-2) | `src/jimu/runtime/{evidence,aggregation}/` | `tests/runtime/test_wp_a3_a4.py` |
| R4 WP-A5 | `docs/contracts/frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md` (§3-7) | `src/jimu/runtime/comparator/` | `tests/runtime/test_wp_a5_comparator.py` |
| C1-C2 资产与门禁 | `docs/contracts/frozen/D03_V1.1.md` | `src/jimu/control_plane/` | `tests/control_plane/` |
| C3 编译与打包 | `D03_V1.1.md` + `D05_R2.2.2.md` + `WP-A1_V1.1.md` | `src/jimu/compiler/` | `tests/compiler/` |

---

## 6. 单工单交付与分级门禁

### 6.1 开发执行顺序（单工单）

1. 涉及数据模型时，先实现 Pydantic v2 Schema 及相应 Validator。
2. 实现核心逻辑，保持纯函数无副作用。
3. 按对应模块的契约、正反例和 Exit Gate 补齐定向测试。
4. 依据本次实际差异选择 6.2 的级别，按 6.3 路由执行，按 6.4 汇报。

### 6.2 分级门禁矩阵（L1 / L2 / L3）

| 级别 | 判定依据 | 执行范围与环境 |
| --- | --- | --- |
| **L1 子功能 / 局部改动（默认）** | 日常子功能、Bug 修复、单模块重构、前端改动、测试补齐。 | 仅使用默认主环境。Python 静态检查执行 `ruff check <changed_paths>` 和 `mypy --strict <changed_src_dirs>`；测试仅执行 `pytest -q <mapped_test_paths>`。纯前端按 6.3 执行。禁止自行运行 Pydantic 2.7.0 兼容性回归。 |
| **L2 契约与跨层变更（自动升级）** | 仅当改动触及 `src/jimu/contracts/`、变更核心 `StrictModel` 的字段或校验器，或新增跨层 import 时触发。 | 主环境先执行 L1，再追加 `pytest -q tests/architecture/test_layer_boundaries.py` 和 `python -m jimu.contracts.verify_schemas`。仅当涉及 Pydantic 版本敏感的 `ConfigDict`、Validator 或 Schema 导出时，才在 2.7.0 环境运行 `pytest -q tests/contracts/` 及本次映射的定向测试文件；重合文件只跑一次，严禁在兼容环境跑全量。 |
| **L3 里程碑签收（显式授权）** | 仅当用户在当前对话中明确要求「里程碑签收」「全量回归」或「运行 L3 门禁」时触发。规范中的示例、历史指令和变更规模均不构成授权。 | 在默认主环境执行下列五条门禁。L3 本身不授权在第二套 Pydantic 环境重复全量。 |

L3 命令（仓库根目录）：

```bash
ruff check src/ tests/
mypy --strict src/
pytest -q
pytest -q tests/architecture/test_layer_boundaries.py
python -m jimu.contracts.verify_schemas
```

当前 `pyproject.toml` 未配置 `pytest-xdist`，默认主环境也未安装，使用表中的串行命令。若后续 L3 环境确认已安装该插件，可用 `pytest -n auto -q` 替代第三条，仅执行一次全量。

### 6.3 变更路径 → 定向测试路由表

路径相对仓库根目录。先看 `git diff` 和新增文件，再按受影响行为从表内选取测试文件或具体用例。涉及多行时取并集去重。目录用于定位；L1 不因同属一个目录就运行目录下全部测试。

| 实际变更路径 | 定向测试路由（按行为选取） |
| --- | --- |
| `src/jimu/api/` | 能力目录与流转 → `tests/api/test_capabilities.py`；发布校验 → `tests/api/test_release_validation.py`；工作台门禁、试算、绑定与 Diff → `tests/api/test_workbench.py`。 |
| `src/jimu/control_plane/` | 声明 → `tests/control_plane/test_declarations.py`；哈希 → `tests/control_plane/test_hashing.py`；快照校验 → `tests/control_plane/test_validation.py`；资产库与影响门禁 → `tests/control_plane/test_asset_library.py`；离线门禁与修订 Diff 的公开入口 → `tests/api/test_workbench.py`。 |
| `src/jimu/compiler/` | AST 与算子 → `tests/compiler/test_rule_ast_compiler.py`；Bundle 与规划 → `tests/compiler/test_bundle_compiler.py`；图编译与工程锁 → `tests/compiler/test_graph_bundle.py`。 |
| `src/jimu/contracts/` | 基座、Bundle、图、黄金向量分别对应 `tests/contracts/test_base_types.py`、`tests/contracts/test_bundle_contracts.py`、`tests/contracts/test_graph_contracts.py`、`tests/contracts/test_golden_fixtures.py`；WP-A1、A2、A3–A5 分别对应 `tests/contracts/test_wp_a1_contracts.py`、`tests/contracts/test_wp_a2_contracts.py`、`tests/contracts/test_wp_a345_contracts.py`。自动升级 L2。 |
| `src/jimu/runtime/ast_engine/` | AST 求值与事实 → `tests/runtime/test_ast_evaluator.py`、`tests/runtime/test_wp_a1_ast.py`；工作台试算入口 → `tests/api/test_workbench.py`。 |
| `src/jimu/runtime/n06_ranking.py`、`src/jimu/runtime/object_matching.py` | 排名 → `tests/runtime/test_n06_ranking.py`；逐对象规则匹配 → `tests/runtime/test_object_matching.py`。 |
| `src/jimu/runtime/evidence.py`、`src/jimu/runtime/aggregation.py`、`src/jimu/runtime/comparator.py` | 证据与聚合 → `tests/runtime/test_golden_runtime.py` 中相应 WP-A3/A4 用例；比较 → `tests/runtime/test_comparator.py`。 |
| `src/jimu/runtime/` 的图执行、归档与恢复 | 按改动选择 `tests/runtime/test_graph_admission.py`、`tests/runtime/test_graph_observations.py`、`tests/runtime/test_graph_tools.py`、`tests/runtime/test_graph_delivery.py`；Bundle 闭环与确定性分别见 `tests/runtime/test_compiled_bundle_closure.py`、`tests/runtime/test_graph_determinism.py`、`tests/runtime/test_deterministic_closure.py`。 |
| `src/jimu_host/` | 从 `tests/host/` 选择相应宿主测试，例如部署登记 → `tests/host/test_deployment_registry.py`，执行与恢复 → `tests/host/test_execution_tasks.py`，N02 上下文 → `tests/host/test_n02_task.py`。 |
| `tests/` 内单独变更 | 直接运行改动的测试文件或用例；若改动共享样本或夹具，查找引用它的测试文件，仅运行受影响者。层边界规则对应 `tests/architecture/test_layer_boundaries.py`。 |
| `frontend/`（含 `frontend/src/api/`、`frontend/src/capabilities/`） | 纯前端改动仅执行前端对应的 lint、typecheck 和定向交互/E2E 检查，**不运行任何 Python pytest**。在 `frontend/` 执行 `npm run typecheck`；能力中心及其导航、客户端交互运行 `npm test -- src/capabilities/Center.test.tsx`（Vitest / jsdom）。当前 `frontend/package.json` 无 lint 或独立 E2E 脚本；涉及浏览器流程时按变更路径核对实际页面。 |

`<changed_paths>` 仅取变更的 Python 文件，`<changed_src_dirs>` 仅取受影响的最小 Python 源码范围，`<mapped_test_paths>` 必须替换为实际测试路径。没有适用路径时跳过该项并说明原因，禁止把空参数传给工具。纯规范文档改动归 L1，仅核对文档差异和引用路径。

### 6.4 防卡死与超时熔断红线（强制）

1. **禁止未经授权的全量测试。** 未命中 L3 显式指令，禁止执行无路径参数的 `pytest -q`，也禁止以 `pytest tests/`、并行参数或其他等价方式触发全量。
2. **进程终止即熔断。** 任意测试进程因超时、OOM 或外部中断被终止，立即停止重试。如实报告实际命令、已知退出状态和最后可确认的执行位置；原因或用例未知时标明未知。给出建议的最小复跑命令，留待用户决定。严禁自动重启、拆组补跑或拼接批次结果凑齐全量通过数。
3. **每次任务按四项汇报。** ① 适用级别（L1/L2/L3）及判定依据；② 变更文件清单；③ 实际执行的命令与结果（中断或跳过项注明原因）；④ L1/L2 必须原样标注「未执行全量回归（留待里程碑签收）」。

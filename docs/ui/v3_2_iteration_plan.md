# JIMU 工作台 V3.2 迭代方案

## 1. 基线与迁移范围

本方案以 `main@c3b2be72e45f52eebd26adbde4e95b9b63fab449` 的源码、已生成的 [OpenAPI](../../frontend/openapi.json)（SHA-256 `54073e431b0bc052bd766b410c814869c86a8f754434150faacd03d9069ffbee`）和 [V3.2 原型](jimu_v3_2_workbench.html) 为审计输入。原型最初从工作区读取，后随阶段 A 基线提交 `e49a76f` 入库。原型 SHA-256 为 `85f9691db2dea7283e333ce33df79cf93568e425b3cd489fb273e08cb2a41bfd`。通过 Orca 原样加载该文件，在 1440×900 和 1280×800 打开七个模块并读取渲染后的 DOM。总览样例 3 行、3 张 KPI、每行 1 个详情入口，评测有结果、发起、数据集三个入口，版本影响为空选，回流默认未接。打开了总览精确规则、独立 Agent 与手建、主体与工具、积木评测、发起与数据集、场景详情及六个节点入口，并核对了问项披露行为。两个视口的七个首页主区 `clientWidth == scrollWidth`，常规页面分别为 1220 和 1060 CSS px。上述结果属于原型浏览器观测，样例计数、阈值、发布状态、计时和回流均为演示值。

### 旧基准全仓清点

| 类别 | 位置 | 切换动作 |
| --- | --- | --- |
| 现行规范 | `AGENTS.md` 工作台前端视觉基准，`frontend/README.md` 视觉约束 | 阶段 A 已在 `e49a76f` 同步切换至随提交入库的 V3.2。原型只读、React 独立实现、禁止演示视角控件。 |
| 协调记录 | `artifacts/fe_orchestration_status.md` | 保留历史交付起点，若继续使用同一协调台账则追加带日期、提交和摘要的 V3.2 衔接记录。 |
| 旧原型与验收重放 | `docs/ui/jimu_v3_1_workbench.html`；`artifacts/fe{1,2,3,4}_review/review.mjs`；`artifacts/fe1_review/{README.md,before.json,dom.json}`；`artifacts/fe2_review/{README.md,dom.json,save-navigation/five-states-dom.json}`；`artifacts/fe4_review/{REPORT.md,REPRO.md}` | 保留原型链接、重放脚本和记录的原始行为。新验收使用独立 V3.2 脚本/记录，以摘要锁原文。 |
| 历史页面和门禁产物 | `artifacts/fe4_review/browser/{1280x800,1440x900}/reference-{overview,deployment,impact,pipeline-dialog}.html`，`artifacts/{fe4_r2_second,fe4_rework}/normal/{1280x800,1440x900}/reference-{overview,deployment,impact,pipeline-dialog}.html`；`artifacts/fe4_review/{gates.sh,gates-initial.log,gates-summary.log,gates-9bab8ef-summary.log}`；`artifacts/fe4_r2_second/{gates.sh,gates-summary.log}`；`artifacts/fe4_rework/gates-summary.log` | 保留历史 HTML、命令和日志，避免破坏历史快照和核验路径。 |
| 历史提示词工作 | `artifacts/prompt_refactor_review/{REPORT.md,compat-92d9ff0/logs/source-and-services.log}`；`artifacts/prompt_refactor_rework/REPORT.md` | 保留原提交的设计叙述和无差异证据。 |

以 `git grep -inE 'jimu_v3_1|原型.{0,7}[Vv]3\.1|[Vv]3\.1.{0,7}(原型|基准)'`、`git grep -IilE 'v3[._ -]1|jimu_v3_1'` 和 `git ls-files docs/ui` 复核。工程协议版本 M3.1/2 与视觉基准独立演进。

### 工程约束

V3.2 裁定布局和交互。控制面资产、编译和运行态以现行代码和 [D03](../contracts/frozen/D03_V1.1.md)、[D05](../contracts/frozen/D05_R2.2.2.md)、[WP-A1](../contracts/frozen/WP-A1_V1.1.md)、[WP-A2](../contracts/frozen/WP_A2_Ranking_Schema_V1.1.md)、[WP-A3～A5](../contracts/frozen/WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md) 裁定。冻结目录只读。控制面持有声明资产、精确版本及引用索引，Compiler 负责 WP-A1、Category/Rule 1:1、锁定依赖并产生不可变 Bundle，宿主校验安装并驱动 Runtime。Runtime 只读契约和所获 Bundle，沿用 D05 DAG、Clean Frame、Comparator Priority 0～7 和无最终处置字段的约束。接口遵循 StrictModel、确定性排序、无损缺失状态、可导出 JSON Schema；新增 API 只做授权、校验、适配、调度和响应投影，查询与写入归对应所有者。新增目录优先在控制面提供公开读方法，逐步降低现有 API 直接查询库表的依赖。

下文“已有”表示源码与生成 OpenAPI 均有依据，“部分”表示已有窄能力可复用，“缺失”表示本基线没有相应公开能力。“拟”表示尚未存在的路径/字段，交付前须重新导出 OpenAPI 和生成 TS 类型。现有路径均写实际 HTTP 方法，POST 只读查询会明确说明。

## 2. 全站壳、TopBar、三级导航、默认折叠与检索

| 范围 | 原型与现状 | 施工及验收 |
| --- | --- | --- |
| 布局与 TopBar | 原型 `renderSidebar/renderTopBar` 为三组七入口、220/64 px 侧栏、48 px 黏性头、窄屏抽屉、业务面包屑和条件返回条。正式 `Shell.tsx::Shell/navigate` 已有组折叠、单独栏宽、激活态、上下文返回，另有规则试算／资产摘要／发布校验三个诊断入口。 | 纯 FE。七个业务主入口与原型对应，诊断功能移入与资产/规则/发布相关的次级入口，保留 URL/入口迁移映射。业务 TopBar 展示精确对象及来源返回，移植流程说明的正式内容。原型重置、走查剧本、产品/算法演示视角留在原型。 |
| 三级导航 | 原型有模块、模式/页面和对象详情，局部 Tab 随渲染状态，`manual_create` 甚至未在侧栏 matchNavs。现有 Shell 同样依赖 React 内存态和 `WorkbenchLink`；`Algorithm` 有未保存守卫。 | 纯 FE。建议模块 → 工作模式 → 精确详情，示例 `/evaluations/results/blocks`、`/evaluations/launch`、`/evaluations/datasets`、`/algorithms/assembly/agent`、`/algorithms/assembly/manual`、`/scenes/<id>/<version>`。完整 ref 由带 hash 的链接或服务器准确解析，回退时还原筛选/选中/滚动。刷新、前进后退、跨模块、面包屑与键盘点击均通过同一守卫。 |
| 默认折叠 | 原型 `createInitialState` 的 `subPreviewOpen/toolPreviewOpen/composeSnippetOpen/jointPayloadOpen/jointSysPromptOpen/traceOpen` 为 false，`capPreviewOpen` 实为 true，浏览器首次见“收起模型片段与平台契约预览”。 | 纯 FE。问项内核内容可见，模型/平台披露初始关闭。场景节点、主体词串、工具 JSON、样本追溯与诊断独立披露，切对象复位、关闭时免触发昂贵请求。 |
| 检索 | 原型能力中心按类型各自搜标识/名称、主体加检测词，评测按对象/数据集，场景按名称/ID，算法多选弹窗按名称、rule_id 或语义。原型顶栏没有全局搜索。现有 `Center.tsx` 搜名称或标识，其他模块筛选能力不齐。 | 先纯 FE，对已装载的真实目录做受控、去空白的大小写无关匹配并展示零结果。长期分页前需裁决数据规模，届时扩展对应 GET 的 `q/cursor`，合同明确范围、排序及权限。跨标签切换、中文 IME 输入、清空、焦点和空态逐一验收。 |

## 3. 七模块施工表

### 3.1 巡检项总览

- 原型 `getAggregatedAlgorithms/renderOverviewView` 展示 3 KPI 和五列算法清单，每个 `rule_id` 一行，详情进入精确规则。部分已有。 `inspection/Overview.tsx::Overview/OverviewRow/History/detail` → `api/workbench.ts::inspection.overview` → **GET /api/v1/inspection/overview** → `inspection.py::overview/_overview` 读取规则目录、场景发布和 `operations.list_operations`。版本历史、场景、策略和多个动作在现有主表内。 `detail` 已发出携带完整规则 ref 的 `WorkbenchLink`。
- FE 收敛为三张统计卡加一张带内嵌搜索的清单，主表为算法名、上线状态、场景与点位、上线通过指标、唯一“详情”；历史、多个场景/点位及进一步操作下沉到详情。精确规则默认取唯一可证明的展示版本，建议优先已绑定且有可证上线范围的版本，多版本明确列出范围，未绑定时使用现有后端投影。筛选统一全部／已上线／待上线，待部署和待达标在行内保留不同语义。
- API 部分。优先复用现有 `InspectionOverview/OverviewVersion/OverviewScope`。若现有投影不足，扩展 GET 返回明确的展示 `rule_ref`、有效上线范围、指标聚合分母及未知覆盖数。指标来自 `launch_evaluations.py::stage_launch/read_launch` 锁定的上线快照；离线评测、配置登记和现场可证在线分别标记。覆盖建议按权威设备身份去重，身份缺失显示不可证。由产品定上线定义及 P/R 宏平均或微平均，避免叠加同设备或重复统计多次上线。模块只读。
- 验收覆盖多版并存、一算法跨场景、多个策略指向同一点、上线锁定证据与当前评测不同，以及登记／点位未配置。详情唯一可点击，回到总览保留筛选，深链接按精确 hash 加载。

### 3.2 算法工作台

- 原型 `renderAsmHome/renderComposeView/renderManualCreateView` 有需求文本、内容指南（场景/检测对象/触发条件/不可判约束，示例填充）、待装配筛选、独立 Agent 双栏与独立手建。 `cmpSend` 使用内置演示蓝图；原型提交不会生成真实版本。部分已有。 `algorithm/Algorithm.tsx::Algorithm/nextDraft/save` 读取 **GET /api/v1/capabilities**，管理本地修订任务与 dirty；当前新增必须复制模板，`Composer.tsx::AssemblyAdapter.generate` 抽象只给回对话及四层字符串，`Shell` 未注入真实适配器。 `RuleEditor.tsx/Sandbox.tsx` 经 `ruleDrafts.check/save、workbench.trials` 调用 **POST /api/v1/rules/drafts/check、/rules/drafts/save、/rules/trials**；`workbench.py::check_rule/save_rule/trials` 经 `rule_drafts.py::check_draft` 调编译器，保存重验 checked_ref 并写 AssetLibrary。
- FE 先实现首页指南、两个独立路由、能力选择、结构化蓝图展示与未保存导航。空白手建允许无模板进入，逐步选 Subject、Question、AST/Category；未达到 Schema 的内容放在 FE 工作副本，若要求跨会话续写再引入独立工作单存储。完整材料复用 check/save，版本以服务器回执为准。缺失的蓝图移交、需求池等来源将显示未接入，产品决定是否持久化任务。
- 真实 Agent 服务缺失且不阻塞 B。先交付独立 Agent 子页、真实的“未接入”和独立手建入口，严禁生成假蓝图或假回执。有源后可接拟议的 **POST /api/v1/assembly/sessions**、**POST /api/v1/assembly/sessions/{id}/messages**、**GET /api/v1/assembly/sessions/{id}**，仅在有持久工作单时再考虑 handoff 写端。蓝图表达精确资产 ref 或新建建议、判定目标、AST 草案和诊断，跟踪模型来源及用户确认。共享主体、问项和工具的保存只走能力中心，确认精确回执后回到装配锁定引用，规则仅走规则 check/save。
- 规则草稿保存与已发布算法之间存在公开流转缺口。能力 change 面向共享资产，场景 publish 签发场景快照。若要求用户闭环发布算法，需独立控制面规则评审/晋级命令并读回冻结精确版本，先确认角色和评测门禁；场景选择继续验证正式可用版本。验收空库手建、已存在版本冲突、Agent 未配置/失败/旧响应、手建不依赖 Agent、草稿 reload、已发布不可覆盖、三值与 Required 逻辑保持。

### 3.3 能力中心

| 子项 | 公开证据和差距 | 施工与验收 |
| --- | --- | --- |
| 双视图与资产流转 | `Center.tsx::CapabilityCenter`、`Graph.tsx`、`Detail.tsx` 有积木/算法及关系、精确版本、编辑与删除。**GET /api/v1/capabilities** 对应 `capabilities.py::catalog`，**POST /api/v1/capabilities/change、/capabilities/delete** 对应 `change/delete`，经 AssetLibrary 的 `work_on_capability/delete`。 | FE 补紧凑布局和精确详情。若交付原型的无模板“新建资产”，新增受控 create 命令（拟 **POST /api/v1/capabilities**，typed 新资产、冲突返回和精确回执）；change 的 `expected/action/fields/version` 适用于现有版本。所有破坏性操作遵循反向引用门禁。 |
| 问项去重、折叠 | `QuestionTask.tsx/OutputEditor.tsx/ModelSnippetPreview.tsx` 和 **POST /api/v1/capabilities/observation-preview**（只读）已提供已保存契约与草稿预览。 `prompt_previews.py::_guidance/_lines/observation_snippet` 对已知文本 strip 后按首次出现去重，统一字段条件，服务端拒绝重复字段 key。原型把通用提示纪律集中并将平台契约与模型片段分栏或分签。 | 纯 FE 首先移除同一页面重复说明，复用 API 的 guidance/lines，双 Tab 与完整 JSON 默认折叠。语义相似且版本不同的 Question 保持各自身份，合并去重仅由编译器按冻结契约实施。预览明确区分文本排版、Unicode 字数、工作副本、已保存版本与实际 N04 请求。验收同文本多来源、重复 field_key 422、合法 unknown/null、版本切换无旧预览、折叠时不请求。 |
| 观察主体多词与 N03 | `SubjectGrounding.tsx` 已读写有序 `grounding_terms`，优先读资产声明。**GET /api/v1/capabilities/subject-grounding**（`asset_id/version/content_hash`）的 `capabilities.py::subject_grounding` 仅在该精确主体无声明词、设置了 `JIMU_SCENE_ENGINEERING`、配置为 M3.1/2 且 graph 中有精确 ref 的带词 Profile 时返回 terms 和 profile digest。无适用来源为 null，配置或匹配 Profile 损坏为显式 503。它查询当前配置里的历史主体精确锁，已安装/归档某次运行的 Profile 需单独查验。 | FE 支持逐条或批量英文逗号录入，显示 `terms.join(', ')` 为“词条展示预览”。重复索引、空白、NFC、控制字符、保留 token 由声明校验，持久写继续走 change，编译校验 profile 词序与声明相等。短语可逐条录入并保留词内标点。真实 `GroundingCodec.render` 使用摘要锁定的 GAM 语法 `build_dense_bbox_prompt(p.terms)`，另加图像与解码配置，`ParkingGroundingProfile.check_request` 约束所证路径仅支持精确单主体且 alias_groups 有约束。D03 §6.2 的联合逻辑请求要求继续适用。验收历史工程未配置、M2.2/1、hash 不匹配、损坏 Profile 和有效匹配分别呈现。 |
| 工具 N05 输入／输出 | `Detail.tsx` 可读 scope/implementation 并编辑 output_schema，`ToolCapabilityDefinition` 已有 `input_schema/output_schema/supported_scopes/implementation_ref/implementation_version`。`control_plane/impact_gate.py::breaking_change` 已在精确规则的 `tool_plan_steps[step_key].tool_ref` 引用路径上返回 `tool_input_schema_changed`。 | 先展示输入与输出，拟扩展 `AssetLibrary.work_on_capability` 的草稿允许键（当前工具仅 description/output_schema）以支持经校验的 input_schema；复用并验收现有破坏性门禁。绑定及生效参数从编译计划或宿主投影读取。未接执行端的 `execution_mode/timeout_ms` 显示未接入，禁止呈现为可编辑且已生效，不阻塞 B 或 D。验收工具输入差异命中真实计划路径，编辑/派生、GLOBAL fact、重复键和实现锁拒绝。 |

### 3.4 评测中心

- 原型 `renderEvalView/renderEvalLaunchPage/renderEvalDatasetsPage` 提供结果（算法／积木）、独立发起、数据管理。算法显示 P/R/U、混淆/问题样本；积木分 Question N04、Subject N03、Tool N05。发起选择对象和数据集、指标与阈值，演示点击不会调用真实执行器。
- 部分已有。 `validation/Evaluation.tsx` 经 `evaluations.list/run` 调 **GET /api/v1/evaluations?kind=rule|question**、**POST /api/v1/evaluations**。`evaluations.py::_inputs` 仅接受已登记的精确目标/数据集，Question 限单个 boolean 字段，非布尔或重复的 Question/数据集/字段证据使配置返回 503。N03/N05 缺结果协议。现有 POST 重算已登记证据、返回计算时间，未匹配为 404，无新评测运行或持久化。P/R/F1/U、FP/FN/UNKNOWN 来自已登记标签。
- `control_plane/offline_gate.py::OfflineEvidence.distinct_rules/assess` 对每个精确 RuleRef 只接受一个 run，同一规则精确版本换数据集仍属于重复。现有门禁同时要求 P 与 R 各有可计算分母且达到各自最低阈值；未知真值不进分母，无 run 报 missing。U、F1 当前只作报告指标。数值 0 与不可计算的 null 分开，0 是否达标按现有阈值判断。
- C 阶段四页为算法结果、积木结果、发起评测、数据管理。早期目录使用现有 GET 报告的 dataset metadata 和精确 ref，POST 明示为“重算已登记证据”。若需独立目录，拟 **GET /api/v1/evaluation-datasets** 只读复用 `JIMU_EVALUATION_DATASETS`、`JIMU_OFFLINE_EVIDENCE` 与 `JIMU_BLOCK_EVIDENCE`，分别说明目录与证据来源。目录交付独立于后续数据导入或封存写端。
- 已批准门禁模式须启用至少一项适用指标。前端拦截零项提交并提示，拟议后端拒绝空列表或全部停用并返回字段级 422，禁止零指标自动通过。重复或不适用的指标显式拒绝。此要求适用于 C 阶段门禁模式的发起表单及新 API，现有 `OfflineEvidence` 与 P/R gate 继续使用现行模型和语义。验收零项、全停用、单项及有实测零值四个情形。
- 多次评测可产生多条独立不可变报告。每个精确 RuleRef 需显式选定唯一精确报告引用（版本与摘要），存入 dataset_ref、rule_ref、评测策略、证据摘要和当时的指标、运算符、阈值、启用状态、实测值与结论。适配层只向现有 `OfflineEvidence` 投影该 RuleRef 的唯一 run，歧义、缺选和身份不符显式报告，禁止按最新时间挑选。签发关联及安装快照保留当时的报告引用，重评和新阈值均只影响新报告。现有 `launch_evaluations.py::stage_launch` 保存精确 rule/dataset、evidence digest 与 P/R/U，报告身份与按次门禁快照属于 C 阶段拟议实现。
- 真发起拟 **POST /api/v1/evaluation-jobs**（202，完整目标/数据集/字段/编译部署或模型锁/评测策略 ref，幂等键）、**GET /api/v1/evaluation-jobs/{id}** 和结果查询，宿主或离线 worker 按精确运行契约生成可追溯证据，输出报告与样本出处。指标配置版本单独锁定，只有已批准证据可进入发布门禁。N03 指标需先定匹配/真值和集合语义，N05 需先定输入 fixture/数值容差/错误期望，禁止套用二分类 P/R 伪造指标。执行身份/预算、取消重试、样本授权和保留期由产品及宿主负责人确认。验收无证据/无样本、真实任务状态、重复提交、数据版本隔离、样本明细、来源断链和反向跳转。

### 3.5 场景与发布

- 原型 `renderReleasesView/compileScenarioFullPipeline` 提供搜索、场景/设备标识、已发布算法多选、启用状态、双门禁、默认折叠六节点载荷。当前部分已有。 `validation/Scenes.tsx::Scenes` 读取 `scenes.list` 和 `capabilities.list`，按 published 过滤规则，支持多分类选集、精确规则选择、独立启用勾选。 `scenes.py::prepare_scene` 以现有 `base_ref` 继承策略和 Prompt 资产，从选中的 `category_id + rule_ref` 追索锁定的依赖；必须给出至少一个分类与启用分类。原型演示的临时空选集或默认设备属于 UI 状态。
- 真实入口经 `api/workbench.ts::scenes` 调用 **GET /api/v1/scenes**（列已签发）、**POST /api/v1/scenes/candidate**（生成候选，无持久化）、**POST /api/v1/scenes/gate**（只读结构＋离线门禁）、**POST /api/v1/scenes/publish**（再次校验，签发不可变声明，409 有类型）、**POST /api/v1/scenes/read**（精确快照、已有 Bundles/预览，只读）、**POST /api/v1/scenes/compile**（重验、按工程设置编译并以摘要原子写入）。对应 `scenes.py::list_scenes/prepare_scene/check_scene_gate/publish_scene/read_scene/compile_scene`。旧 **POST /api/v1/releases/validate、/releases/gate、/bundles/compile** 仍为兼容校验、低阶门禁或通用编译入口，场景业务流使用 /scenes。工程源 `JIMU_SCENE_ENGINEERING` 缺失时 503；同场景的多个 Bundle 必须显式锁定所选摘要。已签发与已编译各有独立回执，成功写回须读回相同 ref 和 digest。
- `scenes.py::check_scene_gate` 按 `snapshot.release.categories` 的 category_id 排序评估所有已选规则，含已选但停用的规则。 `active_category_ids` 控制运行启用范围，停用不会绕过当前门禁。publish、compile、operations bind 均复用此检查。验收停用规则缺报告仍阻断，移出选集后重新门禁。
- FE 复用候选、门禁、发布和编译，新增弹窗检索与已发布算法多选确认，按 Category/Rule 1:1 拒绝异版冲突，保留独立启用选择，选择变化立即使原有门禁回执失效。候选以读取的精确引用追索依赖，发布由后端复核精确版本、资产状态和一致性，非法 ref、缺失依赖、未达标保持可诊断。场景搜索只读。如果用户要跨刷新保存候选，拟 **POST /api/v1/scene-drafts** 与 **GET/PUT /api/v1/scene-drafts/{id}**，独立 draft/revision；若需零基线首次签发，另选经批准的策略/Prompt 模板精确 refs，当前必填 `base_ref` 无法覆盖空库。
- 已批准场景新建首版使用单个必填 `device_id`。设备目录 API 缺失时先手动输入，前后端 trim 后非空校验，禁止自动填充 `cam_default_01` 或其他假设备。关联按精确场景身份作为独立管理数据存储与回读，保留现行 `SceneSelection/ScenarioReleaseSpec`、Bundle 摘要与宿主准入。拟建立独立关联读写命令，设备目录将来可再提供候选。现存历史场景可显示关联缺失，已输入设备不等同于已安装或在线。验收空白和多项输入拒绝、目录缺失仍可完成真实提交、并发冲突、回读精确引用及失败无假回执。

#### N01～N06 证据与载荷显示

当前 `SceneObservationPreview` 只随已出包的 `scenes.read` 返回，`prompt_previews.py::scene_observation_preview` 用精确快照和 Bundle 的 N04 Question Catalog 投影计数字数，包含 `bundle_hash/question_groups`。原型 `compileScenarioFullPipeline` 的拼装 JSON 即使在草稿也能展示，应以“候选声明／编译产物／真实归档”三种来源实施。已有 Bundle DTO 的静态只读视图可先做成 FE；当字段需后端归一时拟扩展 `PublishedScene` 的 `node_previews` 或 **POST /api/v1/scenes/compiled-preview** 只读传 `release_ref/bundle_digest`，返回按节点分类的 typed projection。每行标识来源对象、精确 ref/digest、可用性与版本。草稿仅展示声明，编译预览按准确 Bundle 数据，实执行证据另由宿主归档读取。

**Bundle 版本与节点可用性。** `compiler/bundle_compiler.py::compile_bundle` 在 M2.2/1 下可提供声明编译锁、质量策略、活跃分类与规则/主体引用、N04 Question Catalog、N05 编译计划、N06 Category Catalog/策略和 AST，展示为静态材料。M2.2/1 无 `GraphCompilationSettings/GraphEngineeringManifest`，N02 图路由和 N03 Profile 投影以及六节点安装/执行均标为不可用。M3.1/2 才带图工程绑定、N02 选集和 Grounding Profiles，且须经 `runtime/bindings.py::bind_deployment` 校验 Bundle/策略锁与已安装组件，旧版返回 `UNSUPPORTED_BUNDLE_VERSION`。下表运行列限于已绑定的 M3.1/2，每节点区分可证明执行、跳过、无证据或失败。

| 节点 | 编译/静态来源 | 运行来源与预览边界 |
| --- | --- | --- |
| N01 质量门禁 | `compiler/bundle_compiler.py::compile_bundle` 产物中的工程质量策略，展示 policy 锁、阈值、degraded_action 和组件锁。 | `runtime/orchestrator.py::_execute` 发 `QualityInput`，记录 policy hash、结果和 N01 attempt；拒绝或策略拒绝 degraded 后跳过下游。真实质量评估与 Task 上下文来自执行档，不以设备明细替代。 |
| N02 触发与路由 | Bundle manifest 的 active selection、规则/适用主体和工程 Prompt/Adapter 锁。 | `orchestrator._execute` 构造 `TriggerInput` 并验匹配与协议；`jimu_host/stage1_trigger.py::TriggerRenderer`、`n02_task.py::TaskSelectionRenderer/TaskStage1Selection` 对应不同配置。真实模式、校准、分数和匹配读取版本化宿主记录；无匹配按契约短路。 |
| N03 Grounding | Bundle 工程 `grounding_profiles`、精确 Subject 和有序词条，当前配置限定时显示范围。 | `orchestrator._execute` 将匹配主体和 profile 下发；`jimu_host/grounding.py::GroundingCodec.render/parse` 与 `grounding_adapter.py::GroundAnythingAdapter.ground` 按安装锁生成 GAM 语法 payload 并投影坐标。展示用词串与真实渲染分开，N02 结果决定实际请求范围。 |
| N04 联合观察 | `compiler/n04_planner.py` 和 `CompiledN04Plan.question_catalog` 给出合并、字段、规则依赖与索引，可阅读当前压平预览。 | `orchestrator.prepare_graph_plan` 建目标和 ObservationTask，`runtime/observation_executor.py::execute_observations` 负责调用、重试和对账；`jimu_host/observation_renderer.py::ObservationRenderer.render` 绑定原图与 SoM 标注图、发出的有序索引任务、marks 和 Prompt 资产，经 `vllm_observation.py::VllmObservationAdapter.observe` 调用。实际请求包含图像和 JSON/索引，仅从指定执行尝试证明。“全局系统提示词一份”和 token 仅可标明为预览语义或特定 renderer 证据，现有 renderer 的指令放在 user content。 |
| N05 工具 | `compiler/n05_planner.py` 和 `CompiledN05Plan` 的步骤、工具引用、绑定与依赖，结合工程 adapter/实现锁。 | `runtime/tool_executor.py::execute_tools/_arguments/verify_tool_execution` 实例化和核验，N04/N05 按 DAG 并行，最终事实按 scope 进入后续。区分未配置、空步骤、失败、无可执行目标；N05 是否执行从归档读取。 |
| N06 联合判定 | Bundle 的 Category Catalog/digest、Ranking/Mapping Policy、规则编译结果与依赖。实际协议由安装绑定的 N06 `io_version` 裁定。 | 旧 WP-A2/JEV 走 `judgment.py::request_context/execute_n06`、`n06_ranking.py::validate_n06_output`，按索引与分数解析，Comparator 依冻结 Priority 给出逐类别差异及满足条件时的 Top-K。 `object-rule-match/v1` 走 `object_matching.py::execute_object_matching`，返回对象–规则评分，`orchestrator._execute` 标记 Comparator 跳过，`delivery.py::_finish` 走独立评分交付，保留 AST 轨迹。此分支无 JEV/Top-K 比较结果。 |

**执行依赖。** `orchestrator._execute` 在 Planner 后并发执行 N04 与 N05，收集 N04 Final Attempt 与 N05 Final Execution，`admit_judgment` 核验输入。N04 未收敛时跳过 N06、AST、Comparator。输入就绪后以同一 `TaskGroup` 分别调 N06 和每目标 `delivery.evaluate_and_archive`，两个分支各自消费已核验的最终事实；AST 不等模型评分，也不把评分当作事实。仅旧 JEV 路径在交付中执行 Comparator。

部署必须经安装验证；编译 Bundle 本身无安装回执。宿主执行所有者为 `jimu_host/execution_tasks.py::ExecutionTasks.run` 所在执行任务服务、`runtime/orchestrator.py::run_image/resume_delivery` 和 `jimu_host/execution_archive.py::PersistentExecutionArchive`。归档 wire 读取如纳入范围，拟 **GET /api/v1/operations/executions/{id}/nodes/{node}**，由宿主核验 deployment/Bundle/execution/attempt，角色授权并最小化返回，默认屏蔽原图、密钥和大 payload，摘要核验后才展示可审计片段。现有 OpenAPI 仅有反馈摘要入口。验收草稿零虚构节点产物、双 Bundle 精确切换、历史工程缺件、N01 拒绝、Clean Frame 跳过、N04 最终重试、N05 无步骤、N06 局部失败，所有展示状态均可追到真实来源或明确缺失。

### 3.6 部署与策略

- 已有主要读写和无源空态。 `inspection/Deployment.tsx::Deployment/BindingForm/PointForm/RuntimeFeedback` 读 scenes/list/read 及 `operations.list`。 **GET /api/v1/operations** → `operations.py::list_operations`， **POST /api/v1/operations/bind** → `bind_installed` 读回精确 release+Bundle、复核门禁、锁定 launch 证据、调 `api/host_cli.py` 宿主边界，再保存绑定后策略。 `jimu_host/deployment_registry.py::DeploymentRegistry.build/bind/get_attempt` 校验构建与安装。 **PUT /api/v1/operations/policy** → `register_bound_policy` 恢复成功绑定后的策略登记， **PUT /api/v1/operations/point** → `save_point` 用 expected_revision CAS 更新项目/点位时段、等级、策略。旧 **POST /api/v1/deployments/bind、/deployments/disposition** 属于通用绑定校验/处置路径，业务持久写走 /operations。
- `operations.py::bind_installed` 以当前工程配置经宿主重编。实编摘要与所选 Bundle 不一致时在调用宿主 bind 前返回 HTTP 409 `engineering_changed_recompile_selected_release`。此时引导重新编译并由用户选择新摘要，保留未绑定状态，避免以旧回执显示已安装。
- **POST /api/v1/operations/feedback**（只读）→ `feedback.py::read_feedback/_read_feedback` 用 deployment digest、近七日 UTC 半开区间、`JIMU_EXECUTION_INDEX` 和 `JIMU_EXECUTION_ARCHIVE` 分点位核验索引/归档。索引或归档源未接入时为 `source_missing`，显示“现场回流未接入”；整窗覆盖且无事件时为 `zero`，可显示零；覆盖缺口或归档不可核验时保留缺口，禁止以零补齐。受控数据标注索引的 origin/source。JEV 违规目标数来自比较归档，实际告警投递暂无来源。
- 执行级反馈在 `c3b2be72` 有明确依据。`contracts/execution_archive.py::ImageObjectRuleResult` 继承 `ImageInferenceResult`，继承的 `rule_evaluation_count` 与密封计划一致，合法 Clean Frame 计数为 0。`api/host_cli.py::ArchiveExecution/read_execution` 接纳评分子型和旧结果。`api/feedback.py::_summarize` 在归档完成且结果是 `ImageInferenceResult` 时读取 `rule_evaluation_count`，故正常对象评分返回 `rule_evaluations = rule_evaluation_count`、`jev_violation_targets = null`（评分结果无比较记录）。任一协议的合法 Clean Frame 均返回两项为 0。旧 JEV 有完整判断时按实际结果计数，AST 轨迹可独立提供 `ast_unknown`。完整覆盖的汇总仍逐指标判断可计量性，遇到 null 显示“—”，保留另一项可证的规则评估数。
- 先纯 FE 收敛布局、权限状态和诊断折叠。保留重试和来源细分。缺现场接入、设备清册或投递事件时由产品指定外部所有者与覆盖定义后才扩展反馈投影，使用带 provenance 和完整性状态的字段。验收无源、受控、真实现场、覆盖缺口、索引损坏、不可核验及证实为零，真实安装不可用、注册失败恢复、CAS 冲突和重复提交。保存策略／点位仅确认本次实际写入，切换部署立即使旧反馈失效。

### 3.7 版本与影响

- 原型 `renderImpactView` 初始 Question 标签、对象/基准/目标为空，提供四种类型及交换方向。当前部分已有。 `inspection/Impact.tsx::Impact/AssetImpact` 默认第一对象、首尾版本并触发比对；类型来自全目录。 `inspection.versions/impact` 调 **GET /api/v1/inspection/versions**、**POST /api/v1/inspection/impact**（只读）。 `inspection.py::list_versions/impact` 返回 `InspectionDiff`，经 `workbench.py::compare` 调 `control_plane/revision_diff.py::compare_versions`，另按实际登记合并两个版本侧的点位。旧 **POST /api/v1/assets/diff** 提供基础声明差异，**POST /api/v1/assets/check-switch** 校验明确提交的候选切换快照，Diff 查看不写资产或切换 consumer。
- FE 固定 Question/Subject/Rule/Scenario 四标签，初始及换标签清空对象与双版本，比较请求须有同类同 ID 的两个不同精确 ref。可选显式深链带全 ref，经核验后预填，退回并还原。支持清空、对调和筛选；中止旧请求、核查返回 ref，暂无版本和源缺失各有解释。
- 兼容性有方向。`compare_versions` 只按基准侧 downstream 的实际 Rule 引用路径计算从基准切到目标的 `broken_paths/switch_blocked`，对调须重算。 `inspection.py::impact/_point_releases` 则分别取两侧 release 引用，以已登记的策略点位和 Bundle 关联展示 `before/after`；没有登记时结合 registry/settings 状态区分空记录与源未接。第三类现场实际覆盖须来自相关部署范围的可核验现场索引（§3.6），当前 Diff 不查询该覆盖，也无告警实际投递数据。验收只有基准侧引用、只有目标侧登记点位、登记存在但无现场覆盖三个独立情形。

| 类型 | 已有事实 | 扩展与验收 |
| --- | --- | --- |
| Question | `inspection.impact` 已有字段增删改、声明模板 unified diff、紧凑判据行差和 Unicode 字数、下游规则路径/点位/破坏性诊断。 | FE 投影正式分区及跳转，展示影响和兼容性来自同一精确两侧。字段删除、类型变更及同文本不同版本均能定位。 |
| Subject | 基础声明 diff、反向引用、共享资产破坏性检查已有。 | 扩展 POST /inspection/impact typed `subject_diff`，含有序词条增删移动、粒度/目标语义、各自声明或历史 profile 来源及 digest；历史无数据显式空，展示词串可作为 FE 派生。 |
| Rule | 基础声明 diff、引用路径及两版点位；试算只属于规则编辑入口。 | 扩展 typed `rule_diff` 对 AST 节点路径、unknown 分支、Question/Tool refs 和 Category 语义作结构化差异。离线报告按精确 ref、同 dataset/评测策略比对，可比性不足展示原因。 |
| Scenario | `compare_versions` 比较两个 release roots；`inspection.impact` 给对应点位，并无联合 N04 跨 Bundle 差。 | 扩展 typed `scenario_diff` 比较规则 refs/启用分类/锁差；N04 preview 差需分别指定 Bundle digest 或展示可选编译产物，复用 scene read 的权威投影，缺侧不算。设备差应等待 §3.5 权威来源裁决。 |

建议 `InspectionDiff` 新增带种类标签的可选 typed 明细，保留原 `RevisionDiff` 和诊断。默认态零 POST；同 ref、同名异 ID、错误 hash、任一侧缺 Bundle、排序与交换方向、过时响应以及缺现场来源均纳入负例。

## 4. 已批准的产品口径与阶段顺序

1. 场景首版单个必填 `device_id`，无设备目录时手输并做非空校验，禁止默认假设备。设备关联独立存储，现行场景契约保持原状。见 §3.5。
2. 门禁模式至少有一项启用指标，前后端拒绝零项。报告按次不可变地记录指标、运算符、阈值、启用状态、实测值与结论，历史随原报告读取。见 §3.4。
3. Agent 服务、设备目录及 N05 未接执行端的运行参数均不阻塞主线。页面结构先落齐，明确未接入，未生效字段不得伪装成已生效可编辑项，禁止假蓝图、假回执、假七日数据。见 §3.2、§3.3、§3.5、§3.6。

| 阶段与依赖 | 可交付施工 | 退出条件与风险 |
| --- | --- | --- |
| A 基线、全站外壳与巡检总览 | 基线部分已由 `e49a76f` 单独提交。交付壳和三级导航，巡检总览三张统计卡、一张含内嵌搜索的清单、操作仅详情。 | 基准与真实数据源可追溯，查找及详情返回可回放。 |
| B 算法工作台与能力中心 | 需求输入指南、独立 Agent／手建子页，Question／Subject／Tool 的编辑、预览及折叠。 | 保存读回与未保存守卫通过，服务缺失时显示诚实状态。 |
| C 评测与数据管理 | 算法结果、积木结果、发起评测和数据管理四页，按次锁定门禁和报告。 | 早期目录复用只读输入，前后端拒绝零项，重评后旧报告保持原值。 |
| D 场景装配与六节点交接 | 单设备、检索多选已发布算法、结构和离线双门禁、N01～N06 默认折叠预览。 | 候选、发布、编译、设备关联与运行证据的身份和保存边界可核验。 |
| E 部署回流、四类资产影响与端到端签收 | 复用真实部署登记和回流，四类精确 Diff，验收 A～E 保存、读回和异常链路。 | 按 §5 回流用例区分不可计量、可证零及未接入，Diff 的兼容性、登记点位及实际覆盖可区分。 |

按 A→B→C→D→E 连续自主推进，阶段间无需再次确认。仅无法绕开的冻结契约冲突或外部依赖阻塞须询问。其他可选集成随可用来源推进，保留文中已批准的未接入态。本文记录实现计划，拟议 API 和 DTO 由各阶段实现与验收。

## 5. 证据保存及验收清单

- 可复核输入记录提交、原型 SHA、OpenAPI SHA、环境类目（未配置／受控／现场）、工程配置 digest 和浏览器版本。引用用相对源码路径＋符号、OpenAPI operationId＋method/path、样例 exact ref，`git show c3b2be72:<path>` 可查源码审计基线。各阶段保存三视口 PNG、关键 DOM、请求响应和 JSON 指标，带运行时间与脱敏配置标识。无现场权限的数据按缺失验收。
- **1280×800、1440×900、1920×1080** 三个视口均为批准的验收规格。各阶段验证当期页面，E 再贯通七模块。核对侧栏、TopBar、三级面包屑、表格局部滚动、控制区无裁切、键盘焦点、折叠复位及宽屏空间利用。另验证窄屏菜单、下拉和弹窗 Escape、焦点归还，检查没有原型视角、重置或受控索引注入控件。
- 总览唯一详情和返回；算法两路新建、离开未保存守卫、保存读回/精确 hash；能力类型搜索、重复判据、历史词条、N05 双向 schema；评测两视图、独立发起和数据管理、真实证据缺失；场景设备空态、多选、门禁拒绝、签发回读、真实编译/安装；策略 CAS 和回流来源；四类 Diff 空选、精确选择、交换、影响穿透。每个动作记录网络请求为已有、拟新增或纯 FE，核对读动作零写、写动作一次提交及精确回执。
- E 回流验收逐项核对 API 与 UI。正常对象评分的 `rule_evaluations` 等于密封计划计数，`jev_violation_targets = null`，展示计数及 JEV“—”；旧 WP-A2 有完整判断时按比较记录计数。两个协议分别验证合法 Clean Frame，单条执行两项均为 0。源已接且整窗覆盖无事件时，点位状态为 `zero`、记录为空，完整部署合计可显示 0。覆盖缺失、部分归档不可核验时保留缺口，完整合计显示“—”；索引或归档源未接入时显示“现场回流未接入”且无七日数值。混合协议且覆盖完整时，有任一 JEV 缺值即显示汇总“—”，各执行规则评估计数均已知时照常求和。
- **逐阶段提交前的全量门禁已获授权。** 在默认主环境执行 `ruff check src/ tests/`、`mypy --strict src/`、`pytest -q tests/architecture/test_layer_boundaries.py`、`pytest -q`、`python -m jimu.contracts.verify_schemas`。在 `frontend/` 执行前端构建和类型检查（`npm run build`、`npm run typecheck`），用 `npm run check:api` 核对 OpenAPI/TS 同步，生成物过期时执行 `npm run generate:api` 并复核差异，保存各命令和结果。沿用 AGENTS 的超时熔断。
- 以上整套检查之外，每阶段按 AGENTS §6.3 根据实际改动路径累加定向前端 Vitest。在 `frontend/` 对能力中心及其导航、客户端交互运行 `npm test -- src/capabilities/Center.test.tsx`；算法工作台相关交互可运行 `npm test -- src/algorithm/Algorithm.test.tsx`。两文件均已存在，`npm test` 使用 Vitest/jsdom；涉及浏览器流程按变更路径核对实际页面。

本修订是 L1 文档审计，仅改 `docs/ui/v3_2_iteration_plan.md`。已核对 Git 与原型摘要、生成 OpenAPI、路由源码及引用路径。§1 记录既有两视口原型观察，新增 1920×1080 和产品功能留给对应阶段实测。本文修订未启动正式产品或实调 API、模型、宿主与现场数据。未执行全量回归（留待里程碑签收）。

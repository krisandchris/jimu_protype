# JIMU 工作台 V3.2 迭代方案

## 1. 基线与迁移范围

本方案以 `main@c3b2be72e45f52eebd26adbde4e95b9b63fab449` 的源码、已生成的 [OpenAPI](../../frontend/openapi.json)（SHA-256 `54073e431b0bc052bd766b410c814869c86a8f754434150faacd03d9069ffbee`）和当前主工作区未跟踪的 [V3.2 原型](jimu_v3_2_workbench.html) 为审计输入。原型 SHA-256 为 `85f9691db2dea7283e333ce33df79cf93568e425b3cd489fb273e08cb2a41bfd`。通过 Orca 原样加载该文件，在 1440×900 和 1280×800 打开七个模块并读取渲染后的 DOM。总览样例 3 行、3 张 KPI、每行 1 个详情入口，评测有结果、发起、数据集三个入口，版本影响为空选，回流默认未接。打开了总览精确规则、独立 Agent 与手建、主体与工具、积木评测、发起与数据集、场景详情及六个节点入口，并核对了问项披露行为。两个视口的七个首页主区 `clientWidth == scrollWidth`，常规页面分别为 1220 和 1060 CSS px。上述结果属于原型浏览器观测，样例计数、阈值、发布状态、计时和回流均为演示值。

### 旧基准全仓清点

| 类别 | 位置 | 切换动作 |
| --- | --- | --- |
| 现行规范 | `AGENTS.md` 工作台前端视觉基准，`frontend/README.md` 视觉约束 | 在后续独立基准切换工单同步换链接、版本与复核口径，先确认 V3.2 入库和摘要。保留原型只读、React 独立实现、禁止演示视角控件的要求。 |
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
| 默认折叠 | 原型 `createInitialState` 的 `subPreviewOpen/toolPreviewOpen/composeSnippetOpen/jointPayloadOpen/jointSysPromptOpen/traceOpen` 为 false，`capPreviewOpen` 实为 true，浏览器首次见“收起模型片段与平台契约预览”。 | 纯 FE。明确优先采用本工单所需默认折叠，问项内核内容可见、模型/平台披露初始关闭。申请产品确认该处与原型默认值差异。场景节点、主体词串、工具 JSON、样本追溯与诊断独立披露，切对象复位、关闭时免触发昂贵请求。 |
| 检索 | 原型能力中心按类型各自搜标识/名称、主体加检测词，评测按对象/数据集，场景按名称/ID，算法多选弹窗按名称、rule_id 或语义。原型顶栏没有全局搜索。现有 `Center.tsx` 搜名称或标识，其他模块筛选能力不齐。 | 先纯 FE，对已装载的真实目录做受控、去空白的大小写无关匹配并展示零结果。长期分页前需裁决数据规模，届时扩展对应 GET 的 `q/cursor`，合同明确范围、排序及权限。跨标签切换、中文 IME 输入、清空、焦点和空态逐一验收。 |

## 3. 七模块施工表

### 3.1 巡检项总览

- 原型 `getAggregatedAlgorithms/renderOverviewView` 展示 3 KPI 和五列算法清单，每个 `rule_id` 一行，详情进入精确规则。部分已有。 `inspection/Overview.tsx::Overview/OverviewRow/History/detail` → `api/workbench.ts::inspection.overview` → **GET /api/v1/inspection/overview** → `inspection.py::overview/_overview` 读取规则目录、场景发布和 `operations.list_operations`。版本历史、场景、策略和多个动作在现有主表内。 `detail` 已发出携带完整规则 ref 的 `WorkbenchLink`。
- FE 收敛主表到算法名、上线状态、场景与点位、上线通过指标、唯一“详情”；历史、多个场景/点位及进一步操作下沉到详情。精确规则默认取唯一可证明的展示版本，建议优先已绑定且有可证上线范围的版本，多版本明确列出范围，未绑定时由后端按产品批准的版本策略择一。筛选统一全部／已上线／待上线，待部署和待达标在行内保留不同语义。
- API 部分。优先复用现有 `InspectionOverview/OverviewVersion/OverviewScope`。若现有投影不足，扩展 GET 返回明确的展示 `rule_ref`、有效上线范围、指标聚合分母及未知覆盖数。指标来自 `launch_evaluations.py::stage_launch/read_launch` 锁定的上线快照；离线评测、配置登记和现场可证在线分别标记。覆盖建议按权威设备身份去重，身份缺失显示不可证。由产品定上线定义及 P/R 宏平均或微平均，避免叠加同设备或重复统计多次上线。模块只读。
- 验收覆盖多版并存、一算法跨场景、多个策略指向同一点、上线锁定证据与当前评测不同，以及登记／点位未配置。详情唯一可点击，回到总览保留筛选，深链接按精确 hash 加载。

### 3.2 算法工作台

- 原型 `renderAsmHome/renderComposeView/renderManualCreateView` 有需求文本、内容指南（场景/检测对象/触发条件/不可判约束，示例填充）、待装配筛选、独立 Agent 双栏与独立手建。 `cmpSend` 使用内置演示蓝图；原型提交不会生成真实版本。部分已有。 `algorithm/Algorithm.tsx::Algorithm/nextDraft/save` 读取 **GET /api/v1/capabilities**，管理本地修订任务与 dirty；当前新增必须复制模板，`Composer.tsx::AssemblyAdapter.generate` 抽象只给回对话及四层字符串，`Shell` 未注入真实适配器。 `RuleEditor.tsx/Sandbox.tsx` 经 `ruleDrafts.check/save、workbench.trials` 调用 **POST /api/v1/rules/drafts/check、/rules/drafts/save、/rules/trials**；`workbench.py::check_rule/save_rule/trials` 经 `rule_drafts.py::check_draft` 调编译器，保存重验 checked_ref 并写 AssetLibrary。
- FE 先实现首页指南、两个独立路由、能力选择、结构化蓝图展示与未保存导航。空白手建允许无模板进入，逐步选 Subject、Question、AST/Category；未达到 Schema 的内容放在 FE 工作副本，若要求跨会话续写再引入独立工作单存储。完整材料复用 check/save，版本以服务器回执为准。缺失的蓝图移交、需求池等来源将显示未接入，产品决定是否持久化任务。
- 缺失真实 Agent 服务。拟 **POST /api/v1/assembly/sessions** 创建，**POST /api/v1/assembly/sessions/{id}/messages** 返回消息与结构化蓝图，**GET /api/v1/assembly/sessions/{id}** 回读，拟 **POST /api/v1/assembly/sessions/{id}/handoff** 仅在有持久工作单时落库。蓝图用判别联合表达已存在的精确资产 ref 与新建建议、判定目标、AST 草案和诊断；跟踪会话修订、模型来源及用户确认。服务授权、模型、超时、数据保留需裁决。建议显式“应用到草稿”，将建议送往对应的编辑入口。共享主体、问项和工具的保存只走能力中心，确认精确回执后回到装配锁定引用，规则仅走规则 check/save。独立保存并明确失败恢复边界。
- 规则草稿保存与已发布算法之间存在公开流转缺口。能力 change 面向共享资产，场景 publish 签发场景快照。若要求用户闭环发布算法，需独立控制面规则评审/晋级命令并读回冻结精确版本，先确认角色和评测门禁；场景选择继续验证正式可用版本。验收空库手建、已存在版本冲突、Agent 未配置/失败/旧响应、手建不依赖 Agent、草稿 reload、已发布不可覆盖、三值与 Required 逻辑保持。

### 3.3 能力中心

| 子项 | 公开证据和差距 | 施工与验收 |
| --- | --- | --- |
| 双视图与资产流转 | `Center.tsx::CapabilityCenter`、`Graph.tsx`、`Detail.tsx` 有积木/算法及关系、精确版本、编辑与删除。**GET /api/v1/capabilities** 对应 `capabilities.py::catalog`，**POST /api/v1/capabilities/change、/capabilities/delete** 对应 `change/delete`，经 AssetLibrary 的 `work_on_capability/delete`。 | FE 补紧凑布局和精确详情。若交付原型的无模板“新建资产”，新增受控 create 命令（拟 **POST /api/v1/capabilities**，typed 新资产、冲突返回和精确回执）；change 的 `expected/action/fields/version` 适用于现有版本。所有破坏性操作遵循反向引用门禁。 |
| 问项去重、折叠 | `QuestionTask.tsx/OutputEditor.tsx/ModelSnippetPreview.tsx` 和 **POST /api/v1/capabilities/observation-preview**（只读）已提供已保存契约与草稿预览。 `prompt_previews.py::_guidance/_lines/observation_snippet` 对已知文本 strip 后按首次出现去重，统一字段条件，服务端拒绝重复字段 key。原型把通用提示纪律集中并将平台契约与模型片段分栏或分签。 | 纯 FE 首先移除同一页面重复说明，复用 API 的 guidance/lines，双 Tab 与完整 JSON 默认折叠。语义相似且版本不同的 Question 保持各自身份，合并去重仅由编译器按冻结契约实施。预览明确区分文本排版、Unicode 字数、工作副本、已保存版本与实际 N04 请求。验收同文本多来源、重复 field_key 422、合法 unknown/null、版本切换无旧预览、折叠时不请求。 |
| 观察主体多词与 N03 | `SubjectGrounding.tsx` 已读写有序 `grounding_terms`，**GET /api/v1/capabilities/subject-grounding?asset_id=&version=&content_hash=`** 可查精确历史工程 profile 的 terms/digest。 `control_plane/assets.py` 对新版词条校验空白、NFC、控制字符、保留 token、重复及索引错误。 `bundle_compiler.py` 校验锁定 profile 的顺序一致。 | FE 用逐词条编辑/批量英文逗号录入，显示 `terms.join(', ')` 为“词条展示预览”；重复显式标记并修正后保存，持久写继续走 change。允许短语，单词内含逗号时逐条录入或按产品确定转义，不做静默拆分。实际是 `grounding.py::GroundingCodec.render` 载入摘要验证的 GAM 语法，用 `build_dense_bbox_prompt(p.terms)` 组装，加入图像和解码配置；`ParkingGroundingProfile.check_request` 的已证明路径限定精确单主体集合，alias_groups 有独立约束。不能把纯逗号串、任意多主体合并、自动 profile 注册作为已实现。D03 §6.2 要求每图一个联合逻辑请求，后续扩展须在同一请求上兼容多主体，并校验跨主体身份，禁止按主体逐个调用替代。真实预览如获授权，由宿主提供只读受限回放投影。验收词序、同义词、历史空态、旧 hash、profile 不匹配和协议反例。 |
| 工具 N05 输入／输出 | `Detail.tsx` 可读 scope/implementation 并编辑 output_schema，声明 `ToolCapabilityDefinition` 已有 `input_schema/output_schema/supported_scopes/implementation_ref/implementation_version`。原型还演示输入来源、执行模式、超时和注册 JSON。 | FE 补输入声明只读与 draft 结构化编辑、输出 fact 类型/nullable 双列、原始 JSON 折叠。`AssetLibrary.work_on_capability` 现只开放 tool 的 description 和 output_schema，拟扩展同一更改命令允许类型校验后的 input_schema，并补下游输入绑定破坏性检查。运行时依赖、绑定、超时及安装来源通过编译计划或宿主投影读取；若需配置则在相应工程声明命令落库，禁用未注册实现。写前校验和引用门禁保持，验收编辑/派生/版本冻结、GLOBAL fact、重复键和实现锁拒绝。 |

### 3.4 评测中心

- 原型 `renderEvalView/renderEvalLaunchPage/renderEvalDatasetsPage` 提供结果（算法／积木）、独立发起、数据管理。算法显示 P/R/U、混淆/问题样本；积木分 Question N04、Subject N03、Tool N05。发起选择对象和数据集、指标与阈值，演示点击不会调用真实执行器。
- 部分已有。 `validation/Evaluation.tsx` 经 `evaluations.list/run` 调 **GET /api/v1/evaluations?kind=rule|question**、**POST /api/v1/evaluations**。 `evaluations.py::list_evaluations/run_evaluation/_inputs/_load_datasets/_load_blocks` 对已登记精确 `kind/target_ref/dataset_ref/field_key` 证据计算报告；POST 仅匹配注册证据并给出计算时间，未匹配为 404，无执行任务、真实模型调用或新运行写入。P/R/F1/U、FP/FN/UNKNOWN 来自真实已有标注对，N03/N05 未列入 kind。数据集配置 `JIMU_EVALUATION_DATASETS`、Question 证据 `JIMU_BLOCK_EVIDENCE` 是只读入口，缺独立目录写入和数据版本治理。
- FE 先拆 results/launch/datasets 并展示算法与积木结果，原有 POST 操作标为“重算已登记证据”。建议先加 **GET /api/v1/evaluation-datasets** 以精确 ref 投影名称、类型、样本数、版本、来源和可用状态；数据管理写入拟 **POST /api/v1/evaluation-datasets** 新版本导入/封存，不覆盖已被评测引用样本。若产品只需浏览，发起和数据管理可先保持只读＋受控导入。
- 真发起拟 **POST /api/v1/evaluation-jobs**（202，完整目标/数据集/字段/编译部署或模型锁/评测策略 ref，幂等键）、**GET /api/v1/evaluation-jobs/{id}** 和结果查询，宿主或离线 worker 按精确运行契约生成可追溯证据，输出报告与样本出处。指标配置版本单独锁定，只有已批准证据可进入发布门禁。N03 指标需先定匹配/真值和集合语义，N05 需先定输入 fixture/数值容差/错误期望，禁止套用二分类 P/R 伪造指标。执行身份/预算、取消重试、样本授权和保留期由产品及宿主负责人确认。验收无证据/无样本、真实任务状态、重复提交、数据版本隔离、样本明细、来源断链和反向跳转。

### 3.5 场景与发布

- 原型 `renderReleasesView/compileScenarioFullPipeline` 提供搜索、场景/设备标识、已发布算法多选、启用状态、双门禁、默认折叠六节点载荷。当前部分已有。 `validation/Scenes.tsx::Scenes` 读取 `scenes.list` 和 `capabilities.list`，按 published 过滤规则，支持多分类选集、精确规则选择、独立启用勾选。 `scenes.py::prepare_scene` 以现有 `base_ref` 继承策略和 Prompt 资产，从选中的 `category_id + rule_ref` 追索锁定的依赖；必须给出至少一个分类与启用分类。原型演示的临时空选集或默认设备属于 UI 状态。
- 真实入口经 `api/workbench.ts::scenes` 调用 **GET /api/v1/scenes**（列已签发）、**POST /api/v1/scenes/candidate**（生成候选，无持久化）、**POST /api/v1/scenes/gate**（只读结构＋离线门禁）、**POST /api/v1/scenes/publish**（再次校验，签发不可变声明，409 有类型）、**POST /api/v1/scenes/read**（精确快照、已有 Bundles/预览，只读）、**POST /api/v1/scenes/compile**（重验、按工程设置编译并以摘要原子写入）。对应 `scenes.py::list_scenes/prepare_scene/check_scene_gate/publish_scene/read_scene/compile_scene`。旧 **POST /api/v1/releases/validate、/releases/gate、/bundles/compile** 仍为兼容校验、低阶门禁或通用编译入口，场景业务流使用 /scenes。工程源 `JIMU_SCENE_ENGINEERING` 缺失时 503；同场景的多个 Bundle 必须显式锁定所选摘要。已签发与已编译各有独立回执，成功写回须读回相同 ref 和 digest。
- FE 复用候选、门禁、发布和编译，新增弹窗检索与已发布算法多选确认，按 Category/Rule 1:1 拒绝异版冲突，保留独立启用选择，选择变化立即使原有门禁回执失效。后端在候选及发布入口复核精确版本、发布状态和一致性，非法 ref、缺失依赖、未达标保持可诊断。场景搜索只读。如果用户要跨刷新保存候选，拟 **POST /api/v1/scene-drafts** 与 **GET/PUT /api/v1/scene-drafts/{id}**，独立 draft/revision；若需零基线首次签发，另选经批准的策略/Prompt 模板精确 refs，当前必填 `base_ref` 无法覆盖空库。
- `SceneSelection/ScenarioReleaseSpec` 无 `device_ids`，`operations.PointScope` 只有 deployment_digest/project/point。建议归属点位和设备清册，场景详情读取已关联设备及其来源。拟 **GET /api/v1/devices** 返回权威 `device_id/project/point` 及状态，并在明确数据所有者后由点位更新 DTO 加精确设备引用或建立独立登记命令。若产品要求场景成为设备准入清单，先裁决快照版本、hash 与宿主生效语义，在独立受版本控制的控制面配置实现。空输入无设备，严禁复制原型的 `cam_default_01` 兜底。验收同名异 ID、设备迁移跨部署、撤销、无源、并发、单套规则多选及刷新精确复现。

#### N01～N06 证据与载荷显示

当前 `SceneObservationPreview` 只随已出包的 `scenes.read` 返回，`prompt_previews.py::scene_observation_preview` 用精确快照和 Bundle 的 N04 Question Catalog 投影计数字数，包含 `bundle_hash/question_groups`。原型 `compileScenarioFullPipeline` 的拼装 JSON 即使在草稿也能展示，应以“候选声明／编译产物／真实归档”三种来源实施。已有 Bundle DTO 的静态只读视图可先做成 FE；当字段需后端归一时拟扩展 `PublishedScene` 的 `node_previews` 或 **POST /api/v1/scenes/compiled-preview** 只读传 `release_ref/bundle_digest`，返回按节点分类的 typed projection。每行标识来源对象、精确 ref/digest、可用性与版本。草稿仅展示声明，编译预览按准确 Bundle 数据，实执行证据另由宿主归档读取。

| 节点 | 编译/静态来源 | 运行来源与预览边界 |
| --- | --- | --- |
| N01 质量门禁 | `compiler/bundle_compiler.py::compile_bundle` 产物中的工程质量策略，展示 policy 锁、阈值、degraded_action 和组件锁。 | `runtime/orchestrator.py::_execute` 发 `QualityInput`，记录 policy hash、结果和 N01 attempt；拒绝或策略拒绝 degraded 后跳过下游。真实质量评估与 Task 上下文来自执行档，不以设备明细替代。 |
| N02 触发与路由 | Bundle manifest 的 active selection、规则/适用主体和工程 Prompt/Adapter 锁。 | `orchestrator._execute` 构造 `TriggerInput` 并验匹配与协议；`jimu_host/stage1_trigger.py::TriggerRenderer`、`n02_task.py::TaskSelectionRenderer/TaskStage1Selection` 对应不同配置。真实模式、校准、分数和匹配读取版本化宿主记录；无匹配按契约短路。 |
| N03 Grounding | Bundle 工程 `grounding_profiles`、精确 Subject 和有序词条，当前配置限定时显示范围。 | `orchestrator._execute` 将匹配主体和 profile 下发；`jimu_host/grounding.py::GroundingCodec.render/parse` 与 `grounding_adapter.py::GroundAnythingAdapter.ground` 按安装锁生成 GAM 语法 payload 并投影坐标。展示用词串与真实渲染分开，N02 结果决定实际请求范围。 |
| N04 联合观察 | `compiler/n04_planner.py` 和 `CompiledN04Plan.question_catalog` 给出合并、字段、规则依赖与索引，可阅读当前压平预览。 | `orchestrator.prepare_graph_plan` 建目标和 ObservationTask，`runtime/observation_executor.py::execute_observations` 负责调用、重试和对账；`jimu_host/observation_renderer.py::ObservationRenderer.render` 绑定原图与 SoM 标注图、发出的有序索引任务、marks 和 Prompt 资产，经 `vllm_observation.py::VllmObservationAdapter.observe` 调用。实际请求包含图像和 JSON/索引，仅从指定执行尝试证明。“全局系统提示词一份”和 token 仅可标明为预览语义或特定 renderer 证据，现有 renderer 的指令放在 user content。 |
| N05 工具 | `compiler/n05_planner.py` 和 `CompiledN05Plan` 的步骤、工具引用、绑定与依赖，结合工程 adapter/实现锁。 | `runtime/tool_executor.py::execute_tools/_arguments/verify_tool_execution` 实例化和核验，N04/N05 按 DAG 并行，最终事实按 scope 进入后续。区分未配置、空步骤、失败、无可执行目标；N05 是否执行从归档读取。 |
| N06 联合判定 | Bundle 的 Category Catalog/digest、Ranking/Mapping Policy、规则编译结果和依赖；Rule AST 及证据闭包独立可读。 | `runtime/judgment.py::request_context/execute_n06` 汇集目标索引和 N04/N05 最终证据；图编排还支持绑定选择的 object-rule matching 路径。普通 N06 wire 以索引/分数定位，`n06_ranking.py::validate_n06_output` 处理；之后由现有 AST/证据完整性/聚合和 Comparator 出分歧。严守 Priority 与隔离；策略处置另行应用。 |

部署必须经安装验证；编译 Bundle 本身无安装回执。宿主执行所有者为 `jimu_host/execution_tasks.py::ExecutionTasks.run` 所在执行任务服务、`runtime/orchestrator.py::run_image/resume_delivery` 和 `jimu_host/execution_archive.py::PersistentExecutionArchive`。归档 wire 读取如纳入范围，拟 **GET /api/v1/operations/executions/{id}/nodes/{node}**，由宿主核验 deployment/Bundle/execution/attempt，角色授权并最小化返回，默认屏蔽原图、密钥和大 payload，摘要核验后才展示可审计片段。现有 OpenAPI 仅有反馈摘要入口。验收草稿零虚构节点产物、双 Bundle 精确切换、历史工程缺件、N01 拒绝、Clean Frame 跳过、N04 最终重试、N05 无步骤、N06 局部失败，所有展示状态均可追到真实来源或明确缺失。

### 3.6 部署与策略

- 已有主要读写和无源空态。 `inspection/Deployment.tsx::Deployment/BindingForm/PointForm/RuntimeFeedback` 读 scenes/list/read 及 `operations.list`。 **GET /api/v1/operations** → `operations.py::list_operations`， **POST /api/v1/operations/bind** → `bind_installed` 读回精确 release+Bundle、复核门禁、锁定 launch 证据、调 `api/host_cli.py` 宿主边界，再保存绑定后策略。 `jimu_host/deployment_registry.py::DeploymentRegistry.build/bind/get_attempt` 校验构建与安装。 **PUT /api/v1/operations/policy** → `register_bound_policy` 恢复成功绑定后的策略登记， **PUT /api/v1/operations/point** → `save_point` 用 expected_revision CAS 更新项目/点位时段、等级、策略。旧 **POST /api/v1/deployments/bind、/deployments/disposition** 属于通用绑定校验/处置路径，业务持久写走 /operations。
- **POST /api/v1/operations/feedback**（只读）→ `feedback.py::read_feedback/_read_feedback` 用 deployment digest、近七日 UTC 半开区间、 `JIMU_EXECUTION_INDEX` 和 `JIMU_EXECUTION_ARCHIVE` 分点位核验索引/归档；无源展示“现场回流未接入”，有覆盖且无事件才可为 0。受控数据来自索引的 origin/source，正式 UI 不提供原型“切换受控测试索引”按钮。JEV 违规目标数与应用实际告警投递事件不同，现有档案不能提供真实告警总数。
- 先纯 FE 收敛布局、权限状态和诊断折叠。保留重试和来源细分。缺现场接入、设备清册或投递事件时由产品指定外部所有者与覆盖定义后才扩展反馈投影，使用带 provenance 和完整性状态的字段。验收无源、受控、真实现场、覆盖缺口、索引损坏、不可核验及证实为零，真实安装不可用、注册失败恢复、CAS 冲突和重复提交。保存策略／点位仅确认本次实际写入，切换部署立即使旧反馈失效。

### 3.7 版本与影响

- 原型 `renderImpactView` 初始 Question 标签、对象/基准/目标为空，提供四种类型及交换方向。当前部分已有。 `inspection/Impact.tsx::Impact/AssetImpact` 默认第一对象、首尾版本并触发比对；类型来自全目录。 `inspection.versions/impact` 调 **GET /api/v1/inspection/versions**、**POST /api/v1/inspection/impact**（只读）。 `inspection.py::list_versions/impact` 返回 `InspectionDiff`，经 `workbench.py::compare` 调 `control_plane/revision_diff.py::compare_versions`，另按实际登记合并两个版本侧的点位。旧 **POST /api/v1/assets/diff** 提供基础声明差异，**POST /api/v1/assets/check-switch** 校验明确提交的候选切换快照，Diff 查看不写资产或切换 consumer。
- FE 固定 Question/Subject/Rule/Scenario 四标签，初始及换标签清空对象与双版本，比较请求须有同类同 ID 的两个不同精确 ref。可选显式深链带全 ref，经核验后预填，退回并还原。支持清空、对调和筛选；中止旧请求、核查返回 ref，暂无版本和源缺失各有解释。

| 类型 | 已有事实 | 扩展与验收 |
| --- | --- | --- |
| Question | `inspection.impact` 已有字段增删改、声明模板 unified diff、紧凑判据行差和 Unicode 字数、下游规则路径/点位/破坏性诊断。 | FE 投影正式分区及跳转，展示影响和兼容性来自同一精确两侧。字段删除、类型变更及同文本不同版本均能定位。 |
| Subject | 基础声明 diff、反向引用、共享资产破坏性检查已有。 | 扩展 POST /inspection/impact typed `subject_diff`，含有序词条增删移动、粒度/目标语义、各自声明或历史 profile 来源及 digest；历史无数据显式空，展示词串可作为 FE 派生。 |
| Rule | 基础声明 diff、引用路径及两版点位；试算只属于规则编辑入口。 | 扩展 typed `rule_diff` 对 AST 节点路径、unknown 分支、Question/Tool refs 和 Category 语义作结构化差异。离线报告按精确 ref、同 dataset/评测策略比对，可比性不足展示原因。 |
| Scenario | `compare_versions` 比较两个 release roots；`inspection.impact` 给对应点位，并无联合 N04 跨 Bundle 差。 | 扩展 typed `scenario_diff` 比较规则 refs/启用分类/锁差；N04 preview 差需分别指定 Bundle digest 或展示可选编译产物，复用 scene read 的权威投影，缺侧不算。设备差应等待 §3.5 权威来源裁决。 |

建议 `InspectionDiff` 新增带种类标签的可选 typed 明细，保留原 `RevisionDiff` 和诊断。默认态零 POST；同 ref、同名异 ID、错误 hash、任一侧缺 Bundle、排序与交换方向、过时响应以及缺现场来源均纳入负例。

## 4. 分阶段实施与裁决

| 阶段与依赖 | 可交付施工 | 退出条件与风险 |
| --- | --- | --- |
| P0 基准签认 | 入库 V3.2 及 sha、按 §1 更新现行文档，记录默认折叠等产品裁决，锁定作为验收输入的 OpenAPI。 | 已签认原型和规范链接，历史可重放。 |
| P1 复用现有接口，依赖 P0 | FE 壳与路由、总览单详情、能力展示与折叠、独立手建路线、评测目录与重算文案、场景多选、部署空态、Diff 默认空选。 | 保存读回与 dirty 守卫通过；无源诚实呈现。产品优先确认技术入口去向、总览版本/上线/指标口径。 |
| P2 读模型与低风险写，依赖 P1 口径 | 补精确目录、工具 input_schema 写入与影响门禁、编译节点投影、四类 typed Diff、可选可版本化 draft 与数据集读管理。 | CSV/JSON 或媒体导入格式、权限、资产新建/算法晋级、无 base 首次发布和设备归属获裁决后启用对应写。保持编译产物 hash 可重现，防止跨版本引用漂移。 |
| P3 集成，依赖 P2 DTO 和所有者 | 真实 Agent、评测 worker 和 N03/N05 真值、现场索引/设备与归档能力。 | 合格证据可复用、失败可追溯、源断开仍可使用其他模块。数据保留/访问、调度容量、模型错误及重试由实现明确。 |

开放决策按依赖关闭。建议先确定“覆盖/在线/已安装/已发告警”的四个来源与定义，其次确定规则流转、场景设备归属及无基线发布；Agent 会话保存、评测真执行及归档明细权限可以独立迭代。N03 的真实多主体选择与服务协议兼容性需要宿主证明，若仅要求词条展示，现有声明态能力可先发布。Token 上限如需作为门禁，要求真实 adapter/tokenizer 以及模型配置证据；原型估算只作展示。

## 5. 证据保存及验收清单

- 可复核输入记录提交、原型 SHA、OpenAPI SHA、环境类目（未配置／受控／现场）、工程配置 digest 和浏览器版本。引用用相对源码路径＋符号、OpenAPI operationId＋method/path、样例 exact ref；`git show c3b2be72:<path>` 可重定位。正式后续验收保存双视口 PNG、关键 DOM、请求响应和 JSON 指标，带运行时间与脱敏配置标识。无现场权限的数据按缺失验收，不用演示 fixture 冒充现场。
- 1440×900 与 1280×800 各跑完整七模块，核对浅底白卡、侧栏折叠、TopBar 固定、三级面包屑、专属二级/三级入口、表格局部滚动、控制区无裁切、键盘焦点以及折叠复位。另验证窄屏菜单、下拉和弹窗 Escape、焦点归还，检查没有原型视角、重置或受控索引注入控件。
- 总览唯一详情和返回；算法两路新建、离开未保存守卫、保存读回/精确 hash；能力类型搜索、重复判据、历史词条、N05 双向 schema；评测两视图、独立发起和数据管理、真实证据缺失；场景设备空态、多选、门禁拒绝、签发回读、真实编译/安装；策略 CAS 和回流来源；四类 Diff 空选、精确选择、交换、影响穿透。每个动作记录网络请求为已有、拟新增或纯 FE，核对读动作零写、写动作一次提交及精确回执。
- 后续按实际变更路径执行仓库 L1/L2，纯 FE 在 `frontend/` 按规范做 typecheck 与映射 Vitest/浏览器检查。触及核心 Schema 或新增跨层 import 才升级 L2，版本敏感检查按 AGENTS 的条件执行。L3 留待明确授权。

本工单为 L1 文档审计，唯一新增 `docs/ui/v3_2_iteration_plan.md`。已核对 Git HEAD、原型摘要、两视口原型浏览器 DOM、生成 OpenAPI、路由源码和引用路径。未启动正式产品，未实调用 API、安装宿主、模型、评测、现场回流或验证未来实现，浏览器观测无独立截图产物。未执行全量回归（留待里程碑签收）。

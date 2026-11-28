# M3.2 停车示例宿主接入

本轮使用 D03 场景发布、D05 N02/N03/§7.4、WP-A1～A5 以及 M3.1 的图级部署、渲染与归档协议。宿主通过既有 M3.1/2 Bundle 在独立 Python 环境中安装模型。物理请求记录沿用内核的图、部署、阶段、Attempt 和逻辑请求摘要。模型或供应商返回的原文、附件、解释记录分别按实际字节寻址。

## N02 场景初筛

停车场景 `nonmotor_parking@2` 的 PromptMaster 以 `purpose=n02_selection` 和 `schema_version=parking-trigger/1` 发布两行显式选择器。发布端分别以 `parking_outside_marked_bay`、`parking_wheel_on_tactile_paving` 解析唯一 Category、Rule 及其适用的 `non_motor_vehicle` Subject。每行包含规则 ID、主体 ID 和原生标签。绑定摘要使用解析后的完整 Rule/Subject 引用、有序允许原因以及模型、校准和原生策略各自的版本引用。Master 和引用 Master 的上层摘要排除在这次计算之外。

安装从已核验 Bundle 的选择正文、主体引用和锁定的 Master 还原绑定。模型报告受训检查点版本、模型 ID 和实际路由策略版本；宿主校验校准文件的原始字节、阈值、margin 和模型/策略身份。派发前核对完整活动 Rule/Subject 集。新增同主体规则需独立获得覆盖。旧发布使用其原有候选语义，两条规则的 N06 候选条件和 AST 继续锁定到 v1 规则资产。

停车宿主另持 `PARKING_APPROVAL`，逐项核对批准的 Master 完整引用和两条 Rule/Subject/原生标签。输入 Bundle 自身通过封签仍须经过这次部署准入。停车启动器在读取图像、加载任何模型或探测服务前精确匹配已批准的 N04 地址 `http://192.168.32.6:8029/v1/chat/completions`。

| 输入 | 处理 |
| --- | --- |
| 全部活动规则获覆盖，原生 gate 开启且原因为 threshold 或 conservative_margin | 两条已签发 Rule/Subject 进入定位。归档概率、阈值、margin、理由及原包。 |
| 全部获覆盖，原生结果为 below_threshold | 正常零匹配，进入 Clean Frame。 |
| 实际范围有未获覆盖的规则或主体 | 派发前报告 unavailable，保留缺项清单。 |
| 原生校准 gate 回报 insufficient_evidence | 记录 gate 证据并报告 unavailable。 |
| 原包身份、分数或原因与受锁校准矛盾 | 记录原包与 request_failed。 |

## N03 别名与坐标

停车 Grounding Profile 锁定 Subject 版本、OBJECT、有序 GAM 词项 bicycle 和 electric bicycle、两词的可共指分组、模型、解析器、身份策略、0–999 xyxy 整数网格和原图变换。宿主逐次核对正式请求中的 Subject 和 Profile。只在本图本次调用内，将来自不同获准词项且每词恰一条的完全相同整数框合为一个平台候选。单独出现的框保留。近框和舍入后像素相同的不同网格框独立。重复块、同词同框或不完整/截断的原答触发显式失败。每个请求词项均有规范的空块时可以产生零候选。

像素值按 `grid / 999 * (size - 1)` 保留浮点数。来源记录包含原生响应摘要、调用身份、原图大小、词项、从零计数的块/框序号、整数框及转换结果。候选身份在反转原答顺序后保持稳定。内核 `index_grounding` 一次分配目录索引供 SoM、N04 和 N06 共用。两个别名指向同一实物仍是一项需要现场验证的假设。

同卡宿主在 N06 成功返回前释放该进程的空闲 CUDA 缓存。N03 的物理错误分别标注 `resource_exhausted`（显存申请失败）、`fatal_cuda_context`（非法地址）及其他原生错误，原文按派发归档。出错派发结束后回收该子进程。下一图启动新进程，重验完整安装身份再派发。启动失败或身份不符交付 `unavailable`；原图保持 `n03_failed`。设备 PID 和采样显存属于运维记录。

### N03 实际加载清单

独立部署清单 `examples/m3_2_parking/reference/n03_load_manifest.json` 分别封签处理器与原生模型读取的 base 目录、分词器与 DLM wrapper 读取的 checkpoint 目录。两者各自锁定处理器、聊天模板、分词文件、自定义 Python 模块、配置与实际张量文件。派生 base 的配置按已批准的 checkpoint 注册词表中的一个训练 token，张量只去掉 wrapper 的键名前缀；载荷字节与偏移保留。清单分别登记派生结果和原文件的字节摘要，并锁定 GroundAnything 加载代码、上游提交、内置 Transformers 来源、Torch 版本与本地 worker。

宿主持有清单的独立 SHA-256。首次安装及每次重新启动都在创建进程前重验清单与 worker，子进程在加载代码及模型前重验两个实际目录中的文件和上游源码。每个进程使用独立的动态模块缓存。READY 携带清单摘要，N03 实现引用覆盖完整 READY；每次派发比对实际 READY 与绑定身份。配置错配交付 `unavailable` 且该实例推理零次。重新计算候选目录自己的摘要不能更新部署批准。真实安装将清单原字节与 READY 一并归档。

## N04 物理双图

逻辑原图、内核 SVG 与摘要继续归档。物理消息按顺序携带原 PNG、同尺寸同坐标叠加 PNG、任务说明。宿主锁定 librsvg、Cairo、字体实物、探针像素、Pillow 与 PNG 编码设置。容量以实际完整 UTF-8 请求字节计算，同时保存两个附件的摘要和字节数。仅序列化本次下发的问题和精确引用、用途为 n04_observation 的 Prompt。N02 的场景配置不进入 N04/N06 的物理消息。本地容量拒绝、服务 HTTP 拒绝、超时、finish_reason=length 和 stop 分别保留各自记录。原始 inner content 直接交正式字段对账。

## N05 与 N06

两条示例规则均有真实 N04 观测依赖、没有 ToolPlan。编译自然产生空 N05 计划，工具调用数与工具证据数均为零。

N06 获准在一次派发中向本机 Stage1 system_one 提交各有效目标、激活类别、独立无违规命题、可弃权的下发证据选择及受限理由选项。每道题绑定实际几何和该目标的最终事实，记录原生回答与选项。valid=false、原生弃权及显式 none 保持可区分，均不产出选中的证据索引。理由选择目前仅获准用于能力试验。试验部署保留 AST 回执和 n06_failed 图级终态，comparisons 为空。正式 reasoning 的形式由负责人另行裁定。

## 独立合成人员口罩测试

`synthetic_person_mask_visual@1` 使用单独的 Master、Rule、Subject、原生标签及图像清单。N02 仅在受锁 `person` 概率达到本次原生阈值时选入。原生 `below_threshold` 走零命中；仅落在 `conservative_margin` 时记录概率和原因并报告本场景证据不足。N03 使用单词项 `person` 的原图框。N04 分别下发每人的脸部可判性、是否清楚可见未戴口罩。可判且未戴触发视觉 Rule，清楚覆盖口鼻时不触发。脸部不可判或半戴时保留不确定。Rule 的工具声明为空，按正式 Planner 生成空计划。

现有可信名册的图像、相机、设备、区域、身份锚点和几何只用于推理后的独立参照。图级结果保留人员视觉类别；正式员工适用性仍需可以绑定本次目标的外部身份输入。旧栈的 N03 与 JEV 输出仅作历史对照。

## N06 对象级规则匹配，object-rule-match/v1

负责人批准新协议用于逐对象评分。发布的 Rule 版本、Category 的 1:1 映射与候选正文由场景及编译包锁定。工程清单在 N06 槽位显式签发 `io_version=object-rule-match/v1`，同时锁定 Adapter、Renderer、实际 Stage1 权重、原生推理实现与配置。安装和图入口都核对工程锁及独立策略锁。旧槽位 `M3.1/1` 继续执行原 WP-A2 解析、Top-K、独立无违规映射与 WP-A5 比较。旧能力试验保留原始失败、AST 和空比较。两种结果有独立的反序列化类型。

**阈值与目录。** 同一 Bundle 的全部获派对象规则对统一使用发布的 `N06RankingPolicy.min_candidate_score`。记录完整策略正文及 `(policy_id, version, content_hash)`，重算正文摘要并核对部署的 `ranking_policy_ref`。本协议的命中条件为原始有限分数 `score >= min_candidate_score`，保留所有命中，按分数降序、类别 ID 升序展示。旧策略中的 `top_k` 不参与此计算。一次图级派发携带一份按类别 ID 升序去重的 `rule_set`，索引解析到精确 RuleRef、Category 和候选定义。目录由实际激活评估的并集产生，并有独立摘要。

**对象与事实。** 每个对象以稳定 `object_id` 和原始稀疏 `target_index` 寻址，`rule_set_index` 逐项来自该目标的 Planner 评估。逐对象任务与目录共用同一逻辑请求摘要。OBJECT 的原图框、组成员标签和并集框来自 Grounding。观测限定该目标的 N04 最终 Attempt。工具数据按规则绑定解析到图内最终物理入口和实际运行，TARGET 隔离到本目标，GLOBAL 仅随获派依赖提供。每个工具条目保留适用规则索引。合法 UNKNOWN、NULL、可证明不适用及空工具目录各自可追溯。获派工具执行失败、计划错误，或 Required 依赖缺失、错误、不可用时，记录受影响的规则并将对象标为未判定。

**模型与归档。** 一张有评估的图执行一次本地 `MSO1.system_one`。每个获派对对应一个目标区域上的 `noul` 问项，题键编码稳定对象、原目录索引及规则索引。平台直接保留原生 `noul` 数值精度。模型得到原图、该目标的几何、最终观测及对应工具结果；参照标签留在评估侧。平台分别存储模型实际调用日志、物理请求和原答、逻辑请求、评分 Wire、规则目录、阈值版本及规范结果。新交付类型 `ImageObjectRuleResult` 的成功评估终态为 `object_rule_matching`。按原流程归档 AST；旧 Comparator 跳过，`comparisons=[]`。本版本不生成 WP-A2 reasoning、独立无违规分、active_ranking 或 AST 匹配结论。

| 范围 | 具名诊断 | 发布形状 |
| --- | --- | --- |
| 图 | `response_invalid`（包括无法归属的对象或重复信封成员）、`response_identity_mismatch`、`unknown_object`（含未下发目标）、`dispatch_failed`、`output_truncated`、`capacity_exceeded` | 图级失败。每个获派对象均为 `undetermined`，`matched_rules=null`。容量预检拒绝时模型调用为零。 |
| 图级评分原文归档 | `score_wire_archive_write_failed` 表示存储异常或写后读不到原文，`score_wire_archive_digest_mismatch` 表示返回地址或读回的字节与预期摘要不符 | `n06_failed` 携带该子码。`expected_wire_digest` 封存实际 UTF-8 回包字节的 SHA-256，`raw_response_ref=null`。所有获派对象均为 `undetermined`，原分为空且 `matched_rules=null`。 |
| 已知对象 | `object_missing`、`duplicate_object`、`object_index_mismatch`、`invalid_object` | 隔离到可归属的稳定 ID，其他对象独立交付。 |
| 已知规则对或该对象的额外规则 | `missing_score`、`duplicate_score`、`invalid_score`、`unassigned_rule`、`input_unavailable` | 对象为 `undetermined`，可核验的原分仍可审计，`matched_rules=null`。拒绝布尔值、字符串、非有限值及范围外数值。 |
| 完整或无派发 | 完整评估为 `evaluated`；未发给 N06 的目标为 `not_dispatched` | 完整评分且全部低于阈值时 `matched_rules=[]`。未派发时为 `null`，保留实际目标数。 |

交付封条锁定新协议的完整任务、阈值、返回身份、原始 Wire 摘要和逐对处置。恢复时按原签发 Bundle 重建请求并验锁，补齐待确认的 AST 回执后发布已封存的原分。已发布结果按部署版本从缓存递归重验。该版本与阈值对应的检测质量分别按样本记录。

Runtime 在解析分数前计算原文字节摘要、核对写入地址并读回核验。评分原文归档失败时，N06 节点记录仍指向本次派发。AST 回执齐备后可发布具名失败。若同时缺少 AST 回执，先交付 `ARCHIVE_WRITE_FAILED` 和原始 N06 失败记录，恢复仅补待确认的 AST。恢复和缓存交付均复核已经封存为可读的原文地址。

评分部署的独立锁 `BoundDeployment.bindings` 只要有一个 N05 槽位，N05 归档就必须保存签发的 `CompiledBundle`，即使该图的物理入口为空或包内没有工具步骤。Bundle 摘要覆盖整个规范正文，独立回读据此对齐部署锁、编译工具计划摘要和单图物理计划。按每个对象实际获派的 RuleRef、模板来源及 GLOBAL/TARGET 作用域重建全部预期入口和适用规则索引，再逐项核对最终运行、事实和工具清单。仅在受锁部署没有 N05 槽位时，才使用普通空计划记录，此时编译摘要必须等于规范空计划摘要，物理运行数必须为零。评分请求只向模型发送该对象获派的工具数据。

## N02 主体与规则候选模式

新版场景的 PromptMaster 以 `stage1-n02-selection/2` 固定模式、阈值和配置摘要。配置摘要覆盖完整已批准的 Rule/Subject/原生标签绑定、主体 Router 模型与校准、以及可选的规则评分模型和原生代码锁。规则命题来自签发包的候选定义。渲染器版本锁定题本和映射代码。新版 N02 槽位在编包和绑定阶段独立识别，沿用 `MatchedRuleSet` 交给 N03 和 Planner。

- 默认 `subject`。从 Router 原答校验标签集合、主体概率及校准处置，输出场景支持的主体集合。问项必要性保留在原答。平台按获批准的精确版本绑定与活动规则求交，生成匹配。停车接受 `threshold` 和 `conservative_margin`，口罩视觉例只接受 `threshold`。历史停车与口罩部署继续使用各自原发布及原绑定。
- 可选 `rule_probability`。对整图送一次 `MSO1.system_one`，每条活动规则一个独立、不带区域框的 `noul` 命题，询问是否存在值得定位的该规则候选。题键封签 Rule 与适用 Subject 引用。原生输出已受模型头自身参数处理，本轮无规则任务级校准。两个样例发布均使用功能阈值 `0.5`，完整回复按 `score >= threshold` 判候选命中。该阈值独立于 N06，也独立于 Router 主体门槛。
- 覆盖不足报告 `unavailable`。缺分、额外/重复答项、错误身份或分值使整图 N02 失败，归档原因并阻断定位。只有完整合法回复才可产生零匹配。N03 仅接收本次匹配主体的 Profile，Planner 用实际定位结果展开适用规则。N06 仍按实际目标和规则独立评分。

`stage1-n02-selection/3` 使两种模式的正式 `archive.matched` 都直接提供 `detected_subjects`、规则派发与物理请求/回包摘要。主体模式从一次受锁 Stage1 Router 实调取主体。增强模式遵循 D03 §6.1，在一次整图 `MSO1.system_one` 调用中提交两组独立命题。主体问项只问是否看见该主体。规则问项询问该规则是否值得送定位。问项摘要输入分别以 `subject` 和 `rule` 区分，原始答卷可逐项复算。原始主体分和规则分分别归档，两类任务均标记 `uncalibrated`。样例发布单独锁定两个 `0.5` 功能门槛。

有主体且无规则达门槛时，正式图仍保留主体，N03 零调用。规则分达门槛但没有检出的适用主体时，原分和该规则引用保存在 `rules_without_detected_subject`，派发为空。多适用主体时仅派发已检出的获准主体。单独缺主体分或规则分分别交付 `n02_missing_subject_score` 或 `n02_missing_rule_score`，整图 `n02_failed`。原生调用、耗时与两类问项原答可通过物理归档核对。

N02 v3 的正式图档将完成节点和类型化选择证据绑定。两者必须同时出现，已有 Planner 记录也要求两者齐备。N01 提前结束或 N02 自身失败可无选择证据。

### N02 v4 逐图任务开关

仓库内的执行入口是 `jimu.runtime.run_image`。调用端通过 `n01_context={"n02_mode": "subject" | "rule_probability"}` 注入已校验的逐图任务选项，缺省为 `subject`。逻辑 N01 请求、后续派发身份、正式图档及恢复封条均携带生效上下文。N01 照常负责质量门槛。非法模式、旧部署携带新上下文、外场景引用在派发前拒绝。v4 归档端口须原子保留执行 ID，同一逻辑归档内重复提交在 N01 前返回 `EXECUTION_ID_CONFLICT`。故障恢复沿原封条，不重发图级请求。已签发的旧协议保留固定模式及旧归档结构。

v4 一份签发包同时锁定 Router、联合评分模型与代码、主体映射、两路门槛及默认模式。默认只调用一次 Router。Runtime 从签发包完整活动目录按实测主体派发候选。正式 `scene_rules` 保存含 Category 和 Subject 的完整目录，`matches` 保存主体适用的候选，`rules_without_detected_subject` 保存因此未派发的规则。已匹配却没有实际目标的规则可由 `matches` 与 Planner 的 `active_evaluations` 对照。实际评估和违规结论由后续节点提供。场景全部规则停用时，质量通过后以 `NO_ACTIVE_RULES` 早退。增强模式独立返回主体与规则原分，使用一次整图联合调用及两个功能阈值。

已登记样图 CLI 的 `--n02-mode` 设置首图模式，`--n02-followup rule_probability --n02-followup subject` 可用同一图字节和同一发布、部署、Registry、归档连续执行，并分配独立执行 ID。该 CLI 调用正式 Python 入口。本仓库检索未发现消费该入口的任务 UI 或 API。

v4 正式图档同时封存经校验的签发 Bundle。独立回读按原部署锁复算 Bundle 摘要，并逐项比对主体模式的完整规则正文、版本、适用主体和顺序。未派发规则同样受校验。缓存及恢复沿用此校验，已有锁定 N03 请求只准回送本次获派主体。

v4 根据原始 N01 逻辑请求摘要与生效上下文复算 N01 派发身份，覆盖无 N02 结果的早退。入口与归档共用签发策略校验，增强版回读必须核对原阈值和校准状态。归档用签发规则、N02 匹配和 Grounding 重新投影实际 Planner 评估，保留未形成目标的候选。旧适配器实现仍使用原签发的源码指纹。

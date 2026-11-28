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

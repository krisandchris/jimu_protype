# FE-2 至 FE-4 里程碑进度

协调者为 orchaster。起点为已通过独立验收的 FE-1，提交 `fd964d5e201073abc23245a43ff907f638b31d7a`。视觉与交互基准为 [工作台原型](../docs/ui/jimu_v3_1_workbench.html)。

| 里程碑 | 当前阶段 | 专属验收 | 证据目录 |
| --- | --- | --- | --- |
| FE-2 算法工作台（Orca #10） | 已签收 | 待装配清单、规则编辑与 AST、真实 K3 轨迹及真值表、v2 断链禁存、四层装配画布 | [五态截图](fe2_review/README.md) · [保存与导航证据](fe2_review/save-navigation/README.md) |
| FE-3 评测、场景与发布（Orca #11） | 已签收 | 双评测视图、场景列表、四步向导、5 条缺引用聚合成 1 个根因、无达标评测阻断发布、快照与真实编译回执 | [六态截图](fe3_review/authorized/README.md) · [独立测试报告](/tmp/jimu-fe3-independent-test.IK0m98/REPORT.md) |
| FE-4 部署、影响与巡检总览（Orca #12） | 已签收 | 真实部署绑定、近 7 日回流工程对接、双版本字段与提示词逐行 Diff、动态影响面、巡检总览与端到端验证、前后端全量门禁 | [仓库截图](fe4_r2_second/REPORT.md) · [独立终态测试](/tmp/jimu-fe4-final-test.TLjXPe/REPORT.md) |

## 串行签收规则

1. 每次只推进表内一个里程碑。开发完成实现并执行命令行门禁，提交固定版本。独立 Review 审查通过后，独立 Test 在同一候选上核对门禁并执行真实浏览器功能、DOM 和截图验收。
2. 每个里程碑运行前端 typecheck、build、完整 npm test。变更薄 API 时重新生成前端契约，两套指定 Pydantic 环境各跑五项后端门禁。FE-4 结案要求前后端全量门禁通过。
3. 双视口为 1440×900 与 1280×800。记录浏览器错误、溢出、返回导航与页头留白、实心蓝主按钮数、测试浮窗及表头与操作列折行；截图与真实接口证据按里程碑归档。
4. 失败按验收项登记固定候选、复现证据、返工轮次和复验结果。同一验收项连续两轮返工仍失败，即停止派发并向负责人报告。遵守仓库对测试进程被终止的熔断规定。
5. 每次签收记录变更文件、实跑命令及结果、视觉偏差与修复、截图路径，向负责人发送 Checkpoint。前一里程碑签收后再启动下一项。

## 记录

| 里程碑 | 固定候选 | 命令行门禁 | 独立审查 | 独立测试 | 返工 |
| --- | --- | --- | --- | --- | --- |
| FE-2 | 实现 `4f6752d4`，证据 `dcae133a` | 生成一致、前端 9/9；两版各 1,038 全量、59 架构、112 文件严格类型、226 Schema/17 对夹具、Ruff 通过 | [APPROVE](/tmp/jimu-fe2-review-718377/REPORT.md) | [PASS](/tmp/jimu-fe2-test.4vLIA46K/REPORT.md)，正常五态双视口、10 张正式图和 10 张参考图各自与归档逐像素一致 | K3 末行第 2 轮独立通过；FE2-SAVE-LEAVE 第 1 轮独立通过 |
| FE-3 | 产品 `006bf40f`，证据 `90348806` | 生成一致；前端 9/9；双版各 1,041 项全量、59 项架构、严格类型 114 文件、226 Schema/17 对黄金向量、Ruff 通过 | [APPROVE](/tmp/jimu-fe3-r3-review.bS3cAu/REPORT.md) | [PASS](/tmp/jimu-fe3-independent-test.IK0m98/REPORT.md)，独立实拍 76 张 | R1、R2、R3 各首轮通过，终态重验通过。此前采集熔断及授权续验证据分别为 `1221dae3`、`f6f6643e`。 |
| FE-4 | 产品 `1a4d0295`，证据 `5560c8f5` | 独立 L3 前端 9/9，双版后端各 1,043 项全量、59 项架构通过 | [APPROVE](/tmp/jimu-fe4-r2-final-review.PQvhi9/INDEPENDENT-REVIEW.md) | [PASS](/tmp/jimu-fe4-final-test.TLjXPe/REPORT.md)，两视口 E2E、R1 与 R2 通过 | R1 首轮通过，R2 第二轮通过 |

## FE-4 七日回流的数据来源

负责人已确认先验工程对接，真实现场七日历史另行验收。接口配置预留可选的现场只读索引入口。独立测试以明确标注的受控索引和真实执行归档核验了 UTC 七日窗口、同部署多点位隔离和逐条执行归属。未配置现场索引时，两个视口均显示「现场回流未接入」，回流指标与档案条目均隐藏。现场调度、二次抓拍和实际告警投递留待有现场来源后验收。

## FE-2 首轮开发决定


- 待装配清单使用已登记规则草稿和用户显式发起的已发布规则修订。筛选依据实际来源，生命周期单列。独立需求池与蓝图移交尚无服务接入。
- 规则保存通过资产库生成不可变新修订；验收时检查新旧精确引用可回读，切至缺字段版本后保存受阻且没有新增修订。
- 回归用例挂载限当前编辑会话，界面注明有效期；视图切换或沙箱折叠后仍可运行。期望值由用例提供，实测值与求值轨迹来自真实后端。跨会话持久化未纳入当前签收。

保存与离开并发的原复现为：暂缓转发真实保存请求，点击「丢弃并离开」，页面先回清单；随后保存成功写入新修订，迟到回包又打开编辑器。修复验收需同时核对用户承诺、最终导航位置、请求次数及新旧版本，并覆盖失败后保留编辑内容。

## FE-2 Checkpoint

- 文件：`frontend/src/algorithm/{Algorithm.tsx,Algorithm.test.tsx,Composer.tsx,Conditions.tsx,RuleEditor.tsx,Sandbox.tsx,algorithm.css,ast.ts}`、`frontend/src/{Shell.tsx,api/workbench.ts,api/schema.d.ts,capabilities/Graph.tsx}`、`frontend/openapi.json`、`src/jimu/api/{rule_drafts.py,workbench.py}`、`tests/api/test_workbench.py`，及 `artifacts/fe2_review/` 的复跑材料。核心四层与冻结资产零差异。
- L3：主环境重新生成 OpenAPI/TS 与候选一致；前端 typecheck、build、完整 npm test 通过。Pydantic 2.14.4、2.7.0 各自五项门禁退出 0。逐条命令与结果见独立 Test 报告。
- 视觉：收紧轨迹区和真值表行距，800px 高视口第九行底边在 795.5px。双视口无横向溢出，五态主蓝按钮数均为 1/1/1/0/0，正常态 console.error 和 pageerror 均为 0。另测真实 422 冲突时，各视口各有一条预期网络诊断。
- 功能：指定 K3 输入实返 unknown；切 v2 精确报错且零保存请求；保存中拦住重复提交与导航，成功仅新增一版，失败保留编辑内容。真实刷新已验证；额外程序化关闭标签页探针不用于推断通用关页行为。
- 图片：[五态双尺寸截图索引](fe2_review/README.md#正式图索引)。每种尺寸覆盖待装配清单、业务与 K3、动态 AST、断链、四层装配画布。

## FE-3 Checkpoint

- 文件：`frontend/src/validation/{Evaluation.tsx,Scenes.tsx,validation.css}`、`frontend/src/{GateResult.tsx,Shell.tsx,components.tsx,api/schema.d.ts,api/workbench.ts}`、`frontend/openapi.json`、`src/jimu/api/{app.py,evaluations.py,scenes.py,workbench.py}`、`tests/api/test_workbench.py`，证据在 `artifacts/fe3_review/`。
- L3：独立执行 generate:api、check:api、typecheck、build、完整 npm test；两套 Pydantic 各执行五项后端门禁，全部退出 0。四个核心层、冻结契约、原型与三组黄金向量零差异。
- 双视口六态通过，正常流程浏览器错误为零。修复了晚到回包抢占场景、签发 409 结构与生成契约不一致，以及事务拒绝后页面误示可锁定。两个尺寸中，旧原文均不能触发额外写入；有效修正后只签发一次且可精确回读。1280px 下积木长名称与状态徽标分行，表头与操作保持单行。
- 页面实测同一精确引用的五条缺失诊断聚合为一张可展开卡，缺报告或引用不全时拒绝零写入。恢复报告后签发 `east_gate_review@1` 并编译 M3.1/2，刷新后回读一致。评测适用于已登记的离线样本；草稿跨整页刷新和线上指标不在本次验收范围。
- 截图：[仓库截图及原型对照](fe3_review/authorized/README.md)、[最终修复证据](fe3_review/r3/README.md)、[独立实拍及 DOM](/tmp/jimu-fe3-independent-test.IK0m98/REPORT.md)。

## FE-4 Checkpoint

- 产品变更共 24 个文件。前端涉及 `frontend/src/inspection/{Overview.tsx,Deployment.tsx,Impact.tsx,common.tsx,inspection.css}`、`frontend/src/{Shell.tsx,Workbench.tsx,algorithm/Algorithm.tsx,algorithm/Algorithm.test.tsx,capabilities/Center.test.tsx,validation/Evaluation.tsx,validation/Scenes.tsx,api/workbench.ts,api/schema.d.ts}` 和 `frontend/openapi.json`。后端涉及 `src/jimu/api/{app.py,feedback.py,host_cli.py,inspection.py,operations.py,scenes.py}`、`tests/api/{test_fe4_feedback.py,test_fe4_operations.py}` 及 `docs/fe4-operations.md`。冻结契约、三组夹具、核心四层、宿主与参考原型差异为零。
- 独立测试先运行 API 生成与一致性检查、前端类型检查、构建、完整 npm test，全部通过。Pydantic 2.14.4 和 2.7.0 各自的 Ruff、严格 mypy、架构、全量 pytest、Schema 核验均退出 0。每版严格检查 118 个源文件，核验 226 个 Schema、17 对夹具。
- 双视口各测 16 个状态。正常链路每尺寸 38 个 HTTP 200，控制台错误与页面异常均为 0。横向溢出 0px，实心蓝主按钮峰值 1 个，表头和操作列保持单行。修正了歧义索引误示点位统计，以及策略写入失败时遗漏宿主已绑定回执的页面状态。
- 两个问项可独立切换版本，行级 Prompt 增删与 API 一致。口罩问项删字段后的 3 条断链诊断定位到实际引用。普通 UID 使用只读策略库时宿主构建、绑定均零调用，三库存档字节一致；恢复可写后成功绑定。绑定后才发生策略写入失败时，重载可补登记，同一操作重复提交返回相同回执。
- 截图和完整链路记录见[总览 1440](fe4_r2_second/normal/1440x900/01-overview.png)、[总览 1280](fe4_r2_second/normal/1280x800/01-overview.png)、[部署与策略](fe4_r2_second/normal/1440x900/06-deployment-missing-source.png)、[版本与影响](fe4_r2_second/normal/1440x900/09-impact-prompt.full.png)、[仓库 E2E 报告](fe4_review/REPORT.md)和[独立实拍、DOM、HTTP 与 Trace](/tmp/jimu-fe4-final-test.TLjXPe/REPORT.md)。

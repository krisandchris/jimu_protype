# FE-4 开发验证

候选 `be48f7453d3fb802c2a1f5926d6d3e594cd41793`，tree `201f9bc58ddc0007230ff9ccf3145b053157f672`。本里程碑执行 L3 双环境门禁，包含生产 API 薄层、工作台交互、受控档案归属单测和浏览器验收。独立 Review 与独立 Test 属于后续签收流程。

## 数据口径

- 巡检总览以资产库中的精确规则版本、持久发布快照、规则对应的离线门禁及点位配置统计。浏览器流程中的规则、评测数据及部署安装均为隔离的工程资料。未持久化的场景草稿没有进入全局 KPI。
- 绑定由现有宿主 CLI 驱动真实宿主构建、运行时绑定和登记读回，保存成功及拒绝回执。点位配置单独持久化并使用修订号防止并发覆盖，现场调度与告警投递仍由接入方负责。
- 七日反馈按旁路索引的事件时间和点位筛选，并与 ExecutionTasks 的执行身份、部署摘要逐条对账。`[start, end)` 采用 UTC。现场索引未接入时显示「现场回流未接入」。受控索引只用于真实工程档案的联调，现场七日历史和实际告警投递待单独接入与验证。
- 版本影响以资产类型、业务 ID、精确版本双锁选择版本。字段和 Prompt 行差异来自后端，规则路径来自真实索引，潜在告警来自两份快照关联的点位配置。

## 首次失败与修复

| 验收项 | 首次发现 | 第 1 轮处理 | 第 2 轮处理 |
| --- | --- | --- | --- |
| 层边界 | 候选 `1e56f166` 的主环境层边界检查报 API 直接依赖 `jimu_host` 和控制面私有模块。该候选已启动的全量进程自然退出 1，结果为 1041 通过、1 失败。暂停旧命令调度器保留已启动测试，待其退出后关闭旧调度器，避免后续命令读取已修复的候选 | 改为宿主公开 CLI 过程调用和公共控制面导出，定向检查 72 项通过，最终双环境层边界均 59 项通过 | 无 |
| 测试材料 | 初次加载受控问项修订时，已发布状态触发资产影响审查 | 比对目标标为隔离草稿，基准仍取原真实发布。初始化后，宿主按执行 ID 核验读回工程归档 | 无 |
| Vite 启动基准 | 首次采集脚本从仓库根启动时，未加载项目 Tailwind token，页面阻于 PostCSS 的 `bg-canvas` 错误 | 采集脚本明确载入项目 Tailwind 配置和内容根路径。总览的浏览器渲染随后通过 | 无 |
| 规则精确定位 | 用错种子规则的类别 ID 作为规则业务 ID | 依据实际离线数据集来源选择种子规则，再用 API 返回的 exact ref 驱动 E2E。真实规则试算与离线评测随后通过 | 无 |
| 场景来源选择器 | Playwright 的精确标签匹配漏掉含原生下拉框的标签文本 | 放宽为标签子串匹配时，同名删除按钮和隐藏 JSON 文本也被选中 | 将有标签的查询同时限定为 `input` 或 `select`。全链路前进到最终版本与影响页 |
| 正常控制台 | 精确规则页将带对话框的版本引用控件放在段落内，React 报出非法 HTML 嵌套 | 将引用控件与说明段落改为同级节点，保留原精确版本及对话框功能。两个视口的正常流程均为 `console.error=0`、`pageerror=0` | 无 |
| 部署页布局 | 1440×900 的缺源和绑定态右栏存在由左侧长表单撑开的空白 | 把两栏改为独立排布，右栏的点位配置紧接回流区域，并保持原始摘要的独立可读展示。两个视口复验通过 | 无 |

## 命令行门禁

最终候选的 `npm run generate:api`、生成文件无差异核查、`npm run check:api`、`npm run typecheck`、`npm run build` 与 `npm test` 均退出 0。Vitest 的 2 个文件、9 项测试通过。

| 命令 | Pydantic 2.14.4 | Pydantic 2.7.0 |
| --- | --- | --- |
| `ruff check src/ tests/` | 退出 0 | 退出 0 |
| `mypy --strict src/` | 118 个文件，退出 0 | 118 个文件，退出 0 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 59 通过 | 59 通过 |
| `pytest -q` | 1042 通过，362.91 秒 | 1042 通过，572.47 秒 |
| `python -m jimu.contracts.verify_schemas` | 退出 0 | 退出 0 |

最终候选与 FE-3 `006bf40` 对比，冻结契约、WP-A1/A2/A345 夹具、原型、四层源码和宿主源码差异均为零。实际导入位置和退出码见 [门禁摘要](gates-summary.log) 与 [原始输出](gates-final.log.gz)。

## Playwright 全链路

1. 从首页按规则业务 ID 筛选，直达 `person_visible_no_mask@1` 的精确 AST。打开修订，试算 `face_assessable=unknown`、`mask_absent=false`，回执为 `UNCERTAIN`。离开后从面包屑回到原筛选，再从同一行进入 `mask_visual_anchor_labels` 的真实离线评测并重新获得通过回执。
2. 用原精确场景锁新建 `fe4_east_gate@1`。选择规则 v2 时独立断言离线证据缺失。恢复 v1 后故意漏选问项，观察结构门禁拒绝，再补回运行双门禁，通过后签发和编译。发布前后的 SHA、HTTP 请求及服务端结果收录于两个视口的 `normal-records.json`。
3. 从编译回执直达部署，先观察空登记和缺源，再批准对应 Bundle。登记的 Unknown 动作为人工复核。运维配置另存 `东门工程验证 / 东门 A-17`、`08:00–18:00 Asia/Shanghai`、高告警级别和期望二次抓拍。回到总览后从同一规则行进入同一项目点位，按修订 1 读回。宿主绑定探针记录零推理派发。
4. 用 `person_mask_observation@1` 和 v2 比较，发现 `mask_absent` 移除及受影响规则的 `ast_definition` 路径。实际 Prompt 行与 HTTP 顺序一致，删除行为红色、新增行为绿色。切换到 `parked_bicycle_geometry` 后保留真实上下文行，且先前口罩点位不出现。另验证无基线、同版及单版本母版。延迟口罩请求后切换停车问项，最终 DOM 只包含新资产的后端行。
5. 故意提交错误审批摘要，宿主原样记录 `BUNDLE_DIGEST_MISMATCH`。故意用旧配置修订提交更新，返回 HTTP 409 `point_settings_revision_conflict`，随后读回设置仍为修订 1。预期的资源 409 控制台诊断保存在 `rejection-errors.json`，并与正常流分开。
6. 单独启动受控回流来源。同一部署下，A 点位通过 `fe4-controlled-parking` 读回执行档案，归档为 `evaluated`、规划评估 4、JEV 违规目标 1、AST 无法判断 0。B 点位在有完整覆盖的窗口内为零，C 点位缺少覆盖。关联结果、原始索引、独立归档读回和 `host-state.tar.gz` 中的实际 SQLite 与物理归档收录在两个视口的 `controlled/`。固定时钟单测另外覆盖起点、终点、窗口外、未来、归档缺失和部署身份错配。

| 实体 | 两个隔离视口中的固定摘要 |
| --- | --- |
| 发布快照 `fe4_east_gate@1` | `sha256:d46ed931aec88e2234b449c13e00b112c0d62fcbe64aa4b1dcf7b50153e45838` |
| Bundle | `sha256:6b5a1c2230bf7a3b37db6ee9b263283d7ba29b0a8ad61fce97056a09818da435` |
| Category Catalog | `sha256:ab257a839f7833f273763114bb7b87de5dd0ae0efc38e6ef6f144474c396f756` |
| 构建登记 | `sha256:82c929b5cbde7e468d3dc9cb547b4d751f4803d7a7af1e88dc8a2c9bf69132b4` |
| 部署身份 | `sha256:9a512496fe6f9a9db62bc22b1db6f4c6963eb9a4059937bdea0d74594badaa73` |
| Unknown 处置回执 | `sha256:1dc8d6e2a6e26bc7d08c3d22ac0ac3247d59b160b7d9c1fb113b7194edfc9d68` |

## 双视口截图与原型对照

原型按 Git blob `docs/ui/jimu_v3_1_workbench.html` 直接读取，未借用以前工作台的渲染截图。每个 PNG 文件为指定的视口尺寸。超高页面另外提供 `.full.png`。同名 `.html` 和 `.json` 各存真实 DOM 和测量数据。

| 状态 | 1440×900 | 1280×800 | 与原型逐项对照 |
| --- | --- | --- | --- |
| 巡检项总览 | [产品](browser/1440x900/01-overview.png) · [原型](browser/1440x900/reference-overview.png) | [产品](browser/1280x800/01-overview.png) · [原型](browser/1280x800/reference-overview.png) | 保留标题、四项指标、琥珀色阻断提示和全景表。加入实时筛选、精确规则版本和直接操作，KPI 使用接入数据口径。 |
| 部署和策略缺源 | [产品](browser/1440x900/06-deployment-missing-source.png) · [原型](browser/1440x900/reference-deployment.png) | [产品](browser/1280x800/06-deployment-missing-source.png) · [原型](browser/1280x800/reference-deployment.png) | 保留等宽两列和主操作。左列呈现发布快照、Bundle、审批与登记身份，右列连续展示缺源提示和实际点位配置。 |
| 版本影响 | [产品](browser/1440x900/09-impact-prompt.png) · [原型](browser/1440x900/reference-impact.png) | [产品](browser/1280x800/09-impact-prompt.png) · [原型](browser/1280x800/reference-impact.png) | 保留指标、字段差异和红绿 Prompt 面板，增加精确双锁与实际部署归属，直接展示后端 `-`、`+` 和上下文。 |
| N01→N06 弹窗 | [产品](browser/1440x900/07-pipeline-dialog.png) · [原型](browser/1440x900/reference-pipeline-dialog.png) | [产品](browser/1280x800/07-pipeline-dialog.png) · [原型](browser/1280x800/reference-pipeline-dialog.png) | 使用居中遮罩和原生对话框，逐一解释节点与并行依赖，验证 Escape 与焦点恢复。 |
| 受控档案回流 | [1440](browser/1440x900/controlled/14-controlled-feedback.png) | [1280](browser/1280x800/controlled/14-controlled-feedback.png) | 三种点位状态按明确来源展示。缺少完整覆盖时只累加已核验的档案条目。 |

其余关键态编号为 `02-rule-trial`、`03-evaluation`、`04-blocked-gate`、`05-published`、`05b-deployment-empty`、`08-deployment-readback`、`10-impact-second-asset`、`11-impact-single-version`、`12-binding-rejection` 和 `13-impact-delayed-response`。普通 HTTP、拒绝 HTTP、控制台、服务端日志、数据来源与绑定探针记录均按视口存档。

正常两视口均为 `console.error=0`、`pageerror=0`。全部核心捕获态的根文档宽度等于视口，每屏实心蓝主操作最多 1 个，面包屑与标题之间没有额外返回条，表头和操作列均为不折行。更窄视口中长规则名和版本标签在内容列自然换行。产品中没有原型测试视角控件。

浏览器证据使用 Playwright 1.60.0、Chromium 148.0.7778.96、Node v20.19.6 和 Vite 7.3.8。原型 blob 为 `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8`，原型 Tailwind CDN 3.4.17 缓存副本 SHA-256 为 `176e894661aa9cdc9a5cba6c720044cbbf7b8bd80d1c9a142a7c24b1b6c50d15`。产品改动路径见 [产品文件清单](product-files.tsv)，跑法见 [复跑说明](REPRO.md)，浏览器候选与状态见 [运行记录](browser/run.json)。

两个 `host-state.tar.gz` 已重新解包并分别通过 `python -m jimu_host.execution_cli --archive <path> show --execution-id fe4-controlled-parking` 复读，排序后的 JSON 与各自现场录制的 `archive-readback.json` 逐字节一致。文件完整性见 [SHA-256 清单](SHA256SUMS)，布局与截图尺寸核对见 [视觉检查结果](visual-audit.log)。

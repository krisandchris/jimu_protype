# V3.2 阶段 C 验收证据

门禁级别为 L3。工单明确授权全量签收，产品树与浏览器候选一致。[输入与摘要](inputs.txt) · [产品变更文件](product-files.tsv) · [逐命令退出码](gates-summary.txt) · [复验步骤](REPRO.md)

固定树上的 Ruff、严格 mypy、架构测试、Python 全量、Schema 导出、OpenAPI/TS 生成与一致性检查、前端类型检查、构建以及全量与定向 Vitest 全部退出 0。Python 全量 1062 通过并记录一项 Starlette TestClient 依赖弃用提示，架构测试 59 通过，前端全量 17 通过。浏览器及重启脚本各退出 0。[完整门禁日志](gates.log.gz) · [浏览器退出码](browser-run.log)

## 评测中心

| 视口 | 算法结果 | 积木结果 | 发起评测 | 测试数据管理 |
| --- | --- | --- | --- | --- |
| 1280×800 | [截图](browser/1280x800/01-rule.png) | [截图](browser/1280x800/02-block.png) | [截图](browser/1280x800/03-launch.png) | [截图](browser/1280x800/04-datasets.png) |
| 1440×900 | [截图](browser/1440x900/01-rule.png) | [截图](browser/1440x900/02-block.png) | [截图](browser/1440x900/03-launch.png) | [截图](browser/1440x900/04-datasets.png) |
| 1920×1080 | [截图](browser/1920x1080/01-rule.png) | [截图](browser/1920x1080/02-block.png) | [截图](browser/1920x1080/03-launch.png) | [截图](browser/1920x1080/04-datasets.png) |

- [1280×800](browser/1280x800/browser.json)、[1440×900](browser/1440x900/browser.json) 和 [1920×1080](browser/1920x1080/browser.json) 保存四页产品图、同尺寸原型图、关键 DOM 和请求。三组均核查结果切换处于左清单顶栏、搜索恢复、精确数据来源跳转及返回，确认四页无横向裁切。另检查窄屏导航、版本核对窗口的 Escape 与焦点归还、未登记数据及目录中无样本的精确版本。
- 算法显示 P/R/U、F1、真值与观测分布和异常样本。积木 N04 仅消费精确 Question 的布尔字段，N03/N05 显示待接的各自协议。发起页明确标注“重算已登记证据”，当前数据读自安装登记。测试数据管理显示目录来源、标签与观测来源、受评版本、字段与样本量。[三视口及窄屏汇总](browser/browser-summary.json)
- 三个视口分别实证空项、全停用以及复制或关闭版本核对窗口均不发出 POST，每个单指标重算有一个 POST，返回 201 和精确回读位置。算法实测精确率 0 在阈值 ≤ 0 时达标，Question 无精确率分母时返回 null 与 `uncomputable`。HTTP 覆盖重复、不适用、未登记数据版本、缺选、多选、跨协议报告错配和报告不达标。[关键 HTTP 请求响应](browser/publication-http.json)

## 发布与安装锁

- 签发侧对每个精确 RuleRef 接受一份明确选择的报告。报告门禁与已登记证据的现有 P/R 门禁都须通过，投影保持 `OfflineEvidence` 每规则唯一 run。相关 Rule 已有阶段 C 报告时，新场景遗漏选择会受阻。只有旧登记证据的新发布保留原 P/R 路径。旧发布和安装快照保留原关联。
- 签发保存精确 release、rule、report 引用和锁定摘要。既有发布页可手选并回读签发报告，安装回执也保存同一组引用。带报告引用的安装快照采用独立结构，旧安装快照的规范字节和摘要继续可核对。浏览器确认选择初始为空，核证、签发及从已发布场景跳转回读使用同一报告摘要。[发布界面截图](browser/gate-explicit-selection.png) · [发布界面 HTTP](browser/browser-scene-http.json)
- 实际关闭并重启 FastAPI，保留 SQLite，移走当前规则证据。当前证据接口返回 503，早期与重评报告均按完整引用逐字段相等。同一证据的 U 实测值为 0.3333333333333333，旧阈值 ≤ 0.4 达标，新阈值 ≤ 0.2 未达标。精确率阈值 0.8 和停用的 F1 阈值 0.9 均完整读回。签发锁、编译 Bundle 摘要、原安装回执和同一安装请求重放均保持相同关联。[重启进程](browser/api-processes.json) · [重启前](browser/before-restart.json) · [重启后 HTTP](browser/restart-http.json) · [浏览器读回](browser/restart-old-report.png)

## 核对范围

本轮使用真实 FastAPI、Vite、Chromium 和隔离测试宿主登记，覆盖已登记离线证据、真实签发、Bundle 编译和安装锁读回。现场样本、真实新模型运行、N03/N05 评测结果协议和测试数据写端仍待接。阶段 D 的场景向导留给下一工单。

开放接口由 `frontend/openapi.json` 和 `frontend/src/api/schema.d.ts` 同步生成。核心新增接口包括 `listEvaluationInputs`（GET /api/v1/evaluation-inputs）、`listEvaluationDatasets`（GET /api/v1/evaluation-datasets）、`listStoredEvaluationReports` 和 `rescoreEvaluationEvidence`（GET/POST /api/v1/evaluation-reports）、`readStoredEvaluationReport`（GET /api/v1/evaluation-reports/{report_id}）。选择由 `checkSceneGate` 和 `publishScene` 消费，关联由 `readScene` 和安装回执提供。现有 `listEvaluations`、`runEvaluation` 继续服务已有调用方。

Modern Web Guidance 影响了原生表单分组、字段错误关联，以及导航、键盘与焦点核验。

# 阶段 C 持久报告完整性修订

基于第二轮产品 `fe4a112f3a3ccb4dda480be576e867f6866d1d72`。本次修订处理独立复审首次发现的 `evaluation_reports.snapshot` 完整性诊断。报告引用采用已登记的标识、版本与摘要，原发布锁仍独立可核对。固定树通过开发复验，阶段 C 继续等待独立复审与终测。[固定输入](inputs.txt) · [产品文件清单](product-files.tsv) · [复验命令](REPRO.md)

## 公开结果与准入

- 保持锁行与真实请求不变，在独立复审库副本上分别验证无法解码的正文、无效结构及结构有效但与已登记摘要不符的正文。精确 GET 返回 409 和 `evaluation_report_corrupt`，同列表显示损坏行、精确引用与不可选状态。其他报告可正常打开并精确读回。
- 新旧核证返回结构检查和报告完整性阻断项。签发、编译、工作台安装及既有部署的策略登记拒绝，两个 CLI 以退出码 1 携带同一报告引用拒绝。HTTP 及界面避免暴露原始校验器文本。
- 逐次核对资产、部署、策略及宿主 SQLite 文件摘要、逻辑转储摘要和表行数。拒绝、列表及历史回读期间四库均零写入。隔离副本恢复原报告字节后，精确报告、签发锁、安装回执逐项相同，重复绑定幂等。注入与恢复只改变隔离资产库的物理文件摘要，逻辑转储摘要与表行数一致，其他三库物理文件相同。原复审输入 14 个文件前后摘要一致。
- 缺报告保留原 404 语义，错误版本保留精确引用错配机器码，无效请求仍有字段级 422。前轮 `release_evaluation_lock_corrupt`、旧发布边界与宿主可核验来源规则通过回放。已选报告当前损坏时，已签发关联合规回读和宿主历史回执仍可查。

共记录 53 次 HTTP、22 次 CLI，覆盖 24 次 HTTP 409 和 12 次 CLI 退出 1。三种故障对应同一精确报告引用。 发布为 `review_explicit@1`，所选报告为 `5c190456-97b3-4e92-b61a-7688a02db8f9@1`（`sha256:b4ce47ff7aaa1fbb91cb83eab11a96e31a7952d24a88e67aa25ed21f7e0137d1`）。

[独立 HTTP、CLI 与四库对照](browser/report-integrity-http-cli-sqlite.json) · [复核摘要](browser/evidence-checks.txt) · [锁和报告引用](browser/selected-report-refs.json) · [前轮宿主准入与发布锁](browser/admission-http-cli-sqlite.json)

## 浏览器与四页回归

| 视口 | 报告列表 | 精确查询 | 发布核证 | 算法、积木、发起评测、测试数据 |
| --- | --- | --- | --- | --- |
| 1280 × 800 | [列表](browser/1280x800-corrupt-report-list.png) | [诊断](browser/1280x800-corrupt-report-read.png) | [核证](browser/1280x800-corrupt-report-gate.png) | [DOM 与 HTTP](browser/1280x800/browser.json) |
| 1440 × 900 | [列表](browser/1440x900-corrupt-report-list.png) | [诊断](browser/1440x900-corrupt-report-read.png) | [核证](browser/1440x900-corrupt-report-gate.png) | [DOM 与 HTTP](browser/1440x900/browser.json) |
| 1920 × 1080 | [列表](browser/1920x1080-corrupt-report-list.png) | [诊断](browser/1920x1080-corrupt-report-read.png) | [核证](browser/1920x1080-corrupt-report-gate.png) | [DOM 与 HTTP](browser/1920x1080/browser.json) |

回放覆盖左清单切换、筛选与回退、样本与资产来源、独立重算、零与不可计算值、空/全停用指标、旧库首次查询零 DDL、双向缺源隔离、工程预检拒绝零写和重启后历史报告与关联精确读回。[新增实际诊断](browser/report-integrity-ui.json) · [首次查询与迁移](browser/migration-sqlite.json) · [安装前后账本](browser/install-sqlite.json) · [重启后的精确读回](browser/restart-http.json)

## L3 门禁

工单授权里程碑全量复验。在单一固定产品树执行五项后端门禁，执行前端 OpenAPI/TS 生成、同步校验、类型检查、构建、全量 Vitest 和绑定的定向 Vitest。具体结果见逐命令退出码。[门禁摘要](gates-summary.txt) · [门禁原始日志](gates.log.gz) · [真实入口退出码](browser-run.log)

故障注入限于已登记报告行的 `snapshot` 列。数据样本来自独立复审，仅使用受控宿主登记和已有标注。冻结契约、fixtures、历史证据和已有验收服务保留。

全量 Python 1064 项、架构 59 项通过。前端全量 18 项通过，定向三组分别通过 6、4、8 项。Python 有一条既有 Starlette 弃用告警。Vitest 的链接点击用例在 jsdom 输出导航能力提示，浏览器实际成功从同列表打开正常报告。

# 阶段 C 统一选报准入第二轮

本轮为 **L3**。工单授权对固定候选执行全量门禁。独立复审的两项剩余验收已在真实宿主 CLI、FastAPI、SQLite 和 Chromium 上复验。[候选信息](inputs.txt) · [变更清单](product-files.tsv) · [逐命令结果](gates-summary.txt) · [复验命令](REPRO.md)

最终固定树的 Ruff、严格 mypy、架构测试、Python 全量、Schema 导出、OpenAPI/TS 生成与一致性、前端类型、构建和 Vitest 全部退出 0。Python 1064 项通过，架构测试 59 项通过，Schema 校验 226 份及黄金向量 17 对，前端全量 17 项通过。Python 报告一项已有的 Starlette TestClient 依赖弃用提示。[完整日志](gates.log.gz)

## 宿主构建和绑定

- 在独立复审的 `report-era.sqlite` 与 `review-host.sqlite` 副本上，原无可证发布的新构建和旧构建重投均返回 `release_evaluation_unproven`。已存在的构建直接绑定也被拒绝。提供原资产库时定位到无可证发布，省略来源时返回 `build_admission_unproven`。这些命令均退出 1，原账本文件摘要全等，空账本没有被创建。原尝试仍按完整摘要读回。
- 新构建原子保存精确构建、资产库来源、发布及报告锁。不同 CLI 进程可通过 `check-admission` 重验。具有相同构建正文、相同 Bundle、但选定另一份达标报告的副本返回 `build_admission_conflict`。损坏构建来源摘要返回 `build_admission_corrupt`，旧尝试仍可读。
- 真实前阶段库的 `pre_report_schema` 历史发布可构建；缺少新来源字段的历史构建可用精确资产库核证后绑定。上轮已选报告的旧宿主构建，使用原资产库和由工程配置版本锁定的安装评测快照完成重放。原安装回执和账本字节均相等。新已选报告构建在独立 CLI 进程间重复绑定也一致。[CLI 退出码、输入摘要及 SQLite 前后](browser/admission-http-cli-sqlite.json)

## 损坏锁诊断

更改已存选报锁的 `selection_digest` 并保留相同请求。新旧 HTTP 核证返回阻断门禁和 `release_evaluation_lock_corrupt`，发布、构建、回读、安装和策略恢复返回 409。控制面 CLI 的发布、读锁及宿主 CLI 的构建、绑定均退出 1，返回同一机器码。请求体类型无效仍由字段级 422 报告。拒绝前后的资产、部署和策略库摘要全等。OpenAPI/TS 包含具名诊断，发布校验和签发回读展示已存锁损坏的说明。[HTTP/CLI 与摘要](browser/admission-http-cli-sqlite.json) · [1280×800](browser/1280x800-corrupt-lock-gate.png) · [1440×900](browser/1440x900-corrupt-lock-gate.png) · [1920×1080](browser/1920x1080-corrupt-lock-gate.png)

## 首轮回归与交付范围

- 重新验证新旧工作台、控制面 CLI、报告已锁定和旧 P/R、混合启停规则、工程换版拒绝零写、错误审批留痕及成功和失败重放。[HTTP/CLI](browser/repair-http.json) · [工程换版 SQLite](browser/install-sqlite.json)
- 重新验证 Rule 与 N04 单独缺源、另一类型与目录继续可读，以及显式迁移和首读零 DDL。旧报告、阈值和发布锁在真实 FastAPI 重启后精确读回。[Rule 缺源](browser/source-rule.json) · [N04 缺源](browser/source-question.json) · [迁移证据](browser/migration-sqlite.json) · [重启 HTTP](browser/restart-http.json)
- 算法、积木、发起评测、数据目录在 1280×800、1440×900、1920×1080 均复验，覆盖筛选返回、精确跳转、缺失态、左清单切换、只读动作、窄屏和焦点归还。采用 Modern Web Guidance 的持久化故障提示方式。[三视口截图及 DOM/请求](browser/browser-summary.json) · [浏览器脚本退出码](browser-run.log)

首个固定树的两项独立复审复现通过。该树的 Python 全量同时发现执行 CLI 对缺失账本提示的兼容性回退，随后恢复 SQLite 的原 `OperationalError`。定向回归通过，最终树重新运行完整门禁和实体复验。[首个固定树门禁日志](preliminary-gates.log.gz)

受控边界为离线标注、受控宿主登记和本地 SQLite。现场模型、N03/N05 评测结果协议和数据写端仍按原范围。上轮独立复审输入文件的前后摘要相同；冻结契约、fixtures、原型和既有证据保持只读。阶段 D 留待阶段 C 独立复审与终测。

# 阶段 C 独立审查返修

本轮为 **L3**。工单明确要求在固定产品树运行全量门禁及前端回归。[候选及摘要](inputs.txt) · [变更清单](product-files.tsv) · [逐命令结果](gates-summary.txt) · [复验命令](REPRO.md)

最终固定树的 Ruff、严格 mypy、架构测试、Python 全量、Schema 导出、OpenAPI/TS 生成及一致性检查、前端类型检查、构建和全部 Vitest 均退出 0。Python 全量 1064 项通过，架构测试 59 项通过，Schema 校验 226 份及黄金向量 17 对，前端全量 17 项通过。Python 记录一项已有的 Starlette TestClient 依赖弃用提示。真实浏览器、CLI/SQLite、双向来源隔离与重启脚本均退出 0。[完整门禁日志](gates.log.gz) · [真实复验退出码](browser-run.log)

## 四项复验

1. **精确选报。** 场景、旧核证、旧编包、旧绑定和控制面 CLI 使用同一精确 RuleRef 判定。一个规则有多份报告时，缺省、重复或改变已签发选择都会拒绝。草稿可带合法选报编译，现代绑定要求已签发的关联。混合规则逐个精确核对，包含关闭的目录规则。签发事务原子核证并写入同一关联。配置的旧 P/R 门禁与结构闭包仍参与核证。CLI 和场景接口读回同一报告锁，旧绑定响应包含相同引用。[真实 HTTP 和 CLI](browser/repair-http.json) · [资产库拒绝前后](browser/admission-sqlite.json)
2. **工程不一致。** 将当前图配置的执行超时增加 1 ms，旧 Bundle 安装得到 409。评测锁、工程修订、构建、绑定尝试和策略库的表行数、SQL 摘要以及 SQLite 文件摘要均相等。恢复配置后，同一次安装重放返回相同回执，账本保持相同字节。错误审批依旧产生可审计的宿主失败尝试和无策略回执，重放该失败不会新增记录。[账本和策略库证据](browser/install-sqlite.json) · [HTTP 回执](browser/repair-http.json)
3. **来源隔离。** 分别移走 Rule 和 N04 文件，缺失类型自身查询为 503，仍可用类型的评测对象和样本目录为 200。目录显示可用、未配置或不可用的来源及各类型的精确样本贡献。三个批准视口复核目录和可用类型的结果。真实重启后，原报告、阈值、签发锁和安装回执保持逐字段一致。[Rule 缺失](browser/source-rule.json) · [N04 缺失](browser/source-question.json) · [重启比较](browser/restart-http.json)
4. **读与迁移。** 评测前布局的资产库首次 GET、场景精确回读及拒绝的重算前后，SQLite 表结构、逻辑转储与文件摘要完全一致。CLI `initialize` 显式迁移，重复初始化无差异。报告表出现前的发布由迁移登记为历史，首次相关报告之前的新发布在签发事务中登记历史边界。报告时代已有发布缺少可核验关联时需以新版本签发。精确锁丢失不会回退到旧 P/R。[SQLite 前后证据](browser/migration-sqlite.json) · [HTTP 与 CLI](browser/repair-http.json)

## 四页与范围

| 视口 | 算法结果 | 积木结果 | 发起评测 | 测试数据管理 |
| --- | --- | --- | --- | --- |
| 1280×800 | [截图](browser/1280x800/01-rule.png) | [截图](browser/1280x800/02-block.png) | [截图](browser/1280x800/03-launch.png) | [截图](browser/1280x800/04-datasets.png) |
| 1440×900 | [截图](browser/1440x900/01-rule.png) | [截图](browser/1440x900/02-block.png) | [截图](browser/1440x900/03-launch.png) | [截图](browser/1440x900/04-datasets.png) |
| 1920×1080 | [截图](browser/1920x1080/01-rule.png) | [截图](browser/1920x1080/02-block.png) | [截图](browser/1920x1080/03-launch.png) | [截图](browser/1920x1080/04-datasets.png) |

三规格继续验证左清单切换、精确跳转与返回、搜索、数据来源、缺数据、空指标、全停用、实测零、不可计算和真实写入一次。另验证窄屏、Escape 和核对窗口复制或关闭零写入。目录采用可访问状态提示，参照 Modern Web Guidance。[浏览器 DOM 与 HTTP](browser/browser-summary.json)

首次定向命令因测试把执行超时写到了错误层级返回 1，修正用例后四项评测用例通过。首轮混合场景使用口罩的单主体工程配置，编译器正确拒绝不完整的 grounding profile。增加停车的精确 profile 后，在同一产品树和新隔离状态复验通过。

本轮使用隔离的离线标注、真实 API/CLI、SQLite 和受控宿主。现场数据、真实新模型执行、N03/N05 评测结果协议、测试数据写端和阶段 D 留在各自工单范围。原独立审查 HOLD、冻结契约和既有验收证据均按原路径保留。

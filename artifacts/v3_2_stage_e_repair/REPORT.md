# 阶段 E 独立审查返修

返修以产品 `31d7b3ae30be308690042746eeaba9f5c5d88e7a` 为基线。原审查工作区与历史证据保持原样。[原审查报告](baseline/REPORT.md) 与三条反例的关键证据以原字节复制。返修 [产品输入](inputs.txt)、[变更文件](product-files.tsv)、[门禁与退出码](gates-summary.txt) 和 [重放方法](REPRO.md) 随本目录交付。

| 问题 | 修前证据 | 返修复验 |
| --- | --- | --- |
| 首次 CAS 污染 SQLite | [原始 HTTP](baseline/first-cas-http.json.gz)，[原始 SQLite 变化](baseline/fault-ledger.json) | 不存在的点位库收到 revision 1，返回具名 409，文件仍不存在，后续 GET 为 200。两个 revision 0 请求使用不同设置并发竞争，一个 200、一个 409，唯一胜者回读为 revision 1。已有库再拒绝时全部数据库摘要一致。 |
| CLI 工厂基础设施异常留下孤立记录 | [原始 HTTP](baseline/standard-bind-http.json.gz)，[原始台账](baseline/standard-bind-ledger.json) | CLI 真实加载注册工厂后才准备持久化。工厂抛错返回 503，四库摘要一致。另在有效工厂与审批准备完成后用 attempt INSERT trigger 注入故障，验证已暂写的 build、engineering、admission 与 launch 一起回滚。合法工程锁拒绝保留宿主失败回执，原样重放零写。真实成功绑定后的策略故障保留宿主和 launch 回执，补登记及并发重放读到同一精确绑定。 |
| 已访问比较页缺少新修订 | [原始选项](baseline/independent-browser.json)，[原始截图](baseline/browser-outdated-version-catalog.png) | 同一个 Chromium 页从精确基准问项进入能力中心，经正常派生、编辑与保存返回。刷新版本目录且产生零比较 POST，原先有效的精确双选仍在；新增版本直接可选。1440×900 把真实版本目录响应截留至方向互换后再放行，方向和请求计数保持正确。受控组件测试另验证已离开页面的旧目录回包以及旧比较回包。 |

服务端探针保存[原始后端 HTTP](repair/http.json.gz)、[数据库前后摘要及精确回执](repair/storage.json)和[浏览器请求](repair/browser-http.json.gz)。[逐行对账](row-reconciliation.json)确认原有宿主、策略和点位行保留，此次加入同一 build 的一条合法拒绝和一条合法成功，重复调用保持行数。[宿主 CLI 的独立读回](host-readback.json)与补登记响应中的 trace 完全一致。双库事务采用 SQLite 回滚日志模式进行联合提交，处置策略登记保持绑成功后独立重试。既有 WAL 或其他不支持该联合提交语义的日志模式会在业务写入前返回 503，应用保留数据库的原日志配置。受控 WAL 副本已由 [宿主 CLI](journal-boundary.json) 核验，拒绝前后数据库摘要一致。

## 三视口与精确回流

| 视口 | 原七模块与视觉复验 | 目录刷新 | 该部署的归档读回 |
| --- | --- | --- | --- |
| 1280×800 | [工作台与原型](browser/1280x800/) | [保留双选](repair/1280x800/01-refresh-preserves-pair.png) | [精确回流](repair/1280x800/03-linked-archive.png) |
| 1440×900 | [工作台与原型](browser/1440x900/) | [保留双选](repair/1440x900/01-refresh-preserves-pair.png) | [精确回流](repair/1440x900/03-linked-archive.png) |
| 1920×1080 | [工作台与原型](browser/1920x1080/) | [保留双选](repair/1920x1080/01-refresh-preserves-pair.png) | [精确回流](repair/1920x1080/03-linked-archive.png) |

原七模块流程在返修候选树完整重跑，保留受控对象评分、旧 JEV、Clean Frame、半开 UTC 边界、覆盖不足、归档不可核验和四类资产比较。额外由这次浏览器新签发和安装的 exact release、Bundle 和 deployment 运行真实宿主，持久化 Clean Frame 后从比较页穿透至同一个精确点位并显示 0 / 0。[归档读回](managed-execution.json)与[受控 SQLite 和归档](controlled-state.tar.gz)可用宿主 CLI 复验。现场采集和实际告警投递依然缺少来源，演练索引明确标记为受控。

本任务使用明确授权的 L3。门禁在同一固定候选树上运行，完整命令输出保留在 [gates.log.gz](gates.log.gz)。

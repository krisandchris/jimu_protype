# 阶段 E 绑定兼容性返修

## 持久化与兼容

新上线快照与 engineering、build、admission、attempt 在宿主部署 SQLite 的同一个事务保存。注册工厂在开启写事务前加载。宿主回执返回前，事务内核对落库的尝试、构建、准入与新上线快照。失败回滚这一组写入。两个数据库都沿用原有 SQLite journal mode。成功绑定后的处置登记仍独立完成，出错时凭精确宿主回执补登记。

已有策略库内的上线快照按内容摘要只读核证。对历史完全相同的安装及合法拒绝重放，保持原安装身份及快照位置。对已签发报告，宿主准入仍核对相同的精确 release、Bundle、评测报告和审批。旧版缺准入记录的 CLI 路径保留对显式证据输入的要求。

## 独立输入与矩阵

[独立复审报告](baseline/REPORT.md)记录了此前默认 DELETE 可绑定和三条 WAL 配置返回 503 的对照。使用其留存状态和空部署／策略库分别重放以下组合。矩阵的初始和最终模式一致。

| 部署 / 策略 | 留存库 | 新库 |
| --- | --- | --- |
| DELETE / DELETE | 通过 | 通过 |
| WAL / DELETE | 通过 | 通过 |
| DELETE / WAL | 通过 | 通过 |
| WAL / WAL | 通过 | 通过 |

每个组合覆盖工厂 503、合法工程锁拒绝和零写重放、上线快照写入错误、尝试被忽略、同时一个新成功和另一个候选失败、独立策略故障、补登记以及重启读回。逐事务比较四库摘要和行证明，失败写没有留下孤立记录。并行失败与成功只产生成功调用的绑定尝试。保留库还复核了原有策略库快照和历史安装重放。

- [留存库 HTTP](retained/http.json.gz) 与 [四库账本、宿主 CLI 回执及报告锁](retained/storage.json)
- [新库 HTTP](fresh/http.json.gz) 与 [四库账本、宿主 CLI 回执及报告锁](fresh/storage.json)
- [空库首次成功 HTTP](fresh-first/http.json.gz) 与 [首次成功及重启后的精确回执](fresh-first/storage.json)
- [模式和 HTTP 状态总表](matrix-summary.json) · [原有行与新建宿主行对账](row-reconciliation.json)
- [复跑命令](REPRO.md) · [变更文件](product-files.tsv) · [固定候选输入](inputs.txt)

## 浏览器与全量门禁

隔离 FastAPI、Vite 与 Chromium 重跑原七模块、首笔点位 CAS 和目录刷新，覆盖 1280×800、1440×900、1920×1080。同一浏览器保存 Question 修订再进入影响页，刷新目录保持有效双选和零比较 POST。四类资产比较、精确绑定对应的真实宿主归档，以及七日回流两协议、来源缺失与不可计量保留。现场和实际告警没有数据来源，所用索引及离线适配器明确标记为受控。

[三视口及原型](browser/) · [七模块 HTTP](browser/http.json.gz) · [返修探针截图与 HTTP](repair/) · [精确宿主执行回读](managed-execution.json) · [可复读的已连接状态](linked-state.tar.gz) · [门禁命令与退出码](gates-summary.txt) · [完整门禁日志](gates.log.gz)

本轮门禁级别为 L3，按工单明确授权执行。前轮独立复审定向 Pytest 以 143 结束并已熔断，未重跑其旧树或拆组。历史证据清单误含未跟踪 pycache，本轮继续保留原历史证据，新清单取 Git 文件并完整核对固定导出。产品变更和门禁输出的 SHA 见 [inputs.txt](inputs.txt)。

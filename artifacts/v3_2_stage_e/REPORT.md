# JIMU V3.2 阶段 E 开发验收

## 产品与证据范围

- 承接阶段 D 产品 `74bd1e0516fbb96cbaf79401f7f421909b1005c3`、证据 `cddb691feba3aaa718162456022135bd14a0babc`。阶段 E 产品与受测树见 [inputs.txt](inputs.txt)，改动文件见 [product-files.tsv](product-files.tsv)。
- 门禁采用 L3，本工单明确要求在同一候选树执行全量回归。逐项命令、退出码和结果见 [gates-summary.txt](gates-summary.txt)，完整输出见 [gates.log.gz](gates.log.gz)。
- 新增的项目环境仅使用隔离 SQLite、回环 TCP 和受控离线适配器。默认主 Python 环境承担全部 Python 门禁。

## 部署与策略

| 场景 | 可复核证据 |
| --- | --- |
| 精确发布与 Bundle | 浏览器创建规则草稿并校验精确摘要。受控资产管理员登记同 ID 的已发布修订后，浏览器在独立设备场景中选择该规则和对应不可变评测报告，执行双门禁，签发并编译。回执保留 release、Bundle、报告、设备绑定，拒绝签发前后的 SQLite 摘要一致。 |
| 工程变化和绑定重放 | 修改隔离工程配置的超时字段后，旧 Bundle 安装返回 HTTP 409。资产、绑定、策略及点位库的原始字节摘要一致。恢复原配置后，同一次批准重复提交读回同一 attempt 和 policy，数据库摘要一致。 |
| 策略恢复和 CAS | 隔离 SQLite trigger 触发策略登记失败，真实宿主绑定已落盘。移除故障后，`PUT /operations/policy` 从确切绑定补登。点位写入读回修订 1，重复以 revision 0 提交返回 409，数据库摘要一致。 |
| 进程重启 | 新 FastAPI 进程重读发布、设备、点位和反馈，无数据库写入。开发服务进程归属见 browser 日志；原人工验收端口独立。 |

## 回流与现场边界

| 条件 | API 与 UI |
| --- | --- |
| 缺索引或归档 | `totals=null`，页面显示「现场回流未接入」，数值区缺席。 |
| 对象规则评分 | 密封计划 4 次规则评估。API 中 JEV 为 `null`，页面显示 4 / —。 |
| 旧 JEV | 密封计划 4 次规则评估。比较归档有一个 VIOLATION 和一个 NON_VIOLATION，页面显示 4 / 1。 |
| 两协议 Clean Frame | 每条归档的规划评估与 JEV 都为 0，按各自的归档类型核对。 |
| 完整混合 | 两个精确部署合计 4 条执行、8 次规则评估，JEV 合计为 `null` / —。相同项目和点位名按部署身份隔离。 |
| 覆盖完整且无事件 | 点位为 `zero`。纯空的完整部署返回并呈现可证的 0。 |
| 覆盖不足、归档不可核验 | 一个点位的覆盖证明不足，另一个点位有缺失归档。可核验的记录保留，完整合计显示 —。 |
| 索引损坏 | 重复 JSON 成员返回 HTTP 503，页面显示索引不可用。恢复正确的索引后重试读回。 |
| 迟到回执 | 切换部署时截留已由上游生成的旧回执。放行后页面保持当前部署工单的精确记录。 |
| UTC 边界 | 固定窗口末尾重查。起点上的归档纳入，末端与起点之前的索引条目排除。 |

上述索引的 `origin=controlled`，执行时间及点位取自索引，执行与部署身份逐条对账。运行归档由真实宿主执行编排和持久化生成，答复来自离线受控适配器。现场采集与真实告警投递缺少来源，页面明确标示未接入。底层证据包含 [受控索引](browser/index.json)、[运行来源](browser/runtime-sources.json)、[四条归档的重放摘要](archive-readback.json) 和 [SQLite 与归档快照](controlled-state.tar.gz)。

## 四类版本比较

- 打开影响页先读版本目录，初始三个选择为空，零比较 POST。搜索支持去首尾空白与大小写匹配，换类型及清空会复位。规则和场景精确跳转带 ID、版本和 hash。
- Question 显示字段契约与双侧模型片段行级差异。基准侧引用字段类型从 Boolean 改为 String 时报告切换断链，互换后按新基准重算。登记点位随比较方向独立移动，现场覆盖保留独立来源状态。
- Subject 分别显示有序词条、主体粒度、精确声明或历史 Profile 来源。增、删和移动以两侧声明顺序计算，任一侧缺数据时保留未知。
- Rule 显示动态 AST 路径、空值和不适用保护、可选事实、精确问项与工具版本及类别语义。离线报告使用精确规则、数据集和相同指标策略配对，保留报告引用和单侧缺失状态。
- Scenario 显示类别启停、声明与签发锁、独立设备关联。缺一侧 Bundle 时提示来源缺口，双侧选定摘要并展开披露后，以各自精确 release 和 Bundle 请求 N04 联合载荷。
- 过时比较响应由 [Impact.test.tsx](../../frontend/src/inspection/Impact.test.tsx) 按返回顺序倒置验证。影响读取和拒绝路径以 SQLite 前后摘要复核。
- [附加源核验](browser/source-checks.json.gz) 验证了安装工厂未接入的 503、Question 删除以及 Subject 单侧缺失、精确历史 Profile 和历史 Profile 引用错误三种来源状态。

## 浏览器与布局

| 视口 | 部署产品 | 部署原型 | 比较产品空态 | 比较原型 |
| --- | --- | --- | --- | --- |
| 1280×800 | [部署](browser/1280x800/06-deployment.png) | [原型](browser/1280x800/reference-deployment.png) | [空态](browser/1280x800/07-impact-empty.png) | [原型](browser/1280x800/reference-impact.png) |
| 1440×900 | [部署](browser/1440x900/06-deployment.png) | [原型](browser/1440x900/reference-deployment.png) | [空态](browser/1440x900/07-impact-empty.png) | [原型](browser/1440x900/reference-impact.png) |
| 1920×1080 | [部署](browser/1920x1080/06-deployment.png) | [原型](browser/1920x1080/reference-deployment.png) | [空态](browser/1920x1080/07-impact-empty.png) | [原型](browser/1920x1080/reference-impact.png) |

每个目录中的 01–07 覆盖七个产品模块。比较栏由左边距起排，保留满宽外壳与单 TopBar。七步流转的完整 DOM 和 HTTP 见 [summary.json](browser/summary.json) 与 [http.json.gz](browser/http.json.gz)。[重放方法](REPRO.md) 包含隔离启动和精确归档读回。

[渲染复核](browser/verified-rendering.json) 逐条检查了两种协议的正常及 Clean Frame 行，以及每种视口的 PNG 尺寸、TopBar 数量、页面横向宽度和左对齐比较栏。[窄屏](browser/700x800/impact-narrow.png) 检查了主导航的 Escape 关闭和焦点归还。

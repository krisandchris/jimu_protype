# 工作台部署登记与七日回流

启动 `jimu_host.workbench_app:factory` 时，部署页使用安装方提供的 `JIMU_REGISTRY_FACTORY=module:factory`。`JIMU_ASSET_DB` 指向资产库，`JIMU_OFFLINE_EVIDENCE` 指向离线评测证据，`JIMU_SCENE_ENGINEERING` 指向场景编译配置。批准时选定已编译场景和 Bundle，核对审批摘要和策略锁。API 通过公开的宿主 CLI 调用登记服务，重新构建并核对 Bundle、执行正式绑定、保存绑定尝试和诊断。CLI 使用服务进程的 Python 环境，安装工厂须能在该环境中从独立进程加载。

- `JIMU_DEPLOYMENT_DB` 指向宿主部署登记 SQLite。可读取以部署 CLI 登记的历史绑定。API 经宿主服务登记新的构建和绑定尝试。
- `JIMU_POLICY_DB` 指向已登记的 Unknown 处置策略 SQLite。策略回执锁定部署和动作，可由既有处置入口解析对应规则判定。
- `JIMU_OPERATIONS_DB` 指向独立的点位运维配置 SQLite。每个部署、项目、点位独立保存配置，写入须携带当前修订号。时段按含时区的运维文本保存，告警级别与期望 Unknown 动作为运维配置。现场调度、二次抓拍与告警投递仍由现场宿主负责。

绑定前在策略数据库的主库事务中试写原有的 SQLite `user_version`，随后回滚，保留原值和业务数据。只读或不可写的库会返回 `policy_store_preflight_failed`。若预检后宿主绑定已写入而策略登记失败，回执会保留独立的绑定结果、部署摘要和策略状态。可在恢复存储后选择这条宿主记录，补登记 Unknown 处置动作。补登记按绑定尝试与部署摘要校验身份，从宿主登记回读原 Bundle，复用相同策略时返回同一回执。

运行态回流由安装方选择是否接入。`JIMU_EXECUTION_INDEX` 指向上游提供的只读 JSON 索引，`JIMU_EXECUTION_ARCHIVE` 指向同一来源的既有宿主执行归档根目录。每次读取使用下列字段。

| 字段 | 内容 |
| --- | --- |
| `source` | 可追溯的上游出处名称或索引标识 |
| `origin` | `site` 表示现场来源，`controlled` 表示仅用于工程联调的受控来源 |
| `coverage` | 每条包含 `deployment_digest`、`project`、`point`、含时区偏移的 `start` 和 `end`，表示上游确认完整的时间段 |
| `events` | 每条包含 `deployment_digest`、`project`、`point`、全局唯一的归档 `execution_id` 和含时区偏移的 `occurred_at` |

七日窗口为服务端 UTC 当前时刻向前 168 小时，起点包含、终点排除。API 只采纳已配置点位与部署锁一致的索引记录，通过宿主 `execution_cli show` 调用 `ExecutionTasks.show` 查回已有归档，逐条核对执行及部署身份。项目、点位与事件时间依赖外部索引提供，同一部署可覆盖多个点位。连续覆盖整个窗口且无事件时可报告零值。覆盖不足时仅展示已核验记录，缺档或部署错配单列，且不进入统计。宿主读取归档需要既有归档目录及其进程锁的访问权限。

当索引或归档根目录未接入时，部署页显示「现场回流未接入」。N06 JEV 指标来自已归档的比较判定，逐对象匹配协议不提供同口径的 JEV 违规数。版本影响页的告警级别来自当前点位配置，表示潜在影响范围。实际投递统计需要独立告警来源。

索引任意层级出现重复 JSON 成员时整份拒绝，返回 `execution_index_duplicate_json_members`。该状态下工作台展示索引不可用，统计和归档条目暂不展示。

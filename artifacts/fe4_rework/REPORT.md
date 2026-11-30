# FE-4 独立 Review HOLD · 第一次返工

产品候选 `57c054a5196bfe4a1a09c3d4d09dc3c1bb5a849c`，tree `4709dc6482b66586a39f2b05cd551e3d99a5ba4e`。本次按明确授权运行 L3 双环境门禁。原产品 `be48f74`、原证据 `abaf874`、原独立 [HOLD](initial-hold/INDEPENDENT-REVIEW.md) 及其复现材料保留。独立复审和终态 Test 由协调者串行派发。

## 分项返工

| 项目 | 原 HOLD | 第一次返工 |
| --- | --- | --- |
| FE4-R1 | 同一事件的两个 `point` 成员导致执行归到另一点位 | 用现有 `WireObject` 保留对象成员歧义，遍历所有对象和数组，在类型校验前返回 HTTP 503 `execution_index_duplicate_json_members`。页面公布具名不可用状态，隐藏档案和指标。保留未配置源的「现场回流未接入」。 |
| FE4-R2 | 策略库不可写，宿主已绑定，页面仍显示无回执 | 绑定前检查策略库可读写和已存记录。宿主已成功而策略写入失败时，保留真实绑定回执及精确部署身份，单列 `registration_failed`。补登记按尝试及部署摘要复核，从宿主登记取回原 Bundle，经既有策略入口幂等写入并读回。 |

单测使用实际宿主与临时 SQLite。R1 还覆盖固定 UTC 窗口的含起点、排除终点、窗口之外、未来、同部署分点位、合法零、覆盖缺口、缺档和部署错配。R2 在可预检时点使用目录误配置，随后用 SQLite 触发器在预检成功后的真实策略写入点故障注入。补登记时用不可用的安装工厂证实补登记只依赖现有宿主登记和 Bundle。首次定向命令的失败来自测试准备 v2 发布时沿用了 v1 摘要。测试改用既有资产库签发 v2，重跑定向 R2 测试通过。

## 命令与证据

- `FE4_PARALLEL_ENVS=1 bash artifacts/fe4_review/gates.sh` 在固定提交上先执行前端 `generate:api`、生成文件无差异核查、`check:api`、`typecheck`、`build` 和 `test`，再在 Pydantic 2.14.4、2.7.0 分别执行 Ruff、严格 mypy、层边界、全量 pytest 和 Schema 导出。
- 既有门禁脚本还从 `006bf40` 核查旧 `artifacts/fe4_review/`，将原证据 DOM 和原始日志的尾空白报为格式错误。保留该原始输出，另运行 `git diff --check be48f74 HEAD -- src tests frontend docs artifacts/fe4_rework` 核查本次差异，退出 0。旧原始证据以原 SHA-256 清单校验，内容保留。
- 浏览器使用既有 `artifacts/fe4_review/review.mjs` 重跑正常 E2E 与只读原型对照，再执行本次 `artifacts/fe4_rework/edges.mjs`。两个脚本都核对同一个候选 SHA。后者通过公开 `jimu_host.workbench_app:factory` 和隔离 SQLite 复现边界条件。

| 门禁 | 实跑结果 |
| --- | --- |
| 前端 API 生成、`check:api`、`typecheck`、`build`、`test` | 全部退出 0，2 个 Vitest 文件，9 项通过 |
| Pydantic 2.14.4 | Ruff、严格 mypy、架构 59 项、全量 1043 项和 Schema 导出均通过，环境退出 0 |
| Pydantic 2.7.0 | Ruff、严格 mypy、架构 59 项、全量 1043 项和 Schema 导出均通过，环境退出 0 |
| 只读边界 | 冻结文档、三组夹具、四层核心、宿主和只读原型差异为零，原始证据完整性校验退出 0 |

两套全量均有一条 Starlette `TestClient` 弃用警告。实际导入路径、运行命令和退出码见 [门禁摘要](gates-summary.log) 与 [完整原始输出](gates.log.gz)。

### 复跑设置

`FE4_PRODUCT` 设置为报告中的产品 SHA。`FE4_PLAYWRIGHT` 指向 Playwright 1.60.0 的 `cli.js`，`FE4_TAILWIND_CDN` 可指向原型 Tailwind 3.4.17 CDN 缓存副本。正常采集目录由 `FE4_OUT` 选择，边界采集目录由 `FE4_EDGE_OUT` 选择。边界脚本可从证据提交复制到候选目录，页面与服务器只使用固定候选的产品代码。

## 双视口证据索引

| 验证状态 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 正常部署，缺少现场索引 | [产品](normal/1440x900/06-deployment-missing-source.png) · [原型](normal/1440x900/reference-deployment.png) | [产品](normal/1280x800/06-deployment-missing-source.png) · [原型](normal/1280x800/reference-deployment.png) |
| R1 受控归档与合法零 | [截图](edges/1440x900/R1-valid-and-zero.png) | [截图](edges/1280x800/R1-valid-and-zero.png) |
| R1 矛盾成员，具名不可用且停止出数 | [截图](edges/1440x900/R1-duplicate-unavailable.png) | [截图](edges/1280x800/R1-duplicate-unavailable.png) |
| R2 策略路径预检失败 | [截图](edges/1440x900/R2-before-bind-unavailable.png) | [截图](edges/1280x800/R2-before-bind-unavailable.png) |
| R2 宿主已绑定，策略写入失败 | [截图](edges/1440x900/R2-bound-policy-failed.png) | [截图](edges/1280x800/R2-bound-policy-failed.png) |
| R2 重载后从宿主回执补登记 | [截图](edges/1440x900/R2-recovery-action.png) | [截图](edges/1280x800/R2-recovery-action.png) |
| R2 补登记完成 | [截图](edges/1440x900/R2-policy-recovered.png) | [截图](edges/1280x800/R2-policy-recovered.png) |
| 边界 HTTP、SQLite 前后快照与宿主归档读回 | [汇总](edges/1440x900/evidence.json) · [HTTP](edges/1440x900/http.json) | [汇总](edges/1280x800/evidence.json) · [HTTP](edges/1280x800/http.json) |

两个视口的正常 E2E 与原型对照均通过，正常流程 `console.error=0`、`pageerror=0`。边界流程只有故意触发的两个 HTTP 503 资源诊断，页面异常为零。R1 的合法输入读回 `verified / zero / coverage_missing`，A 点位的执行 ID、部署摘要及规划评估数与实际归档一致。矛盾输入只返回具名错误，恢复原输入后三个点位的归属与恢复前完整一致。

R2 的错误策略路径返回 `policy_store_preflight_failed`，未添加宿主登记。写入阶段错误保留一个新宿主登记和 `registration_failed` 回执，重载页面从已存尝试定位同一精确部署。补登记与第二次重复补登记返回同一策略和绑定回执。浏览器只发送两次绑定请求，其中一次前置拒绝，SQLite 证实补登记前后绑定原文一致、其他点位原文一致、策略条目从一条增为两条。页面和 HTTP 数据中明确显示受控输入来源，现场执行回流及告警投递仍待生产来源验证。

产品路径见 [变更清单](product-files.tsv)。证据可按 [SHA-256 文件索引](SHA256SUMS) 核查。原型 blob 和两次浏览器候选分别记录在 [正常流程](normal/run.json) 与 [边界流程](edges/run.json)。

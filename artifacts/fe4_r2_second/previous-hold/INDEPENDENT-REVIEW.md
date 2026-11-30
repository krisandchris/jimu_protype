# 事项 12 · FE-4 首轮返工独立复审

**整体 HOLD。FE4-R1 APPROVE，FE4-R2 HOLD。**

产品 `57c054a5196bfe4a1a09c3d4d09dc3c1bb5a849c`，tree `4709dc6482b66586a39f2b05cd551e3d99a5ba4e`，证据 `68a63f2b938d67435441f93be55be9cc4e5ac516`。证据提交的父提交为固定产品，`src/`、`frontend/`、`docs/`、`tests/` 无证据层差异。以原 HOLD 产品 `be48f74` 及证据 `abaf874` 区分历史与返工差异。

## R1 回流歧义拒绝通过

- 同一真实归档执行的事件对象重复写入两个互斥的 `point`，在两种视口都得到 HTTP 503 `execution_index_duplicate_json_members`。页面明确显示索引不可用，无统计卡或归档行。API 补测顶层 `origin` 重复和嵌套覆盖对象 `start` 重复，均返回同一具名错误。两个对象重复使用同一执行 ID 的原有校验也拒绝输入。恢复合法索引后，重新读回原点位归属。
- 同一部署下 A 为 `verified`，B 为 `zero`，C 为 `coverage_missing`。独立调用 `jimu_host.execution_cli show` 复读物理归档，对齐索引事件、执行 ID、部署摘要、点位范围及 `4 / 1 / 0` 三项原始指标。固定时钟和同一归档核验 UTC 七日窗口，起点、终点前 1 微秒计入，起点前 1 微秒、终点和未来排除。回流无配置的两个视口均精确显示「现场回流未接入」且无模拟数。工程索引归因依赖上游点位和时间声明，现场历史和告警投递仍无来源。
- [运行复核和边界](/tmp/jimu-fe4-rework-review.71gYMo/independent-archive.json) · [1440 合法](/tmp/jimu-fe4-rework-review.71gYMo/edges/1440x900/R1-valid-and-zero.png) · [1440 拒绝](/tmp/jimu-fe4-rework-review.71gYMo/edges/1440x900/R1-duplicate-unavailable.png) · [1280 合法](/tmp/jimu-fe4-rework-review.71gYMo/edges/1280x800/R1-valid-and-zero.png) · [1280 拒绝](/tmp/jimu-fe4-rework-review.71gYMo/edges/1280x800/R1-duplicate-unavailable.png)

## R2 策略库预检仍有缺口

**具名阻断 FE4-R2｜已存在但只读的策略库通过写入预检。** 在两个隔离 FastAPI/SQLite 浏览器实例，由普通用户 `hy` 运行公开宿主入口。用受控种子建好已有一条策略的 SQLite，将策略文件权限设为 `0444`，保持有效的场景、审批 Bundle 和安装工厂，点击「批准并绑定部署」。预期在可检测的不可写状态下返回 503 `policy_store_preflight_failed`，绑定数不增长。实测两尺寸都是 HTTP 200 `registration_failed`。宿主绑定由 1 条增至 2 条，策略仍 1 条，原 3 个点位未改；用宿主 CLI 查到了与页面/API 相同的新绑定回执。页面对部分成功的展示正确，但该请求本应在宿主构建/绑定前被拦截。

[预检源码](/tmp/jimu-fe4-rework-review.71gYMo/product/src/jimu/api/operations.py:135) 只执行 `BEGIN IMMEDIATE` 和查询。SQLite 可在该只读文件上成功执行这些语句，在实际持久写入时才报 `attempt to write a readonly database`。最小修复是在相同连接上做一次可回滚且会触及写路径的预检，并验证真实只读文件用例在调用宿主前停止。保留真正发生于预检后的失败回执与幂等补登记逻辑。该用例是首轮首次扩展复现，归入既有 R2 的同一预检不变量。 [复现程序](/tmp/jimu-fe4-rework-review.71gYMo/readonly-browser.mjs) · [1440 截图](/tmp/jimu-fe4-rework-review.71gYMo/readonly/1440x900/R2-read-only-policy-preflight-through.png) · [1280 截图](/tmp/jimu-fe4-rework-review.71gYMo/readonly/1280x800/R2-read-only-policy-preflight-through.png) · [HTTP 和 SQLite](/tmp/jimu-fe4-rework-review.71gYMo/readonly/1280x800/evidence.json)

R2 已经通过的子场景

- **目录误配置。** 两尺寸返回 `policy_store_preflight_failed`，页面显示绑定未启动，原账本无新增，点位无变更。
- **允许预检后实际策略写失败。** 用真实 SQLite INSERT 触发器故障注入，HTTP 返回结构化 `registration_failed`。页面显示已绑定且策略登记失败；GET 回读相同精确部署，策略为 `not_registered`。独立用宿主 CLI 核对原尝试、导出 Bundle 字节哈希、快照引用及绑定摘要。
- **重载补登记。** 从服务端已有回执选择同一尝试，填 `recapture`，提交 `PUT /policy`。再发同请求返回相同策略和原绑定回执。SQLite 完整行比较证明无新增绑定且其他点位原文未变。定向测试也通过了部署摘要错配 409 和恢复期工厂不可用的子场景。产品提交内的边界脚本涵盖当前页面直接补登记，证据提交脚本另加真实浏览器重载和截图。两套都对固定产品实跑。
- [1440 重载](/tmp/jimu-fe4-rework-review.71gYMo/reload/1440x900/R2-recovery-action.png) · [1280 重载](/tmp/jimu-fe4-rework-review.71gYMo/reload/1280x800/R2-recovery-action.png) · [原始 HTTP 和持久投影](/tmp/jimu-fe4-rework-review.71gYMo/reload/1440x900/evidence.json) · [宿主 CLI 复读](/tmp/jimu-fe4-rework-review.71gYMo/host-readback.json)

## 正常链路与视觉

Playwright 1.60.0 / Chromium 148.0.7778.96，通过真实 Vite、FastAPI 与各自隔离 SQLite，在 1440×900、1280×800 重跑原 FE-4。从精确规则试算和离线评测到场景双门禁拒绝及恢复、发布、编译、绑定、点位保存及逐版本影响，两个视口均通过，正常 `console.error=0`、`pageerror=0`。在各尺寸 14 个正常和相关采集状态中，根横向溢出为 0，采集视口可见实心蓝最多 1 个，表头/操作列不折行，面包屑到标题最大 45px，未见外挂返回条、多余空白条或原型测试视角。对照同一固定原型 Git blob `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8`，总览保留 KPI、阻断提示和表格，部署保留独立两栏，版本影响保留红绿 Diff，链路弹窗居中、Escape 恢复焦点。 [1440 对照](/tmp/jimu-fe4-rework-review.71gYMo/comparison-1440x900.png) · [1280 对照](/tmp/jimu-fe4-rework-review.71gYMo/comparison-1280x800.png) · [测量](/tmp/jimu-fe4-rework-review.71gYMo/metrics.json)

## 门禁与只读边界

本次为 L1 独立只读复审，未修改产品、既有证据或协调文件。隔离 checkout 验证记录仅写在 `/tmp/jimu-fe4-rework-review.71gYMo` 及其隔离进程生成的临时数据目录。比较已签 FE-3 到固定候选和原 FE-4 到固定候选，冻结契约、3 组 WP 夹具、原型、四层源码、宿主源码零差异。两份证据的 SHA-256 清单均校验通过。

| 命令范围 | 结果 |
| --- | --- |
| 开发原始日志的固定 SHA/tree、环境/导入路径、节点与 npm 版本 | 一致，主 2.14.4 / 兼容 2.7.0 的 Python 模块均来自候选工作树 |
| 开发 `npm run generate:api`、生成文件 `git diff --exit-code HEAD -- openapi.json src/api`、`npm run check:api`、`npm run typecheck`、`npm run build`、`npm test` | 各退出 0，Vitest 9 项 |
| 开发双环境 `ruff check src/ tests/`、`mypy --strict src/`、`pytest -q tests/architecture/test_layer_boundaries.py`、`pytest -q`、`python -m jimu.contracts.verify_schemas` | 各命令各环境退出 0，架构 59+59，全量 1043+1043，分别一条 Starlette 警告；Schema 226 个和 17 对夹具 |
| 旧 `git diff --check 006bf40 HEAD -- src tests frontend docs artifacts/fe4_review` | 开发记录退出 2，独立重查也为 2，全部诊断来自原 FE-4 的已封存 DOM 及日志尾空白；本轮 `git diff --check abaf874 57c054a -- frontend src tests docs artifacts/fe4_rework` 为 0，旧证据目录对 `abaf874` 差异零 |
| 独立 `ruff check src/jimu/api/{feedback,host_cli,operations}.py tests/api/test_fe4_{feedback,operations}.py`、`mypy --strict src/jimu/api`、`python -m jimu.contracts.verify_schemas` | 均退出 0 |
| 独立 `python -m pytest -q tests/api/test_fe4_feedback.py tests/api/test_fe4_operations.py tests/architecture/test_layer_boundaries.py` | 61 项通过，1 条 Starlette 警告 |
| 独立 `npm run typecheck`、`npm test -- src/algorithm/Algorithm.test.tsx src/capabilities/Center.test.tsx` | 退出 0，9 项通过 |
| 独立 `node artifacts/fe4_review/review.mjs`、`node artifacts/fe4_rework/edges.mjs`、`node edges-reload.mjs`、`node readonly-browser.mjs`、`python audit-archive.py`、`python audit-host.py` | 正常与证据场景通过；权限探针在两尺寸稳定复现阻断。双视口对照图脚本初始引用了重载版独有的文件名，纠正验证路径后成功生成，无产品改动 |

旧门禁脚本整体非零来自历史证据的 diff 检查，其他命令逐项退出 0。本轮无测试因超时、OOM 或外部中断而终止。开发双全量是历史留档，独立终态 Test 待协调者另派。未执行全量回归（留待里程碑签收）。

[开发原始门禁日志](/tmp/jimu-fe4-rework-review.71gYMo/evidence/development-gates.log) · [旧检查原样输出](/tmp/jimu-fe4-rework-review.71gYMo/legacy-diff-check.log)


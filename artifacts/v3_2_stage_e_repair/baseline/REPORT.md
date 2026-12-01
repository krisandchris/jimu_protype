# JIMU V3.2 阶段 E 独立审查

**整体判定 HOLD。** 首次点位 CAS 拒绝污染 SQLite、导致工作台后续读取失败。宿主工厂请求失败留下无绑定回执的台账写入，版本比较目录也会漏掉刚保存的修订。请修订后三处回归，协调者在 APPROVE 后另派独立终测。

- 产品 `31d7b3ae30be308690042746eeaba9f5c5d88e7a`，树 `f579d33c9e97a85fdf82d31f81bbbfb3c02c4c6f`。
- 开发证据 `723a3ca5123719c845f6fc46018e2fb8533ce0c8`，直接父提交为产品。审查范围为迭代方案 §3.6、§3.7、§5、V3.2 原型，以及该范围对应的前端与 HTTP 实现。产品树及证据目录分别用 `git archive` 导出，前端和 Python 依赖复用主环境。
- 本次为只读独立审核，按 L1 定向验证并核读固定树提交前 L3。仓库改动文件清单为空，报告、脚本和 SQLite 副本均位于本目录。原人工验收监听 `127.0.0.1:18000` 保留，临时服务按自有 PID 退出。**未执行全量回归（留待里程碑签收）**。

## 阻断项与最小修订

| 优先级 | 可复核的偏差 | 最小修订与验收 |
| --- | --- | --- |
| P1 | 正式点位库配置到一个尚不存在的文件，合法部署与策略、首次 PUT 提交已经过期的 `expected_revision: 1`。初始 GET /operations 为 200。PUT 返回正确的 409 `point_settings_revision_conflict`，但留下 0 字节 SQLite，下一次 GET /operations 变为 503 `workbench_storage_unavailable`。接着以正确 revision 0 重交也返回同一个 503。见 [正确修订的复交原文](proof/first-cas-http.json.gz)。见 [SQLite 前后](proof/fault-ledger.json)、[HTTP 原文](proof/fault-http.json.gz)，对应 `operations.py::save_point/_point_records`。 | 首写入口对未创建的存储明确处理修订 0。拒绝路径保持事务和文件状态，确保空库读取不会毒化目录。回归从不存在的文件起步，409 后 GET 仍为 200，接着 revision 0 保存成功，并保持已有库的并发 CAS。 |
| P1 | 有效发布和 Bundle，标准 ASGI 工厂正常启动，但受控的宿主 CLI 注册工厂在绑定时抛错。POST /operations/bind 返回 503 `registry_installation_failed`。SQLite 中绑定和策略行数保持 3，但构建、配置和 admission 各从 3 增至 4，launch 快照从 1 增至 2。同一实现另有合法 200 `ENGINEERING_LOCK_MISMATCH` 失败回执，确实追加一个 attempt、无策略，原样重放无写。这两条路径的回执和副作用应分别保证。见 [HTTP](proof/standard-bind-http.json.gz)、[注册与绑定台账](proof/standard-bind-ledger.json)，对应 `operations.py::bind_installed` 中 `stage_launch → build_release → bind_release`。 | 持久写前完成真实宿主安装工厂可用性核证，并为阶段间不可预检故障提供安全一致的提交或清理方式，避免移除共享、既有或并发已提交记录。回归 503 失败不新增业务行、合法拒绝保留唯一失败回执、后续成功和重放读到各自精确 attempt，保留实际绑定成功后策略故障的恢复入口。 |
| P2 | 在同一个真实 Chromium 页首次打开比较页，使用正常能力 API 派生并保存 Question `person_mask_observation@review-live`，版本 HTTP 目录可查完整 hash。切换到能力中心再返回版本与影响，清空重选后仍只有旧的两个版本，整页重载后才出现新修订。见 [独立 DOM / 截图](proof/browser-outdated-version-catalog.png)、[重载结果](proof/browser-reloaded-version-catalog.png)、[选项原始数据](proof/independent-browser.json)。`Shell.tsx` 保留已访问的 Impact 实例，`Impact.tsx` 目录 effect 只在首次挂载执行。 | 比较页每次进入时刷新版本目录或消费资产写入失效事件。精确历史返回仍需保留当前选择。新版本应可不刷新浏览器直接选择，目录刷新自身仍为零比较 POST。 |

## 部署来源、运行归档与计量

- 独立 HTTP 使用生产路由。为确定性边界测试只固定 `feedback.datetime.now(UTC)`，终点 `2026-12-01T08:00:00Z`，起点恰好早 7 天。纳入起点和终点前 1 微秒，排除起点前 1 微秒和终点。相同 `same-point` 横跨项目和部署，分别只读回本登记范围内的记录。禁用索引或归档配置得到 `source_missing`、`totals:null`；已配置的索引文件消失得到 503 `execution_index_unreadable`，与无配置区分；重复 JSON 成员得到 503。配置完整且点位无执行得到 `zero`。覆盖缺口和归档无法读回保留已核验行，规则评估与 JEV 合计为 null。见 [逐请求结果](proof/fault-http.json.gz)、[独立受控索引](proof/fault-controlled-index.json)。
- 独立宿主命令回读四份归档。普通对象评分的密封计划 4、结果计数 4、无 JEV 比较，UI 显示 4 / —。旧协议评估同为 4，完整比较中一项 VIOLATION，UI 4 / 1。每协议 Clean Frame 均为 0 / 0。完整混合为 4 条、8 次规则评估、JEV —，全覆盖无事件为 0。浏览器补测将旧部署回应截留在真实 HTTP 上游处理完成后，切换后再放行，最终仅呈现当前部署。见 [四份独立归档读回](proof/)、[重放渲染校验](proof/verify-rendering.log)、[迟到反馈 DOM 与截图](proof/browser-delayed-feedback.png)、[跨项目同名点位](proof/browser-cross-project-feedback.png)。
- 工程锁变化、错误 Bundle、错误恢复身份、错误点位策略与已有点位过期 CAS 均没有改四库摘要。真实绑定、受控策略写故障后补登、读回、幂等提交、原 API 进程重启，均以新生成样本成功重放。合法拒绝及宿主基础设施失败的区别见阻断表。回执和拒绝均为真实 FastAPI 与宿主 CLI 调用，宿主安装适配器受控，绑定未调用模型。见 [重放账本与回执](replay/browser/summary.json)、[独立负例账本](proof/fault-ledger.json)。
- 实际现场采集、在线模型与告警投递缺少源。本次受控索引明确带 `origin=controlled`，发生时间及项目/点位归属是独立索引事实。执行归档来自真实宿主编排和持久化，适配器应答由离线受控样本生成。完整覆盖及零事件只适用于该索引声明的部署、项目、点位和窗。额外实测相邻覆盖窗可合并，1 微秒缺口不可填零，错部署的归档和本副本物理 blob 被篡改的归档均进入不可核验。相同修订并发 PUT 得一个 200 和一个 409，且读回胜者修订 2。见 [补测 HTTP](proof/corruption-http.json.gz) 和 [补测台账](proof/corruption-ledger.json)。受控索引只用于工程审查。

## 四类比较与独立来源

| 比较 | 已观察的 HTTP 和浏览器行为 |
| --- | --- |
| 初始与方向 | 目录请求先于选择，初始对象、基准、目标均空，零比较 POST。清空、换种类复位，互换重算。同 ref、同名异 ID、错误 hash 被拒。Question 精确跳转和历史返回保留选择。真实旧比较 200 先截留、再交换回当前版，释放旧响应后仍保留当前方向和断链诊断。实现没有入站双精确 ref 路由，迭代方案将显式深链列为可选，本次核对实际已实现的详情与历史往返。 |
| Question | 字段 Boolean → String、字段删除及 Unicode 模型片段行级差异可复核。基准的唯一方向产生实际下游 Rule/字段路径诊断，交换后无断链并显示目标侧登记，登记点位与执行覆盖单独展示。 |
| Subject | 有序声明样本有增、删、移动。历史 Profile 分别核对精确 ref 和 digest、Profile 内 ref 矛盾及另一侧缺数据，缺侧保持 null。 |
| Rule | 真实 Rule 声明变更呈现动态 AST 路径、比较与 Unknown 保护；报告只按两侧 exact rule ref、同 dataset ref、同策略和指标配置配对，显式展示可比不足。 |
| Scenario | 使用同一场景两版本。第二设备关联由审查在隔离 SQLite 按精确 release 登记，用于证明双侧投影，正式产品 UI 仅登记新场景第一版。两侧经实际发布/编译/绑定并各有签发报告、设备、同名运维点位。两条记录按精确部署区分，分别为已核验执行及全窗无事件。未选择双 Bundle 不请求预览，展开按各自 release / digest 发两次联合 N04 请求，误配 digest 返回 404；单侧缺 Bundle 状态另在重放通过。 |

证据为 [浏览器旧比较与目录](proof/independent-browser.json)、[浏览器网络](proof/independent-browser-http.json.gz)、[四类比较独立 HTTP](proof/pair-http.json.gz)、[对照 SQLite](proof/pair-ledger.json)、[双设备及 N04 的截图](proof/dual-scenario-input.png)、[其请求响应](proof/dual-scenario-browser-http.json.gz)、[历史 Profile 来源检查](replay/browser/source-checks.json.gz)。四类比较独立读前后哈希一致。另核对 [独立 Unknown guard、可选事实与同名异 ID](proof/rule-exact-http.json.gz)。

## 七模块、真实连接与视觉

- 1280×800、1440×900、1920×1080 各有七模块首次快照、关键 DOM 与固定原型对照；另各有已精确串联的八幅截图。重放时在浏览器新建实际规则草稿，并读回 hash；规则发布态由受控资产管理员在独立库登记，新版本同业务 ID 并有独立精确 hash。离线样本由隔离 seed 登记，真实评测 API 保存不可变报告。双门禁验证该 report，正式签发并锁 Rule、报告、设备，再由真实编译和宿主登记产生 Bundle、部署、策略与点位 CAS。
- 我另外用上述新建发布自己的精确部署 `sha256:91dd52d1affce3d7140db32228be6fd973d8ae899b95f6cf5cbeb7937468388a` 运行真实宿主并持久化 `stage-e-independent-managed-clean`，用同部署、点位与独立受控索引再经 HTTP/UI 读回。各视口都按实际总览详情、场景→部署、部署→本次报告、Question 影响→精确点位回流穿透。能力和场景的精确比对也用正常地址进入，场景→部署先传精确 release/Bundle，再明确选择宿主 attempt。报告 `report_hash` 与签发锁和上线评测锁精确一致，执行归档和回流的 release、Bundle、部署与点位一致。原开发样本中的普通双协议执行归属于另两份受控部署；本次追加的 Clean Frame 填补了从新规则到实际执行的精确连接。见 [三视口与 DOM](proof/joined/)、[其原始 HTTP](proof/joined/http.json.gz)、[执行归档读回](proof/managed-clean-readback.json)、[受控索引](proof/managed-chain-index.json)。
- 外壳三视口均为一条 TopBar，主区与页面没有横向溢出。比较栏左起，长字段在 1280 局部换行，原生下拉闭合时长标签截短，双侧精确 ID 在结果头可见。正式空态为紧凑行提示，原型为大面积居中步骤及快速选样，正式页面承担搜索和明确选择。部署页维持双列，但正式页用多段真实回执和可折叠诊断代替原型静态范围卡，点位保存自然在 1280 首屏下方。窄屏导航 Escape 与焦点归还见重放 DOM，原型测试视角、重置和受控索引按钮在正式页面没有出现。见 [三视口原型和产品](replay/browser/)、[已连接的三视口截图](proof/joined/)。

## 命令与固定树保护

所有服务均监听回环。以下的 `D` 指本报告的目录。重放脚本、审查脚本、原始响应、DB 快照和退出日志保留于本目录。

| 命令 | 结果 |
| --- | --- |
| `git archive 31d7b3ae…`，`git archive 723a3ca… artifacts/v3_2_stage_e`，`sha256sum -c artifacts/v3_2_stage_e/SHA256SUMS` | 干净独立导出，证据校验通过 |
| `git show -s --format='%H %T %P %cI' 31d7b3a 723a3ca`，`git diff --check cddb691..HEAD`，定向 `git diff --name-status` | 固定提交及树匹配，证据提交仅新增其自己的阶段 E 目录。冻结契约、fixtures、原型及历史证据路径无改动，主工作区干净。 |
| `npm run check:api`，`npm run typecheck`，`npm run build`，`npm test -- src/capabilities/Center.test.tsx src/Shell.test.tsx src/inspection/Impact.test.tsx` | 独立通过，三个定向 suite 11 项。OpenAPI 和 TS 自动生成物核查通过。 |
| `PYTHONPATH="$PWD/src:$PWD" .venv/bin/pytest -q tests/api/test_fe4_feedback.py tests/api/test_fe4_operations.py` | 2 passed，1 条现有 TestClient 弃用警告。 |
| `bash artifacts/v3_2_stage_e/browser.sh "$D/replay"`，`PYTHONPATH="$PWD/src:$PWD" .venv/bin/python artifacts/v3_2_stage_e/source_checks.py "$D/replay"`，`.venv/bin/python artifacts/v3_2_stage_e/verify_evidence.py "$D/replay"` | 退出 0。重放使用端口 25631–25634、Google Chrome、本地同版本 Tailwind 文件和明确的 Playwright 模块路径。 |
| `python -m jimu_host.execution_cli --archive "$D/replay/state/archive" show --execution-id=…`，及同 CLI 的 run/show 追加 `stage-e-independent-managed-clean` | 四条双协议旧样本都可读，追加样本真实执行和复读通过。 |
| `python "$D/review-faults.py"`、`python "$D/review-verification.py"`、`REVIEW_STATE=adversarial-r4 python "$D/browser-only.py"`、`python "$D/pair-review.py"`、`python "$D/pair-browser.py"`、`python "$D/joined.py"`、`python "$D/standard-bind-boundary.py"` | 独立的 HTTP/SQLite、时钟、Chrome 和工厂用例。早先浏览器探针有原生 option 定位和歧义断言错误，均退出 1 并保留日志。补测精确 locator 后，浏览器独立探针退出 0。无效工厂按默认组成会阻止服务启动，早期探针因此未进 HTTP 绑定请求，现以标准应用和仅宿主 CLI 抛错的受控工厂单独复现 503 台账副作用。 |
| 开发提交前 L3 | 原始压缩日志前后为同一 `f579d33…` 树，时间早于产品提交。Ruff 和 strict mypy 通过，层边界 59、全量 1073 passed/1 warning、226 schema 与 17 golden 对，前端生成、同步、构建、类型、Vitest 与定向门禁全部退出 0。只核读原始证据，独立全量留给后续终测。 |

额外命令为 `python "$D/first-cas.py"`、`REVIEW_STATE=runtime-corruption-r2 python "$D/corruption.py"`、`REVIEW_STATE=rule-isolated-r2 python "$D/rule-and-exact.py"`。后两项从导出仓库根设置 `PYTHONPATH="$PWD/src:$PWD"`。复核脚本按所列目录和环境创建新副本，重放时为每次运行分配空目录。

命令输出见 [证据摘要和哈希](proof/source-integrity.log)、[前端构建](proof/build.log)、[定向 Pytest](proof/pytest-directed.log)、[开发 L3 原文](product/artifacts/v3_2_stage_e/gates.log.gz)。

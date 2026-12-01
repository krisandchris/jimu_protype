# JIMU V3.2 阶段 E 独立复审

**整体 HOLD。** 首次点位 CAS 和比较目录刷新已通过复验。宿主写入在默认回滚日志库中通过故障与并发复验，但新联合事务拒绝了基线可用的既有 SQLite WAL 配置，普通安装、合法拒绝回执和幂等绑定均受影响。

产品 `11b4b9748f5db6f0c8e85dab9a7f55d05445f3a1`，树 `0c4d9acfdc7edf5e4e7d4a981189328dbc4f60ef`。证据 `5139ef4e4caccc0c35f766b5d77f8cf5a4b618fa` 的直接父提交为该产品。基线为 `31d7b3ae30be308690042746eeaba9f5c5d88e7a`。三棵固定树分别导出，复用默认环境依赖，在上次独立样本副本和新建受控状态上执行。仓库无改动文件。本次为 L1 独立复审，核读了固定树提交前 L3。**未执行全量回归（留待里程碑签收）**。

## 原阻断项逐项裁决

### ① 首次点位 CAS 通过

- 新点位路径不存在，首次 GET 返回 200。合法部署及策略以 `expected_revision=1` 发送第一笔 PUT，返回 409 `point_settings_revision_conflict`，新路径仍不存在，旧四库行和文件摘要一致。随后 GET 读回同一空列表。
- 两笔并行 revision 0 使用不同的告警等级，返回一个 200 和一个 409，目录唯一读回胜者的 revision 1 和实际等级。原四库保持一致。并发结束再发过期请求，包含新库在内的五个摘要和行账本均保持一致。证据为 [HTTP](proof/atomic-http.json.gz) 和 [前后台账](proof/atomic-ledger.json)。

### ② 宿主写入部分通过，WAL 兼容性 HOLD

- 两库均为默认 `DELETE` 回滚日志时，标准 ASGI 正常启动、真实 CLI 工厂受控抛错返回 503，四库摘要和行均一致。预检后分别让 launch 表和 binding attempt 表的 INSERT 触发错误，均返回 503，构建、配置、admission、launch 和尝试没有孤立行。
- 同一精确构建先由真实宿主返回合法 `ENGINEERING_LOCK_MISMATCH` 失败回执，再用兼容安装成功绑定。并行的另一笔确切审批因 attempt trigger 失败，原有行全部保全，唯一新增 attempt 属于并发的成功绑定。策略 INSERT 单独故障时，成功绑定及 launch 仍可回读，状态为 `registration_failed`。移除 trigger 后通过 PUT 补登记，重复补登记和绑定均读回同一 trace、同一策略且四库零写。证据为 [独立 HTTP](proof/atomic-http.json.gz)、[行账本](proof/atomic-ledger.json) 和 [新样本重放的宿主回执](replay/repair/storage.json)。
- 对旧样本只改 journal mode，再在同一副本、同一精确 release/Bundle/审批和安装工厂上切换基线与返修树。三条 WAL 路径均复现。根因是 `jimu_host/deployment_registry.py::DeploymentRegistry.install` 在 `ATTACH` 后只允许 `delete/persist/truncate`，`operations.py::bind_installed` 将拒绝传为 503。原《工作台部署登记与七日回流》只要求宿主登记和策略为 SQLite，未规定使用回滚日志。返修前默认入口在 WAL 成功，返修后的 503 虽保全数据，仍使原可用配置无法完成绑定。证据为 [仓库运维文档](product/docs/fe4-operations.md) 和 [各模式 HTTP 汇总](proof/journal-matrix-summary.json)。

| 既有数据库模式 | 基线 | 返修版同一配置的 POST /operations/bind | 返修版 PUT /operations/policy |
| --- | --- | --- | --- |
| 两库 DELETE | 成功、合法拒绝、重放均为 200 | 同样通过 | 200，重放无写 |
| 部署 WAL / 策略 DELETE | 成功、合法拒绝、重放均为 200 | 首次有效绑定、既有成功及合法拒绝的重放均为 503，细节为 `main.journal_mode` | 实际补登基线留下的未登记策略为 200，重放无写 |
| 部署 DELETE / 策略 WAL | 同上 | 同样 503，细节为 `launch_store.journal_mode` | 同上 |
| 两库 WAL | 同上 | 同样 503，先拒绝 `main.journal_mode` | 同上 |

各 WAL 503 保留四库哈希、行以及 journal mode。另用三个未曾绑定目标版本的 WAL 副本重复，从返修版首次绑定 503 开始，以基线成功写入绑定并注入策略写故障，再切回返修版补登记成功。补登记后再次 POST 仍返回 503。原始 HTTP 和台账包括 [仅部署 WAL](proof/fresh-deployment-http.json.gz)、[仅策略 WAL](proof/fresh-policy-http.json.gz)、[双方 WAL](proof/fresh-both-http.json.gz)，及 [部署 WAL 台账](proof/fresh-deployment-ledger.json)、[策略 WAL 台账](proof/fresh-policy-ledger.json)、[双方 WAL 台账](proof/fresh-both-ledger.json)。

**最小修订方向。** 保持已经验证的失败回滚和精确回执。可将新上线评测快照与 build、admission、attempt 放进同一个既有宿主库事务，保留策略库中历史上线快照的只读核证路径与成功绑定后的策略补登。回归应覆盖部署 WAL、策略 WAL、两库 WAL 以及默认回滚日志，并对正常、合法拒绝、故障、补登、重放和并行成功逐项对账。不要以自动改用户 journal mode 代替其原配置的绑定能力。

### ③ 版本比较目录刷新通过

同一真实 Chromium 文档从影响页的精确 Question 基准打开能力中心，用正常 UI 派生并保存 `person_mask_observation@independent-rereview`。返回触发版本目录 GET，原基准和目标仍选中，比较 POST 计数维持 1。新 ref 出现在目录和选项中，明确选择后才产生新 POST。浏览器全程保留同一文档标记。所有四个类型都使用回读目录，初始三选为空且零 POST。证据为 [保留精确双选截图](proof/same-document-refresh.png)、[DOM](proof/same-document-refresh.dom.json) 和 [浏览器网络](proof/independent-browser-http.json.gz)。

先截留真实上游已处理的目录 200，互换两侧之后才放行，方向及请求数保持正确。再截留真实 Question 比较 200，切到 Subject 并完成精确比较后放行，DOM 留在 Subject，有序词条结果及两侧 ref 一致。证据为 [截留数据](proof/independent-browser.json)、[互换结果](proof/directory-after-swap.png) 和 [切标签后结果](proof/old-comparison-after-kind-change.png)。

## 回流、方向与三视口

- 独立 HTTP 只固定 API 使用的 UTC 时钟，以 `[2026-11-24T08:00:00Z, 2026-12-01T08:00:00Z)` 核对起始纳入、末端排除。一致复验无索引/无归档为 `source_missing` 和空合计，无事件但全覆盖为可证零，部分覆盖和缺档保留核验行。对象评分 4 / —、旧 JEV 4 / 1、两协议 Clean Frame 0 / 0，混合执行 4 条、评估 8、JEV 不可计量。另一组复现页面在切部署后拒绝展示旧响应。见 [独立受控索引](proof/runtime-index.json)、[HTTP 原文](proof/runtime-http.json.gz)、[页面数值复核](replay/browser/verified-rendering.json) 和 [七日重放](replay/browser/flow/)。
- 四类 API 分别发送两个方向，读前后四库摘要及行一致。Question 下游断链只沿基准方向，反向点位移到目标。Subject 词条增删反转、移动保留并交换来源，历史 Profile 精确与缺源由重放样本验证。Rule AST 节点和精确离线报告两侧互换。Scenario 使用先前隔离登记的两侧独立设备、签发锁、两个部署同名点位及覆盖状态。两份 Bundle 各自依精确 release 预览，双侧选择前没有 N04 请求。所见覆盖是受控的一侧有归档和一侧可证零。见 [双向 HTTP](proof/direction-http.json.gz)、[读前后台账](proof/direction-ledger.json)、[Scenario 浏览器 N04](proof/scenario-exact-n04.png) 和 [历史 Profile](replay/browser/source-checks.json.gz)。
- 新建样本重跑七模块，规则草稿由工作台实写，发布态由隔离资产管理员登记。离线报告、签发锁、精确 Bundle、宿主 binding、策略和点位通过产品读回。再执行并归档 `stage-e-repair-managed-clean`，宿主 CLI 确认同一 `stage-e-managed@1`、相同 Bundle 和部署，页面从比较穿透至 `CAM-A` 并显示 0 / 0。另一真实 Chromium 会话在前次留存的样本副本上穿透到同部署的旧受控归档。见 [新宿主归档](proof/managed-archive.json)、[新样本绑定输入](replay/repair/inputs.json)、[三视口穿透](replay/repair/) 和 [留存样本穿透](proof/previously-retained-exact-archive.png)。
- 1280×800、1440×900、1920×1080 均有七模块截图和 DOM，并与部署、影响原型同尺寸对照。单 TopBar、页面和主区无横向溢出、比较栏从左起排，详情折叠可用。与原型相比，正式版以紧凑提示和明确的精确选择代替居中示例，部署列承载实际回执和回读控制，1280 点位保存随纵向滚动可达。窄屏 Escape 和焦点归还复验通过。场景设备、离线答复、采集时间与点位索引均明确受控，真实现场采集、在线模型和警报投递没有接入。见 [工作台及原型截图](replay/browser/)。

## 命令、保护路径和未完成项

| 实际执行 | 结果 |
| --- | --- |
| `git archive` 固定产品 11b4b97、基线 31d7b3a 与证据 5139ef4。执行 `git diff --check 723a3ca..5139ef4` 及保护路径差异 | 产品树和证据父链吻合。冻结契约、fixtures、原型、既有阶段证据、OpenAPI、生成 TS 无差异。旧独立报告 316 项原始校验全通过。 |
| `sha256sum -c artifacts/v3_2_stage_e_repair/SHA256SUMS` | 固定导出中缺少清单列出的本地 `__pycache__/probe.cpython-311.pyc`，该文件从未进入证据提交，完整清单校验有一项无法读取。过滤该单项后 154 个固定文件校验通过。证据修订时从 Git 跟踪文件生成清单即可。 |
| 在固定候选树运行 `npm run check:api`、`npm run typecheck`、`npm test -- src/inspection/Impact.test.tsx src/Shell.test.tsx src/capabilities/Center.test.tsx` | 均退出 0，Vitest 3 文件 12 项，jsdom 提示对 `search` 标签的支持，真实 Chromium 流程通过。 |
| `.venv/bin/pytest -q tests/api/test_fe4_operations.py tests/api/test_fe4_feedback.py tests/host/test_deployment_registry.py` | 最后日志打印 6 passed、1 个 TestClient 弃用警告，执行器回收退出码为 143，终止原因未知。按熔断未重试。若需要最小复跑，使用 `pytest -q tests/api/test_fe4_operations.py`。 |
| `bash artifacts/v3_2_stage_e/browser.sh "$D/replay"`，随后直接运行 `source_checks.py`、`verify_evidence.py`、`artifacts/v3_2_stage_e_repair/probe.py`，以及 `python -m jimu_host.execution_cli --archive "$D/replay/repair/state/archive" show --execution-id=stage-e-repair-managed-clean` | 四个重放步骤及独立宿主复读均退出 0。Chrome 与 Vite 和 FastAPI 使用回环端口 25701–25706，依赖使用默认安装。 |
| `python matrix.py {atomic,delete,ledger-wal,policy-wal,both-wal}`，`python wal_fresh.py {deployment,policy,both}`，`python browser.py`，`python runtime.py`，`python direction.py` | 各命令在独立旧样本副本执行。使用端口见脚本的 `REVIEW_PORT` 与保存的服务日志，矩阵、CAS、时钟与浏览器断言均通过。 |
| 核读开发提交前 L3 原始日志 | 写树开始和结束为同一候选树，结束早于提交。Ruff、strict mypy、59 项层边界、1073 项全量、226 schemas 与 17 对 golden fixtures，以及前端生成、构建、类型和 Vitest 均完成。 |

保护和命令见 [Git 与 L3 日志摘要](proof/source-integrity.log)、[全量开发日志](product/artifacts/v3_2_stage_e_repair/gates.log.gz)、[跟踪证据哈希](proof/repair-tracked-checksums.log)、[定向 Pytest](proof/pytest.log) 和 [Vitest](proof/vitest.log)。自有服务按 PID 关闭，原人工验收实例保留。WAL 兼容修订后需重评 APPROVE，终态 Test 由协调者安排。

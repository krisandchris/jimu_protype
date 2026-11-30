# 事项 12 · FE-4 独立 Review · HOLD

候选产品 `be48f7453d3fb802c2a1f5926d6d3e594cd41793`，tree `201f9bc58ddc0007230ff9ccf3145b053157f672`。开发证据 `abaf874ed7f8b7daa0e03c79d4d394ed17bd9e15` 的父提交为候选产品。FE-3 签收产品采用 `006bf40fbe46b5891f699032c199252c1ae4799e`，其 R3 原证据为 `9034880`。本次为 L1 只读审查与定向实测。以下两项为本轮首次发现，尚无产品返工。

## 阻断项

1. **FE4-R1｜回流索引含矛盾的重复 JSON 字段时静默覆盖点位。** 在两个点位共享一个真实已绑定部署的受控索引中，保留唯一的 `fe4-controlled-parking` 事件和真实归档，在同一个事件对象中同时写入 `"point":"A 有档案"` 与 `"point":"B 完整覆盖零事件"`。请求 `POST /api/v1/operations/feedback` 返回 200。A 被报告为完整覆盖零事件，B 则被报告为已有可核验档案，两个视口都显示了这个错误结果。两个独立事件对象重复使用同一执行 ID 时会返回 503。前者绕过了同一语义门禁，因为 [feedback.py](/tmp/jimu-fe4-independent.cC55oj/product/src/jimu/api/feedback.py:143) 直接使用 `model_validate_json`，对象成员重复已在模型校验前丢失。最小修复是在现有类型校验前拒绝任何层级的重复 JSON 成员，保留不可用状态和诊断，并用真实归档回归矛盾点位。 [原始索引](/tmp/jimu-fe4-independent.cC55oj/edge-state/feedback/duplicate-members-input.json) · [API 结果](/tmp/jimu-fe4-independent.cC55oj/independent-edges.json) · [1440](/tmp/jimu-fe4-independent.cC55oj/browser-edges/duplicate-members-1440.png) · [1280](/tmp/jimu-fe4-independent.cC55oj/browser-edges/duplicate-members-1280.png)

2. **FE4-R2｜策略存储失败后，部署登记已写入，页面仍称没有回执。** 以公开 `jimu_host.workbench_app:factory` 启动有可用场景库、空部署账本和可用安装的隔离实例，将 `JIMU_POLICY_DB` 配置成目录，提交正确的场景与 Bundle 审批。宿主已完成绑定，随后登记策略失败，API 返回泛化的 503 `workbench_storage_unavailable`。原页面两尺寸均继续显示「暂无宿主绑定回执。」，实时 GET 已读到一条成功的 `BoundDeployment` 和 `policy=null`。原因是 [operations.py](/tmp/jimu-fe4-independent.cC55oj/product/src/jimu/api/operations.py:234) 先持久写入宿主，再登记策略，而 [Deployment.tsx](/tmp/jimu-fe4-independent.cC55oj/product/frontend/src/inspection/Deployment.tsx:172) 的失败分支只显示错误。最小修复是区分宿主拒绝与已绑定但策略登记失败。保留已写回执和部署身份，返回可定位到策略步骤的诊断，立即回读列表并允许幂等补登记。对可预检的策略路径错误，在提交宿主绑定前报出。 [持久回读](/tmp/jimu-fe4-independent.cC55oj/independent-policy-storage.json) · [1440](/tmp/jimu-fe4-independent.cC55oj/browser-edges/storage-1440.png) · [1280](/tmp/jimu-fe4-independent.cC55oj/browser-edges/storage-1280.png)

## 已复核的行为与来源

- **绑定、拒绝与并发。** 以公开宿主入口启动隔离 FastAPI，发 4 个并发相同审批再重复一次，均为 200，只有一条绑定记录，回执一致。独立调用 `deployment_cli get-attempt` 与 `export-bundle`，逐项核对场景 ref、Bundle、独立导出字节 SHA-256、Category Catalog 与审批策略锁。正常安装的零派发探针为空。错误审批的宿主 CLI 退出 1，stderr 回执是 `BUNDLE_DIGEST_MISMATCH`，HTTP 返回可持久回读的拒绝记录且无策略。切换为真实错装 renderer 夹具后，独立 API 与双视口均收到 `ENGINEERING_LOCK_MISMATCH`，原始路径 `n04/n04/renderer` 可展开；重新提交拒绝保持记录数、原成功选项和原点位。指定不存在的工厂时，宿主入口启动失败。直接启动 API 时，CLI 的 `registry_installation_failed` 传播为 503，未添绑定尝试。该启动行为来自 FE-3 的宿主代码。 [独立 API](/tmp/jimu-fe4-independent.cC55oj/independent-api.json) · [错装 1440](/tmp/jimu-fe4-independent.cC55oj/browser-edges/wrong-1440.png) · [错装 1280](/tmp/jimu-fe4-independent.cC55oj/browser-edges/wrong-1280.png)
- **运维配置与策略。** 同一修订发起两条并发点位写入，HTTP 为 200/409，GET 只有胜出值和下一修订。已登记 `manual_review` 可经公开 `/api/v1/deployments/disposition` 对场景内精确规则的真实 `UNCERTAIN` 试算回执解析。草稿修订回执因不属于 Bundle 目录被拒为 422。期望 `recapture`、项目、点位、带时区的时段字符串和告警级别均从点位配置读回。页内正文明确实际调度和投递由接入方执行，版本页实际告警投递为「—」且注明无来源。 [策略解析与口径](/tmp/jimu-fe4-independent.cC55oj/independent-edges.json)
- **七日回流。** 正常实例两尺寸仅显示「现场回流未接入」，无回流 KPI。受控实例显示「受控工程数据」和真实归档源，A 有一条工程档案，B 完整覆盖合法零，C 覆盖未知，部署全窗口指标显示缺口。用 `execution_cli show` 读取独立重跑生成的物理归档，核对事件执行 ID、准入执行 ID、部署摘要、A 的索引范围，查到 `evaluated`、规划规则评估 4、JEV 违规目标 1、AST UNCERTAIN 0。固定 UTC 时钟下使用同一真实归档，起点和终点前 1 微秒采纳，起点前 1 微秒、终点及未来均排除。无档案标为未核验，定向测试另用两个真实部署证实错配排除。重叠覆盖取并集，同一执行 ID 使用两条事件或跨点位矛盾时整份索引 503 且 UI 无统计。点位、项目、事件发生时间及覆盖声明由上游索引提供，物理回执只封存执行和部署身份。单条索引把同一执行改报同部署另一点位时，本接口无独立现场佐证。受控覆盖只能说明工程联调回执，现场七日历史、实际投递和厂商安装工厂未验证，未连接现场。 [受控 HTTP 与原档](/tmp/jimu-fe4-independent.cC55oj/browser/1440x900/controlled/feedback-reconciled.json) · [时界与错配证据](/tmp/jimu-fe4-independent.cC55oj/independent-edges.json) · [重复记录 UI](/tmp/jimu-fe4-independent.cC55oj/browser-edges/duplicate-1440.png)
- **总览与版本。** 用只读 SQLite 按完整 ref 重算数据来源。总览初始 5 个精确规则版本、2/5 门禁通过、3 个阻断（两条未达标、一条缺报告）、0 点位及 0 宿主登记。绑定和保存后为 1 点位、1 宿主登记；规则条目按发布场景活跃类别和点位策略归属关联。用带真值的离线报告核对 precision / recall 分母，expected=unknown 不纳入分母，缺报告无评测指标。版本目录实列 7 种资产类型，双视口在问项业务 ID、精确双版本和提示词母版间切换。口罩问项的 `mask_absent` 移除，3 份精确规则有对应断链。沿 SQLite 引用索引到精确 Rule 文档并逐项定位 AST 节点；两个问项的 structured_prompt 从资产原文重做行 Diff，与 API、DOM 顺序和红绿颜色一致。停车问项无关联点位、保留上下文行，慢回的口罩响应没有覆盖停车对象。无基线、单版本、同版各有独立反馈。 [复算程序](/tmp/jimu-fe4-independent.cC55oj/provenance.py) · [版本测量](/tmp/jimu-fe4-independent.cC55oj/browser/1440x900/09-impact-prompt.json)
- **说明与边界。** N01 图像质量门禁、N02 选择、N03 对象与 Planner、N04/N05 共同输入就绪、N06/AST 并行和逐目标比较，与冻结 D05 和受控物理归档中的节点状态一致。无规划有效评估为 Clean Frame，逐对象匹配协议另有输出。Git 差异确认核心四层、宿主、冻结契约、WP-A1/A2/A345 夹具和只读原型零差异，运行面未反向依赖 API。写入和归档模型校验经公开宿主 CLI 或既有公开运行时入口。列表层仍直接读取宿主 `binding_attempts` 键和策略 `dispositions` 表，存在私有 SQLite 布局耦合。详情经 get-attempt 回读，权威绑定与归档均来自宿主；未发现本地代算绑定或 UI 模拟指标。

## Playwright 与视觉

- Chromium 148.0.7778.96、Playwright 1.60.0、Node 20.19.6、Vite 7.3.8，独立启动真实 FastAPI / SQLite。用证据所附采集脚本重放全链路，另写脚本验证宿主错装、回流矛盾和策略库失败。原型使用候选只读 Git blob `efc95d936581eacd7cdc19d1c9d0b46ced9cfef8` 与校验过的本机 Tailwind CDN 副本。
- 两尺寸通过从总览筛选精确规则→草稿 AST 试算→面包屑返回并保留筛选→同一行实际离线评测→场景门禁 B、A 分别阻断→恢复和发布锁定→编译→从编译回执部署→从总览行读回点位→版本差异。N01→N06 弹窗 Escape 可关闭并还原焦点。
- 截图逐项与原型对比。总览保留四项 KPI、琥珀阻断与表格骨架；部署页两列独立排布，缺源与点位配置上下相接；影响页保留红绿行和 AST 表；说明弹窗居中且逐节点展示。普通状态 DOM 根宽恰等视口，采集视口主蓝最多一个、表头和操作列 nowrap、面包屑到主标题间距最大 43.5px。无外挂返回条、双层空白或原型测试浮窗。两视口正常流程均是 console.error=0、pageerror=0。真实冲突分支保留原始 409 或 503 网络诊断，页面异常为零。 [1440 对照组图](/tmp/jimu-fe4-independent.cC55oj/browser/1440x900/comparison.png) · [1280 对照组图](/tmp/jimu-fe4-independent.cC55oj/browser/1280x800/comparison.png) · [独立浏览器记录](/tmp/jimu-fe4-independent.cC55oj/browser/run.json)

## 命令、历史与交付范围

| 执行 | 结果 |
| --- | --- |
| `git rev-parse be48f74^{tree}`，`git diff --name-only 9034880 be48f74 -- docs/contracts src/jimu/{contracts,control_plane,compiler,runtime} src/jimu_host docs/ui`，`git diff --check 9034880 be48f74 -- src tests frontend docs artifacts/fe4_review` | tree 匹配，受保护路径零差异，差异格式检查通过 |
| `sha256sum --check --status artifacts/fe4_review/SHA256SUMS`（证据导出根）与 `gzip -cd artifacts/fe4_review/gates-final.log.gz` | 校验通过。原日志开头实列固定 SHA/tree；主环境 2.14.4、兼容环境 2.7.0 实际导入路径指向候选源码，1042+1042、架构 59+59、Schema 和前端门禁均记录退出 0 |
| `ruff check src/jimu/api/{app,feedback,host_cli,inspection,operations,scenes}.py tests/api/test_fe4_feedback.py`；`mypy --strict src/jimu/api`；`python -m jimu.contracts.verify_schemas` | 通过；API 12 个文件；导出核验 226 个 Schema 和 17 对黄金夹具 |
| `python -m pytest -q tests/api/test_fe4_feedback.py tests/architecture/test_layer_boundaries.py` | 60 项通过，15.33 秒 |
| `npm run typecheck`；`npm test -- src/algorithm/Algorithm.test.tsx src/capabilities/Center.test.tsx` | 退出 0，9 项通过 |
| `node artifacts/fe4_review/review.mjs`、`python probe.py`、`python edges.py`、`python policy-storage.py`、`python verified-findings.py`、`python3 provenance.py` | 独立隔离运行成功，复现两项产品问题。自写工具首次有响应字段读取断言和两视口共享账本的断言，均自然退出 1，修正验证代码和隔离状态之后运行；产品无改动 |

开发 `1e56f16` 的初次架构失败、后续 CLI 过程边界修复、浏览器采集选择器两轮、React 非法嵌套和部署布局修复均按开发记录归类。早期全量的退出 1 为测试失败，最终 `be48f74` 双版本的全量数字只核验开发原日志。独立复审无测试因超时、OOM 或外部中断被终止，无产品返工。同项超过两轮修复须由协调者处理。后续独立双版本全量 Test 需等 Review 通过。

产品、既有证据和协调文件无变更。新增的独立材料均在 `/tmp/jimu-fe4-independent.cC55oj`，包括本报告、测试探针、两视口新截图与原始记录。未执行全量回归（留待里程碑签收）。


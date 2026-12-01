# 阶段 B 独立审查 · HOLD

固定产品 `feac98a71164e29a8868fe9a015ffcef63015051`、证据 `c1b33c5a9ebbb64997aaf1ca7f960aa8db91b763`。我使用 Git 导出的只读源码和独立临时数据库，工作区无改动。

## 阻塞项

**N04 默认 v2 静默删除已签发问项里的观察判据。** 在两个激活问项的 `structured_prompt` 各加入 `inspection_criteria` 和 `text`，分别要求排除地面接缝假边界、区分电线阴影与停车线。另设 `instruction` 为已知观察指引、`editor_notes` 为平台元数据，并加入一个未激活问项。真实编译器接受快照，正式宿主经图执行、PNG/SoM 渲染和离线传输归档请求。两个协议均有两个激活问项和四个有序观察任务，均完成评估。V1 请求含两条自定义判据。V2 请求保留任务定义、`instruction` 和字段限制，正确排除未激活问项及平台管理内容，却同时丢失两条业务判据。编排预览共用该选择逻辑，也会省略这些内容。

`src/jimu/prompt_text.py:15` 按固定字段名选择内容，`src/jimu_host/observation_renderer.py:154` 的题级调用还沿用 `include_text=False`。`structured_prompt` 的资产声明允许开放 JSON 对象。要关闭阻塞，须明确可核验的业务判据与管理元数据边界，确保合法判据经 V2 交付到宿主，且不能映射的材料有显式诊断。使用双激活问项的正式离线线包复验。见 [复现脚本](physical/independent.py)、[运行日志](physical/independent.log)、[V1 原始请求](physical/multi-v1-wire.json) 和 [V2 原始请求](physical/multi-v2-wire.json)。

## 实际验证

- **阶段 B 浏览器**。真实 Vite 7.3.8、FastAPI、独立 SQLite 与 Chromium 148.0.7778.96 在 1280×800、1440×900、1920×1080 对照原型截图。三规格均通过 Agent／手建独立路由、需求迁移及刷新、前进后退、手建放弃守卫、一次保存和精确规则刷新；问项、主体与工具完成真实派生、保存、精确读回与折叠。检查了 Agent 不发送写请求、不生成蓝图，及 N05 模式和超时显示未接入。补查空库、无数据源、错误摘要、重复规则、390 像素抽屉 Escape 与焦点。主流程使用 Playwright 1.58.2，阶段 A 和边界复查使用 1.60.0。边界脚本首次退出 1，原因是未初始化的空库返回 503，Playwright 等待空目录状态 30 秒后抛出 TimeoutError。初始化独立空库后，返回 200 空数组并通过边界回放。见 [三规格请求和几何](browser/results.json)、[主流程日志](browser/replay.log)、[边界结果](browser-edge/edge.json)。
- **阶段 A 回归**。从配置副本重放三个同规格的场景列表精确深链、刷新历史、搜索上下文、总览详情回退、变动目录焦点回退、表格局部 PageDown、黏性顶栏与表头、七模块布局以及 390 像素局部横向滚动。无业务写入或页面错误。见 [阶段 A 回放](stage-a-browser/results.json)。
- **N03 字节和精确绑定**。独立执行生产 codec、adapter 和归档，受控客户端收到 `bicycle, electric bicycle`，第二个词保留短语内部空格，词序保持。逐项录入的 `["bicycle, electric bicycle"]` 仍可进入历史声明，预览文本与两个词相同，新协议 codec 在发出请求前明确拒绝这类歧义。从父提交重建旧产物，N03、N04 的 V1 请求字节与本候选的相应协议一致，真实绑定摘要不同，旧 N04 归档可经当前 CLI 回放。当前 1→1、2→2 绑定通过，交叉版本和父提交旧锁配当前安装均返回 `ENGINEERING_LOCK_MISMATCH`，定位 N03/N04。新版定位和真实模型服务未调用。见 [N03 请求](physical/n03-v2-request.json)、[词条与协议日志](physical/check-n03.log)、[绑定矩阵](physical/check-cross-bindings.log)、[历史回放](physical/legacy-replay.json)。
- **N05 输入输出与影响**。真实 API 拒绝数组输入、重复输出键与修改实现锁，保存对象输入及输出字段描述后经目录读回精确摘要，候选到批准正常，发布 422 `breaking_change_requires_review`。定向门禁实测 `tool_input_schema_changed` 定位 `tool_plan_steps[detect].tool_ref`。输入按声明校验为 JSON 对象，现场执行数据未涉及。见 [写读校验](api-check.log)、[发布门禁](api-impact.log)。

## 门禁与变更

1. **独立审查 L1**。只读审查和定向验证。引用证据提交中已授权执行的候选树 L3，不在本次审查重复跑全量。最终签收的独立 Test 保留给后续派发。
2. **变更文件**。仓库零改动。独立报告、脚本、请求字节与截图均保存在此临时目录，未操作原验收服务及其证据。
3. **命令与结果**。独立运行 `PYTHONPATH=src:. .venv/bin/pytest -q tests/api/test_capabilities.py tests/runtime/test_graph_admission.py tests/host/test_grounding_projection.py tests/host/test_parking_observation.py`，67 通过。运行上述 Node/Chromium 主流程、边界和阶段 A 回放，以及 Python 宿主捕获、独立用例、旧归档回放、绑定矩阵和实际 API 验证。运行 `git diff --check`、保护路径差异核验、提交文件与 blob 清单对比及 `sha256sum -c SHA256SUMS`。冻结契约、夹具、原型、FE1–FE4 归档无差异。候选树 `5ae6bcf6e3c3c561da1e1fbad542ab42a9a4d741` 与归档一致，提交前 L3 日志的 Ruff、mypy、架构 59 通过、全量 1057 通过及 1 告警、Schema 导出、生成 API、API 一致性、类型检查、构建、Vitest 14 通过、两项定向 Vitest 6 与 4 通过，全部退出 0。见 [独立定向测试](targeted.log) 和 [固定候选树 L3 日志](artifacts/v3_2_stage_b/gates.log.gz)。
4. 未执行全量回归（留待里程碑签收）

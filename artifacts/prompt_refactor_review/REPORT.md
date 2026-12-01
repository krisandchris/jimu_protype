# 观察提示词重构开发验收

产品候选 `4098711b6346931c716d80eebcdd23f9dc15276b` 直接基于已签收的 `mian@b676e90b`，位于本机同一 Git 仓库的 `krisandchris/prompt-refactor-19` 工作树。原路径的 `mian` 和验收服务保持可用。产品提交与本证据提交分开，均为本地提交。[产品变更清单](product-files.tsv) · [保护路径和服务探测](worktree-and-services.log)

## ① 门禁级别

L3。工单明确要求在固定产品候选运行前端四项命令，并在 Pydantic 2.14.4 与 2.7.0 各运行 Ruff、严格 mypy、层边界、全量 pytest 和 Schema 导出验证。

## ② 变更与约束

- 后端代码集中于 `src/jimu/api/`。观察预览按精确 ID、版本和摘要读取。草稿预览使用当前版本及临时输出字段，经过现有字段 Schema 并检查重复字段。字段判据取输出字段的 `description`，空白时使用既有 `observation_definition`。枚举、布尔、可空、unknown 许可来自声明版或编译版的对应字段。
- 模型片段使用字段键、域和判据。字段判据的源换行折入紧凑文本，编辑区和资产契约保留源文字。枚举值的真实换行和引号保留在展示及返回值中，因此一个逻辑字段行可能跨越多行屏幕文本。`structured_prompt` 在平台资产契约单独呈现并仍可编辑。
- 场景编译完成后，既有精确场景回读从保存的 Bundle 生成联合预览。每个 Bundle 使用一个全局 System Prompt，并按编译目录平铺字段。问项归属保存在平铺数组外的精确引用及行区间，两个问项的同名字段均保留。字符按 Unicode 码点统计，包含文本内的空白和实际换行，以及拼接全局提示、字段行的换行。前端判据实时计数采用原始输入，120 字时无提示，121 字起显示提示。
- 能力中心以 `question_id` 合并目录条目，详情页头保留精确修订选择。工作台依赖抽屉、智能装配已存观察草稿与能力中心共用实际预览 API。版本影响同时保留旧结构化行级 Diff 并展示精简片段的行级 Diff 和真实字符变化。场景交接的全局指令可折叠。
- OpenAPI 和 TypeScript 类型由仓库脚本生成。Tab 采用原生按钮、键盘方向键和受控面板，场景及装配披露采用原生 `details`。视觉基准采用工作台原型 V3.1 的浅底、白卡、分栏和蓝色选中态，Tab 与披露交互参考 Modern Web Guidance。

## ③ 实测结果

| 命令 | Pydantic 2.14.4 | Pydantic 2.7.0 |
| --- | --- | --- |
| `ruff check src/ tests/` | 通过 | 熔断后未启动 |
| `mypy --strict src/` | 通过，120 个源码文件 | 熔断后未启动 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 59 通过 | 熔断后未启动 |
| `pytest -q` | 中断，最后完整进度 41% | 熔断后未启动 |
| `python -m jimu.contracts.verify_schemas` | 熔断后未执行 | 熔断后未启动 |

前端 `npm run generate:api`、产物一致性检查、`npm run typecheck`、`npm run build`、`npm test` 均退出 0，Vitest 9 个通过。开发过程中修复了一项前端测试暴露的缺省字段说明读取问题，固定候选上的前端门禁随后通过。

主环境执行绝对路径 `/mnt/lc/LC/ares_xtws/4_agent/RSI_ares/jimu_protype/.venv/bin/pytest -q` 时，门禁 Runner 在 2026-12-01 10:38:53 确认为退出 143（与 SIGTERM 相符），Runner 与 pytest 进程均已退出。pytest 自身退出码、信号来源和在途用例未知。最后一个完整进度标记为 41%，后有未完成一行的通过点。按 AGENTS.md §6.4 停止测试重试和后续门禁，无全量通过数。[实测门禁日志](gates.log)

待协调者授权后，可从产品工作树执行最小复跑命令 `PYTHONPATH=src:. /mnt/lc/LC/ares_xtws/4_agent/RSI_ares/jimu_protype/.venv/bin/pytest -q`。Schema 验证及 Pydantic 2.7.0 的五项门禁仍待执行。

### Chromium 与真实 API

Chromium 148.0.7778.96 经 Vite 代理访问独立 FastAPI。1280×800 和 1440×900 各完成四项截图以及 DOM、HTTP、API 回执断言。[复验脚本](review.mjs) · [DOM / API 证据](dom-api.json)

| 场景 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 观察问题详情和底部双 Tab | [截图](1440x900/01-observation.png) | [截图](1280x800/01-observation.png) |
| 精确依赖抽屉 | [截图](1440x900/02-dependencies.png) | [截图](1280x800/02-dependencies.png) |
| 版本行级 Diff | [截图](1440x900/03-impact.png) | [截图](1280x800/03-impact.png) |
| 编译交接联合载荷 | [截图](1440x900/04-scene.png) | [截图](1280x800/04-scene.png) |

- 两个问项、三个资产版本，能力中心显示两条问项目录行。详情确认精确 v1→v2、ArrowRight 选中契约 Tab、枚举胶囊中的真实引号和换行，以及用户列出的三处旧文案和可见原始 JSON 转义消失。
- 改写草稿并检查 120/121 个补充平面 Unicode 字符、增删带引号和换行的枚举值、实时预览刷新。原草稿通过 API 回读验证无写入，智能装配里展开该已存草稿得到相同片段。
- 发布快照编译回读显示 3 条规则、2 个精确问项、4 个逻辑字段行。共享问项只出现一次，`outside_marked_bay` 在两个问项各保留一次。联合预览仅一个全局提示，计数 451 字。选中的问项版本差异为 157→163 字，增量 +6 字。
- 两个视口均核对目标组件几何位置，滚动可访问底部 Tab，依赖抽屉内容可见，页面无横向溢出，检测到的浏览器未捕获异常为 0。

### 正式请求与精简预览的边界

`src/jimu/runtime/observation_executor.py` 负责构造 N04 逻辑请求。正式的 `src/jimu_host/observation_renderer.py` 将活跃问项、任务、标注信息、选定的提示词资产与两张图交给现有 VLLM 聊天封装。离线取证走了实际的 `ObservationRenderer` 和 `VllmObservationAdapter`，传输为 `OfflineChatSample`。捕获的单条 `user` 消息含两张图和带 `question_ref`、`prompt_template`、`output_fields` 的 JSON 文本，角色列表中没有 `system`。同一 Bundle 的 API 编排投影另有独立全局指令和紧凑字段行。这是工作台预览和交接功能的实测，正式宿主/运行时发送仍遵循原协议。本次线上模型调用数为 0。[离线脚本](offline_wire.py) · [实际序列化取证](offline-wire.json)

### 复验命令

从产品候选工作树根目录运行。Node 依赖来自 `npm --prefix frontend ci`，浏览器脚本使用本机已安装的 Playwright 与 Chromium。

```bash
export JIMU_MAIN=/mnt/lc/LC/ares_xtws/4_agent/RSI_ares/jimu_protype/.venv/bin
export JIMU_COMPAT=/tmp/jimu-ui-api-py27/bin
export JIMU_CANDIDATE=4098711b6346931c716d80eebcdd23f9dc15276b
export JIMU_PLAYWRIGHT="$HOME/.npm/_npx/e41f203b7505f1fb/node_modules/playwright"
bash artifacts/prompt_refactor_review/gates.sh "$JIMU_CANDIDATE" "$JIMU_MAIN" "$JIMU_COMPAT"
PYTHONPATH=src:. "$JIMU_MAIN/python" artifacts/prompt_refactor_review/offline_wire.py
PYTHONPATH=src:. "$JIMU_MAIN/python" artifacts/prompt_refactor_review/serve.py /tmp/jimu-prompt-refactor-state --port 18119
```

另开终端，在同一工作树的 `frontend/` 目录启动代理。

```bash
node --input-type=module -e 'import { createServer } from "vite"; const server = await createServer({ server: { host: "127.0.0.1", port: 15179, strictPort: true, proxy: { "/api": "http://127.0.0.1:18119" } } }); await server.listen(); server.printUrls();'
```

回到工作树根目录运行。

```bash
JIMU_REVIEW_URL=http://127.0.0.1:15179 \
  JIMU_REVIEW_OUTPUT=artifacts/prompt_refactor_review \
  node artifacts/prompt_refactor_review/review.mjs
```

## ④ 交接

本次为开发自验。独立 Review / Test 由协调者按工单串行派发。

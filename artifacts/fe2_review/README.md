# FE-2 算法工作台验收材料

## 候选与范围

候选实现 `0838ae44b234c7d6403d415b3ca064eaa9b6b120`。验收资料另行提交。清单复用 FE-1 的侧栏和面包屑，入口为「算法工作台 → 待装配清单」。新增 API 位于 `src/jimu/api/`，沿用控制面的封签和 SQLite 版本库、WP-A1 静态编译及运行态试算。冻结契约、冻结夹具与 `src/jimu/{contracts,control_plane,compiler,runtime}` 相对 `fd964d5` 的差异为零。

- 清单显示 SQLite 中已有的规则草稿和用户在清单上显式发起的发布修订。待处理的发布修订留在当前工作台页面会话，保存后正式进入版本库。需求池和蓝图移交均无来源接入。
- 规则与所属类别沿用现有内联 1:1 归属。修订保留 Rule 和 Category 的 ID。保存前显示目标版本，编译通过后通过 API 同时锁定内容摘要与实际回读版本。
- 编辑器支持 Boolean 观察字段、AND/OR 条件组和可选的 Boolean 保护字段。已有 AST 的其他节点保持其声明形状，实时树均可查看。真值表沿用后端 `boolean_trials` 的 Boolean 观察字段范围，最多 5 个字段（243 行）。
- 挂载用例在当前规则编辑会话中有效。业务与 AST 切换、沙箱折叠会保留用例。改动规则后，试算和回归结果需要按当前声明重跑。
- 智能装配预留独立 `AssemblyAdapter`，测试环境未接入生成服务。画布展示四层结构及连接关系，发送不可用。

## 重跑

在仓库根目录准备两个 Python 虚拟环境。此次使用 Python 3.11 虚拟环境，Pydantic 2.14.4 对应 FastAPI 0.165.0，Pydantic 2.7.0 对应 FastAPI 0.115.14。两套环境都装入当前仓库的 `.[dev]`。前端使用 Node 20.19.6 和仓库锁文件。浏览器使用 Playwright 1.60.0 的 Chromium。实际 Python 环境路径为仓库的 `.venv` 和 `/tmp/jimu-ui-api-py27`。

```bash
cd frontend
npm ci
npm run generate:api
npm run typecheck && npm run build && npm test
npm run check:api
cd ..
bash artifacts/fe2_review/gates.sh "$PWD/.venv" /path/to/pydantic-2.7.0-venv
git diff --exit-code fd964d5 -- docs/contracts/frozen docs/contracts/fixtures src/jimu/contracts src/jimu/control_plane src/jimu/compiler src/jimu/runtime
```

命令行门禁完成后，从仓库根目录运行浏览器验收。将 Playwright CLI 的可执行路径加入 `PATH`，或将其 `cli.js` 绝对路径传给 `FE2_PLAYWRIGHT`。每个视口使用不同的临时 SQLite，Vite 和 FastAPI 使用独立的回环端口。脚本退出时清理服务和数据库。

```bash
node artifacts/fe2_review/review.mjs --reference
FE2_OUT=/tmp/jimu-fe2-reference node artifacts/fe2_review/review.mjs --reference-only
```

原型单独由 Chromium 读取原始 HTML。若访问 CDN 受限，设置 `FE2_TAILWIND_CDN` 为已下载的 Tailwind CSS 3.4.17 CDN 脚本路径。此开关仅用于原型渲染。用 `FE2_OUT` 可以把重跑产物写到临时目录。

## 数据与证据

隔离库种入仓库已有的口罩和停车示例，并提供一个派生的停车规则草稿及一个缺少 `mask_absent` 的观察问题 v2 草稿。v2 只写入临时库，旧发布快照仍引用原版。口罩规则的 K3 输入沿用 `tests/api/test_workbench.py::test_wp_a1_truth_table_and_single_row`。脚本在页面手动设置 `face_assessable=unknown` 和 `mask_absent=false`，以真实 HTTP 响应、AST 根节点与页面结果共同核验。

## 正式图索引

| 状态 | 候选 1440×900 | 候选 1280×800 | V3.1 对照 | 逐态差异 |
| --- | --- | --- | --- | --- |
| 待装配清单 | [1440](01_queue_1440.png) | [1280](01_queue_1280.png) | [1440](reference/01_queue_1440.png) · [1280](reference/01_queue_1280.png) | 延用横幅、来源筛选和状态色条。真实草稿与用户发起的发布修订分两行，生命周期在条目中单独显示。 |
| 业务规则与 K3 | [1440](02_business_k3_1440.png) | [1280](02_business_k3_1280.png) | [1440](reference/02_business_k3_1440.png) · [1280](reference/02_business_k3_1280.png) | 候选显示不可变保存目标、内联类别和独立精确依赖抽屉。K3 以真实回包展开深色轨迹，并在同一屏显示 9 组真值。 |
| 实时 AST | [1440](03_live_ast_1440.png) | [1280](03_live_ast_1280.png) | [1440](reference/03_live_ast_1440.png) · [1280](reference/03_live_ast_1280.png) | 候选用点阵与缩进连线展示路径，截图中左分支已由 AND 改为 OR。右侧保持当前会话挂载的用例。 |
| 断链阻断 | [1440](04_blocked_1440.png) | [1280](04_blocked_1280.png) | [1440](reference/04_blocked_1440.png) · [1280](reference/04_blocked_1280.png) | 原型的 v2 移除了盲道字段。真实库的 v2 移除了口罩字段。候选在同一规则的 AST 上标红编译器返回的精确路径，并禁用保存。 |
| 全高智能装配 | [1440](05_assembly_1440.png) | [1280](05_assembly_1280.png) | [1440](reference/05_assembly_1440.png) · [1280](reference/05_assembly_1280.png) | 原型展示模拟生成的四层内容。候选的双栏等宽等高，右侧四层骨架与三段连线均可见，并显示服务未接入。 |

[DOM 与几何](dom.json)记录每态截图前后上下文一致。两个视口的文档宽度分别为 1440 与 1280，页头与面包屑间距均为 24 CSS px，状态条为 3 CSS px。可见实心主蓝按钮分别按五态计为 1、1、1、0、0。固定浮窗、外挂返回、测试视角标记、候选 console.error 和 pageerror 均为 0。可见表头和任务操作文字为单行。装配双栏在 1440×900 各为 578×706，在 1280×800 各为 498×606。每侧面板下方留 24 CSS px。

[HTTP 请求与回包](http.json)中两组视口都得到如下结果。

- 口罩规则交互试算 HTTP 200，根节点 `$.root` 得到 `unknown`，Judgment 为 `UNCERTAIN`，轨迹引用为 `rule-trace/sha256:0cb74b7853401a63b048caf244233b69d80ce12c00a5152a0be3de6e0157b00f`。页面结果与输入见 DOM 中的 02 态。
- 完整真值表 HTTP 200，包含两字段的 9 种组合。挂载两条回归用例，切换 AST 并折叠沙箱后逐条运行，期望与实测分别是 `unknown`、`false`，均保留各自轨迹。另行将保护字段切换为 `mask_absent`，后端仍按实际编辑后的 AST 返回预期结果。
- v2 的唯一编译断点是 `field_not_found`，路径为 `$.root.left.right`。浏览器对比了切换前后的 AST，除问题版本锁外表达式一致。断链期间保存禁用，SQLite 目录回读与进入前一致。
- 继续编辑保留 AST 视图与断点。切回旧锁后恢复保存。确认丢弃后回到原来源筛选。真实保存后独立 GET 回读 `person_visible_no_mask@1.draft.1` 与完整哈希，发布旧版原文保持一致。

## 执行记录

L3 为工单在薄 API 改动时显式授权的双环境门禁。Python/API 和生成物在截图返工时字节一致，所以视觉返工仅重新跑前端门禁和浏览器。

| 命令 | Pydantic 2.14.4 | Pydantic 2.7.0 |
| --- | --- | --- |
| `ruff check src/ tests/` | 通过，退出 0 | 通过，退出 0 |
| `mypy --strict src/` | 112 个源码文件通过，退出 0 | 112 个源码文件通过，退出 0 |
| `pytest -q tests/architecture/test_layer_boundaries.py` | 59 通过，4.54 秒，退出 0 | 59 通过，7.93 秒，退出 0 |
| `pytest -q` | 1,038 通过，337.09 秒，退出 0 | 1,038 通过，537.30 秒，退出 0 |
| `python -m jimu.contracts.verify_schemas` | 226 个 Schema、17 对黄金夹具，退出 0 | 226 个 Schema、17 对黄金夹具，退出 0 |

- `npm run generate:api`、`npm run check:api` 均退出 0，生成差异见 `frontend/openapi.json` 和 `frontend/src/api/schema.d.ts`。生成客户端 `client.ts` 字节一致。
- 最终 `npm run typecheck && npm run build && npm test` 退出 0，7 个 Vitest 用例通过。其中 6 个覆盖 FE-1 现有入口，1 个覆盖 FE-2 来源筛选与编辑返回。无独立 lint 脚本。
- `node artifacts/fe2_review/review.mjs --reference` 退出 0。Playwright 1.60.0 使用 Chromium 148.0.7778.96。产出 10 张正式图和 10 张原型对照图。`--reference-only` 另外运行并退出 0，独立产出 10 张原型图。
- `git diff --check` 和前述冻结路径差异检查退出 0。

## 失败与返工

| 项目 | 发现与复验 |
| --- | --- |
| 原型 K3 回看 | 首次启动退出 1，原型内有两个同名结果。将定位器限定到沙箱结果行，复验通过。涉及采图脚本。 |
| 原型断链回看 | 第二次启动退出 1，所选白线规则的字段在原型 v2 中仍然存在。改用引用已移除盲道字段的原型规则，复验通过。涉及采图脚本。 |
| 候选 K3 视口 | [初始 1440](before/02_business_k3_1440.png) 与 [初始 1280](before/02_business_k3_1280.png) 的展开轨迹占用较多高度。第一轮限制轨迹高度后，1440 截图能看到 9 行，1280 仍只完整显示 [8 行](before/02_business_k3_1280_round1.png)，浏览器命令退出 1。第二轮调整真值表行距与沙箱间距，双视口各 9 行完整可见。 [初始测量](before/dom.json) · [第一轮测量](before/round1-dom.json) |
| 原型装配画布 | 初次截图在原型流式演示尚未结束时采集。最终让浏览器等待真实原型的「移交算法调优」出现再截图，四层内容均已生成。涉及采图脚本。 |

## 变更路径

- 共用导航与生成客户端接线为 `frontend/src/Shell.tsx`、`frontend/src/api/workbench.ts`、`frontend/src/capabilities/Graph.tsx`。生成物为 `frontend/openapi.json`、`frontend/src/api/schema.d.ts`。
- 算法工作台为 `frontend/src/algorithm/{Algorithm.tsx,Algorithm.test.tsx,Composer.tsx,Conditions.tsx,RuleEditor.tsx,Sandbox.tsx,algorithm.css,ast.ts}`。
- 薄 API 与定向测试为 `src/jimu/api/{rule_drafts.py,workbench.py}`、`tests/api/test_workbench.py`。
- 复跑入口为本目录的 `gates.sh`、`review.mjs`、`serve.py`。同目录保存测量、HTTP 证据和正式图，`reference/` 保存原型对照，`before/` 保存返工前证据。

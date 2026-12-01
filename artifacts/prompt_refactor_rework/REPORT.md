# 观察提示词重构复审候选

新产品候选 `1b0cbd7b44cf4d90a9eb1619f08271dc199519d0`。上一产品候选 `4098711`、证据 `dce80a6` 及其全量中断记录均保留。修订依据为独立 Review 的三个阻断项。 [产品变更文件清单](product-files.tsv) · [上一轮开发报告](../prompt_refactor_review/REPORT.md)

## ① 门禁级别

L1 定向修复。生产后端变更在 `src/jimu/api/`，其余产品变更为正式前端、生成契约与定向测试。冻结契约、黄金样本、V3.1 视觉原型、核心三层和宿主路径通过与 `b676e90` 的无差异检查。上一轮证据目录与 `dce80a6` 一致。

## ② 修订内容

1. **题级指引与正式发送边界。** 详情、装配、依赖抽屉、版本影响和场景均标识「观察判据编排预览」。独立题级指引区计入 `observation_definition` 和 `task`、`instruction`、`instructions`、`sections`、`uncertainty` 的已识别文本，同一问项内相同指引只出现一次。其他键留在完整模板和结构化行级 Diff。只改题级指引的已保存版本或未保存工作副本均能反映相应文字，等长替换的 Diff 仍显示一删一增。正式 N04 说明披露实际单条 `user` 线包、图像与 JSON 内容，以及按命中的规则和目标激活问项的范围。场景的 System 是预览角色。
2. **逻辑字段归属。** 场景按编译目录组合题级指引和紧凑字段行。每个逻辑字段旁有行号，点开引用可核对对应问项 ID、版本和摘要。同名字段有独立归属，枚举真实换行留在同一逻辑行。归属和控件标签在投影文本及其计数之外。布局沿用现有卡片和独立原生按钮，参考 Modern Web Guidance。
3. **持久契约与工作副本。** API 的 `contract` 始终是已保存精确版本，临时字段和模板独立返回在 `working_copy`，并携带 `baseline_ref`。页面以单独状态标识工作副本。空白字段说明的输入字数按原输入计，空串为 0。投影采用题级观察定义，字段行写「沿用题级观察定义」，正文在题级区计一次。非空字段说明折合为紧凑字段行。编排统计按 Unicode 码点，包含实际文本、枚举换行和分隔换行，场景总数包含全局指令。

## ③ 实测结果

- Pydantic 2.14.4 下，`ruff check src/jimu/api/capabilities.py src/jimu/api/prompt_previews.py tests/api/test_capabilities.py`、`mypy --strict src/jimu/api`、`pytest -q tests/api/test_capabilities.py` 均通过，API 测试 6 项。回归包含精确 v2/v3 等长指引替换、草稿覆盖前后同一基线、空白回退及持久回读。
- `npm run generate:api` 重新导出，固定候选上的 `npm run check:api`、`npm run typecheck`、`npm run build` 和 `npm test -- src/capabilities/Center.test.tsx src/algorithm/Algorithm.test.tsx` 均通过。 [定向命令完整日志](focused-gates.log)
- Chromium 通过隔离 Vite 和真实 FastAPI 在 1440×900 与 1280×800 实测。覆盖双 Tab、版本切换、仅改工作副本模板、字段 0/120/121 码点、引号与换行枚举、依赖/装配复用、等长版本 Diff、每个逻辑字段的完整精确引用，以及页面可达性。 [浏览器运行](browser.log) · [DOM 与 API](dom-api.json)
- 联合发布快照由真实 FastAPI 编译为 M3.1/2 Bundle `sha256:f528a6b4c076e72e23a0c08cfcab5177cbd2f2d6b7987eef00f2af2908c7fb6c`。浏览器回读与离线正式宿主序列化使用同一 Bundle。预览含 2 个问项、4 个逻辑字段和 520 字。生产渲染器分别在 2 问项/4 个任务、1 问项/2 个任务两种激活范围下序列化。两次实际 wire 都只有一个 `user` 角色，含原图、标注图、宿主指令和 JSON。两问同时激活时，JSON 携带完整 `prompt_template`，包括 `internal_only`、空/非空字段说明及题级观察定义。回包来自离线测试适配器，线上模型调用为 0。 [离线序列化与编排对照](offline-wire.json)

| 页面 | 1440×900 | 1280×800 |
| --- | --- | --- |
| 观察详情与双 Tab | [截图](1440x900/01-observation.png) | [截图](1280x800/01-observation.png) |
| 精确依赖抽屉 | [截图](1440x900/02-dependencies.png) | [截图](1280x800/02-dependencies.png) |
| 等长替换 Diff | [截图](1440x900/03-impact.png) | [截图](1280x800/03-impact.png) |
| 联合预览和逐行归属 | [截图](1440x900/04-scene.png) | [截图](1280x800/04-scene.png) |
| 已保存契约与未保存工作副本 | [截图](1440x900/05-working-copy.png) | [截图](1280x800/05-working-copy.png) |

复验时用 [serve.py](serve.py) 启动临时 SQLite FastAPI（18122），在 `frontend/` 用 Vite `createServer` 将 `/api` 指向 18122，监听 15182。先向 `/api/v1/scenes/compile` POST `{"ref": <临时目录 identity.json 内容>}`，再用相同临时目录运行 [offline_wire.py](offline_wire.py) 生成 `offline-wire.json`，最后运行 [review.mjs](review.mjs)。Python 命令从项目根目录执行，使用 `PYTHONPATH=src:.` 与主环境；浏览器脚本通过 `JIMU_PLAYWRIGHT` 选本机 Playwright。原验收 Vite 与 FastAPI HTTP 探测均为 200。

## ④ 交接

未执行全量回归（留待里程碑签收）

上一轮因退出 143 中断的全量命令及 41% 记录保留，本轮没有复跑或拆批。双环境五项门禁由协调者在本候选复审通过后派独立 Test。
